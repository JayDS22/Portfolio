#!/usr/bin/env python3
"""Weekly portfolio-maintenance cron.

Covers the full 16-item pipeline:
  BLOCKERS: dedup state, rename detection, first-run backfill, chapter sha drift
  HIGH: classification with raw signals, fork/archived filter, actionable commands,
        Claude Code cross-post
  MEDIUM: broken chapter link check, retry/backoff, decision log, mobile screenshot (separate wf)
  EXTRAS: OSS PR tracking, star deltas, paper citations (stubbed), weekly digest file

Usage:
  python scripts/weekly_portfolio_review.py            # weekly diff mode
  python scripts/weekly_portfolio_review.py --backfill # first-run, top 10 only
  python scripts/weekly_portfolio_review.py --dry-run  # print, do not write
"""

from __future__ import annotations
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = REPO_ROOT / "scripts" / ".repo-review-state.json"
DECISION_LOG = REPO_ROOT / "scripts" / "decision-log.md"
DIGEST_DIR = REPO_ROOT / "data" / "digests"
CROSS_POST = REPO_ROOT / ".claude" / "last-review.txt"
CHAPTER_GLOB = "post/chapter-*/index.html"
GH_USER = "JayDS22"
PORTFOLIO_REPO = f"{GH_USER}/Portfolio"
NAG_THRESHOLD_DAYS = 14
DEMOTE_AFTER_FLAGS = 4


# ---------- GitHub API with retry ----------

def _gh_request(url: str, token: str | None = None, retries: int = 3) -> dict | list:
    req = urllib.request.Request(url)
    req.add_header("Accept", "application/vnd.github+json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode())
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as e:
            last_err = e
            time.sleep(2 ** attempt)
    raise RuntimeError(f"GitHub API failed after {retries} tries: {url}: {last_err}")


def fetch_public_repos(token: str | None) -> list[dict]:
    """All public non-fork non-archived repos for GH_USER."""
    repos: list[dict] = []
    page = 1
    while True:
        batch = _gh_request(
            f"https://api.github.com/users/{GH_USER}/repos?per_page=100&page={page}&sort=updated",
            token=token,
        )
        if not isinstance(batch, list) or not batch:
            break
        repos.extend([r for r in batch if not r.get("fork") and not r.get("archived")])
        if len(batch) < 100:
            break
        page += 1
    return repos


def fetch_repo_head_sha(full_name: str, token: str | None) -> str | None:
    try:
        data = _gh_request(f"https://api.github.com/repos/{full_name}/commits?per_page=1", token=token)
        if isinstance(data, list) and data:
            return data[0].get("sha")
    except Exception:
        return None
    return None


def search_user_merged_prs_external(token: str | None) -> list[dict]:
    """PRs authored by GH_USER, merged, NOT in own repos."""
    q = f"author:{GH_USER}+is:pr+is:merged+-user:{GH_USER}"
    url = f"https://api.github.com/search/issues?q={q}&per_page=30&sort=updated"
    try:
        data = _gh_request(url, token=token)
        return data.get("items", []) if isinstance(data, dict) else []
    except Exception:
        return []


# ---------- Chapter inventory ----------

CHAPTER_REPO_RE = re.compile(rf"github\.com/{GH_USER}/([A-Za-z0-9._-]+)")


def scan_chapters() -> dict[str, dict]:
    """Return {chapter_slug: {path, repos: [slug], url: str}}."""
    out: dict[str, dict] = {}
    for p in REPO_ROOT.glob(CHAPTER_GLOB):
        slug = p.parent.name
        text = p.read_text(encoding="utf-8", errors="ignore")
        repos = sorted({m.group(1).rstrip("/)\"'") for m in CHAPTER_REPO_RE.finditer(text)})
        out[slug] = {"path": str(p.relative_to(REPO_ROOT)), "repos": repos}
    return out


def chapter_url_resolves(full_name: str, token: str | None) -> bool:
    try:
        _gh_request(f"https://api.github.com/repos/{full_name}", token=token)
        return True
    except Exception:
        return False


# ---------- State ----------

def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {
        "first_run_done": False,
        "last_run": None,
        "repos": {},        # slug -> {first_seen, last_seen, created_at, flag_count, last_flag, decision, stars_history: [(iso, n)]}
        "chapter_shas": {}, # chapter_slug -> {repo_slug: sha}
    }


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, sort_keys=True))


