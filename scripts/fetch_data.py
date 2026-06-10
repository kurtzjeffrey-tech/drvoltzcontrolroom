#!/usr/bin/env python3
"""
PPR Rankings Aggregator
=======================
Pulls player data, injury status, headshots, multi-site ADP, and news,
then writes a single docs/data/data.json consumed by the static site.

Sources (each fails gracefully if unreachable):
  1. Sleeper        - full player database, injury status, headshot IDs (no key)
  2. FFC            - Fantasy Football Calculator PPR ADP from real drafts (no key)
  3. ESPN           - fantasy API ADP + league-wide news feed (no key)
  4. FantasyPros    - consensus ADP across major sites (optional free API key,
                      set env var FANTASYPROS_API_KEY)
  5. (extensible)   - add more sources to ADP_SOURCES below

Consensus rank = average of available ADP values per player. The site shows
the per-source spread so you can see where sites disagree.

Usage:
  python3 scripts/fetch_data.py            # live fetch
  python3 scripts/fetch_data.py --demo     # generate sample data (no network)
"""

import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SEASON = int(os.environ.get("SEASON", datetime.now().year))
OUT_PATH = Path(__file__).resolve().parent.parent / "docs" / "data" / "data.json"
MAX_PLAYERS = 350
POSITIONS = ["QB", "RB", "WR", "TE", "K", "DEF"]

UA = {"User-Agent": "Mozilla/5.0 (ppr-rankings personal project)"}


def http_json(url, headers=None, timeout=30):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def norm_name(name):
    """Normalize player names for cross-source matching."""
    name = name.lower().strip()
    name = re.sub(r"\b(jr|sr|ii|iii|iv|v)\.?$", "", name).strip()
    name = re.sub(r"[^a-z ]", "", name)
    name = re.sub(r"\s+", " ", name)
    return name


def key(name, pos):
    pos = "DEF" if pos in ("DST", "D/ST", "DEF") else pos
    return f"{norm_name(name)}|{pos}"


# ---------------------------------------------------------------- Sleeper ---

def fetch_sleeper_players():
    """Returns dict: match_key -> player record (bio, injury, headshot ids)."""
    data = http_json("https://api.sleeper.app/v1/players/nfl")
    players = {}
    for pid, p in data.items():
        pos = p.get("position")
        if pos not in POSITIONS or not p.get("full_name") and pos != "DEF":
            continue
        name = p.get("full_name") or f"{p.get('first_name','')} {p.get('last_name','')}".strip()
        if pos == "DEF":
            name = f"{p.get('first_name','')} {p.get('last_name','')}".strip()
        rec = {
            "name": name,
            "pos": pos,
            "team": p.get("team"),
            "age": p.get("age"),
            "status": p.get("status"),
            "injury_status": p.get("injury_status"),
            "injury_part": p.get("injury_body_part"),
            "injury_notes": p.get("injury_notes"),
            "news_updated": p.get("news_updated"),
            "years_exp": p.get("years_exp"),
            "sleeper_id": pid,
            "espn_id": p.get("espn_id"),
            "search_rank": p.get("search_rank"),
        }
        players[key(name, pos)] = rec
    return players


# ------------------------------------------------------------ ADP sources ---

def adp_ffc():
    url = f"https://fantasyfootballcalculator.com/api/v1/adp/ppr?teams=12&year={SEASON}"
    data = http_json(url)
    out = {}
    for p in data.get("players", []):
        pos = p.get("position")
        pos = "DEF" if pos == "DEF" else pos
        if pos == "PK":
            pos = "K"
        out[key(p["name"], pos)] = float(p["adp"])
    return out


ESPN_POS = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "DEF"}

def adp_espn():
    url = (f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{SEASON}"
           f"/segments/0/leaguedefaults/3?view=kona_player_info")
    flt = {"players": {"limit": 400, "sortAdp": {"sortAsc": True, "sortPriority": 1}}}
    data = http_json(url, headers={"X-Fantasy-Filter": json.dumps(flt)})
    out = {}
    for p in data.get("players", []):
        info = p.get("player", {})
        pos = ESPN_POS.get(info.get("defaultPositionId"))
        adp = (info.get("ownership") or {}).get("averageDraftPosition")
        if pos and adp and adp > 0:
            out[key(info.get("fullName", ""), pos)] = round(float(adp), 1)
    return out


