"""mogul.py plex update: put your movie flags on the movies in Plex.

Every flag in the list (mogul.py movie flag) becomes a Plex label of the
same name. Movies are matched by TMDB number, so it works after moving,
renaming or rebuilding a library: let Plex finish scanning, run this again.

  - Other labels on a movie are kept.
  - A label is only taken off when you took that flag off in MOGUL
    (movie flag ... --remove). Labels you made in Plex are left alone.
  - Each change is read back from Plex to make sure it stuck.
"""

import csv
import os
import re
import sys
import time

from mogul_core.progress import Bar
from modules.movie import flags

from . import client

GUID_RE = re.compile(r"(?:tmdb|themoviedb)://(\d+)")


def tmdb_ids(item):
    """TMDB numbers Plex has for a movie (new and old Plex agents)."""
    texts = [g.get("id", "") for g in item.get("Guid", [])] + [item.get("guid", "")]
    return {m.group(1) for t in texts for m in [GUID_RE.search(t)] if m}


def run(args, config):
    pcfg = config.section("plex")
    data = flags.load(config)
    listed = {tid: m for tid, m in data["movies"].items() if m.get("flags") or m.get("removed")}
    if not listed:
        sys.exit("Nothing is flagged yet. Flag some movies first: mogul.py movie flag adult")

    url = pcfg.get("url", "http://localhost:32400")
    plex = client.Plex(url, client.token(config))
    print(f"MOGUL plex update{'  (DRY RUN, nothing changes in Plex)' if args.dry_run else ''}")
    print(f"  Plex:      {url}")

    libraries = plex.movie_libraries()
    names = args.library or pcfg.get("libraries") or []
    if names:
        wanted = {n.lower() for n in names}
        missing = wanted - {t.lower() for _, t in libraries}
        if missing:
            sys.exit(f"No Plex movie library called {', '.join(sorted(missing))}. "
                     f"There are: {', '.join(t for _, t in libraries) or 'none'}")
        libraries = [x for x in libraries if x[1].lower() in wanted]
    if not libraries:
        sys.exit("Plex has no movie libraries.")
    print(f"  libraries: {', '.join(t for _, t in libraries)}")
    print(f"  flagged:   {sum(1 for m in listed.values() if m.get('flags'))} movie(s)")

    hits, no_number = [], 0
    for key, title in libraries:
        with Bar(f"reading {title}") as bar:
            for item, total in plex.movies(key):
                bar.total = total
                bar.step()
                ids = tmdb_ids(item)
                if not ids:
                    no_number += 1
                for tid in ids & listed.keys():
                    hits.append((key, title, item, tid))
    print()

    rows, counts = [], {}

    def note(status, tid, title, lib="", detail=""):
        counts[status] = counts.get(status, 0) + 1
        rows.append([status, tid, title, lib, detail])
        if status != "ALREADY":
            print(f"{status:<12} {tid:>8}  {title}" + (f"  [{lib}]" if lib else "")
                  + (f"  {detail}" if detail else ""))

    for key, lib, item, tid in hits:
        m = listed[tid]
        rk = item["ratingKey"]
        name = item.get("title", "?") + (f" ({item['year']})" if item.get("year") else "")
        try:
            have = plex.labels(rk)
            low = {x.lower() for x in have}
            add = [f for f in m.get("flags", {}) if f not in low]
            drop = [x for x in have if x.lower() in m.get("removed", {})
                    and x.lower() not in m.get("flags", {})]
            if not add and not drop:
                note("ALREADY", tid, name, lib)
                continue
            detail = " ".join([f"+{x}" for x in add] + [f"-{x}" for x in drop])
            if args.dry_run:
                note("WOULD CHANGE", tid, name, lib, detail)
                continue
            for x in drop:
                plex.remove_label(key, rk, x)
            if add:
                plex.set_labels(key, rk, [x for x in have if x not in drop] + add)
            now = {x.lower() for x in plex.labels(rk)}
            kept = {x.lower() for x in have if x not in drop}
            if not (set(add) | kept) <= now or {x.lower() for x in drop} & now:
                note("NOT CHANGED", tid, name, lib, f"{detail}: Plex took it but the label didn't stick")
            else:
                note("UPDATED", tid, name, lib, detail)
        except client.PlexError as e:
            note("ERROR", tid, name, lib, str(e))

    seen = {tid for _, _, _, tid in hits}
    for tid, m in sorted(listed.items(), key=lambda x: (x[1].get("title") or "").lower()):
        if m.get("flags") and tid not in seen:
            note("NOT IN PLEX", tid, m.get("title") or "?")

    os.makedirs(config.reports, exist_ok=True)
    report = os.path.join(config.reports, time.strftime("plex-update_%Y-%m-%d_%H%M%S")
                          + ("_dry-run" if args.dry_run else "") + ".csv")
    with open(report, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["status", "tmdb_id", "title", "library", "detail"])
        w.writerows(rows)

    print("\n" + "   ".join(f"{k.lower()}: {v}" for k, v in counts.items()))
    if counts.get("NOT IN PLEX"):
        print("NOT IN PLEX: not in the library yet, still being scanned, or Plex matched it to "
              "the wrong movie. Run this again after Plex finishes scanning.")
    if no_number:
        print(f"{no_number} movie(s) in Plex have no TMDB number (unmatched?), so they couldn't be checked.")
    print(f"Report: {report}")
    return 1 if counts.get("ERROR") or counts.get("NOT CHANGED") else 0