# ---------- Rename detection ----------

def detect_renames(repos: list[dict], state: dict) -> list[tuple[str, str]]:
    """Return [(old_slug, new_slug)] where new repo's created_at matches a disappeared slug."""
    known = state.get("repos", {})
    current_slugs = {r["name"] for r in repos}
    disappeared = {slug: meta for slug, meta in known.items() if slug not in current_slugs}
    renames: list[tuple[str, str]] = []
    for r in repos:
        if r["name"] in known:
            continue
        created = r.get("created_at")
        for old_slug, old_meta in disappeared.items():
            if old_meta.get("created_at") == created:
                renames.append((old_slug, r["name"]))
                break
    return renames


# ---------- Classification ----------

def classify(repo: dict) -> tuple[str, list[str]]:
    """Return (bucket, reasons[]). Bucket: chapter|independent|skip."""
    reasons = []
    size = repo.get("size", 0)
    stars = repo.get("stargazers_count", 0)
    has_desc = bool(repo.get("description"))
    topics = repo.get("topics", [])
    language = repo.get("language")
    pushed = repo.get("pushed_at", "")
    has_homepage = bool(repo.get("homepage"))

    if size < 50:
        return "skip", ["size <50KB, likely empty or framework-only"]
    if not has_desc and not topics:
        return "skip", ["no description, no topics"]

    chapter_signals = 0
    if size >= 500: chapter_signals += 1; reasons.append(f"size={size}KB")
    if stars >= 2: chapter_signals += 1; reasons.append(f"{stars} stars")
    if len(topics) >= 2: chapter_signals += 1; reasons.append(f"{len(topics)} topics")
    if language in {"Python", "TypeScript", "Rust", "Go", "C++", "Swift"}: chapter_signals += 1; reasons.append(f"lang={language}")
    if has_homepage: chapter_signals += 1; reasons.append("has homepage")

    if chapter_signals >= 3:
        return "chapter", reasons
    if chapter_signals >= 1:
        return "independent", reasons
    return "skip", reasons or ["low signal"]


# ---------- Issue body ----------

def gh_issue_upsert(title: str, body: str, label: str, dry_run: bool) -> str | None:
    """Upsert a weekly issue. If one with same title exists and is open, update it."""
    if dry_run:
        print(f"[DRY RUN] would upsert issue: {title}")
        print(body[:2000])
        return None
    existing = subprocess.run(
        ["gh", "issue", "list", "--repo", PORTFOLIO_REPO, "--label", label, "--state", "open", "--json", "number,title", "--limit", "20"],
        capture_output=True, text=True, check=True,
    )
    items = json.loads(existing.stdout or "[]")
    match = next((i for i in items if i["title"] == title), None)
    if match:
        subprocess.run(["gh", "issue", "edit", str(match["number"]), "--repo", PORTFOLIO_REPO, "--body", body], check=True)
        return f"updated #{match['number']}"
    out = subprocess.run(
        ["gh", "issue", "create", "--repo", PORTFOLIO_REPO, "--title", title, "--body", body, "--label", label],
        capture_output=True, text=True, check=True,
    )
    return out.stdout.strip()


def build_issue_body(sections: dict[str, list[str]]) -> str:
    parts = [
        "_Generated by `scripts/weekly_portfolio_review.py`. Tick the checkboxes as you decide._",
        "",
    ]
    for header, lines in sections.items():
        if not lines:
            continue
        parts.append(f"## {header}")
        parts.extend(lines)
        parts.append("")
    return "\n".join(parts)