def adp_fantasypros():
    api_key = os.environ.get("FANTASYPROS_API_KEY")
    if not api_key:
        raise RuntimeError("FANTASYPROS_API_KEY not set (optional source, skipping)")
    url = (f"https://api.fantasypros.com/public/v2/json/nfl/{SEASON}"
           f"/consensus-rankings?type=adp&scoring=PPR&position=ALL")
    data = http_json(url, headers={"x-api-key": api_key})
    out = {}
    for p in data.get("players", []):
        pos = p.get("player_position_id", "")
        pos = "DEF" if pos == "DST" else pos
        adp = p.get("rank_ave") or p.get("rank_ecr")
        if pos in POSITIONS and adp:
            out[key(p.get("player_name", ""), pos)] = round(float(adp), 1)
    return out


# Add new sources here: ("Label", callable returning {match_key: adp_float})
ADP_SOURCES = [
    ("FFC", adp_ffc),
    ("ESPN", adp_espn),
    ("FantasyPros", adp_fantasypros),
]


# ----------------------------------------------------------------- News -----

def fetch_espn_news(limit=60):
    url = f"https://site.api.espn.com/apis/site/v2/sports/football/nfl/news?limit={limit}"
    data = http_json(url)
    items = []
    for a in data.get("articles", []):
        athlete_ids = []
        for cat in a.get("categories", []):
            if cat.get("type") == "athlete" and cat.get("athleteId"):
                athlete_ids.append(str(cat["athleteId"]))
        items.append({
            "headline": a.get("headline"),
            "description": a.get("description"),
            "published": a.get("published"),
            "link": (a.get("links", {}).get("web", {}) or {}).get("href"),
            "athlete_ids": athlete_ids,
        })
    return items


# ----------------------------------------------------------------- Build ----

def headshot_urls(rec):
    urls = []
    if rec.get("espn_id"):
        urls.append(f"https://a.espncdn.com/i/headshots/nfl/players/full/{rec['espn_id']}.png")
    if rec.get("sleeper_id") and rec["pos"] != "DEF":
        urls.append(f"https://sleepercdn.com/content/nfl/players/thumb/{rec['sleeper_id']}.jpg")
    if rec["pos"] == "DEF" and rec.get("team"):
        urls.append(f"https://sleepercdn.com/images/team_logos/nfl/{rec['team'].lower()}.png")
    return urls


def build():
    print(f"Building data for {SEASON} season...")
    players = {}
    try:
        players = fetch_sleeper_players()
        print(f"  Sleeper: {len(players)} players")
    except Exception as e:
        print(f"  Sleeper FAILED: {e}", file=sys.stderr)

    adp_data, source_names = {}, []
    for label, fn in ADP_SOURCES:
        try:
            result = fn()
            if result:
                adp_data[label] = result
                source_names.append(label)
                print(f"  ADP {label}: {len(result)} players")
        except Exception as e:
            print(f"  ADP {label} skipped: {e}", file=sys.stderr)

    if not adp_data:
        print("ERROR: no ADP sources available; keeping previous data.json", file=sys.stderr)
        sys.exit(1)

    news = []
    try:
        news = fetch_espn_news()
        print(f"  News: {len(news)} articles")
    except Exception as e:
        print(f"  News FAILED: {e}", file=sys.stderr)

    # union of all players that have an ADP anywhere
    all_keys = set()
    for src in adp_data.values():
        all_keys.update(src.keys())

    out_players = []
    for k in all_keys:
        rec = players.get(k)
        name, pos = k.split("|")
        adps = {label: src[k] for label, src in adp_data.items() if k in src}
        consensus = round(sum(adps.values()) / len(adps), 1)
        espn_id = str(rec.get("espn_id")) if rec and rec.get("espn_id") else None
        player_news = [n for n in news if espn_id and espn_id in n["athlete_ids"]][:5]
        out_players.append({
            "name": rec["name"] if rec else name.title(),
            "pos": pos,
            "team": rec.get("team") if rec else None,
            "age": rec.get("age") if rec else None,
            "yrs": rec.get("years_exp") if rec else None,
            "injury": {
                "status": rec.get("injury_status") if rec else None,
                "part": rec.get("injury_part") if rec else None,
                "notes": rec.get("injury_notes") if rec else None,
                "updated": rec.get("news_updated") if rec else None,
            },
            "adp": adps,
            "consensus": consensus,
            "headshots": headshot_urls(rec) if rec else [],
            "news": [{k2: n[k2] for k2 in ("headline", "description", "published", "link")}
                     for n in player_news],
        })

    out_players.sort(key=lambda p: p["consensus"])
    out_players = out_players[:MAX_PLAYERS]
    for i, p in enumerate(out_players, 1):
        p["overall_rank"] = i
    pos_counts = {}
    for p in out_players:
        pos_counts[p["pos"]] = pos_counts.get(p["pos"], 0) + 1
        p["pos_rank"] = pos_counts[p["pos"]]

    payload = {
        "updated": datetime.now(timezone.utc).isoformat(),
        "season": SEASON,
        "scoring": "PPR",
        "sources": source_names,
        "league_news": [{k2: n[k2] for k2 in ("headline", "description", "published", "link")}
                        for n in news[:20]],
        "players": out_players,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, indent=1))
    print(f"Wrote {len(out_players)} players -> {OUT_PATH}")


