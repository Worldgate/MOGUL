"""mogul.py movie flag: keep your own list of flagged movies ("adult", or
any word you like), by TMDB number.

  mogul.py movie flag adult                     flag every movie in the flag
                                                folder (movies-incoming)
  mogul.py movie flag adult --dry-run           show what it would flag
  mogul.py movie flag adult --path /some/folder flag everything in there instead
  mogul.py movie flag adult --tmdb 50433        flag one by number (or 50433,59315)
  mogul.py movie flag adult --remove --tmdb 50433   take the flag off
  mogul.py movie flag --list                    show the list

Flags can include others ([movie] flag_includes): with explicit = ["adult"],
flagging a movie explicit makes it adult too, and taking adult off takes
explicit off with it.

The list goes by TMDB number, so it doesn't care where a movie is, what
the file is called, or whether you replaced it. `mogul.py plex update`
sends it to Plex as labels.

Settings, [movie]:
  flag_source   folder to flag (default: pull_target)
  flags         the list (default mogul_userdata/movie/flags.json).
                Private, not on GitHub: back it up.

Nothing in your movie folders is touched.
"""

import os
import re
import sys

from mogul_core import store

from . import library

SCHEMA = "mogul.movie.flags"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9 _-]*")


def path(config):
    return config.resolve(config.section("movie").get("flags", "mogul_userdata/movie/flags.json"))


def load(config):
    """{"schema": ..., "movies": {"50433": {"title", "flags": {name: date},
    "removed": {name: date}}}}. A damaged file stops everything rather than
    being quietly replaced by an empty one."""
    p = path(config)
    if not os.path.exists(p):
        return {"schema": SCHEMA, "schema_version": 1, "movies": {}}
    try:
        data = store.load(p)
        data["movies"].items()
        return data
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        sys.exit(f"The flag list can't be read, so nothing was changed: {p}\n  {e}")


def clean_name(text):
    name = " ".join((text or "").strip().lower().split())
    if not NAME_RE.fullmatch(name):
        sys.exit(f"'{text}' can't be a flag: use letters, numbers, spaces, - and _ (e.g. adult).")
    return name


def includes(config):
    """[movie] flag_includes, tidied: {"explicit": ["adult"]}."""
    return {clean_name(k): [clean_name(x) for x in v]
            for k, v in config.section("movie").get("flag_includes", {}).items()}


def related(name, rules, removing):
    """The flag plus the ones that go with it: adding explicit adds adult;
    removing adult removes explicit."""
    names, todo = [], [name]
    while todo:
        n = todo.pop(0)
        if n in names:
            continue
        names.append(n)
        todo += [k for k, v in rules.items() if n in v] if removing else rules.get(n, [])
    return names


def show_list(data, only=None):
    groups = {}
    for tid, m in data["movies"].items():
        for f in m.get("flags", {}):
            groups.setdefault(f, []).append((m.get("title") or "?", tid))
    if only:
        groups = {k: v for k, v in groups.items() if k == only}
    if not groups:
        print("No flagged movies" + (f" for '{only}'." if only else " yet."))
    for name in sorted(groups):
        print(f"\n{name.upper()} ({len(groups[name])})")
        for title, tid in sorted(groups[name], key=lambda x: x[0].lower()):
            print(f"  {tid:>8}  {title}")


def movies_in(folder, config):
    """{tmdb number: name} for the movies in a folder, and the names of
    things in it that have no usable number."""
    from .pull import find_units
    exts = config.section("movie").get("extensions", ["mkv", "mp4", "avi"])
    units, unnamed = find_units([folder], exts)
    try:
        imdb = store.load(library.imdb_map_path(config))
    except (OSError, ValueError):
        imdb = {}
    found, unknown = {}, []
    for tid, imdb_id, _, p in units:
        tid = tid or imdb.get(imdb_id)
        name = os.path.basename(p)
        if tid:
            title = library.ID_RE.sub("", name)
            found[str(tid)] = " ".join(title.split())
        else:
            unknown.append(name)
    return found, unknown, unnamed