# ---------- Main ----------

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backfill", action="store_true", help="first-run mode, top 10 only")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    token = os.environ.get("GITHUB_TOKEN") or None
    today = dt.date.today().isoformat()
    state = load_state()
    mode = "backfill" if args.backfill or not state.get("first_run_done") else "weekly"

    try:
        repos = fetch_public_repos(token)
    except RuntimeError as e:
        print(f"GitHub API unreachable, skipping run: {e}", file=sys.stderr)
        return 0

    # Chapter inventory and rename detection
    chapters = scan_chapters()
    chaptered_slugs = {r for c in chapters.values() for r in c["repos"]}
    renames = detect_renames(repos, state)

    # Classification pass
    sections: dict[str, list[str]] = {
        "Renamed repos (update chapter URLs)": [],
        "Chapter candidates": [],
        "Independent projects (quick-add to about/)": [],
        "Chapters with upstream drift": [],
        "Broken chapter links (deleted or private repo)": [],
        "External OSS contributions this week": [],
        "Star delta leaders (last 7 days)": [],
        "Skipped (low-signal)": [],
        "Potential paper citations (unverified, stub)": [],
    }

    for old_slug, new_slug in renames:
        sections["Renamed repos (update chapter URLs)"].append(
            f"- [ ] `{old_slug}` → `{new_slug}` — grep portfolio for the old slug and swap URLs"
        )

    # Determine candidate set
    now = dt.datetime.now(dt.timezone.utc)
    seven_days_ago = now - dt.timedelta(days=7)
    new_slugs = {r["name"] for r in repos} - set(state.get("repos", {}).keys())
    recently_pushed = {
        r["name"] for r in repos
        if r.get("pushed_at") and dt.datetime.fromisoformat(r["pushed_at"].replace("Z", "+00:00")) > seven_days_ago
    }
    candidate_slugs = new_slugs | (recently_pushed if mode != "backfill" else set())

    if mode == "backfill":
        ranked = sorted(repos, key=lambda r: (
            r.get("stargazers_count", 0) * 10
            + (r.get("size", 0) // 100)
        ), reverse=True)
        candidate_slugs = {r["name"] for r in ranked[:10]}

    by_slug = {r["name"]: r for r in repos}
    for slug in sorted(candidate_slugs):
        if slug not in by_slug:
            continue
        if slug in chaptered_slugs:
            continue
        r = by_slug[slug]
        bucket, reasons = classify(r)

        # dedup state: nag count, demote after N flags
        meta = state["repos"].get(slug, {"first_seen": today, "flag_count": 0, "decision": None, "created_at": r.get("created_at")})
        meta["last_seen"] = today
        meta["flag_count"] = meta.get("flag_count", 0) + 1
        meta["last_flag"] = today
        state["repos"][slug] = meta

        if meta["flag_count"] >= DEMOTE_AFTER_FLAGS:
            # silently demote: skip from the issue but keep in state for history
            continue

        nag = f" (flagged {meta['flag_count']}x)" if meta["flag_count"] > 1 else ""
        line = (
            f"- [ ] **{slug}**{nag} — {r.get('description') or '_no description_'}\n"
            f"  signals: {', '.join(reasons)}\n"
            f"  [{r['html_url']}]({r['html_url']}) · created {r.get('created_at', '?')[:10]} · pushed {r.get('pushed_at', '?')[:10]}\n"
            f"  action: `/add-project chapter-N from {r['html_url']}`" if bucket == "chapter" else
            f"- [ ] **{slug}**{nag} — {r.get('description') or '_no description_'} · [repo]({r['html_url']})\n"
            f"  signals: {', '.join(reasons)}"
        )
        if bucket == "chapter":
            sections["Chapter candidates"].append(line)
        elif bucket == "independent":
            sections["Independent projects (quick-add to about/)"].append(line)
        else:
            sections["Skipped (low-signal)"].append(line)

    # Chapter sha drift
    chapter_sha_state = state.setdefault("chapter_shas", {})
    for chapter, meta in chapters.items():
        for repo_slug in meta["repos"]:
            full = f"{GH_USER}/{repo_slug}"
            current_sha = fetch_repo_head_sha(full, token)
            if not current_sha:
                continue
            last = chapter_sha_state.get(chapter, {}).get(repo_slug)
            if last and last != current_sha:
                sections["Chapters with upstream drift"].append(
                    f"- [ ] `{chapter}` → `{repo_slug}` moved from `{last[:7]}` → `{current_sha[:7]}`. Review chapter body."
                )
            chapter_sha_state.setdefault(chapter, {})[repo_slug] = current_sha

    # Broken chapter links
    for chapter, meta in chapters.items():
        for repo_slug in meta["repos"]:
            if not chapter_url_resolves(f"{GH_USER}/{repo_slug}", token):
                sections["Broken chapter links (deleted or private repo)"].append(
                    f"- [ ] `{chapter}` points at `{repo_slug}` which no longer resolves (deleted / private / renamed without redirect)."
                )

    # External OSS contributions
    prs = search_user_merged_prs_external(token)
    recent_prs = [p for p in prs if p.get("closed_at") and dt.datetime.fromisoformat(p["closed_at"].replace("Z", "+00:00")) > seven_days_ago]
    for p in recent_prs[:15]:
        repo_full = "/".join(p["html_url"].split("/")[3:5])
        sections["External OSS contributions this week"].append(
            f"- [ ] [{repo_full}#{p['number']}]({p['html_url']}): {p['title']}"
        )

    # Star deltas
    for r in repos:
        slug = r["name"]
        stars_now = r.get("stargazers_count", 0)
        history = state["repos"].get(slug, {}).get("stars_history", [])
        prev = history[-1][1] if history else stars_now
        if stars_now - prev >= 3:
            sections["Star delta leaders (last 7 days)"].append(
                f"- [ ] `{slug}`: {prev} → {stars_now} (+{stars_now - prev}) · [repo]({r['html_url']})"
            )
        history.append((today, stars_now))
        state["repos"].setdefault(slug, {})["stars_history"] = history[-12:]
        state["repos"][slug].setdefault("created_at", r.get("created_at"))

    # Paper citation stub
    sections["Potential paper citations (unverified, stub)"].append(
        "_Not implemented — would need Semantic Scholar API integration. Flagged as design hook._"
    )

    body = build_issue_body(sections)
    year, week, _ = dt.date.today().isocalendar()
    title = f"Weekly portfolio review: {year}-W{week:02d} ({mode} mode)"
    result = gh_issue_upsert(title, body, "portfolio-maintenance", args.dry_run)
    print(f"issue: {result or 'dry-run'}")

    # Weekly digest
    if not args.dry_run:
        DIGEST_DIR.mkdir(parents=True, exist_ok=True)
        (DIGEST_DIR / f"{year}-W{week:02d}.md").write_text(f"# Portfolio digest {year}-W{week:02d}\n\n{body}")

    # Cross-post for Claude Code hook
    if not args.dry_run:
        CROSS_POST.parent.mkdir(parents=True, exist_ok=True)
        CROSS_POST.write_text(
            f"Weekly portfolio review ran {today}.\n"
            f"Open issue: {title}\n"
            f"Chapter candidates: {len(sections['Chapter candidates'])}\n"
            f"Independents: {len(sections['Independent projects (quick-add to about/)'])}\n"
            f"Drift / broken: {len(sections['Chapters with upstream drift']) + len(sections['Broken chapter links (deleted or private repo)'])}\n"
        )

    # Decision log
    if not args.dry_run:
        with DECISION_LOG.open("a", encoding="utf-8") as f:
            f.write(f"\n## {today} ({mode})\n")
            f.write(f"- {len(new_slugs)} new, {len(recently_pushed)} recently pushed, {len(renames)} renames detected\n")
            f.write(f"- Chapter candidates: {len(sections['Chapter candidates'])}\n")
            f.write(f"- Independents: {len(sections['Independent projects (quick-add to about/)'])}\n")
            f.write(f"- OSS contributions: {len(recent_prs)}\n")

    # Finalize state
    state["first_run_done"] = True
    state["last_run"] = today
    if not args.dry_run:
        save_state(state)

    print(f"mode={mode} new={len(new_slugs)} recent={len(recently_pushed)} renames={len(renames)} drift={len(sections['Chapters with upstream drift'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