# ----------------------------------------------------------------- Demo -----

def build_demo():
    """Offline sample so the site renders before the first live fetch."""
    import random
    random.seed(7)
    sample = [
        ("Ja'Marr Chase", "WR", "CIN"), ("Bijan Robinson", "RB", "ATL"),
        ("Justin Jefferson", "WR", "MIN"), ("Saquon Barkley", "RB", "PHI"),
        ("CeeDee Lamb", "WR", "DAL"), ("Jahmyr Gibbs", "RB", "DET"),
        ("Amon-Ra St. Brown", "WR", "DET"), ("Puka Nacua", "WR", "LAR"),
        ("Malik Nabers", "WR", "NYG"), ("De'Von Achane", "RB", "MIA"),
        ("Nico Collins", "WR", "HOU"), ("Brian Thomas Jr.", "WR", "JAX"),
        ("Ashton Jeanty", "RB", "LV"), ("Christian McCaffrey", "RB", "SF"),
        ("Drake London", "WR", "ATL"), ("A.J. Brown", "WR", "PHI"),
        ("Josh Allen", "QB", "BUF"), ("Lamar Jackson", "QB", "BAL"),
        ("Brock Bowers", "TE", "LV"), ("Trey McBride", "TE", "ARI"),
        ("Jayden Daniels", "QB", "WAS"), ("Derrick Henry", "RB", "BAL"),
        ("Jonathan Taylor", "RB", "IND"), ("Tyreek Hill", "WR", "MIA"),
        ("George Kittle", "TE", "SF"), ("Jalen Hurts", "QB", "PHI"),
        ("Justin Tucker", "K", "BAL"), ("Brandon Aubrey", "K", "DAL"),
        ("Ravens D/ST", "DEF", "BAL"), ("Broncos D/ST", "DEF", "DEN"),
    ]
    injuries = [None] * 24 + ["Questionable", "Out", "IR", None, "Doubtful", None]
    players = []
    for i, (name, pos, team) in enumerate(sample):
        base = (i + 1) * 1.9 + random.uniform(0, 2)
        adps = {s: round(max(1.0, base + random.uniform(-2.5, 2.5)), 1)
                for s in ("FFC", "ESPN", "FantasyPros")}
        consensus = round(sum(adps.values()) / 3, 1)
        inj = injuries[i % len(injuries)]
        players.append({
            "name": name, "pos": pos, "team": team, "age": random.randint(22, 30),
            "yrs": random.randint(0, 8),
            "injury": {"status": inj, "part": "Hamstring" if inj else None,
                       "notes": f"{name.split()[0]} was limited in practice this week." if inj else None,
                       "updated": int(time.time() * 1000) if inj else None},
            "adp": adps, "consensus": consensus, "headshots": [],
            "news": [{"headline": f"{name} impresses in offseason program",
                      "description": "Coaches praised his conditioning and route work during OTAs.",
                      "published": datetime.now(timezone.utc).isoformat(),
                      "link": "https://www.espn.com/nfl/"}] if i % 3 == 0 else [],
        })
    players.sort(key=lambda p: p["consensus"])
    pos_counts = {}
    for i, p in enumerate(players, 1):
        p["overall_rank"] = i
        pos_counts[p["pos"]] = pos_counts.get(p["pos"], 0) + 1
        p["pos_rank"] = pos_counts[p["pos"]]
    payload = {
        "updated": datetime.now(timezone.utc).isoformat(),
        "season": SEASON, "scoring": "PPR",
        "sources": ["FFC", "ESPN", "FantasyPros"],
        "league_news": [
            {"headline": "Training camp dates announced for all 32 teams",
             "description": "Rookies report first, with veterans following within the week.",
             "published": datetime.now(timezone.utc).isoformat(),
             "link": "https://www.espn.com/nfl/"},
        ],
        "players": players,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, indent=1))
    print(f"Wrote DEMO data ({len(players)} players) -> {OUT_PATH}")


if __name__ == "__main__":
    if "--demo" in sys.argv:
        build_demo()
    else:
        build()
