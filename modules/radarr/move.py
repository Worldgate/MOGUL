"""mogul.py radarr move: have Radarr move movies to another root folder.

Radarr does the moving (its mass editor, "move files" on), so it keeps
track of where every movie went. Movies Radarr has no file for move too:
only their folder in Radarr changes, so a copy found later lands in the
new place.

  mogul.py radarr move --cast "Laura Gemser" --to /qnap/movies-adult --dry-run
  mogul.py radarr move --director "Joe D'Amato" --to /qnap/movies-adult
  mogul.py radarr move --title "*Emman*" --title "*Emanu*" --to /qnap/movies-adult
  mogul.py radarr move --tmdb 12345,67890 --to /qnap/movies-adult

Which movies: --cast / --director / --crew (looked up on TMDB, matched to
Radarr by TMDB number), --studio / --genre / --title (Radarr's own info,
* wildcards), --tmdb numbers, --from ROOT (only movies now in that root
folder). Same option twice = either, different options = all.
--has-file = only movies Radarr has a file for (skip the missing ones);
--missing-only = only the ones with no file yet.

Left alone: movies already in --to, and movies with a tag in
[movie] radarr_move_skip_tags (default "sfw-checked": tag a movie in
Radarr after you've decided it stays, and a later move never touches
it). --tag LABEL adds a Radarr tag to every moved movie (e.g. nsfw).

Report: mogul_reports/radarr-move_<date>_<time>[_dryrun].csv
"""

import csv
import datetime
import fnmatch
import os

from mogul_core import tmdb
from modules.movie.pull import fold

from . import add, client as rclient

BATCH = 50


def split(values):
    out = []
    for v in values or []:
        out += [x.strip() for x in str(v).split(",") if x.strip()]
    return out


def wild(patterns, names):
    """Any name matching any pattern (case/accent-insensitive, * wildcards;
    no * = the whole name)."""
    names = [fold(n) for n in names if n]
    for p in patterns:
        p = fold(p)
        if any(fnmatch.fnmatchcase(n, p) for n in names):
            return True
    return False


def under(path, root):
    path, root = (path or "").rstrip("/"), root.rstrip("/")
    return path == root or path.startswith(root + "/")


def people_ids(args, config, mcfg):
    """TMDB movie numbers for --cast / --director / --crew, or None if none
    given. Same option twice = either, different options = all."""
    wanted = [(k, getattr(args, k)) for k in ("cast", "director", "crew") if getattr(args, k)]
    if not wanted:
        return None, []
    client = tmdb.Client(config, per_second=float(mcfg.get("tmdb_requests_per_second", 20)))
    language = mcfg.get("tmdb_language", "en-US")
    top = args.top or 0
    sets, names = [], []
    try:
        for kind, values in wanted:
            ids = set()
            for text in values:
                pid, pname = add.resolve_person(client, text)
                names.append(f"{kind} {pname} ({pid})")
                pc = client.get(f"person/{pid}/movie_credits", {"language": language})
                if kind == "cast":
                    for c in pc.get("cast", []):
                        if top and c.get("order") is not None and c["order"] >= top:
                            continue
                        ids.add(c["id"])
                else:
                    ids |= {c["id"] for c in pc.get("crew", [])
                            if kind == "crew" or c.get("job") == "Director"}
            sets.append(ids)
    except tmdb.BadKey as e:
        raise SystemExit(f"TMDB refused the API key: {e}. Check secrets.toml [tmdb].")
    return set.intersection(*sets), names


