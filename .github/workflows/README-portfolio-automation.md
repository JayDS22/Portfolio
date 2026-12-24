# Portfolio automation

Three cron workflows + one Python script keep the portfolio in sync with GitHub without
auto-generating content that would read as AI slop.

## What runs when

| Workflow | Trigger | What it does |
|----------|---------|--------------|
| `sync-github-projects.yml` | Daily 07:00 UTC | Refreshes `data/github.json` from the GitHub API. Powers the `/explore/` 3D graph. Commits only if JSON changed. |
| `weekly-portfolio-review.yml` | Mondays 12:00 UTC | Scans for new repos, renamed repos, chapter drift, broken chapter links, OSS PRs, star deltas. Opens a GitHub issue titled `Weekly portfolio review: YYYY-WW` with actionable checklists. Also writes `data/digests/YYYY-W##.md` and updates `scripts/.repo-review-state.json`. |
| `chapter-mobile-check.yml` | PR touching `post/chapter-*/**` | Screenshots the changed chapters at 375×812 mobile viewport using Playwright, uploads as a PR artifact for 30 days. Catches responsive breakage before merge. |
| `main.yml` | Push to main | Deploys to GitHub Pages. |

## The pipeline, end to end

1. You push a new repo to `github.com/JayDS22/<slug>`.
2. Next day: `sync-github-projects.yml` picks it up, adds it to `data/github.json`, and it appears on the `/explore/` 3D graph automatically.
3. Next Monday: `weekly-portfolio-review.yml` notices the new repo and classifies it (chapter candidate / independent project / skip) using repo signals: size, stars, topics, language, homepage, description.
4. It opens / updates a GitHub issue titled `Weekly portfolio review: YYYY-WW` with a checklist row per repo, showing the classification suggestion and a copy-paste command like `/add-project chapter-N from https://github.com/JayDS22/<slug>`.
5. The script also writes `.claude/last-review.txt` (gitignored) so a Claude Code session opening the Portfolio dir can detect there's a pending review.
6. You act on the issue by running the suggested command, or editing `about/index.html`, or ticking "skip".
7. The state file `scripts/.repo-review-state.json` tracks which repos have been flagged and how many times, so Week 2 doesn't re-show Week 1's unresolved items as if they're new.
8. After 4 consecutive flags with no decision, a repo silently demotes out of the issue (still in state for history).

## State file schema

`scripts/.repo-review-state.json`:

```json
{
  "first_run_done": true,
  "last_run": "2026-12-29",
  "repos": {
    "<slug>": {
      "first_seen": "2026-12-01",
      "last_seen": "2026-12-29",
      "created_at": "2026-11-15T...",
      "flag_count": 2,
      "last_flag": "2026-12-29",
      "decision": null,
      "stars_history": [["2026-12-22", 3], ["2026-12-29", 5]]
    }
  },
  "chapter_shas": {
    "chapter-10": { "apap-mcp-service-layer": "<sha>" }
  }
}
```

## Classification signals

Each new/updated repo is scored on five chapter signals:

- `size >= 500KB` → +1
- `stargazers_count >= 2` → +1
- `len(topics) >= 2` → +1
- `language in {Python, TypeScript, Rust, Go, C++, Swift}` → +1
- `has homepage` → +1

| Chapter signals | Bucket |
|-----------------|--------|
| ≥ 3 | **Chapter candidate** |
| 1-2 | **Independent project** |
| 0 (or missing desc+topics, or size <50KB) | **Skip** |

The classification is a *suggestion* — the issue shows raw signals so you can override.

## Rename detection

A "new" repo whose `created_at` matches a previously-known repo whose slug is now missing is flagged as a RENAME (not a new repo). The issue shows `old_slug → new_slug` with a prompt to grep the portfolio for the old slug and swap URLs.

## Chapter drift detection

For every repo referenced from a chapter page, the script tracks the repo's current HEAD sha in `chapter_shas` state. When the sha moves, the chapter is flagged for content review ("APAP has 23 new commits since you last touched chapter-10").

## Broken chapter link check

For every chapter page's referenced GitHub repo, the script hits the API to confirm it still resolves. 404s / private / deleted repos surface as "Broken chapter links."

## OSS contribution tracking

`gh search issues --author=JayDS22 --is=pr --is=merged -user:JayDS22` finds merged PRs in external orgs in the last 7 days. Surfaced for potential "recent OSS contributions" line on the home page.

## Star delta tracking

Each run records stargazer counts per repo (last 12 weeks). Any repo that gained ≥ 3 stars in a week shows up in the star-delta section. Useful for spotting which case study is pulling traffic.

## Paper citation tracking

Currently stubbed with a design-hook line. To enable: add a Semantic Scholar API call in `scripts/weekly_portfolio_review.py` that greps for `github.com/JayDS22/<slug>` in paper references. False positives will be high; treat results as prompts to verify.

## Email digest

Not shipped. Each run writes `data/digests/YYYY-W##.md` which you can pipe to any email service (Zapier, Resend, Buttondown) manually. Shipping an email sender here would mean carrying SMTP secrets in the Actions config.

## Mobile screenshot on PRs

`chapter-mobile-check.yml` runs on any PR that touches `post/chapter-*/**` or `css/modern.css`. It spins up a local server, screenshots each changed chapter at 375×812, uploads as a PR artifact. Open the artifact in the PR UI to catch mobile breakage before merging.

## Local dev

```bash
# Dry-run (no commits, no issue, prints what it would do)
python scripts/weekly_portfolio_review.py --dry-run

# Backfill mode (first run, top 10 only)
python scripts/weekly_portfolio_review.py --backfill

# Normal weekly run
python scripts/weekly_portfolio_review.py
```

## Maintenance

- Classification heuristic lives in `classify()` in `scripts/weekly_portfolio_review.py`. Edit as your bar changes.
- State file is git-tracked so recovery after a lost workflow run is possible; delete it to force a backfill.
- Decision log at `scripts/decision-log.md` is append-only — a human-readable audit trail.
- `.claude/last-review.txt` is gitignored and local-only. If you want Claude Code to surface it on Portfolio entry, add a `SessionStart` hook that reads it.
