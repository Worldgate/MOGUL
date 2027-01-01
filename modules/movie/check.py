"""mogul.py movie check: go through the movie library, find the broken and
wrong movies, and have Radarr move them out of the way.

  mogul.py movie check              check new and changed movies. Moves nothing
  mogul.py movie check --move       the same, and Radarr tags/moves the problems
                                    as it goes (also ones found by earlier runs)
                                    and moves good ones from the import folder
                                    (check_import) to their decade folder
  mogul.py movie check --dry-run    show what --move would do with what's been
                                    found so far. Checks nothing new
  mogul.py movie check --ok 50433   you looked at it and it's fine (TMDB number
                                    or part of the title): remembered, tag taken
                                    off in Radarr. The file stays where it is
                                    (check_ok_moves_back = true: Radarr also moves
                                    it back)
  mogul.py movie check --move-back  Radarr moves every OK'd movie that's outside the
                                    library back to where it came from. Add numbers
                                    or titles for only those; --dry-run shows it first
  mogul.py movie check --ok 50433 --move-back   both at once
  mogul.py movie check --not-ok 50433   take an OK back
  mogul.py movie check --forget 50433   take a movie off the record
  mogul.py movie check --tidy       quick look for files that were moved to another
                                    movie or are gone, and take those off the
                                    record. A normal check does this first
  mogul.py movie check --report     just rebuild the report

What each movie can come out as:

  good         the credits match the name                          stays
  needs-check  not sure, but it plays and the length fits          tagged, and moved if
                                                                   check_radarr_check is set
  broken       won't open, dead spots, or cut off early            moved
  wrong-movie  the credits say it's another movie, or look like    moved
               it (at least two names; check_wrong_score)
  review       not sure and the length is off, or something odd    moved

Each file is checked once. It's recognized by TMDB number, size and modified
date, so moving or renaming it doesn't matter, and replacing it with a better
copy gets it checked again. Saved in [movie] check_record as it goes, so a
long run can be stopped (Ctrl-C) and carried on any time.

Radarr does the moving, so it always knows where a movie is. A movie is only
moved if Radarr's file is the very same one that was checked (same name and
size). Movies Radarr doesn't have stay put and are listed in the report.
Nothing is ever deleted, renamed or downloaded.

Replaced a bad movie with a good copy? Let Radarr put the new file in the same
place, then --ok it with --move-back: Radarr moves it home, and the new copy
gets checked.
"""

import csv
import fcntl
import os
import re
import sys
import time
from collections import Counter

from mogul_core import store, tmdb
from mogul_core.progress import Bar, fmt_duration

from . import library, playable
from .pull import find_units, fold

SCHEMA = "mogul.movie.check"
MOVED = {"broken": "check_radarr_broken", "wrong-movie": "check_radarr_wrong",
         "review": "check_radarr_review", "needs-check": "check_radarr_check"}
OPTIONAL = {"needs-check"}       # no folder set = only tagged, stays in the library
PROBLEMS = ["broken", "wrong-movie", "review", "needs-check"]
PART_RE = re.compile(r"\b(?:cd|disc|disk|part|pt)[ ._-]?(\d)\b", re.IGNORECASE)


DECADE_RE = re.compile(r"^(\d{4})-(\d{4})$")
YEAR_RE = re.compile(r"\((\d{4})\)")


# --------------------------------------------------------------- import folder

class Places:
    """The import folder (new movies wait there until they're checked), and
    what a folder is called on this machine and in Radarr (Docker)."""

    def __init__(self, config, mcfg):
        here, there = mcfg.get("check_import"), mcfg.get("check_radarr_import")
        self.local = self.radarr = self.library = None
        self.pairs = []                       # (Radarr's name, this machine's name)
        if not here and not there:
            return
        if not here or not there:
            sys.exit("Set both check_import (the import folder on this machine) and check_radarr_import "
                     "(the same folder as Radarr sees it) under [movie] in mogul.local.toml, or neither.")
        self.local, self.radarr = str(config.resolve(here)).rstrip("/"), there.rstrip("/")
        a, b = self.radarr.split("/"), self.local.split("/")
        while len(a) > 1 and len(b) > 1 and a[-1] == b[-1]:      # /qnap/x = /media/Movies/x
            a, b = a[:-1], b[:-1]
        self.pairs = [("/".join(a), "/".join(b))]
        lib = mcfg.get("library") or []
        libs = [str(config.resolve(f)).rstrip("/") for f in ([lib] if isinstance(lib, str) else lib)]
        self.library = (mcfg.get("check_radarr_library") or "").rstrip("/") or \
            next((r for r in map(self.to_radarr, libs) if r), None)
        if not self.library:
            sys.exit("Can't tell what the library folder is called in Radarr. Set check_radarr_library under "
                     '[movie] in mogul.local.toml, e.g. check_radarr_library = "/qnap/movies-library".')
        if mcfg.get("check_radarr_library") and len(libs) == 1:
            self.pairs.insert(0, (self.library, libs[0]))
        if any(self.local == f or self.local.startswith(f + "/") or f.startswith(self.local + "/") for f in libs):
            sys.exit("check_import can't be the library folder, or inside it, or around it.")

    def to_radarr(self, path):
        return next((r + path[len(l):] for r, l in self.pairs if path == l or path.startswith(l + "/")), None)

    def to_local(self, path):
        return next((l + path[len(r):] for r, l in self.pairs if path == r or path.startswith(r + "/")), None)

    def waiting(self, path):
        """Is this local path in the import folder?"""
        return bool(self.local) and path.startswith(self.local + "/")

    def folders(self, config, args):
        """What to go through: import folder first, then the library."""
        found = library.roots(config, args.path)
        if self.local and not args.path:
            if not os.path.isdir(self.local):
                sys.exit(f"Import folder not found (drive not connected?): {self.local}")
            found.insert(0, self.local)
        return found