def run(args, config):
    mcfg = config.section("movie")
    if not (args.cast or args.director or args.crew or args.studio or args.genre
            or args.title or args.tmdb):
        raise SystemExit("Say which movies: --cast, --director, --crew, --studio, --genre, "
                         "--title or --tmdb (see: mogul.py radarr move --help)")
    radarr = rclient.connect(config)
    to = radarr.root_folder(args.to)
    source = radarr.root_folder(args.source) if args.source else None
    skip_tags = [] if args.ignore_skip_tags else \
        [t.lower() for t in mcfg.get("radarr_move_skip_tags", ["sfw-checked"])]

    if args.has_file and args.missing_only:
        raise SystemExit("--has-file and --missing-only together would match nothing; pick one.")
    print(f"MOGUL radarr move -> {to}"
          + ("  (only movies with a file)" if args.has_file else "")
          + ("  (only movies with NO file yet)" if args.missing_only else "")
          + ("  (DRY RUN: nothing is moved)" if args.dry_run else ""))
    ids, who = people_ids(args, config, mcfg)
    if who:
        print("  " + "; ".join(who) + f": {len(ids)} movie(s) on TMDB")
    numbers = {int(x) for x in split(args.tmdb) if x.isdigit()}

    tag_names = {t["id"]: t["label"].lower() for t in radarr.get("tag") or []}
    movies = radarr.get("movie") or []
    print(f"  Radarr has {len(movies)} movies")

    rows, move = [], []
    for m in movies:
        tid = m.get("tmdbId")
        if ids is not None and tid not in ids:
            continue
        if numbers and tid not in numbers:
            continue
        if args.studio and not wild(args.studio, [m.get("studio")]):
            continue
        if args.genre and not wild(args.genre, m.get("genres") or []):
            continue
        if args.title and not wild(args.title, [m.get("title"), m.get("originalTitle")]):
            continue
        path = m.get("path") or ""
        if source and not under(path, source):
            continue
        if args.has_file and not m.get("hasFile"):
            continue
        if args.missing_only and m.get("hasFile"):
            continue
        labels = [tag_names.get(t, str(t)) for t in m.get("tags") or []]
        row = {"tmdb_id": tid, "radarr_id": m.get("id"), "title": m.get("title"),
               "year": m.get("year"), "file": "yes" if m.get("hasFile") else "no",
               "from": path, "tags": " ".join(labels)}
        if under(path, to):
            row["status"], row["why"] = "ALREADY THERE", ""
        elif set(labels) & set(skip_tags):
            row["status"], row["why"] = "KEPT", "tagged " + ", ".join(sorted(set(labels) & set(skip_tags)))
        else:
            row["status"], row["why"] = ("WOULD MOVE" if args.dry_run else "MOVE"), ""
            move.append(row)
        rows.append(row)

    if numbers:
        missing = numbers - {m.get("tmdbId") for m in movies}
        for n in sorted(missing):
            rows.append({"tmdb_id": n, "status": "NOT IN RADARR", "why": "add it to Radarr first"})

    # ---- do it
    if move and not args.dry_run:
        tag_ids = list(radarr.tag_ids([add.tag_label(t) for t in split(args.tag)]).values()) \
            if args.tag else []
        for i in range(0, len(move), BATCH):
            chunk = move[i:i + BATCH]
            body = {"movieIds": [r["radarr_id"] for r in chunk], "rootFolderPath": to,
                    "moveFiles": True}
            try:
                radarr.call("PUT", "movie/editor", body=body)
                if tag_ids:
                    radarr.call("PUT", "movie/editor", body={
                        "movieIds": body["movieIds"], "tags": tag_ids, "applyTags": "add"})
                for r in chunk:
                    r["status"] = "MOVED"
            except rclient.RadarrError as e:
                for r in chunk:
                    r["status"], r["why"] = "ERROR", str(e)[:300]

    # ---- screen
    order = ["MOVED", "MOVE", "WOULD MOVE", "ERROR", "KEPT", "ALREADY THERE", "NOT IN RADARR"]
    show = args.show
    for status in order:
        group = sorted((r for r in rows if r["status"] == status),
                       key=lambda r: (str(r.get("title") or ""), r.get("year") or 0))
        if not group:
            continue
        print(f"\n{status} ({len(group)})")
        for r in group[:show or None]:
            title = f"{r.get('title') or ''} ({r.get('year') or '?'})" if r.get("title") else "(TMDB number)"
            line = f"  {r['tmdb_id']:>8}  {title}"
            if status in ("MOVED", "MOVE", "WOULD MOVE"):
                line += "" if r["file"] == "yes" else "  [no file yet]"
                line += f"  from {r['from']}"
            if r.get("why"):
                line += f"  ({r['why']})"
            print(line.rstrip())
        if show and len(group) > show:
            print(f"  ... and {len(group) - show} more (in the report; --show 0 = all)")
    if not rows:
        print("\nNo movie in Radarr matches.")

    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    folder = config.reports
    os.makedirs(folder, exist_ok=True)
    report = os.path.join(folder, f"radarr-move_{stamp}{'_dryrun' if args.dry_run else ''}.csv")
    fields = ["status", "tmdb_id", "radarr_id", "title", "year", "file", "from", "tags", "why"]
    with open(report, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields + ["to"], extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({**r, "to": to if r["status"] in ("MOVED", "MOVE", "WOULD MOVE") else ""})
    print(f"\nReport: {report}")
    if move and not args.dry_run:
        print("Radarr moves the folders in the background (Activity > Queue / System > Tasks).")
        print("An empty folder may be left in the old place; Radarr removes those if "
              "Settings > Media Management > Delete empty movie folders is on.")
    return 0
