# The Consensus Board — Full PPR Rankings

A self-updating fantasy football rankings site. Twice a day it pulls fresh ADP
from multiple fantasy platforms, averages them into a consensus rank at every
position, and republishes — with player headshots, injury designations, and the
latest news attached to each player.

## How it works

```
GitHub Actions (cron, 2x daily)
        │
        ▼
scripts/fetch_data.py  ──►  docs/data/data.json  ──►  GitHub Pages serves docs/
```

- **Frontend**: `docs/index.html` — a single static page. Position tabs
  (Overall / QB / RB / WR / TE / K / D-ST), search, click any player to expand
  per-site ADP, injury report, and recent headlines.
- **Data**: `scripts/fetch_data.py` aggregates, with each source failing
  gracefully if unreachable:
  | Source | What it provides | Key needed |
  |---|---|---|
  | Sleeper | Full player DB, injury status + notes, headshot IDs | No |
  | Fantasy Football Calculator | PPR ADP from thousands of real drafts | No |
  | ESPN Fantasy | ADP + league-wide news feed | No |
  | FantasyPros | Consensus ADP that itself blends ESPN, Sleeper, NFL.com, RTSports, and more | Free key (optional) |
- **Headshots**: ESPN's CDN first, Sleeper's CDN as fallback, monogram avatar
  as final fallback. Team logos for D/ST.
- **Scheduler**: `.github/workflows/update.yml` runs at 6 AM and 6 PM Pacific.

### About the "top 5 sites" requirement
The two keyless ADP sources (FFC, ESPN) get you real multi-site consensus on
day one. Adding a free FantasyPros API key (https://www.fantasypros.com/apis/)
is the highest-leverage upgrade: their ADP is already an aggregate of the major
platforms (ESPN, Sleeper, NFL.com, RTSports, FFC), so with it the board
effectively reflects 5+ sites. To add another source directly, write one
function in `fetch_data.py` returning `{player_key: adp}` and append it to
`ADP_SOURCES` — the spread bars and consensus math pick it up automatically.

## Deploy (one time, ~5 minutes)

1. Create a new GitHub repository and push this folder to it.
2. Repo **Settings → Pages** → Source: *Deploy from a branch* →
   Branch: `main`, Folder: `/docs` → Save.
3. (Optional) **Settings → Secrets and variables → Actions** → add
   `FANTASYPROS_API_KEY`.
4. Go to the **Actions** tab → "Update rankings twice daily" → **Run workflow**
   to do the first live fetch immediately.

Your site is live at `https://<your-username>.github.io/<repo-name>/` and will
refresh itself twice a day from then on.

## Run locally

```bash
python3 scripts/fetch_data.py          # live fetch (needs internet)
python3 scripts/fetch_data.py --demo   # offline sample data
python3 -m http.server -d docs 8000    # open http://localhost:8000
```

## Notes

- The repo ships with demo data so the site renders before your first fetch.
- All endpoints used are public/undocumented-but-open APIs intended for
  personal use; keep it personal-scale (a fetch twice a day is well within
  polite usage). If any site changes its API, that source is skipped and the
  consensus is built from the rest.
- Times in the workflow are UTC; edit the two `cron:` lines to change schedule.