# ------------------------------------------------------------------ the record

class Record:
    def __init__(self, path):
        self.path = path
        self.saved = time.monotonic()
        if os.path.exists(path):
            try:
                self.data = store.load(path)
                self.data["movies"].items()
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                sys.exit(f"The check record can't be read, so nothing was done: {path}\n  {e}")
        else:
            self.data = {"schema": SCHEMA, "schema_version": 1, "movies": {}}
        self.movies = self.data["movies"]

    def save(self):
        store.save(self.path, self.data)
        self.saved = time.monotonic()

    def save_sometimes(self):
        if time.monotonic() - self.saved > 30:
            self.save()

    def find(self, tid, size, mtime):
        """The saved result for this exact file, or None if it's new or
        changed. After a move the date may differ, so size is enough then."""
        r = self.movies.get(f"{tid}:{size}")
        if r is None:
            return None
        if r["mtime"] == mtime:
            return r
        if r.get("date_may_differ"):
            r["mtime"] = mtime
            r.pop("date_may_differ")
            return r
        return None


# ------------------------------------------------------------------- one movie

def movie_files(path, extensions):
    """(main file, all its parts). Biggest video file, or every part of a
    CD1/CD2 movie with the last one (where the credits are) as the main one."""
    exts = tuple("." + e.lower().lstrip(".") for e in extensions)
    if os.path.isfile(path):
        return path, [path]
    files = []
    for d, _, names in os.walk(path):
        for n in names:
            if n.lower().endswith(exts):
                full = os.path.join(d, n)
                files.append((os.path.getsize(full), full))
    if not files:
        return None, []
    main = max(files)[1]
    m = PART_RE.search(os.path.basename(main))
    if m:
        def stem(p):
            return PART_RE.sub("#", os.path.splitext(os.path.basename(p))[0]).lower()
        parts = sorted((f for _, f in files if PART_RE.search(os.path.basename(f))
                        and stem(f) == stem(main) and os.path.dirname(f) == os.path.dirname(main)),
                       key=lambda f: int(PART_RE.search(os.path.basename(f)).group(1)))
        if len(parts) > 1:
            return parts[-1], parts
    return main, [main]


def length_off(minutes, runtime, allowed):
    """How many minutes off, if it's more than allowed; else None."""
    if not minutes or not runtime:
        return None
    diff = minutes - runtime
    return diff if abs(diff) > max(allowed, runtime * 0.10) else None


def judge(tid, credit, minutes, runtime, allowed):
    """(result, why) from what the credits said and the length."""
    status = credit.get("status", "unknown")
    match = credit.get("match") or {}
    says = f"{match.get('title')} ({match.get('year')}) {{tmdb-{match.get('id')}}}" if match else "?"
    off = length_off(minutes, runtime, allowed)
    length = f"{minutes:.0f} min, TMDB says {runtime}" if minutes and runtime else None

    if status == "mismatch":
        return "wrong-movie", f"credits say it's {says}"
    if status == "confirmed" and match.get("id") not in (None, tid):
        return "review", f"credits match {says}, not the number on the folder"
    if status == "confirmed":
        if off is not None and off < 0:
            return "review", f"right movie, but it's short: {length}"
        return "good", "credits match"
    reason = {"weak": "only a few names in the credits matched",
              "identified": f"credits say {says}"}.get(status, "no readable credits")
    if off is not None:
        return "review", f"{reason}, and the length is off: {length}"
    return "needs-check", f"{reason}; " + (f"length fits ({length})" if length
                                           else "TMDB has no length to compare")


def sort_guess(rec, min_score):
    """Not sure, but the credits point to a different movie = wrong-movie
    (Mavrick, 2026-12-28). Works from the saved result, so older ones are
    sorted too without reading the file again, and go back if check_wrong_score
    is raised. True if the result changed."""
    if rec.get("ok"):
        return False
    c = rec.get("credits") or {}
    m = c.get("match") or {}
    other = m.get("id") and int(m["id"]) != int(rec["tmdb_id"]) and (
        c.get("status") == "confirmed" or
        c.get("status") in ("weak", "identified") and (c.get("score") or 0) >= min_score)
    if other and rec["result"] in ("needs-check", "review"):
        rec["before_guess"] = [rec["result"], rec["why"]]
        rec["result"] = "wrong-movie"
        if c["status"] != "confirmed":      # that one already names the movie
            rec["why"] = f"looks like {m.get('title')} ({m.get('year')}) {{tmdb-{m['id']}}}; {rec['why']}"
        return True
    if not other and rec.get("before_guess") and rec["result"] == "wrong-movie":
        rec["result"], rec["why"] = rec.pop("before_guess")
        return True
    return False


def match_id(m):
    return m.get("id") or m.get("tmdb_id") if m else None


def earlier_results(config, mcfg):
    """Credits results `movie verify` already has, by file name, so those
    don't get read again."""
    from .credits import load_results
    path = config.resolve(mcfg.get("verify_results", "mogul_cache/movie-verify_results.jsonl"))
    out = {}
    for r in load_results(path):
        if r.get("status") in ("confirmed", "mismatch") and r.get("checked") and not r.get("error"):
            out[os.path.basename((r.get("moved_to") or r["file"]).replace("(dry run) ", ""))] = r
    return out


