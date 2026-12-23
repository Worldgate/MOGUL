"""mogul.py movie pull: find movies by director, cast, crew, studio...
and move their folders somewhere else.

  mogul.py movie pull --cast "Laura Gemser" --dry-run     show what would move
  mogul.py movie pull --cast "Laura Gemser"               move them

Settings, in mogul.local.toml under [movie] (the options override them):
  pull_source = "/media/Movies/movies-bulk"       where to look  (--path)
  pull_target = "/media/Movies/movies-incoming"   where they go  (--to)
  pull_keep_folders = false                       true keeps decade folders

No pull_source: looks in [movie] library. No pull_target and no --to: it
only LISTS the matches. With pull_target set, a plain run MOVES them; add
--dry-run (or --list) to look first.

Only the movie's own folder moves (pull_keep_folders = false):
    <source>/1970-1979/Some Movie (1975) {tmdb-123}
 -> <target>/Some Movie (1975) {tmdb-123}

How it finds them:
  - It reads the TMDB info saved by `movie tmdb` and matches the numbers in
    your folder names: {tmdb-123} or {imdb-tt0123456}. If everything is
    saved, it doesn't go online at all. Run `movie tmdb` first to bring the
    saved info up to date (it covers [movie] library and pull_source).
  - Movies with no saved info: --cast, --director and --crew ask TMDB for
    that person's movie list and match against that instead. Anything else
    can't be checked and is counted at the end.
  - Upper/lower case and accents don't matter. * is a wildcard.
  - The same option twice = either one. Different options = all of them.

Never overwrites: if the spot in the target is taken, that movie is SKIPPED.
Never deletes: a move on the same drive is a rename; across drives the
folder is copied, every file's size checked, and only then the original
removed. The report has from -> to for every move, so they can be put back.
"""

import argparse
import fnmatch
import os
import shutil
import sys
import time
import unicodedata

from mogul_core import store, tmdb
from mogul_core.progress import Bar

from . import library

PEOPLE = ("cast", "director", "crew")


def fold(text):
    """Lowercase, no accents, so names compare loosely."""
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).casefold().strip()


def matches(patterns, names):
    """First name matching any pattern (wildcards allowed), or None."""
    for name in names:
        n = fold(name)
        for p in patterns:
            if fnmatch.fnmatchcase(n, fold(p)):
                return name
    return None


def people_names(people):
    """Names plus TMDB person numbers, so either can be searched for."""
    out = []
    for c in people:
        out += [c.get("name", ""), str(c.get("id", ""))]
    return out


def check(data, args):
    """None if the movie doesn't match; otherwise a list of reasons."""
    t = data.get("tmdb", {})
    credits = t.get("credits", {})
    cast = sorted(credits.get("cast", []), key=lambda c: c.get("order", 999))
    if args.top:
        cast = cast[:args.top]
    crew = credits.get("crew", [])
    studios = [c.get("name", "") for c in t.get("production_companies", [])]
    reasons = []

    tests = [
        ("director", args.director, people_names(c for c in crew if c.get("job") == "Director")),
        ("cast", args.cast, people_names(cast)),
        ("crew", args.crew, people_names(crew)),
        ("studio", args.studio, studios),
        ("genre", args.genre, [g.get("name", "") for g in t.get("genres", [])]),
        ("title", args.title, [x for x in (t.get("title"), t.get("original_title")) if x]),
    ]
    for label, patterns, names in tests:
        if patterns:
            hit = matches(patterns, names)
            if not hit:
                return None
            reasons.append(f"{label}: {hit}")
    if args.no_studio:
        if studios:
            return None
        reasons.append("no studio listed")
    if args.max_runtime is not None:
        runtime = t.get("runtime") or 0
        if not runtime or runtime > args.max_runtime:
            return None
        reasons.append(f"{runtime} min")
    if args.max_votes is not None:
        votes = t.get("vote_count") or 0
        if votes > args.max_votes:
            return None
        reasons.append(f"{votes} votes")
    return reasons


def tree_sizes(path):
    """{relative file path: size} for a folder (or a single file)."""
    if os.path.isfile(path):
        return {"": os.path.getsize(path)}
    out = {}
    for dirpath, _, files in os.walk(path):
        for f in files:
            full = os.path.join(dirpath, f)
            out[os.path.relpath(full, path)] = os.path.getsize(full)
    return out


