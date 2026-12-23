"""mogul.py plex update: put your movie flags on the movies in Plex.

Every flag in the list (mogul.py movie flag) becomes a Plex label of the
same name. Movies are matched by TMDB number, so it works after moving,
renaming or rebuilding a library: let Plex finish scanning, run this again.

  - It also works the other way for the labels in [plex] pick_up (adult,
    explicit): put one on a movie in Plex by hand, and the next run adds it
    to MOGUL's list. Taking one off is done in MOGUL (movie flag --remove);
    taken off in Plex only, it comes back.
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

from mogul_core import store
from mogul_core.progress import Bar
from modules.movie import flags

from . import client

GUID_RE = re.compile(r"(?:tmdb|themoviedb)://(\d+)")


def tmdb_ids(item):
    """TMDB numbers Plex has for a movie (new and old Plex agents)."""
    texts = [g.get("id", "") for g in item.get("Guid", [])] + [item.get("guid", "")]
    return {m.group(1) for t in texts for m in [GUID_RE.search(t)] if m}


def pick_up(plex, libraries, data, names, rules):
    """Labels put on by hand in Plex -> MOGUL's list. Returns the changes:
    [(tmdb, title, library, [flags added])], and labeled movies with no
    TMDB number."""
    changes, no_number = [], []
    for key, lib in libraries:
        numbers = plex.label_keys(key)
        for name in names:
            if name not in numbers:
                continue
            for item, _ in plex.movies(key, numbers[name]):
                title = item.get("title", "?") + (f" ({item['year']})" if item.get("year") else "")
                ids = sorted(tmdb_ids(item), key=int)
                if not ids:
                    no_number.append(f"{title}  [{name}]")
                    continue
                m = data["movies"].setdefault(ids[0], {"title": title, "flags": {}, "removed": {}})
                have, gone = m.setdefault("flags", {}), m.setdefault("removed", {})
                if name in gone:         # taken off in MOGUL, still to be taken off in Plex
                    continue
                add = [n for n in flags.related(name, rules, False) if n not in have]
                for n in add:
                    have[n] = store.now()
                    gone.pop(n, None)
                if add:
                    changes.append((ids[0], title, lib, add))
    return changes, no_number


def run(args, config):
    pcfg = config.section("plex")
    data = flags.load(config)
    names_to_pick = [flags.clean_name(n) for n in pcfg.get("pick_up", ["adult", "explicit"])]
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
    changes, unnumbered = pick_up(plex, libraries, data, names_to_pick, flags.includes(config))
    for tid, title, lib, add in changes:
        print(f"{'WOULD PICK UP' if args.dry_run else 'PICKED UP':<13} {tid:>8}  {title}  [{lib}]  "
              f"labeled in Plex: {', '.join(add)}")
    for title in unnumbered:
        print(f"NOT PICKED UP: {title} has no TMDB number in Plex (Fix Match it first)")
    if changes and not args.dry_run:
        store.save(flags.path(config), data)
    listed = {tid: m for tid, m in data["movies"].items() if m.get("flags") or m.get("removed")}
    if not listed:
        print("\nNothing is flagged, in MOGUL or in Plex. Start with: mogul.py movie flag adult")
        return 0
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
    if not args.dry_run:
        # labels that are off in Plex now: forget the removal, so the same
        # label put on by hand later counts as new
        failed = {r[1] for r in rows if r[0] in ("ERROR", "NOT CHANGED")}
        done = [tid for tid in seen - failed if data["movies"][tid].get("removed")]
        for tid in done:
            data["movies"][tid]["removed"] = {}
            if not data["movies"][tid].get("flags"):
                del data["movies"][tid]
        if done:
            store.save(flags.path(config), data)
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