class Checker:
    """Loads the credits reader only when the first movie needs it."""

    def __init__(self, args, config, mcfg):
        from . import credits
        from .verify import TMDBAdapter
        self.credits, self.mcfg = credits, mcfg
        credits.configure(mcfg)
        store_dir = config.resolve(mcfg.get("tmdb_store", "mogul_cache/tmdb/movie"))
        cache = config.resolve(mcfg.get("verify_cache", "mogul_cache/tmdb/verify_cache.sqlite"))
        self.tmdb = TMDBAdapter(config, store_dir, cache)
        self.langs = (args.langs or mcfg.get("verify_ocr_langs", "en")).split(",")
        self.ocr_name = args.ocr or mcfg.get("verify_ocr", "auto")
        self.ocr = None
        self.earlier = {} if args.recheck else earlier_results(config, mcfg)
        self.spots = int(mcfg.get("check_spots", 10))
        self.allowed = float(mcfg.get("check_length_minutes", 10))

    def check(self, tid, main, parts):
        """{"result", "why", "note", "facts", "credits"} for one movie."""
        if os.path.splitext(main)[1].lower() in playable.DISC_IMAGES:
            return {"result": "needs-check", "why": "disc image or DVD file, can't be checked",
                    "note": None, "facts": {}, "credits": None}
        facts, notes, minutes, unsure = {}, [], 0, None
        for p in parts:
            t = playable.test(p, self.spots)
            name = f"{os.path.basename(p)}: " if len(parts) > 1 else ""
            if t["broken"]:
                return {"result": "broken", "why": name + t["broken"], "note": None,
                        "facts": t["facts"], "credits": None}
            minutes += t["facts"].get("minutes") or 0
            facts = t["facts"]
            if t.get("unsure"):
                unsure = name + t["unsure"]
            if t["note"]:
                notes.append(name + t["note"])
        if len(parts) > 1:
            facts = {**facts, "minutes": round(minutes, 1), "parts": len(parts)}

        r = self.earlier.get(os.path.basename(main))
        if r and os.path.getmtime(main) <= time.mktime(time.strptime(r["checked"][:19], "%Y-%m-%dT%H:%M:%S")):
            notes.append("credits read earlier by movie verify")
        else:
            if self.ocr is None:
                self.ocr = self.credits.OCR(self.ocr_name, self.langs)
            r = self.credits.identify(main, tmdb=self.tmdb, ocr=self.ocr)
            playable.readable(main)      # drive gone while reading = not a result
            if r.get("note"):
                notes.append(r["note"])
        m = r.get("match") or {}
        credit = {"status": r.get("status"), "score": r.get("score"),
                  "names": (r.get("matched_names") or [])[:10],
                  "match": {"id": match_id(m), "title": m.get("title"), "year": m.get("year")} if m else None}
        movie = self.tmdb.movie(tid) or {}
        result, why = judge(tid, credit, minutes, movie.get("runtime"), self.allowed)
        if unsure and result in ("good", "needs-check"):
            result, why = "needs-check", f"{unsure} ({why})"
        elif unsure:
            notes.append(unsure)
        return {"result": result, "why": why, "note": "; ".join(notes) or None,
                "facts": facts, "credits": credit}


# ---------------------------------------------------------------------- Radarr