def move(src, dst):
    """Move a folder or file. Same drive: rename. Other drive: copy to
    dst + '.part', check every file's size, rename into place, then remove
    the original."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        os.rename(src, dst)
        return "renamed"
    except OSError as e:
        if e.errno != 18:  # 18 = EXDEV, different drive
            raise
    tmp = dst + ".part"
    if os.path.exists(tmp):
        raise OSError(f"leftover from an earlier try is in the way: {tmp}")
    try:
        if os.path.isdir(src):
            shutil.copytree(src, tmp)
        else:
            shutil.copy2(src, tmp)
        if tree_sizes(src) != tree_sizes(tmp):
            raise OSError("copy check failed (file sizes differ)")
        os.rename(tmp, dst)
    except BaseException:
        if os.path.isdir(tmp):
            shutil.rmtree(tmp, ignore_errors=True)
        elif os.path.exists(tmp):
            os.unlink(tmp)
        raise
    if os.path.isdir(src):
        shutil.rmtree(src)
    else:
        os.unlink(src)
    return "copied"


def ids_in(name):
    """(tmdb number or None, imdb number or None) from a folder/file name."""
    t, i = library.ID_RE.search(name), library.IMDB_RE.search(name)
    return (int(t.group(1)) if t else None), (i.group(1).lower() if i else None)


def find_units(folders, extensions):
    """Every movie folder (or loose file) with a TMDB or IMDb number in its
    name: [(tmdb, imdb, root, path)]. Plus how many video files have no
    number anywhere in their path."""
    exts = tuple("." + e.lower().lstrip(".") for e in extensions)
    units, unnamed = [], 0
    with Bar("reading names", unit="folders") as bar:
        for root in folders:
            for dirpath, dirnames, filenames in os.walk(root):
                bar.step()
                dirnames.sort()
                keep = []
                for d in dirnames:
                    t, i = ids_in(d)
                    if t or i:
                        units.append((t, i, root, os.path.join(dirpath, d)))
                    else:
                        keep.append(d)
                dirnames[:] = keep
                for name in sorted(filenames):
                    t, i = ids_in(name)
                    if t or i:
                        units.append((t, i, root, os.path.join(dirpath, name)))
                    elif name.lower().endswith(exts):
                        unnamed += 1
    return units, unnamed


class PeopleClient:
    """TMDB client whose person search includes people TMDB marks as adult
    performers (otherwise they'd come back as "nobody called that")."""

    def __init__(self, client):
        self.client = client

    def get(self, path, params=None):
        params = dict(params or {})
        if "include_adult" in params:
            params["include_adult"] = "true"
        return self.client.get(path, params)


def people_movies(client, args, language):
    """({tmdb number: why}, [names]) for --cast / --director / --crew.
    Same option twice = either, different options = all."""
    from modules.radarr import add  # shares its name -> TMDB person lookup

    client = PeopleClient(client)
    sets, who = [], []
    for kind in PEOPLE:
        values = getattr(args, kind)
        if not values:
            continue
        found = {}
        for text in values:
            pid, name = add.resolve_person(client, text)
            who.append(f"{kind}: {name} (TMDB person {pid})")
            pc = client.get(f"person/{pid}/movie_credits", {"language": language})
            for c in pc.get("cast" if kind == "cast" else "crew", []):
                if kind == "cast" and args.top and (c.get("order") or 0) >= args.top:
                    continue
                if kind == "director" and c.get("job") != "Director":
                    continue
                found.setdefault(c["id"], f"{kind}: {name}")
        sets.append(found)
    ids = set(sets[0]).intersection(*sets[1:])
    return {i: "; ".join(s[i] for s in sets) for i in ids}, who


def run(args, config):
    if not any([args.director, args.cast, args.crew, args.studio, args.genre, args.title,
                args.no_studio, args.max_votes is not None, args.max_runtime is not None]):
        sys.exit("Say what to look for: --director, --cast, --crew, --studio, --genre, "
                 "--title, --no-studio, --max-runtime or --max-votes (see --help).")
    mcfg = config.section("movie")
    store_dir = config.resolve(mcfg.get("tmdb_store", "mogul_cache/tmdb/movie"))
    to = None
    if args.to:
        to = os.path.abspath(os.path.expanduser(args.to))
    elif mcfg.get("pull_target"):
        to = config.resolve(mcfg["pull_target"])
    if args.list:
        to = None
    keep = args.keep_folders or bool(mcfg.get("pull_keep_folders", False))
    source = args.path or mcfg.get("pull_source") or None
    folders = library.roots(config, [source] if isinstance(source, str) else source)

    mode = "list only, nothing moves" if not to else \
        (f"DRY RUN, nothing will be moved; target {to}" if args.dry_run else f"moving to {to}")
    print(f"MOGUL movie pull ({mode})")
    if to:
        for f in folders:
            if os.path.commonpath([f, to]) == f:
                sys.exit(f"The target can't be inside the folder being searched ({f}).")

    for f in folders:
        print(f"  reading names in {f} ...", flush=True)
    units, unnamed = find_units(folders, mcfg.get("extensions", ["mkv", "mp4", "avi"]))
    try:
        imdb = dict(store.load(library.imdb_map_path(config)))
    except (OSError, ValueError):
        imdb = {}

    cache = {}

    def saved(tid):
        """The saved TMDB info for a movie, or None."""
        if tid not in cache:
            try:
                cache[tid] = store.load(os.path.join(store_dir, f"{tid}.json"))
            except (OSError, ValueError):
                cache[tid] = None
        return cache[tid]

    def has_saved(tid):
        return bool(tid) and os.path.exists(os.path.join(store_dir, f"{tid}.json"))

    unsaved = [u for u in units if not has_saved(u[0] or imdb.get(u[1]))]
    print(f"  movies:    {len(units)}   with saved TMDB info: {len(units) - len(unsaved)}   "
          f"without: {len(unsaved)}", flush=True)

    # ---- some have no saved info: ask TMDB for the person's movie list
    people = [n for k in PEOPLE for n in getattr(args, k) or []]
    lookup, client = None, None
    if unsaved and people and not any("*" in n for n in people):
        print("  asking TMDB about the ones without ...", flush=True)
        try:
            client = tmdb.Client(config, per_second=float(mcfg.get("tmdb_requests_per_second", 20)))
            lookup, who = people_movies(client, args, mcfg.get("tmdb_language", "en-US"))
            for w in who:
                print(f"    {w}")
            print(f"    TMDB lists {len(lookup)} matching movie(s)")
            if any(t is None and i not in imdb for t, i, _, _ in unsaved):
                for tid in lookup:
                    num = client.get(f"movie/{tid}/external_ids").get("imdb_id")
                    if num:
                        imdb[num.lower()] = tid
        except tmdb.BadKey as e:
            sys.exit(f"TMDB refused the API key: {e}. Check secrets.toml [tmdb].")
        except tmdb.TMDBError as e:
            print(f"  WARNING: TMDB didn't answer ({e}). Some movies without saved info "
                  "may be missed.")
        except SystemExit as e:  # name not found / several people: saved info still works
            print(f"  WARNING: {e}\n  Using only the saved info.")
    print()

    # the same filters without the people, for movies TMDB already matched
    others = argparse.Namespace(**vars(args))
    others.cast = others.director = others.crew = None
    others.top = None
    has_others = any([args.studio, args.genre, args.title, args.no_studio,
                      args.max_votes is not None, args.max_runtime is not None])

    report = {"action": "movie pull", "started": store.now(), "dry_run": args.dry_run,
              "source": folders, "to": to, "keep_folders": keep,
              "filters": {k: v for k, v in vars(args).items()
                          if k in ("director", "cast", "crew", "studio", "genre", "title",
                                   "top", "no_studio", "max_runtime", "max_votes")
                          and v not in (None, False)},
              "matched": [], "moved": [], "skipped": [], "errors": [], "no_tmdb_data": []}
    planned = set()

    with Bar("checking movies", len(units)) as bar:
        for tid, imdb_id, root, path in units:
            bar.step()
            if tid is None:
                tid = imdb.get(imdb_id)
            rel = os.path.relpath(path, root)
            data = saved(tid) if tid else None
            if data is not None:
                reasons = check(data, args)
            elif lookup is None:
                report["no_tmdb_data"].append(rel)
                continue
            elif tid in lookup:
                reasons = [lookup[tid]]
                if has_others:
                    try:
                        more = check({"tmdb": client.get(f"movie/{tid}")}, others)
                    except tmdb.TMDBError:
                        report["no_tmdb_data"].append(rel)
                        continue
                    reasons = None if more is None else reasons + more
            else:
                continue
            if reasons is None:
                continue
            why = "; ".join(reasons)
            report["matched"].append({"tmdb_id": tid, "path": rel, "why": why})
            if not to:
                bar.print(f"MATCH  {rel}   [{why}]")
                continue
            dst = os.path.join(to, rel if keep else os.path.basename(path))
            if dst in planned or os.path.exists(dst) or os.path.exists(dst + ".part"):
                bar.print(f"SKIP   {rel}   (already something at the destination)")
                report["skipped"].append({"from": path, "to": dst, "reason": "destination taken"})
                continue
            planned.add(dst)
            if args.dry_run:
                bar.print(f"WOULD MOVE {rel}   [{why}]")
                continue
            try:
                how = move(path, dst)
            except OSError as e:
                bar.print(f"ERROR  {rel}   {e}")
                report["errors"].append({"from": path, "to": dst, "error": str(e)})
                continue
            bar.print(f"MOVED  {rel}   [{why}]" + ("  (copied to the other drive)" if how == "copied" else ""))
            report["moved"].append({"from": path, "to": dst, "tmdb_id": tid, "why": why})

    report["finished"] = store.now()
    stamp = time.strftime("%Y-%m-%d_%H%M%S")
    rpath = os.path.join(config.reports, f"movie-pull_{stamp}{'_dry-run' if args.dry_run else ''}.json")
    store.save(rpath, report)

    print()
    print(f"Matched: {len(report['matched'])}"
          + (f"   moved: {len(report['moved'])}   skipped: {len(report['skipped'])}   "
             f"errors: {len(report['errors'])}" if to and not args.dry_run else ""))
    if report["no_tmdb_data"]:
        print(f"{len(report['no_tmdb_data'])} movie(s) have no saved TMDB info yet and "
              "weren't checked (run: mogul.py movie tmdb).")
    if unnamed:
        print(f"{unnamed} video file(s) have no {{tmdb-...}} or {{imdb-tt...}} number in their "
              "name or folder, so they couldn't be checked.")
    print(f"Report: {rpath}")
    return 1 if report["errors"] else 0