def run(args, config):
    data = load(config)
    if args.list:
        show_list(data, clean_name(args.name) if args.name else None)
        return 0
    if not args.name:
        sys.exit("Which flag? e.g. mogul.py movie flag adult   (--list shows the list)")
    name = clean_name(args.name)
    mcfg = config.section("movie")

    unknown, unnamed = [], 0
    if args.tmdb:
        wanted = {}
        for part in ",".join(args.tmdb).split(","):
            part = part.strip()
            if not part:
                continue
            if not part.isdigit():
                sys.exit(f"Not a TMDB number: {part}")
            wanted[str(int(part))] = title_for(part, data, config)
        where = "the numbers you gave"
    else:
        if args.remove and not args.path:
            sys.exit("Say which movies to take the flag off: --tmdb NUMBER or --path FOLDER.")
        folder = args.path or mcfg.get("flag_source") or mcfg.get("pull_target")
        if not folder:
            sys.exit("No folder: use --path FOLDER, or set flag_source (or pull_target) under "
                     "[movie] in mogul.local.toml.")
        folder = config.resolve(folder)
        if not os.path.isdir(folder):
            sys.exit(f"Folder not found: {folder}")
        wanted, unknown, unnamed = movies_in(folder, config)
        where = folder

    names = related(name, includes(config), args.remove)
    print(f"MOGUL movie flag: {'remove' if args.remove else 'add'} {' + '.join(names)}"
          + ("  (DRY RUN, nothing saved)" if args.dry_run else ""))
    print(f"  from: {where}\n")

    changed = same = 0
    now = store.now()
    for tid, title in sorted(wanted.items(), key=lambda x: x[1].lower()):
        m = data["movies"].get(tid, {"title": title, "flags": {}, "removed": {}})
        flags, removed = m.setdefault("flags", {}), m.setdefault("removed", {})
        change = [n for n in names if (n in flags) == bool(args.remove)]
        if not change:
            print(f"{'NOT FLAGGED' if args.remove else 'ALREADY    '}  {tid:>8}  {title}")
            same += 1
            continue
        for n in change:
            if args.remove:
                del flags[n]
                removed[n] = now      # so plex update knows to take the label off
            else:
                flags[n] = now
                removed.pop(n, None)
        if title and title != "?":
            m["title"] = title
        data["movies"][tid] = m
        word = ("WOULD " if args.dry_run else "") + ("REMOVE" if args.remove else "FLAG")
        print(f"{word:<11}  {tid:>8}  {title}  ({', '.join(change)})")
        changed += 1

    if changed and not args.dry_run:
        store.save(path(config), data)
    print(f"\n{'Would change' if args.dry_run else 'Changed'}: {changed}   already that way: {same}")
    for n in unknown:
        print(f"NO TMDB NUMBER, not flagged: {n}")
    if unnamed:
        print(f"{unnamed} video file(s) have no {{tmdb-...}} number in their name or folder, "
              "so they were NOT flagged.")
    total = sum(1 for m in data["movies"].values() if name in m.get("flags", {}))
    if not args.dry_run:
        print(f"'{name}' list: {total} movie(s)   ({path(config)})")
        if changed:
            print("Send it to Plex with: mogul.py plex update")
    return 0


def title_for(tid, data, config):
    """A title for a number typed by hand: from the list or saved TMDB info."""
    known = data["movies"].get(str(int(tid)), {}).get("title")
    if known:
        return known
    folder = config.resolve(config.section("movie").get("tmdb_store", "mogul_cache/tmdb/movie"))
    try:
        t = store.load(os.path.join(folder, f"{int(tid)}.json"))["tmdb"]
        year = (t.get("release_date") or "")[:4]
        return t.get("title", "?") + (f" ({year})" if year else "")
    except (OSError, ValueError, KeyError):
        return "?"