class Mover:
    """Tags and moves problem movies through Radarr."""

    def __init__(self, config, mcfg, dry_run=False, limit=None):
        from modules.radarr import client
        self.error = client.RadarrError
        self.radarr = client.connect(config)
        self.dry = dry_run
        self.targets = {}
        for result, key in MOVED.items():
            folder = mcfg.get(key)
            if not folder and result in OPTIONAL:
                continue
            if not folder:
                sys.exit(f"Set {key} under [movie] in mogul.local.toml: the Radarr root folder "
                         f"for '{result}' movies.")
            self.targets[result] = self.radarr.root_folder(folder)
        self.everything = self.radarr.get("movie") or []
        self.by_tmdb = {m.get("tmdbId"): m["id"] for m in self.everything}
        self.roots = [r.get("path", "").rstrip("/") for r in self.radarr.get("rootfolder") or []]
        lib = mcfg.get("library") or []
        self.library_names = {os.path.basename(config.resolve(f)) for f in ([lib] if isinstance(lib, str) else lib)}
        self.limit = int(mcfg.get("check_max_moves", 100))
        self.send_back = False
        self.moves = 0
        self.places = Places(config, mcfg)
        self.decades, self.in_lib, self.sorted = [], {}, 0
        self.sort_limit = limit or int(mcfg.get("check_max_good_moves", 0))
        if self.places.local:
            self.radarr.root_folder(self.places.radarr)
            for root in self.roots:
                m = DECADE_RE.match(os.path.basename(root))
                if m and os.path.dirname(root) == self.places.library:
                    self.decades.append((int(m.group(1)), int(m.group(2)), root))
            if not self.decades:
                sys.exit(f"Radarr has no decade root folders like {self.places.library}/1990-1999.\n"
                         f"Radarr's root folders: {', '.join(self.roots) or '(none)'}")

    def movie(self, tid):
        rid = self.by_tmdb.get(int(tid))
        return self.radarr.get(f"movie/{rid}") if rid else None

    def decade(self, folder, year=None):
        """Radarr's decade folder for a movie folder name, or None."""
        years = YEAR_RE.findall(os.path.basename(folder))
        year = int(years[-1]) if years else year
        return next((root for a, b, root in self.decades if year and a <= year <= b), None)

    def sort_good(self, rec, extensions):
        """A good movie in the import folder: have Radarr move it to its
        decade folder. Returns (word, detail); SENT = nothing left to do."""
        m = self.movie(rec["tmdb_id"])
        if not m:
            return "NOT IN RADARR", "good, but Radarr can't move it: import it in Radarr first"
        path = m["path"].rstrip("/")
        if os.path.dirname(path) != self.places.radarr:
            if rec.get("sorted") == path:
                return "SENT", "Radarr is still moving it"
            return "SKIPPED", f"good, but Radarr has this movie in {path}"
        have = m.get("movieFile") or {}
        name = os.path.basename((have.get("relativePath") or "").replace("\\", "/"))
        if not m.get("hasFile") or not have:
            return "SKIPPED", "good, but Radarr doesn't have a file for this movie"
        if name not in rec["files"] or have.get("size") != rec["files"][name]:
            return "SKIPPED", f"good, but Radarr's file is a different one ({name})"
        root = self.decade(path, m.get("year"))
        if not root:
            return "SKIPPED", "good, but there's no year in the name, or Radarr has no folder for that decade"
        new = f"{root}/{os.path.basename(path)}"
        here = self.places.to_local(new)
        other = self.in_lib.get(int(rec["tmdb_id"]))
        if not other and here and os.path.isdir(here) and movie_files(here, extensions)[0]:
            other = here
        if other:
            return "SKIPPED", f"good, but there's already a copy in {other}"
        if self.sort_limit and self.sorted >= self.sort_limit:
            return "LEFT", "enough good ones moved this run (--limit or check_max_good_moves)"
        self.sorted += 1
        if self.dry:
            return "WOULD SORT", f"to {root}"
        self.radarr.call("PUT", "movie/editor", body={
            "movieIds": [m["id"]], "rootFolderPath": root, "moveFiles": True})
        rec["sorted"] = new
        rec["at"] = here or new
        rec["date_may_differ"] = True
        return "SORTED", f"to {root}"

    def act(self, rec):
        """Tag, and move if its result says so. Returns (word, detail)."""
        result = rec["result"]
        target = self.targets.get(result)
        if target and self.moves >= self.limit:
            return "LEFT", f"already moved {self.limit} this run (check_max_moves); next run carries on"
        m = self.movie(rec["tmdb_id"])
        if not m:
            return "NOT IN RADARR", "stays where it is"
        have = m.get("movieFile") or {}
        name = os.path.basename((have.get("relativePath") or "").replace("\\", "/"))
        if not m.get("hasFile") or not have:
            return "SKIPPED", "Radarr doesn't have a file for this movie"
        if name not in rec["files"] or have.get("size") != rec["files"][name]:
            return "SKIPPED", f"Radarr's file is a different one ({name})"
        path = m["path"].rstrip("/")
        already = any(path.startswith(t + "/") for t in self.targets.values())
        if self.dry:
            if target and not already:
                self.moves += 1
            return "WOULD MOVE" if target and not already else "WOULD TAG", \
                f"to {target}" if target and not already else result
        tag = self.radarr.tag_ids([result])[result]
        body = {"movieIds": [m["id"]], "tags": [tag], "applyTags": "add"}
        self.radarr.call("PUT", "movie/editor", body=body)
        old = (rec.get("radarr") or {}).get("tag")
        if old and old != result:            # sorted differently since it was tagged
            self.radarr.call("PUT", "movie/editor", body={
                "movieIds": [m["id"]], "tags": [self.radarr.tag_ids([old])[old]], "applyTags": "remove"})
        rec["radarr"] = {"tag": result, "when": store.now()}
        if not target or already:
            if already:
                rec["radarr"]["there"] = True     # in a problem folder, don't try again every run
            return "TAGGED", result
        rec["radarr"]["was"] = path
        self.radarr.call("PUT", "movie/editor", body={
            "movieIds": [m["id"]], "rootFolderPath": target, "moveFiles": True})
        rec["radarr"]["moved_to"] = target
        rec["at"] = self.places.to_local(f"{target}/{os.path.basename(path)}") or f"{target}/{os.path.basename(path)}"
        rec["date_may_differ"] = True
        self.moves += 1
        return "MOVED", f"to {target}"

    def put_back(self, rec):
        """After an OK: take our tag off, and remember where the movie came
        from so --move-back can send it home later. Doesn't move it."""
        done = rec.get("radarr") or {}
        m = self.movie(rec["tmdb_id"]) if done else None
        if not m:
            return "marked OK"
        words = []
        tags = self.radarr.tag_ids([done["tag"]])
        self.radarr.call("PUT", "movie/editor", body={
            "movieIds": [m["id"]], "tags": list(tags.values()), "applyTags": "remove"})
        words.append(f"tag '{done['tag']}' removed")
        path = m["path"].rstrip("/")
        rec["date_may_differ"] = True      # it may still be moved by hand: same size = same file
        if done.get("was") and (not rec.get("home") or self.in_library(done["was"])):
            rec["home"] = done["was"]
        if not self.send_back:
            words.append(f"not moved, it's in {path}")
        rec["radarr"] = None
        return "marked OK, " + ", ".join(words)

    def in_library(self, path):
        """Is this Radarr path in one of the library's root folders?"""
        root = os.path.dirname(path.rstrip("/"))
        return root not in self.targets.values() and bool(self.library_names & set(root.split("/")))

    def home(self, rec):
        """Where a movie belongs, as Radarr's path. One that came from the
        import folder belongs in its decade folder."""
        place = self.came_from(rec)
        if place and self.places.radarr and os.path.dirname(place) == self.places.radarr:
            root = self.decade(place)
            return f"{root}/{os.path.basename(place)}" if root else None
        return place

    def came_from(self, rec):
        """Where a movie was before it was moved, as Radarr's path. Movies OK'd before this was
        remembered: worked out from the library folder it was checked in."""
        known = rec.get("home") or (rec.get("radarr") or {}).get("was")
        if known:
            return known
        folder = rec["folder"].rstrip("/")
        if folder.endswith(tuple(rec["files"])):       # a loose file, no folder of its own
            return None
        parent = os.path.dirname(folder).split("/")
        best, score = [], 0
        for root in self.roots:
            if root in self.targets.values():
                continue
            n = 0
            for a, b in zip(reversed(root.split("/")), reversed(parent)):
                if a != b or not a:
                    break
                n += 1
            if n and n >= score:
                best, score = ([root] if n > score else best + [root]), n
        return f"{best[0]}/{os.path.basename(folder)}" if len(best) == 1 else None

    def send_home(self, rec, extensions):
        """Have Radarr move an OK'd movie back. Returns (word, detail)."""
        m = self.movie(rec["tmdb_id"])
        if not m:
            return "NOT IN RADARR", "Radarr can't move it"
        path, home = m["path"].rstrip("/"), self.home(rec)
        if path == home:
            return "ALREADY HOME", path
        if self.in_library(path):
            return "LEFT ALONE", f"it's already in the library, in {path}"
        if not m.get("hasFile"):
            return "SKIPPED", "Radarr doesn't have a file for this movie"
        if not home:
            return "SKIPPED", f"can't tell where it came from; move it in Radarr (it's in {path})"
        if os.path.dirname(home) not in self.roots:
            return "SKIPPED", f"{os.path.dirname(home)} isn't a root folder in Radarr any more"
        taken = any((x.get("path") or "").rstrip("/") == home and x["id"] != m["id"] for x in self.everything)
        # the same folder as seen from this machine: a video there means another copy
        if not taken and rec["folder"].rstrip("/").split("/")[-2:] == home.split("/")[-2:]:
            taken = os.path.isdir(rec["folder"]) and movie_files(rec["folder"], extensions)[0]
        here = self.places.to_local(home)
        if not taken and here and os.path.isdir(here):
            taken = movie_files(here, extensions)[0]
        if taken:
            return "SKIPPED", f"there's already a movie in {home}"
        if self.moves >= self.limit:
            return "LEFT", f"already moved {self.limit} this run (check_max_moves); run it again for more"
        self.moves += 1
        if self.dry:
            return "WOULD MOVE", f"{path} -> {home}"
        m["path"] = home
        m.pop("rootFolderPath", None)
        self.radarr.call("PUT", f"movie/{m['id']}", params={"moveFiles": "true"}, body=m)
        rec["home"] = home
        rec["at"] = here or home
        rec["date_may_differ"] = True
        return "MOVING BACK", f"{path} -> {home}"


def wants_action(rec, targets):
    """A problem that hasn't been OK'd or dealt with yet, or that was only
    tagged and has been sorted differently since, or has a folder to go to now
    (check_radarr_check was set later)."""
    done = rec.get("radarr") or {}
    return rec["result"] in PROBLEMS and not rec.get("ok") and (
        not done or not done.get("moved_to") and (
            done.get("tag") != rec["result"] or rec["result"] in targets and not done.get("there")))


# ----------------------------------------------------- files that moved or left

def has_file(path, sizes, extensions):
    """Is one of these exact sizes still in this movie folder?"""
    exts = tuple("." + e.lower().lstrip(".") for e in extensions)
    if os.path.isfile(path):
        return os.path.getsize(path) in sizes
    return any(n.lower().endswith(exts) and os.path.getsize(os.path.join(d, n)) in sizes
               for d, _, names in os.walk(path) for n in names)


def tidy(config, mcfg, record, folders, dry=False, yes=False):
    """Take movies off the record when their file was moved to another movie
    or is gone. Only looks at names and sizes, so it's quick."""
    extensions = mcfg.get("extensions", ["mkv", "mp4", "avi"])
    missing = [(k, r) for k, r in record.movies.items()
               if not has_file(r["folder"], set(r["files"].values()), extensions)]
    if not missing:
        print("  tidy:    every movie on the record is where it was")
        return 0
    units, _ = find_units(folders, extensions)
    waiting = Places(config, mcfg).local           # the import folder is allowed to be empty
    empty = [f for f in folders if f != waiting and not any(root == f for _, _, root, _ in units)]
    if empty:
        print(f"  tidy:    skipped, there are no movies in {', '.join(empty)} (drive not connected?)")
        return 0
    by_size = {}
    for t, _, _, path in units:
        main, parts = movie_files(path, extensions)
        for p in parts:
            by_size.setdefault(os.path.getsize(p), []).append((t, path))

    radarr, movies = None, {}
    try:
        from modules.radarr import client
        radarr = client.connect(config)
        movies = {m.get("tmdbId"): m for m in radarr.get("movie") or []}
    except (SystemExit, Exception) as e:
        radarr = None
        print(f"  tidy:    can't ask Radarr ({str(e).splitlines()[0]})")

    refiled, gone, kept = [], [], []
    for k, r in missing:
        tid, sizes = int(r["tmdb_id"]), set(r["files"].values())
        places = [x for s in sizes for x in by_size.get(s, [])]
        same = [p for t, p in places if t == tid]
        if same:
            if not dry:
                r["folder"] = same[0]            # just moved within the library
                r.pop("at", None)
            continue
        if places:
            refiled.append((k, r, f"now filed as {os.path.basename(places[0][1])}"))
            continue
        if radarr is None:
            kept.append((r, "not in the library, and Radarr can't be asked"))
            continue
        m = movies.get(tid)
        if m and m.get("hasFile"):
            size = (m.get("movieFile") or {}).get("size")
            if size is None:
                size = ((radarr.get(f"movie/{m['id']}") or {}).get("movieFile") or {}).get("size")
            if size in sizes:
                if r.get("ok"):
                    kept.append((r, f"OK'd, but Radarr has it in {m.get('path')}. --move-back sends it home "
                                    "(moved it yourself? Refresh it in Radarr)"))
                elif not (r.get("radarr") or {}).get("moved_to"):
                    kept.append((r, f"Radarr still says it's in {m.get('path')}. Moved it yourself? "
                                    "Refresh it in Radarr, then --tidy again"))
                continue
        gone.append((k, r, "file is gone" + ("; still in Radarr without a file, delete it there "
                                             "if you don't want it" if m and not m.get("hasFile") else "")))

    limit = int(mcfg.get("check_max_gone", 25))
    if len(gone) > limit and not yes:
        print(f"  tidy:    {len(gone)} files are gone, more than check_max_gone ({limit}), so those were "
              "left on the record.\n           If that's right: mogul.py movie check --tidy --yes")
        gone = []
    for k, r, why in refiled + gone:
        print(f"  {'WOULD REMOVE' if dry else 'REMOVED'}  {r['title']}  [{r['tmdb_id']}]: {why}")
        if not dry:
            del record.movies[k]
    for r, why in kept:
        print(f"  KEPT     {r['title']}  [{r['tmdb_id']}]: {why}")
    if not dry:
        record.save()
    n = len(refiled) + len(gone)
    print(f"  tidy:    {n} {'would come' if dry else 'taken'} off the record")
    return n


# ---------------------------------------------------------------------- report

def looks_like(r):
    """What the credits pointed to: (movie, score, names found), or blanks."""
    c = r.get("credits") or {}
    m = c.get("match") or {}
    if not m.get("id") or not c.get("names"):
        return "", "", ""
    return f"{m.get('title')} ({m.get('year')}) {{tmdb-{m['id']}}}", c.get("score"), ", ".join(c["names"])


def write_report(config, record):
    folder = config.reports
    os.makedirs(folder, exist_ok=True)
    txt, table = os.path.join(folder, "movie-check.txt"), os.path.join(folder, "movie-check.csv")
    rows = sorted(record.movies.values(), key=lambda r: r["title"].lower())
    groups = {p: [r for r in rows if r["result"] == p and not r.get("ok")] for p in PROBLEMS}
    good = sum(1 for r in rows if r["result"] == "good" or r.get("ok"))
    with open(txt, "w", encoding="utf-8") as f:
        f.write(f"MOGUL movie check  {store.now()}\n\nGood: {good}\n")
        for p in PROBLEMS:
            f.write(f"{p}: {len(groups[p])}\n")
        for p in PROBLEMS:
            if groups[p]:
                f.write(f"\n\n=== {p.upper()} ({len(groups[p])})\n")
            for r in groups[p]:
                f.write(f"\n{r['title']}  [{r['tmdb_id']}]\n    {r['why']}\n")
                guess, score, names = looks_like(r)
                if guess:
                    f.write(f"    looks like: {guess}   score {score}\n    names found: {names}\n")
                if r.get("note"):
                    f.write(f"    note: {r['note']}\n")
                done = r.get("radarr") or {}
                state = f"moved to {done['moved_to']}" if done.get("moved_to") else \
                    f"tagged {done['tag']}" if done else r.get("left") or "nothing done yet"
                f.write(f"    {state}\n")
    with open(table, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["result", "ok_by_hand", "tmdb_id", "title", "why", "looks_like", "score", "names_found", "note", "minutes", "video",
                    "width", "height", "audio", "subtitles", "size", "radarr", "checked", "folder"])
        for r in rows:
            x = r.get("facts") or {}
            done = r.get("radarr") or {}
            w.writerow([r["result"], "yes" if r.get("ok") else "", r["tmdb_id"], r["title"], r["why"],
                        *looks_like(r), r.get("note"), x.get("minutes"), x.get("video"), x.get("width"), x.get("height"),
                        " ".join(f"{a['language']}:{a['codec']}" for a in x.get("audio") or []),
                        " ".join(x.get("subtitles") or []), r["size"],
                        done.get("moved_to") or done.get("tag") or r.get("left"), r["checked"], r.get("at") or r["folder"]])
    return txt, groups, good


# ------------------------------------------------------------------------- run

def pick(texts, rows, where):
    """The movies meant by --forget / --not-ok: a TMDB number or part of a title."""
    chosen = []
    for text in texts:
        hits = [(k, r) for k, r in rows if str(r["tmdb_id"]) == text.strip()]
        if not hits:
            hits = [(k, r) for k, r in rows if fold(text) in fold(r["title"])]
            if len(hits) != 1:
                lines = "\n".join(f"  {r['tmdb_id']:>8}  {r['title']}  ({r['result']})" for _, r in hits[:20])
                sys.exit(f"'{text}' fits {len(hits)} movies {where}; nothing was changed."
                         + (f" Use the number:\n{lines}" if hits else ""))
        chosen += [h for h in hits if h not in chosen]
    return chosen


def forget(args, config, record):
    for k, r in pick(args.forget, list(record.movies.items()), "on the record"):
        del record.movies[k]
        print(f"FORGOTTEN  {r['title']}  [{r['tmdb_id']}]  (if its file is still there, the next run checks it again)")
    record.save()
    return summary(config, record)


def not_ok(args, config, record):
    rows = [(k, r) for k, r in record.movies.items() if r.get("ok")]
    for _, r in pick(args.not_ok, rows, "marked OK"):
        r["ok"] = None
        print(f"NOT OK  {r['title']}  [{r['tmdb_id']}]: back to {r['result']}, {r['why']}")
    record.save()
    return summary(config, record)


def sure_about(r, yes, send_back=False):
    """Before an OK: ask first if the credits say it's a different movie."""
    m = (r.get("credits") or {}).get("match") or {}
    if yes or not m.get("id") or int(m["id"]) == int(r["tmdb_id"]):
        return True
    guess, score, names = looks_like(r)
    print(f"{r['title']}  [{r['tmdb_id']}]\n    {r['why']}")
    if guess:
        print(f"    looks like: {guess}   score {score}\n    names found: {names}")
    if send_back and (r.get("radarr") or {}).get("moved_to"):
        print("    An OK also has Radarr move it back to the library.")
    if not sys.stdin.isatty():
        print("    Not marked OK. Add --yes if it really is the right movie.")
        return False
    try:
        return input("Is the name on the folder really right? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def move_back(args, config, mcfg, record):
    """--move-back: OK'd movies outside the library go back where they came from."""
    rows = [(k, r) for k, r in record.movies.items() if r.get("ok")]
    chosen = pick(args.move_back, rows, "marked OK") if args.move_back else rows
    if not chosen:
        print("No movie is marked OK, so there's nothing to move back.")
        return 0
    mover = Mover(config, mcfg, args.dry_run)
    extensions = mcfg.get("extensions", ["mkv", "mp4", "avi"])
    counts = Counter()
    for _, r in chosen:
        try:
            word, detail = mover.send_home(r, extensions)
        except mover.error as e:
            word, detail = "RADARR ERROR", str(e)[:200]
        counts[word.lower()] += 1
        if word == "MOVING BACK":
            record.save()
        if word != "ALREADY HOME" or args.move_back:
            print(f"{word:<13} {r['title']}  [{r['tmdb_id']}]  {detail}")
    print("\nMove back: " + ", ".join(f"{v} {k}" for k, v in counts.items()))
    if counts["moving back"]:
        print("Radarr moves them in the background. Let it finish before the next movie check.")
    return 0


def mark_ok(args, config, mcfg, record):
    back = args.move_back is not None or bool(mcfg.get("check_ok_moves_back", False))
    if args.move_back:
        sys.exit("With --ok, use --move-back without a name: it moves the ones you're marking OK.")
    if args.dry_run:
        sys.exit("--ok has no dry run, so nothing was done.")
    problems = [r for r in record.movies.values() if r["result"] in PROBLEMS and not r.get("ok")]
    chosen = []
    for text in args.ok:
        hits = [r for r in problems if str(r["tmdb_id"]) == text.strip()] or \
               [r for r in problems if fold(text) in fold(r["title"])]
        if len(hits) != 1:
            lines = "\n".join(f"  {r['tmdb_id']:>8}  {r['title']}  ({r['result']})" for r in hits[:20])
            sys.exit(f"'{text}' fits {len(hits)} movies on the problem list; nothing was changed."
                     + (f" Use the number:\n{lines}" if hits else " See mogul_reports/movie-check.txt."))
        if sure_about(hits[0], args.yes, back):
            chosen.append(hits[0])
        else:
            print(f"SKIPPED  {hits[0]['title']}: left on the problem list")
    mover = Mover(config, mcfg) if chosen and (back or any(r.get("radarr") for r in chosen)) else None
    if mover:
        mover.send_back = back
    for r in chosen:
        text = "marked OK"
        if mover:
            try:
                text = mover.put_back(r)
            except mover.error as e:
                record.save()
                sys.exit(f"{r['title']}: Radarr said no ({e}). Not marked OK; try again.")
        r["ok"] = {"date": store.now(), "note": args.note}
        record.save()
        print(f"OK  {r['title']}: {text}")
        if back:
            try:
                word, detail = mover.send_home(r, mcfg.get("extensions", ["mkv", "mp4", "avi"]))
            except mover.error as e:
                word, detail = "RADARR ERROR", f"{str(e)[:200]}  (it's marked OK; try --move-back again)"
            record.save()
            print(f"    {word}  {detail}")
    write_report(config, record)
    return 0


def run(args, config):
    mcfg = config.section("movie")
    record = Record(config.resolve(mcfg.get("check_record", "mogul_userdata/movie/check.json")))
    os.makedirs(os.path.dirname(record.path), exist_ok=True)
    lock = open(record.path + ".lock", "w")
    if not args.report:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            sys.exit("Another movie check is running. Wait for it, or stop it first.")
    min_score = float(mcfg.get("check_wrong_score", 0))
    resorted = [r for r in record.movies.values() if sort_guess(r, min_score)]
    if resorted:
        n = sum(r["result"] == "wrong-movie" for r in resorted)
        print(f"Re-sorted from what the credits said before: {n} now wrong-movie"
              + (f", {len(resorted) - n} back to what they were" if n < len(resorted) else ""))
        if not args.report and not args.dry_run:
            record.save()
    if args.report:
        return summary(config, record)
    if args.ok:
        return mark_ok(args, config, mcfg, record)
    if args.move_back is not None:
        return move_back(args, config, mcfg, record)
    if args.forget:
        return forget(args, config, record)
    if args.not_ok:
        return not_ok(args, config, record)
    if args.tidy:
        print("MOGUL movie check  (tidy: names and sizes only, no movie is opened)")
        tidy(config, mcfg, record, Places(config, mcfg).folders(config, args), args.dry_run, args.yes)
        return 0 if args.dry_run else summary(config, record)

    moving = args.move or args.dry_run
    print("MOGUL movie check  (" + ("DRY RUN: nothing is checked, tagged or moved" if args.dry_run
          else "Radarr will tag and move the problems" if args.move
          else "only looking: nothing is tagged or moved, add --move for that") + ")")
    places = Places(config, mcfg)
    folders = places.folders(config, args)
    mover = Mover(config, mcfg, args.dry_run, args.limit) if moving else None
    for f in folders:
        print(f"  {'import: ' if f == places.local else 'library:'} {f}")
    if places.local and moving:
        print(f"  good ones from import go to {places.library}/<decade>")
    if record.movies and not args.path:
        tidy(config, mcfg, record, folders, args.dry_run)
    extensions = mcfg.get("extensions", ["mkv", "mp4", "avi"])
    units, unnamed = find_units(folders, extensions)
    try:
        imdb = store.load(library.imdb_map_path(config))
    except (OSError, ValueError):
        imdb = {}
    if mover:
        mover.in_lib = {t: p for t, _, _, p in units if t and not places.waiting(p)}
    units = [(t or imdb.get(i), p) for t, i, _, p in units]
    units = [(t, p) for t, p in units if t]

    checker, counts, checked, errors = None, Counter(), 0, 0
    # the bar and the time left only count movies that need checking, at the
    # pace of the ones checked so far (this run, else earlier runs). Counted
    # by movie, not GB: a check reads about the same few minutes of any movie
    known = {r["tmdb_id"] for r in record.movies.values()
             if not (args.recheck and r["result"] in PROBLEMS and not r.get("ok"))}
    to_check = sum(1 for t, _ in units if t not in known)
    print(f"  movies:  {len(units):,}   left to check: {to_check:,}"
          + (f"   this run: {min(to_check, args.limit):,}" if args.limit else "") + "\n")
    if args.limit:
        to_check = min(to_check, args.limit)
    past = [r["seconds"] for r in list(record.movies.values())[-200:] if r.get("seconds")]
    spent = 0.0

    def time_left():
        pace = spent / checked if checked else sum(past) / len(past) if past else None
        if pace is None:
            return "estimating..."
        return f"~{fmt_duration(max(to_check - checked, 1) * pace)} left"

    try:
        with Bar("checking", len(units) if args.dry_run else to_check) as bar:
            for n, (tid, path) in enumerate(units):
                bar.done = n if args.dry_run else checked    # finished so far, not counting this one
                if tid in known and not args.dry_run:
                    bar.now = f"(going past ones already checked, {n + 1:,} of {len(units):,})"
                bar.step(0)
                title = " ".join(library.ID_RE.sub("", os.path.basename(path)).split())
                try:
                    main, parts = movie_files(path, extensions)
                    if not main:
                        counts["no video file"] += 1
                        continue
                    st = os.stat(main)
                    rec = record.find(tid, st.st_size, int(st.st_mtime))
                    if rec and args.recheck and rec["result"] in PROBLEMS and not rec.get("ok") \
                            and not args.dry_run:
                        rec = None
                    if rec is None:
                        if args.dry_run:
                            counts["not checked yet"] += 1
                            continue
                        if args.limit and checked >= args.limit:
                            counts["not checked yet"] += 1
                            continue
                        if checked >= to_check or tid in known:   # a replaced copy: one more than expected
                            to_check = min(to_check + 1, args.limit or to_check + 1)
                            bar.total = to_check
                        checker = checker or Checker(args, config, mcfg)
                        bar.show(title, time_left())
                        started = time.time()
                        found = checker.check(tid, main, parts)
                        rec = {"tmdb_id": tid, "title": title, "size": st.st_size,
                               "mtime": int(st.st_mtime),
                               "files": {os.path.basename(p): os.path.getsize(p) for p in parts},
                               **found, "checked": store.now(),
                               "seconds": round(time.time() - started, 1), "ok": None, "radarr": None}
                        sort_guess(rec, min_score)
                        for k, old in list(record.movies.items()):   # this file replaced that one
                            if old["tmdb_id"] == tid and old["folder"] == path:
                                del record.movies[k]
                        record.movies[f"{tid}:{st.st_size}"] = rec
                        checked += 1
                        spent += time.time() - started
                        bar.done = checked
                        bar.show("", time_left() if checked < to_check else "")
                        counts[rec["result"]] += 1
                        if rec["result"] != "good":
                            bar.print(f"{rec['result'].upper():<12} {title}\n{'':<13}{rec['why']}")
                    errors = 0
                except (playable.StorageError, OSError, tmdb.TMDBError) as e:
                    counts["couldn't be checked"] += 1
                    errors += 1
                    bar.print(f"ERROR        {title}: {e}")
                    if errors >= 5:
                        bar.print("\nFive in a row failed, so this looks like a drive or network problem, "
                                  "not the movies. Stopping. Nothing was marked broken because of it.")
                        break
                    continue
                rec["folder"], rec["title"] = path, title
                if places.waiting(path) and (rec["result"] == "good" or rec.get("ok")):
                    if mover:
                        try:
                            word, detail = mover.sort_good(rec, extensions)
                        except (mover.error, SystemExit) as e:   # try again next run
                            word, detail = "RADARR ERROR", str(e)[:200]
                        left = None if word in ("SORTED", "SENT") else f"{word.lower()}: {detail}"
                        if word not in ("SORTED", "SENT", "LEFT") and (left != rec.get("left") or args.dry_run):
                            bar.print(f"{word:<13} {title}  {detail}")
                        rec["left"] = left
                        counts[{"LEFT": "good, left for next run", "SENT": "still being moved by Radarr",
                                "SORTED": "sorted into the library"}.get(word, word.lower())] += 1
                elif rec.get("at") and not (rec.get("radarr") or {}).get("moved_to"):
                    rec.pop("at")                  # it got where it was going
                if mover and wants_action(rec, mover.targets):
                    before = rec.get("radarr")
                    try:
                        word, detail = mover.act(rec)
                    except (mover.error, SystemExit) as e:   # try again next run
                        rec["radarr"] = before
                        word, detail = "RADARR ERROR", str(e)[:200]
                    left = None if word in ("TAGGED", "MOVED") else f"{word.lower()}: {detail}"
                    news = left is None or left != rec.get("left") or args.dry_run
                    rec["left"] = left
                    counts["left for next run" if word == "LEFT" else word.lower()] += 1
                    if news and word != "LEFT":
                        bar.print(f"{word:<13} {title}  ({rec['result']}: {rec['why']})  {detail}")
                    if not args.dry_run:
                        record.save()
                if not args.dry_run:
                    record.save_sometimes()
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to carry on.")
    finally:
        if not args.dry_run:
            record.save()

    print("\nThis run: " + (", ".join(f"{v} {k}" for k, v in counts.items()) or "nothing new"))
    if unnamed:
        print(f"{unnamed} video file(s) have no {{tmdb-...}} number, so they weren't checked.")
    return 0 if args.dry_run else summary(config, record)


def summary(config, record):
    txt, groups, good = write_report(config, record)
    print("So far:   " + ", ".join([f"{good} good"] + [f"{len(groups[p])} {p}" for p in PROBLEMS]))
    print(f"Report:   {txt}  (and .csv)")
    return 0
