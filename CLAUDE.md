# MOGUL

Metadata Organizer & Global Unified Library (working name).

A media cataloging tool: scan media files, identify them by hash, dedupe,
rename and sort them, and keep a catalog that can later feed a website.
Starting with the **radio** module (Opie and Anthony, Howard Stern, Ron and
Fez, and about a dozen other shows). Movies, TV, anime, cartoons, audiobooks,
music, ebooks and comics come later.

## Working with Mavrick

- He doesn't write code. Deliver **complete, drop-in files**, never patches
  or "change line 40" instructions.
- Explain in plain terms what a file does and how to run it.
- He thinks out loud and decides as he goes. When something is undecided,
  pick a sensible default, say what you picked, and keep it easy to change
  (usually a config setting).
- Don't build ahead of the current goal. Note future ideas below instead.
- **No Claude session links** (`Claude-Session:` lines, claude.ai/code
  URLs) in commits, PR descriptions or anything pushed (Mavrick's call,
  2026-11-25: the repo is public). The Co-Authored-By line is fine.

## Current goal

Scan the radio collection, **dedupe it, rename it, and sort it**.
Movie module started 2026-11-18 (Mavrick's call), first piece only:
download and keep TMDB info per movie, toward indexing his movies by
actor, director, etc. Video hashing / movie identification comes later
(he's looking for his old identifier script).

## Environment

- Server hostname: `protostar` (also `abyss` for the movie library). Project
  lives in `~/mogul`.
- Python 3.11+ (uses the built-in `tomllib`).
- Tools on the server: `mediainfo`, `fpcalc` (chromaprint), `ffmpeg`.
- Claude Code runs on the server as a separate non-root user named `claude`.
- Repo: GitHub is the main home (so others can suggest changes), with his
  local Gitea as a mirror.

## Architecture

- **One core plus per-media-type modules.** The core handles config, walking
  folders, hashing, the JSON store, SQLite, and the CLI. Each module (radio,
  audiobooks, video, ...) handles what's specific to its media.
- **CLI shape:** `mogul.py <mediatype> <action> [options]`
  e.g. `mogul.py radio scan`, `mogul.py radio dedupe --dry-run`.
- **Radio is split in two halves:**
  1. **Scanner**: finds new files, reads them, hashes them, writes the JSON.
     Read-only, never moves or renames anything.
  2. **Import**: moves, renames and sorts files based on the fields in the JSON.
- Anything that moves or renames files must support `--dry-run`, and should
  **move duplicates to a folder, never delete them**.

## Data storage

- **JSON is the source of truth. SQLite is a disposable index** rebuilt from
  the JSON. Anything done by hand (corrections, verified dates) must be saved
  in JSON, or a database rebuild will lose it.
- **One JSON file per show per month:**
  `mogul_json/radio/<show>/<yyyy>/<mm> - <Month name>.json`
  e.g. `mogul_json/radio/Opie and Anthony/1999/09 - September.json`
  This folder must be backed up, not regenerated (don't call it a "cache").
- Folders (set in `mogul.toml` under `[core]`, relative to that file):
  - `mogul_monitor/<media type>/` downloads waiting for a par2 check
    (`<media> validate`; gitignored; later watched automatically).
    Was `mogul_validate` until 2026-11-16 (renamed by Mavrick).
  - `mogul_incoming/<media type>/` where new files are dropped
  - `mogul_json/` the catalog
  - `mogul_reports/` one report per scan
  `mogul_incoming/` and `mogul_reports/` are in `.gitignore`, plus every
  audio/video extension anywhere in the repo as a safety net. Media never
  goes to GitHub. **`mogul_json/` is pushed to GitHub on purpose** (the
  catalog is versioned in git).
- **No machine paths in the repo.** The catalog JSON has no paths (checked).
  Machine-specific settings (NAS paths, drive names) go in
  `mogul.local.toml`, which is in `.gitignore` and is layered over
  `mogul.toml` (nested sections merge). Template: `mogul.local.toml.example`.
  Reports contain full paths but are gitignored.
- **No API keys or secrets in the repo.** When they're needed, they go in
  `secrets.toml` (already in `.gitignore`) or environment variables.
- Write JSON safely: write to a temp file, then rename over the old one.
- No file paths stored in the JSON. Location is worked out from the naming
  fields; where a file sits during a scan is working state only.

### Monthly manifest layout

```json
{
  "header": {
    "schema": "mogul.radio.month",
    "schema_version": 1,
    "media_type": "radio",
    "show": "Opie and Anthony",
    "code": "O&A",
    "year": 1998,
    "month": 7,
    "created": "2026-11-05T00:40:00-06:00",
    "updated": "2026-11-05T00:40:00-06:00",
    "file_count": 1,
    "mogul_version": "0.1.0"
  },
  "files": [
    {
      "naming": {
        "show": "Opie and Anthony",
        "code": "O&A",
        "year": 1998,
        "month": 7,
        "day": 1,
        "part": null,
        "notes": "Listed as 1998-06-31",
        "extension": "mp3",
        "filename": "O&A 1998-07-01 -- Listed as 1998-06-31.mp3",
        "original_filename": "O&A 1998-06-31.mp3"
      },
      "physical": {
        "hashes": {
          "xxh64": "4dc4c7e1a2b3f00e",
          "audio_blake3": "...",
          "blake3": "...",
          "sha256": "...",
          "sha512": "..."
        },
        "size": 241927168,
        "duration": 15120.404,
        "container": "MPEG Audio",
        "codec": "mp3",
        "bitrate": 128000,
        "bitrate_mode": "CBR",
        "channels": 2,
        "sample_rate": 44100,
        "mtime": "2026-11-04T01:12:00Z",
        "added": "2026-11-05T00:40:00-06:00"
      },
      "fingerprint": {
        "algorithm": "chromaprint",
        "digest_version": 1,
        "digest": "545c212ed43ca02e...",
        "digest_minutes": 40
      }
    }
  ]
}
```

- `files` is a **list**, so duplicates show up as multiple entries sharing
  an `xxh64`. Dedupe = group by `xxh64`.
- Year, month and day are stored as **numbers**. Zero padding (`07`, `01`)
  is added only when building filenames.
- `mtime` is tracked (last modified). `atime` is not (unreliable, changes on
  every play). `added` = when MOGUL first saw the file.
- Planned later: per-step status (scanned, fingerprinted, checked, renamed,
  each with a date) and a `checks` block (see "File checks").

## Hashing

- Three roles:
  | Hash | Covers | Job |
  |---|---|---|
  | `xxh64` | audio only | **identifies the media**: the ID and the HASH8 in filenames |
  | `audio_blake3` | audio only | **confirms the media**: secure, checked before anything counts as a duplicate |
  | `blake3`, `sha256`, `sha512` | whole file | **identify the exact file**, byte for byte |
- xxh64 is fast but not secure: a file can be crafted to match it on purpose
  (poisoning). So xxh64 finds candidates and `audio_blake3` confirms them
  (`hashing.audio_match()` → confirmed / unconfirmed / collision).
  Both audio hashes come from one ffmpeg read.
- Entries made before audio_blake3 existed are "unconfirmed" (treated as a
  match by xxh64 alone) until `radio verify` or an import fills it in.
- **Collision** (same xxh64, different audio_blake3): never moved or treated
  as a duplicate. Scan adds it as its own entry with a WARNING; import
  SKIPs it; verify flags it.
- Mavrick strips tags himself with TagScanner before importing (stripping
  gives him the same whole-file hash every time). MOGUL doesn't strip tags.
- **`xxh64` is the file ID.** Use the full 16-hex-character value, always
  stored as a quoted lowercase hex string (never a number, since JavaScript
  can't hold 64-bit integers exactly).
- Mavrick picked xxhash64 partly because nobody else uses it for media IDs.
- The ID is taken over the **audio packets only**:
  `ffmpeg -i FILE -map 0:a:0 -c copy -f data -` piped into xxh64. No
  container, tags or Xing/Info header frame. Tested: same ID after ID3v2
  retag, ID3v1 tag added, OGG comment retag; different ID after a re-encode.
  (Mavrick also tested MP3 → MKA → MP3 keeps it.)
- Also stored: `blake3`, `sha256`, `sha512` (cheap at radio file sizes,
  under ~200 MB).
- **No CRC32.**
- `md5` and `sha1` added to `hashes` in mogul.toml 2026-11-13 (Internet
  Archive publishes both for every file; needed to check IA uploads/
  mirrors without downloading). New scans take them. **`mogul.py radio
  hashes`** fills in any listed whole-file hash an entry doesn't have yet,
  like the fingerprint pass: finds the file through the catalog, size must
  match, and one hash the entry already has (blake3) is re-read in the same
  pass and must still match, otherwise CHANGED (run `verify --update`
  first). `--dry-run`, `--jobs N` (default 4, disk-bound). Report
  `mogul_reports/radio-hashes_*.json`. Quarantined entries aren't covered.
- First 8 hex characters of the xxh64 may appear in filenames as a short
  label. The full hash in the JSON is the real ID.

## Acoustic fingerprint

- Chromaprint via `fpcalc -raw -length 0` (`-length 0` = whole file; the
  default only covers the first 2 minutes).
- **Digest** stored in the JSON: one 32-bit value per minute (each bit =
  majority vote across that minute's frames), as 8 hex chars per minute.
  About 2 KB for a 4-hour show. Tool: `tools/fpdigest.py`.
- Measured on his files:
  - same recording, mp3 vs IA-made ogg: 98.5–98.8%
  - different shows: about 83.5–86%
  - working cutoff: 95%+ = probably the same recording
- The digest is a **filter**. Confirm likely matches with the full
  fingerprint, kept as a binary sidecar file named by xxh64 (not in JSON).
- A hash *of* the fingerprint does not work for matching (encodes differ
  ~1%, so hashes never match).
- Internet Archive auto-generates OGG copies from uploaded MP3s. When both
  exist, keep the MP3. IA's `_files.xml` marks these OGGs as
  `source="derivative"`.

## Code layout

```
mogul.py              CLI entry point: mogul.py <media type> <action> [options]
mogul.toml            settings
requirements.txt      Python packages (xxhash, blake3)
mogul_core/           shared code
  config.py           loads mogul.toml (+ mogul.local.toml), resolves folders
  hashing.py          audio-only xxh64 + whole-file hashes
  mediainfo.py        technical details via mediainfo
  fingerprint.py      chromaprint digest + similarity
  store.py            safe JSON read/write (temp file + rename)
  progress.py         "[ 53/194  ~12m05s left]" labels, ETA by bytes not file count;
                      Bar = live progress bar (screen only, silent in logs/pipes),
                      used by movie pull / tmdb / count (2026-12-23)
  damage.py           finds damage in a file (mp3val spots -> show times, ffmpeg errors, empty gaps)
  par2.py             par2 verify/repair, cleanup, safe moves (used by validate + tools/par2check.py)
  archives.py         groups + extracts rar/7z/zip sets (partN.rar, .rar+.r00, .7z.001, .zip)
  tmdb.py             TMDB API client: key from secrets.toml/env, shared rate limit, retries
modules/radio/
  __init__.py         radio actions
  naming.py           filename pattern parsing
  scan.py             the radio scanner
  importer.py         the radio importer (move, rename, sort, dupes)
  verify.py           checks the library against the catalog
  fingerprint_pass.py adds missing fingerprints, several files at once
  quarantine.py       moves bad recordings + their entries out of the catalog
  damaged.py          lists recordings with damaged spots; mark ok/keep/bad after listening
  check.py            reads every file for damage; readable worst-first report
  hashes_pass.py      adds whole-file hashes older entries don't have (md5, sha1...)
  validate.py         par2 check/repair of mogul_monitor/radio, good files -> incoming
modules/movie/
  __init__.py         movie actions
  tmdb_fetch.py       `movie tmdb`: download + keep each movie's TMDB info
  library.py          finds movie folders ({tmdb-ID} in the name) under the library roots
  pull.py             `movie pull`: list/move movies by director, cast, studio, genre...
  count.py            `movie count`: how many of your movies each actor/director/studio... is in
  compare.py          `movie compare`: library vs. a streaming service's list (TMDB/JustWatch)
  credits.py          credits-OCR engine (adapted from tools/credits_id.py)
  verify.py           `movie verify`: check movies by their credits, sort by how sure
  (movie radarr = shortcut for `radarr add`, code in modules/radarr/)
  check.py            `movie check`: whole-library pass, Radarr moves the problems
  playable.py         is a movie file broken? (header + spots, no full decode)
  flags.py            `movie flag`: his list of flagged movies (adult...) by TMDB number
modules/plex/         `mogul.py plex update`: sends the flags to Plex as labels
  client.py           Plex API client (token, paging, label edits)
  update.py           matches by TMDB number, adds/removes labels, reads them back
modules/radarr/       everything that talks to Radarr (`mogul.py radarr ...`)
  __init__.py         radarr actions (add / watch / update / backup)
  client.py           Radarr API client (key, commands, file download)
  add.py              `radarr add`: TMDB -> Radarr by dates/cast/director/studio/genre, junk filtered
  watch.py            `radarr watch` list + `radarr update` (monthly run over the list)
  backup.py           `radarr backup`: Radarr's own zip + readable export.json
  move.py             `radarr move`: Radarr moves movies (by cast/director/title...) to another root
modules/music, tv, anime, audiobooks, tiktok, podcasts, comics, manga, youtube/
                      placeholders: IDEAS.md only (not in mogul.py MEDIA_TYPES yet)
tools/                standalone helpers (parsetest.py, fpdigest.py, fixnames.sh, damagemap.py, sameday.py, listen.py, findtags.py, update.sh, filllength.py, par2sort.py, par2check.py, credits_id.py)
examples/             sample JSON
```

Needs on the server: Python 3.11+, `pip install -r requirements.txt`,
`ffmpeg`, `mediainfo`, `fpcalc` (`libchromaprint-tools`), `mp3val`; for
`movie verify` also `tesseract-ocr` (or `pip install easyocr` for GPU OCR).
requirements.txt: xxhash, blake3, numpy, opencv-python-headless, pytesseract.
requirements-gpu.txt = that + easyocr (GPU boxes like Saturn, RTX 3090; protostar has no GPU).

## Radio validate (`mogul.py radio validate`)

- Step before scan, for Usenet downloads: drop them with their .par2 files
  into `mogul_monitor/radio/` (`[core] monitor`, default
  `mogul_monitor`), in subfolders or loose. Every main .par2 is run
  through par2 (repair mode; core code in `mogul_core/par2.py`).
- Pass 1 checks/repairs every set; only then pass 2 moves, so a second
  set in the same folder still finds its files.
- **OK / FIXED** (FIXED re-verified first): the set's audio files (by
  `[radio] extensions`) move flat into `mogul_incoming/radio/`, then the
  set's par2 files and par2's `NAME.1` damaged copies are deleted.
  **COVERED**: a set that couldn't fix its files alone but another set in
  the same folder checked the same files good (duplicate download
  `NAME (2).par2` with no .vol files): its par2 files are deleted.
  **CAN'T FIX / ERROR**: left as is, par2 included (take to MultiPar).
- **Archives** (added 2026-11-16; his sets are `NAME.part01.rar`...): in an
  OK/FIXED set, archive pieces are grouped (`.partN.rar`, `.rar` +
  `.r00/.s00`, `.7z.001...`, `.7z`, `.zip`), extracted into
  `_extracting_<first>/` (its own CRC check), the audio inside moves to
  incoming (numbered if taken), then the pieces are deleted (Mavrick's
  default: delete after a good extract). Non-audio files from inside stay
  in `<first> - other files/`. Extraction fails = **EXTRACT FAILED**:
  extracted bits removed, archive + par2 kept. Tools: rar = `unrar`, else
  7-Zip (`7zz`/`7z`/`7za`); 7z = 7-Zip; zip = Python zipfile. Tested with
  7-Zip 26 built from source + libarchive's multi-volume rar test files
  (part1-3, one part damaged then par2-fixed), a 7z volume set, a zip, a
  rar missing a part; unrar's command line not tested (not installed
  here). Loose archives with no par2 are listed as NO PAR2.
- Never overwrites: if the name is taken in incoming, the file gets a
  number IN THE NOTES so scan can still parse it (a plain `NAME (2).mp3`
  fails the incoming pattern): `O&A 2008-01-01.mp3` -> `O&A 2008-01-01 --
  (2).mp3`; `O&A 2008-01-02 -- CF64k.mp3` -> `... -- CF64k (2).mp3`
  (Mavrick's call, 2026-11-16). Same audio is then a DUPLICATE at scan.
  Audio with no par2 set = NO PAR2, left alone. Non-audio
  files in a set (.nfo) stay; empty folders are removed.
- `--dry-run` = verify only (no repair, moves or deletes). `--extras` also
  scans other files in each set's folder (renamed copies get renamed
  back). `--par2 PROGRAM`. Report: `mogul_reports/radio-validate_*.txt`.
- Tested 2026-11-14 with par2cmdline built from source: ok, damaged,
  too damaged, missing, renamed, duplicate (2) set, name taken, loose set,
  no par2.
- Flow: `validate` → `scan` → `import`.

## Radio scanner (`mogul.py radio scan`)

- Walks `mogul_incoming/radio` and subfolders for the extensions in
  `[radio] extensions`. Read-only: never moves, renames or deletes.
- For each file: parse filename → audio xxh64 + whole-file hashes →
  check catalog → mediainfo → fingerprint digest → add to month JSON.
- Loads the whole radio catalog first, so duplicates are caught across
  every month, not just the file's own month.
- Results per file:
  - **ADDED**: new audio, written to its month file (saved after each
    file, so Ctrl-C keeps progress).
  - **DUPLICATE**: same audio (xxh64, confirmed by audio_blake3) already
    cataloged. Not added. Flagged
    "DIFFERENT DATE" when the catalog has it under another date.
  - **ALREADY**: the same file scanned before (same xxh64, filename and
    first whole-file hash).
  - **PROBLEM**: invalid date, unknown show code, name doesn't match the
    pattern, unreadable audio. Not added.
- Only hash duplicates count. Different releases of one episode (mp3/ogg/
  m4a, full vs commercial free, best-of) have different audio data, so
  each gets its own entry.
- `--dry-run` writes no catalog JSON (still writes a report).
  `--no-fingerprint` skips fpcalc. `--path` scans another folder.
- Every run writes `mogul_reports/radio-scan_<date>_<time>.json` listing
  added, duplicates (with matches), already cataloged, problems, warnings.
- **Cleaner copy alert:** when an ADDED file's show + date already has a
  damaged entry (any verdict but bad), scan prints `^ this date has a
  DAMAGED copy: NAME [verdict], N% alike` (95%+ = same recording) and
  lists it in the report's `better_copies`. Mavrick then checks with
  `tools/sameday.py`, marks the damaged one `--bad --note "replaced by ..."`
  and quarantines it.
- Test result: mp3 vs IA-style ogg vs m4a of the same audio = 99%
  fingerprint digest similarity.
- **Raw .aac (ADTS) files have no length in any header**: mediainfo gives
  no duration or bitrate. `mediainfo.read()` now falls back to
  `packet_length()` (ffprobe adds up every audio packet's duration; reads
  the file, decodes nothing; tested exact on a 95 s ADTS file) and works
  out bitrate from size / length. Entries scanned before that (59 .aac,
  2008) had `duration: null`: `tools/filllength.py` (`--dry-run`) fills
  them in once. Their fingerprints were always fine. Not tested on
  HE-AAC (no encoder here); packet durations should still be right.

## Radio import (`mogul.py radio import`)

- Moves cataloged files from `mogul_incoming/radio` into the radio library,
  renamed and sorted. Run `scan` first; only cataloged files move.
- Settings in `mogul.toml` `[radio]`:
  - `library` (default `mogul_library/radio`, meant to point at the NAS)
  - `dupes` (default `mogul_dupes/radio`), `rename_dupes` (default true)
  - `folder_template = "{show}/{yyyy}/{mm}"`
  - `filename_template = "{yyyy}-{mm}-{dd}_{code}_{HASH8}"` (extension added)
  - Tokens: `{show} {code} {yyyy} {mm} {dd} {month_name} {HASH8} {hash8}
    {part} {notes}`. `{HASH8}` = first 8 chars of the xxh64, uppercase.
    `{part}` = two digits (01, 02...).
  - `[ ... ]` in a template = optional: dropped when a token inside is
    empty. Default filename template is
    `{yyyy}-{mm}-{dd}_{code}[_pt{part}]_{HASH8}`, so files without a part
    keep the old names: `2005-03-14_O&A_pt02_DE8CBE6D.mp3` vs
    `2005-03-15_O&A_D5948F25.mp3`.
  - Example: `Opie and Anthony/1999/09/1999-09-14_O&A_D0DBAAC0.mp3`
- Name collision (a *different* file already has that name): use the next
  8-character run of the xxh64 (offset 1, 2, ... 8).
- Per file:
  - **IMPORT**: it's the exact file the catalog entry was made from
    (original filename + size) and the entry isn't in the library yet.
  - **DUPLICATE**: same audio as something already in the library or
    imported this run → moved to `dupes`. Never deleted. With
    `rename_dupes = true` (default) it gets the same folder and name as the
    library file it matches, keeping its own extension, plus ` (2)`, ` (3)`
    for more copies: `dupes/Opie and Anthony/1998/06/1998-06-26_O&A_7494A5EA (2).mp3`.
    With `false` it keeps its original name and subfolder. The console line
    and report say which library file it's the same as.
  - **WAIT**: a copy whose original is also in incoming; handled as a
    duplicate after the original imports.
  - **SKIP**: not in the catalog, unreadable, or the catalog entry was made
    from a different copy that isn't here. Left in place.
- After a move, the entry's `naming.filename` becomes the library name and
  `status.imported` gets a timestamp. Catalog saved after every file.
- Moves on the same drive are a rename. Across drives: copy to a `.part`
  file, check size + whole-file xxh64, rename into place, then delete the
  source.
- Empty subfolders left in incoming are removed.
- `--dry-run` moves nothing and writes no catalog changes. Every run writes
  `mogul_reports/radio-import_<date>_<time>.json` (from → to for every
  move, so an undo can be built from it later).
- `mogul_library/`, `mogul_dupes/` and `mogul_quarantine/` are in `.gitignore`.
- Not built yet: undo, and choosing *which* copy to keep by quality
  (right now the first one scanned wins).

## Movie TMDB (`mogul.py movie tmdb`)

- Downloads each movie's TMDB info in ONE request per movie
  (`/movie/<id>?append_to_response=...`) and saves the answer untouched in
  `[movie] tmdb_store` (default `mogul_cache/tmdb/movie/<id>.json`),
  wrapped as `{"mogul": {schema mogul.tmdb.movie, tmdb_id, fetched,
  request (address WITHOUT the key), append}, "tmdb": {...}}`.
- `mogul_cache/` is gitignored: it's a re-downloadable copy of TMDB's data,
  not the catalog (also keeps TMDB's data out of the public repo).
- Mavrick's movie layout (2026-11-18): `movies-<something>/<decade>/
  <Title (YYYY) {tmdb-ID}>/<movie>.<ext>`, decade folders like
  `1900-1909`; several `movies-*` roots. `[movie] library` takes one
  path or a list.
- IDs: on the command line (`movie tmdb 550 603`), or read from names
  under `--path FOLDER` / `[movie] library`: `{tmdb-550}`, `[tmdbid-550]`,
  `{tmdb=550}` in folder or file names. Read-only on the movie folders.
  Video files with no ID anywhere in their path are listed in the report.
- Skips movies already saved; `--refresh` = all again, `--older-than DAYS`
  = only stale ones. `--jobs N` (default 4), shared limit
  `tmdb_requests_per_second` (default 20). 429 = wait (Retry-After) and
  retry; 5xx/network = retry with backoff; 404 = NOT FOUND (in report);
  401 = stops (bad key). `--dry-run`. Report `mogul_reports/movie-tmdb_*.json`.
- Settings in `mogul.toml [movie]`: `tmdb_append` (default credits, images,
  videos, release_dates, external_ids, keywords, alternative_titles,
  translations; max 20; the old `releases` is replaced by
  `release_dates`), `tmdb_language` (en-US), `tmdb_image_languages` /
  `tmdb_video_languages` ("en,null": appended images/videos are filtered
  by language; null = no-text images).
- API key: `secrets.toml` `[tmdb] api_key` (or `read_token`), or env
  `TMDB_API_KEY` / `TMDB_READ_TOKEN`. Template `secrets.toml.example`.
- Tested 2026-11-18 against a fake local TMDB server (real TMDB isn't
  reachable from Claude's sandbox): save, skip, refresh, older-than, 429
  retry, 404, bad key, no key, key never written to files.
- Next (not built): a lookup from the saved files, e.g. `movie actor
  "Name"` (for now `movie pull --cast NAME` without --to lists them). People details (birthday, bio, photos)
  are a separate `/person/<id>` request, for later actor pages.

## Movie pull (`mogul.py movie pull`)

- Why (Mavrick, 2026-11-18): lighten the library; lots of filler that's
  basically YouTube videos (six "how The Matrix was made" docs), plus
  pulling by director / cast / studio.
- Reads the saved TMDB files (`movie tmdb` first; movies without one are
  counted as "no saved TMDB info", not checked). Filters: `--director`,
  `--cast` (`--top N` billing), `--crew` (any job), `--studio`
  (production_companies), `--genre`, `--title` (title or original title),
  `--no-studio`, `--max-runtime MIN`, `--max-votes N`. Case- and
  accent-insensitive, `*` wildcards; same option twice = either, different
  options = all.
- Without `--to`: only lists (MATCH + why). With `--to FOLDER`: moves the
  whole movie folder (the first folder with `{tmdb-ID}` in its name; a
  loose file with the ID moves alone), keeping its path under the root
  (`<to>/1990-1999/Title (1999) {tmdb-603}`). `--dry-run`. Never
  overwrites (SKIP). `--to` inside a library root is refused. Same drive =
  rename; other drive = copytree to `.part`, compare every file's size,
  rename, then remove the original. Report `mogul_reports/movie-pull_*.json`
  with from -> to (no undo command yet).
- **Changed 2026-12-23 (Mavrick):** `[movie] pull_source` / `pull_target`
  (mogul.local.toml) are the defaults for `--path` / `--to`; with
  pull_target set a plain run MOVES (`--dry-run` / `--list` to look).
  Only the movie's own folder moves, no decade folder
  (`pull_keep_folders = false`; `--keep-folders`). **Saved TMDB
  info first** (his call): the cache decides for every movie that has a
  file there, and nothing goes online if all do. Only for movies without
  one do `--cast/--director/--crew` ask TMDB for the person's movie list
  (`person/<id>/movie_credits`, including adult performers) and match the
  numbers in the folder names; wildcards = saved info only. TMDB person
  numbers work in place of names.
- `movie tmdb` with no arguments covers `library` + `pull_source` (folders
  missing on this machine are skipped with a warning). `{imdb-tt...}`
  names: looked up once with TMDB `/find`, remembered in `[movie]
  imdb_map` (default `mogul_cache/tmdb/imdb_ids.json`), used by pull too.
  Tested 2026-12-23 against a fake TMDB, not the real one.
- Tested 2026-11-18 on a fake library: wildcards, accents, AND/OR, genre +
  title + runtime, no-studio, dry run, move to another filesystem
  (/dev/shm), re-run, --to inside library refused.

## Movie check (`mogul.py movie check`)

- Mavrick 2026-12-23: one command over the movie library, each file once
  (new/changed only); what doesn't check out, Radarr moves to a folder;
  he looks, then sends it back and it's remembered. This is the 2026-11-20
  "library index + background verify" idea, built.
- Results: **good** (credits match) stays; **needs-check** (unsure, but it
  plays and the length fits) stays, tagged in Radarr (his OK: moving all
  "unknown" would pull out thousands of good older movies); **broken**,
  **wrong-movie**, **review** (unsure + length off; confirmed but short;
  credits match another TMDB number than the folder's) are tagged and moved
  to the Radarr root folders `check_radarr_broken/_wrong/_review` (his:
  `/qnap/mogul-broken`, `-wrong`, `-review`; the mogul- prefix so he never
  reuses them by accident). Paths are Radarr's (Docker), MOGUL never needs
  the local ones.
- **needs-check can move too** (Mavrick 2026-12-29, replaces "stays"): with
  `check_radarr_check` set (his: `/qnap/mogul-check`) those go there like the
  others, also ones only tagged by earlier runs. Not set = only tagged. Why:
  he wants long unattended passes, stopping only to reimport fixed movies.
  `check_max_moves` (100) still caps each run; raise it in mogul.local.toml.
  Tested on a fake Radarr.
- Unsure (weak/identified, 2+ names) but the credits point to another movie
  than the folder's = **wrong-movie**, whatever the length says; same for
  "confirmed" with another number (was review). Mavrick 2026-12-28, after
  Gone (2011) was really the Aeryn Gillern documentary, with the same length.
  `check_wrong_score` (0 = always) limits it by score. `sort_guess()` re-sorts
  saved results at the start of every run, no files read; entries only tagged
  before get the new tag and are moved by `--move`, already moved ones stay.
- Plain run only looks. `--move` acts, also on earlier results. `--dry-run`
  = what --move would do, no new checks. `--ok NUMBER|TITLE [--note]` =
  remembered for that file, tag off in Radarr, file NOT moved (Mavrick
  2026-12-25: he gathers problems in one folder and moves them back himself
  in Radarr). `[movie] check_ok_moves_back = true` = Radarr puts it back at
  its exact old path (`PUT movie/<id>?moveFiles=true`), as if --move-back were
  always added.
- `--move-back [MOVIE...]` (Mavrick 2026-12-28): Radarr moves OK'd movies back
  where they came from, from whatever folder they're in now; no name = every
  OK'd one outside the library. `--dry-run`; `--ok N --move-back` = both.
  `--ok` keeps the old path in the entry's `home`; older OKs didn't, so it's
  worked out from `folder` (same decade folder among Radarr's root folders).
  Left alone: already in a library root (root path contains the `[movie]
  library` folder's name), something already at home, no file in Radarr;
  `check_max_moves` applies. Tested on a fake Radarr, not a real one.
- **Import folder** (Mavrick 2027-01-01): new movies wait in `check_import`
  (his: `/media/Movies/mogul-import`) = `check_radarr_import`
  (`/qnap/mogul-import`) and only reach the library once good. A normal run
  covers import, then `library`. With `--move`, good or OK'd ones there:
  Radarr moves them to `<library>/<decade>`, picked from Radarr's own root
  folders named YYYY-YYYY by the year in the folder name (else Radarr's
  year); problems go to the mogul- folders as before. Radarr must have the
  movie. Left alone and listed: not in Radarr, no year/decade folder, a copy
  already in the library, Radarr's file is another one. The two import paths
  also give the Docker/local translation (`Places`; `check_radarr_library`
  if the library can't be worked out). Good moves have their own cap,
  `check_max_good_moves` (0 = none), and `--limit N` caps them too.
  `--move-back` sends OK'd ones that came from import to the decade folder.
  Entries keep `at` = where the file was sent until it's seen there. Tested
  on a fake Radarr that really moves folders, not a real one.
- Next (Mavrick, same day): a monitor/timer that notices new movies in the
  import folder by itself; must wait until a file stops growing.
- `--limit`, `--recheck` (problems
  only), `--report`, `--path`.
- Progress bar (Mavrick 2026-12-29): counts only movies left to check, not
  the whole library. Time left goes by movies, not GB: a check reads 10 short
  spots and the credits, so file size says little about how long it takes.
- Record `[movie] check_record` = `mogul_userdata/movie/check.json`, keyed
  `<tmdb>:<size>` + mtime (mtime ignored once after a Radarr move). Also
  keeps length, codecs, resolution, audio/subtitle languages. Credits
  results `movie verify` already has (confirmed/mismatch, same file name,
  not changed since) are reused.
- Report `movie-check.txt/.csv` shows what the credits pointed to for every
  problem (looks like, score, names found), also when it wasn't sure
  (Mavrick's question 2026-12-23).
- Broken test (`playable.py`): ffprobe, 10 spots of 3 s, and where the video
  really ends. Dead = fails twice and the drive still reads; drive trouble
  is never "broken" (5 errors in a row stops the run). iso/img/vob =
  needs-check. A cut AVI rewrites its own length, so only the TMDB length
  catches it.
- Safety: moves only if Radarr's file has the same name and size as the one
  checked (two copies of a movie); `check_max_moves` 100 per run; not in
  Radarr = stays, listed. Radarr errors are retried next run.
- Tested 2026-12-23 with real broken video files, a fake Radarr and stubbed
  credits results. Not yet against a real Radarr.
- 2026-12-24 (Mavrick moved files by hand and the record went stale): a normal
  run (no `--path`) starts with **tidy**, `--tidy` does only that. An entry
  whose file isn't where it was: same size in the library under the same
  number = folder updated; under another number = refiled, entry removed (the
  new one gets checked as new); Radarr has that exact file = kept; else gone,
  removed. Nothing removed if a library root is empty, or as "gone" when
  Radarr can't be asked or it's over `check_max_gone` (`--yes`).
- `--forget`, `--not-ok`; `--ok` asks first when the credits point to another
  movie (`--yes` skips it).
- Errors at many spots while every spot still plays = **needs-check**, no
  longer broken (false alarm on a TV recording, Call of the Wild 1972).
  `--recheck` redoes old ones.

## Movie flags + Plex (`mogul.py movie flag`, `mogul.py plex update`)

- Mavrick 2026-12-23: a local list of TMDB numbers marked "adult", sent
  to Plex whenever needed (e.g. after moving the library). His flow:
  `movie pull --cast ...` -> clean the fine movies out of movies-incoming
  by hand -> `movie flag adult` (flags what's left) -> move them into the
  library -> `plex update`.
- List: `[movie] flags` = `mogul_userdata/movie/flags.json` (gitignored,
  back it up): `movies: {tmdb: {title, flags: {name: date}, removed:
  {name: date}}}`. Any flag name works, lowercase. Folder: `--path`, else
  `flag_source`, else `pull_target`. `--tmdb`, `--remove` (needs --tmdb or
  --path), `--list`, `--dry-run`. A damaged list stops the command.
- **adult** = "yes this is adult, but you're not gonna see anything most
  people can't handle" (Mavrick, 2026-12-23): nudity, simulated sex, a
  brief flash in a regular movie (Color of Night's pool scene). **explicit**
  = graphic, lingering or unsimulated, "basically porn" (Caligula). His
  judgment, not a body-part checklist. Explicit is always adult too
  (Mavrick, 2026-12-23): `[movie] flag_includes = { explicit = ["adult"] }`
  adds adult with explicit, and removing adult removes explicit.
- `plex update`: every `[plex] libraries` (default all movie libraries),
  matched by Plex's `tmdb://` guid. Plex replaces the whole label list on
  an edit, so the existing labels are read and sent back too. Labels are
  only removed for flags taken off in MOGUL. Each change is read back.
  Plex capitalizes labels ("Adult"): compared ignoring case. Report
  `mogul_reports/plex-update_*.csv`. `[plex] url`, secrets.toml `[plex]
  token` or `PLEX_TOKEN`.
- It also picks up labels put on by hand in Plex (Mavrick 2026-12-23:
  someone says "that's basically porn", he labels it on the spot, the next
  run learns it): `[plex] pick_up = ["adult", "explicit"]`, explicit adds
  adult. Additions only: a label taken off in Plex comes back (can't be
  told from a rebuilt library); take it off with `movie flag --remove`.
- Hiding by label in Plex needs Plex Pass + a separate (managed) user.
- Tested 2026-12-23 against a fake Plex; request format taken from the
  python-plexapi source. Worked on his real
  Plex 2026-12-23 (label sent, guest account excluding Adult hides it).

## Movie count (`mogul.py movie count`)

- Asked for 2026-11-18 after his first full `movie tmdb` run finished.
  Read-only. Counts, per person/studio/etc., how many of the movies in
  the library folders (or `--path`) they're in, from the saved TMDB
  files. Each TMDB ID counts once (two copies = one movie); people and
  studios are keyed by TMDB ID, not name.
- `--by` (repeatable; default cast, director, studio): cast, director,
  studio, writer, composer, producer, cinematographer, genre, keyword,
  country, collection, decade. `--top N` = only top-N billed cast,
  `--min N` = drop anyone under N movies, `--show N` = how many to print
  per list (default 50, 0 = all).
- Writes `mogul_reports/movie-count_*.txt` (every entry with its titles)
  and `.csv` (list, name, tmdb_id, count, titles joined with " | ").
- `--not-watched` (Mavrick 2026-11-27: "omit actors I already have in the
  monitored actors"): hides people/studios already on the Radarr watch
  list (`radarr watch`), by TMDB ID (name if the entry has none; studio
  entries by their wildcard pattern); watch-list crew entries hide them
  from every crew list (writer, composer...). The header says how many
  were hidden. For picking who to add next.
- Also lists every TMDB ID found in more than one place (two copies of
  one movie, e.g. a 3D and a regular folder), with both paths, on screen
  and at the end of the .txt (Mavrick spotted some doubles, 2026-11-18).
- Tested on the fake library: duplicate folder counted once, missing TMDB
  info reported, --by/--min/--top.

## Movie compare (`mogul.py movie compare`)

- Mavrick's joke: "more movies than Netflix... but maybe not ones you want
  to see". Settles it: `--service netflix` finds the service in TMDB's
  `/watch/providers/movie?watch_region=US` list (exact name first, then
  contains/wildcard; ambiguous = lists the choices), pulls every movie it
  offers via `/discover/movie?with_watch_providers=ID&watch_region=..&
  with_watch_monetization_types=flatrate` (20/page, popularity order;
  over TMDB's 10,000-result cap it goes year by year), matches TMDB IDs
  against the library folders.
- Prints them / you / both / only theirs / only yours, plus the top
  `--show N` (25) popular ones he doesn't have. Writes
  `mogul_reports/movie-compare_<service>_*.txt/.csv` and a dated snapshot
  `mogul_cache/tmdb/providers/<CC>/<service>_<kind>_<date>.json`.
- `--list-services`, `--region CC` (default `[movie] watch_region` = US),
  `--kind flatrate|free|ads|rent|buy`, `--jobs`, `--path`. Data is
  JustWatch's via TMDB (credit it if shown publicly). Lists change monthly.
- Tested against a fake TMDB: service listing, exact vs. wildcard match,
  ambiguous/none, paging, both/only counts, reports, snapshot. Year-split
  path not exercised.

## Radarr add (`mogul.py radarr add`, was `movie radarr`)

- Asked for 2026-11-23: pull "new movies from January 2026" (theatrical
  or Blu-ray) from TMDB and put them into Radarr WITHOUT searching, in one
  root folder (his: `/qnap/movies-tmdb`), skipping what Radarr already
  has, so he can browse months/eras in Radarr. Belongs to the movie area;
  lives here as an action until the rest of that area is worked out.
- `--from 2026-01 [--to 2026-03]` (also `2026` or `2026-01-15`; --to
  defaults to --from's span). TMDB `discover/movie` with `region`,
  `with_release_type` (pipe = OR) and `release_date.gte/lte` (these
  filter on the region's typed release dates, not the original date, so
  older movies with a January disc release show up too). Over TMDB's
  10,000 cap: month by month (note in output if a month is still over).
- Skips: anything in Radarr in ANY root folder (`GET movie`), and
  Radarr's exclusion list (`exclusions`, falls back to
  `importlistexclusion`) when `radarr_respect_exclusions`.
- For each remaining movie, `movie/<id>/release_dates` (stored in
  `radarr_release_store`, default `mogul_cache/tmdb/release_dates/<id>.json`,
  re-fetched after `radarr_release_max_age_days`, `--refresh`) to see
  what matched: theatrical / limited / disc / digital / premiere / tv,
  or **rerelease** (theatrical, but first released > `radarr_rerelease_days`
  earlier; e.g. Madagascar 2005 anniversary run). `radarr_skip_rereleases`.
  TMDB's "physical" (5) is DVD + Blu-ray together; no way to split them.
- Adds via Radarr's own lookup (`movie/lookup/tmdb`) then `POST movie`:
  `monitored: false`, `addOptions {searchForMovie: false, monitor: none}`
  (unmonitored matters: searchForMovie only skips the first search, RSS
  sync would still grab a monitored movie). Root folder and quality
  profile (name or id) checked first, with the list of valid ones on error.
- Tags (Radarr allows lowercase letters, numbers, dashes): `tmdb`,
  `tmdb-YYYY-MM` (month of each matched release), `tmdb-<kind>`; created
  in Radarr if missing. Browse = Radarr movie filter by tag.
- Settings `[movie] radarr_*` in mogul.toml; `radarr_url` and
  `radarr_root_folder` go in mogul.local.toml; Radarr key in secrets.toml
  `[radarr] api_key` or env `RADARR_API_KEY`.
- Report `mogul_reports/movie-radarr_<from>_<to>_<stamp>[_dryrun].csv`:
  ADDED / WOULD ADD / ERROR / NO MATCH / RERELEASE / EXCLUDED / IN RADARR,
  with matched dates, TMDB notes ("Blu-ray", "20th anniversary"), tags.
- Tested 2026-11-23 against a fake local TMDB + Radarr: dry run, add
  (fields + tags checked), re-run skips, paging, month split, exclusions,
  bad root folder, bad TMDB key, no Radarr key. Not run against real
  Radarr yet (Radarr v5 API assumed).

- 2026-11-25 (Mavrick): Radarr got its own module, `mogul.py radarr`,
  "we already know movies are radarr things". `movie radarr` still works
  (same code, same options). Settings stay `[movie] radarr_*` so
  existing mogul.local.toml lines keep working.

### Filters + junk filter (added 2026-11-25)

- Why (Mavrick): adding whole years cost him 2-3 hours deleting
  2-minute shorts and "some guy's school project"; also wanted "every
  Keanu Reeves movie not in Radarr and not on the blocklist".
- `--from` is now optional. Also: `--cast`, `--director`, `--crew`
  (name or TMDB person number; several same-name people = takes one
  5x more popular, else lists them), `--studio` (`*` wildcard over
  TMDB's company search: "Warner Bros*" = every Warner company; or a
  company number), `--genre`. Same option twice = OR, different = AND.
  People: candidates from `person/<id>/movie_credits` (with --from/--to:
  the movie's own first release date in range). No people: `discover`
  with with_companies/with_genres (+ dates/release types when dated;
  year by year over the 10k cap via compare.discover_all).
- Per candidate, one `movie/<id>?append_to_response=credits,release_dates`,
  slimmed and kept in `radarr_details_store`
  (`mogul_cache/tmdb/radarr_details`, 7 days). Replaces the old
  release_dates store.
- Junk filter (settings in mogul.toml, `--no-junk-filter` = off):
  `radarr_min_runtime` 40 (+ `radarr_skip_no_runtime`),
  `radarr_require_studio` (no production company = SKIPPED),
  `radarr_min_votes`, `radarr_skip_genres` ["Documentary"]
  (`--include-docs`), `radarr_released_only` (no --from: skip unreleased).
  Discover mode passes runtime/genre/votes to TMDB so junk isn't even
  downloaded. With --cast: `radarr_cast_top` 10 (`--top`), uncredited
  skipped, character "Self/Himself/Herself" in `radarr_self_skip_genres`
  (Documentary, Music, TV Movie) = "appears as himself" SKIPPED; Self in
  a normal movie is kept and noted "plays himself" (Mavrick: some movies
  have them play themselves, e.g. Always Be My Maybe).
- Also skipped: ON DISK = in `[movie] library` by {tmdb-ID} but not in
  Radarr (`radarr_check_library`, `--no-library-check`). Blocklist =
  Radarr's own exclusion list (decided: one list, editable in Radarr).
- `--also ID[,ID]` adds regardless of filters (and exclusions), tag
  `tmdb-also`. Filter tags `tmdb-cast-keanu-reeves`, `tmdb-studio-...`,
  `tmdb-genre-...` (`radarr_tag_filters`). `--root`, `--profile`,
  `--monitor`, `--search` override the defaults (unmonitored, no search).
- Radarr answering `HTTP 409 UNIQUE constraint failed: MovieMetadata.TmdbId`
  (seen 2026-11-25 on Jimmy Timmy Power Hour 2, TMDB 40707, Frank Welker
  run): Radarr's DB already has a metadata row for that TMDB ID with no
  movie attached; listed as SKIPPED with that reason, not ERROR.
- Screen: grouped lists ADDED / SKIPPED (with reason) / ON DISK /
  BLOCKED / IN RADARR, `--show N` per group (50; 0 = all), NO MATCH
  as a count. Report CSV adds why, role, runtime, studios, genres.
- Tested 2026-11-25 against a fake TMDB + Radarr with Keanu-style cases
  (lead, plays himself, doc, TV special, billed #14, uncredited, 10 min,
  no studio, on disk, excluded, unreleased, --also, studio wildcard,
  cast+studio, cast+dates, whole year, studio alone, bad names). Not yet
  run against real TMDB/Radarr.

## Radarr watch list + update (`mogul.py radarr watch`, `radarr update`)

- Mavrick 2026-11-25: keep a list of actors to check monthly, so new
  movies get added as they hit theaters.
- List: `[movie] radarr_watchlist` = `mogul_userdata/radarr/watchlist.toml`
  (gitignored; `mogul_userdata/` is his local data, back it up). TOML so
  he can hand-edit: `[[cast]] [[director]] [[crew]] [[studio]]` with
  `name`, `tmdb_id` (people; looked up once, then used instead of the
  name), optional `top`, `monitor`, `root`, `profile`, `note`, and
  `added`, `last_checked`, `last_added` kept by MOGUL. The file is
  rewritten by MOGUL, so hand comments are lost (header says use note).
- `radarr watch add --cast/--director/--crew/--studio NAME [--top N]
  [--monitor] [--root F] [--profile P] [--note T]` (checks the name on
  TMDB first, refuses duplicates), `watch list`, `watch remove NAME`
  (`--cast` etc. to pick when a name is on twice).
- People are told apart by TMDB number, not name (2026-11-29: two
  different "Frank Mills", 47001 and 174710, both wanted). Same name,
  different number = both allowed (add says so); `watch remove 174710`
  removes one. `movie count --not-watched` hides by number too.
- `radarr update`: backs up first (`radarr_backup_before_update`; a failed
  backup stops the run, `--no-backup` skips). By default that backup is
  the quick export.json only: Radarr's zip takes 10-15 min on Mavrick's
  Radarr ("15 minutes for the backup then 4 movies appear"), so
  `radarr_update_zip = false`; `--zip` makes it too. Then `add.run()` per entry
  with a shared ctx (Radarr library, exclusions, on-disk IDs and the TMDB
  client read once; movies added by one entry count as IN RADARR for the
  next). Unreleased movies are skipped until a later run (released_only).
  One entry failing (bad name) doesn't stop the rest. Per-entry CSV +
  summary `mogul_reports/radarr-update_*.txt`. Only entries due are run
  (Mavrick 2026-11-25: "add 10 people, it only updates those 10"):
  never checked, or `last_checked` older than `radarr_update_every_days`
  (25, so a monthly cron never skips February); `--all` = everyone,
  `--only` ignores it. A dry run doesn't save last_checked, so a dry run
  then a real run both cover the same people. `--only NAME`, `--show N`
  (10), `--dry-run` (nothing added, list not saved). Meant for a monthly
  cron/systemd timer on protostar (not set up yet).
- Note: Radarr's own Import Lists have a "TMDb Person" list that does the
  watching by itself; MOGUL's version is for the junk filter (billing,
  cameos, "himself" docs, shorts, no-studio).

## Radarr backup (`mogul.py radarr backup`)

- Mavrick 2026-11-25: be able to rebuild Radarr if its DB is ever
  corrupted (he runs it in Docker after losing data before).
- Into `radarr_backup_folder/<YYYY-MM-DD_HHMMSS>/`
  (default `mogul_userdata/radarr/backup`):
  1. Radarr's own zip: `POST command {name: Backup}`, wait (up to
     `radarr_backup_wait_minutes`, 30; his takes 10-15 min), `GET
     system/backup`, download the newest by its `path` (with `apikey=` in
     the address). Restore it in Radarr: System > Backup. Failure here is
     a warning; the export still runs. `radarr_backup_zip`, `--no-zip`.
  2. `export.json` (schema mogul.radarr.export): movies slimmed to tmdbId,
     path, rootFolderPath, qualityProfileId, monitored, availability,
     tags, file (relativePath, size, quality...), plus tags, root folders,
     quality profiles/definitions, custom formats, delay/release
     profiles, auto tagging, naming, media management, indexer/download
     client/ui settings, remote path mappings, import lists, exclusions
     (the blocklist: Mavrick plans to clear his, so a backup first keeps
     the old one), indexers, download clients, notifications, metadata.
     Endpoints Radarr doesn't have go in `errors`. `config/host` left out
     (Radarr's own API key and login). Radarr masks other passwords.
- Keeps the newest `radarr_backup_keep` (12; 0 = all), removing only
  MOGUL's own dated folders.
- Not built: `radarr restore` from export.json (settings first, then
  movies re-added with their old paths so Radarr finds the files;
  profile/tag IDs need remapping). For now: Radarr's zip.
- Tested 2026-11-25 against a fake Radarr (command, backup list,
  download, export, rotation). Not yet against a real one.

## Radarr move (`mogul.py radarr move`)

- Mavrick 2026-12-01: move "adults only" movies (his line: nudity meant
  to titillate, not just a nude scene) to a separate library, e.g. by
  actor (Laura Gemser) or title (Emmanuelle), and Radarr must keep track.
- Radarr does the move: `PUT movie/editor {movieIds, rootFolderPath,
  moveFiles: true}` in batches of 50; Radarr moves the folders in the
  background. Movies with no file move too (only their path in Radarr
  changes). Old empty folders: Radarr's "Delete empty movie folders".
- Which: `--cast/--director/--crew` (TMDB `person/<id>/movie_credits`,
  matched to Radarr by TMDB number; `--top N` billing, default any),
  `--studio/--genre/--title` (Radarr's own fields, `*` wildcards,
  accent/case-insensitive), `--tmdb 123,456`, `--from ROOT` (only movies
  now in that root), `--has-file` (skip movies with no file; Mavrick
  2026-12-01: leave the missing ones for later) / `--missing-only`.
  Same option twice = OR, different = AND. `--to` must
  be a Radarr root folder.
- Left alone: ALREADY THERE (in --to), KEPT (a tag in
  `radarr_move_skip_tags`, default `["sfw-checked"]`: tag a movie after
  deciding it stays; `--ignore-skip-tags`). `--tag nsfw` adds tags to the
  moved ones. `--tmdb` numbers Radarr doesn't have = NOT IN RADARR.
- Screen: MOVED / WOULD MOVE / ERROR / KEPT / ALREADY THERE, `--show N`.
  Report `mogul_reports/radarr-move_<stamp>[_dryrun].csv` (from -> to).
- Tested 2026-12-01 against the fake Radarr (cast, top, title wildcards +
  --from, studio, tmdb numbers, skip tag, already there, tags, bad root).
  Not yet against a real Radarr.

## Credits identifier (`tools/credits_id.py`, Mavrick's older script)

- Found 2026-11-18 in an old chat; saved into the repo as-is so it isn't lost.
  Standalone (not wired into mogul.py yet). Identifies/verifies a movie
  file by OCRing its credits and matching names against TMDB cast/crew.
- How it works: ffprobe length; ffmpeg samples a frame every 2 s over the
  last 12 min (fallback: first 5 min), scaled to 1280 wide; keeps frames
  that look like credits (dark, a little bright text, many edges) and
  skips repeats; OCR with EasyOCR (GPU, his 3090) or Tesseract; names
  normalized (accents, CJK spacing) and fuzzy-matched (0.86). Candidates:
  {tmdb-ID}/{imdb-tt} tag in the name, then a filename title search.
  Score = share of top-15 billed cast found (+ a bit for deeper cast and
  key crew; crew-only score for documentaries). strong = score >= 0.30 and
  3+ names. No strong match: opening credits, then a "blind search" (look
  up OCR'd names on TMDB, find the movie they share), then an Indian CBFC
  certificate read (title + exact duration). Sequels sharing a cast:
  filename picks among the tied ones, else runtime decides.
- Statuses: confirmed / mismatch / identified / weak / unknown. Crew-only
  matches can't overrule the filename (weak). Moves sure matches to
  VERIFIED_DIR renamed "Title (Year) {tmdb-ID}" (articles last, release
  tags from the old name kept), or with SORT_BY_STATUS every file into
  SORT_DIR/<status>/. Never overwrites. Results in credits_results.jsonl
  (resumable), report credits_report.html + .csv. --dry-run, --no-move,
  --redo, --fix-names, --image (screenshot test), --langs en,ja.
- Own settings at the top (SCAN_DIR etc.), own TMDB client + sqlite cache
  (~/.credits_id_cache.sqlite), key from TMDB_API_KEY / TMDB_TOKEN env.
- Folded in as `mogul.py movie verify` (below); the original stays as-is.

## Movie verify (`mogul.py movie verify`)

- Engine `modules/movie/credits.py` = credits_id.py with: settings from
  mogul.toml `[movie] verify_*` (`configure()`), TMDB through
  `verify.TMDBAdapter` (claimed movie's cast from the saved
  `mogul_cache/tmdb/movie/<id>.json`; searches/person lookups via
  mogul_core.tmdb with the secrets.toml key, cached in
  `mogul_cache/tmdb/verify_cache.sqlite`), decade folders for renamed
  movies, "Matrix, The" read back as "The Matrix" for searches, and the
  title search skipped when the {tmdb-ID} tag already matches (only tried
  if it doesn't).
- Folders: `verify_source` -> `verify_target/<verify_folders[result]>/`
  (Mavrick asked for source/target in the settings; set in
  mogul.local.toml). Layout FLAT by default (Mavrick 2026-11-18: Radarr
  takes a decade folder like 1900-1909 for a movie): sure results
  (confirmed/identified/mismatch) renamed to
  `<result>/Title (Year) {tmdb-ID}/Title (Year) <tags>.ext`; weak/unknown
  keep their names: `<result>/<movie folder>/<file>`. Old behaviour via
  `verify_decade_folders = true` / `verify_keep_source_path = true`. Whole movie folder moves (srt, nfo...).
  Never overwrites ("already have a copy" -> left, shown as not moved).
- Results: `verify_results` (default
  `mogul_cache/movie-verify_results.jsonl`, resumable; paths inside, so
  not in mogul_json). Report rebuilt each run:
  `mogul_reports/movie-verify_report.html` + `.csv`.
- A file checked with `--no-move` (result has `no_move: true`) and still
  in source is NOT re-OCR'd by a later moving run: its saved result is
  reused and it's just moved (Mavrick's flow: check, read report, move).
- Second pass for credits over bright/colored video (Mavrick's misses,
  2026-11-18: "white text over bright colored video", "or no credits"):
  the dark-background frame filter threw those frames away. If nothing
  strong after end+start, the end is read again with `white_channel()`
  (min of B/G/R, so only near-white text survives) and
  `looks_like_bright_credits()`; `searched` gets "+bright-end". Then the
  opening the same way ("+bright-start"): first real batch (23 of his
  70s/80s Italian films, Tesseract) = 16 confirmed, 1 weak, 6 unknown,
  the unknowns mostly Italian films whose credits are all at the start,
  over the picture. Also likely: pseudonyms in the credits (D'Amato's
  crowd) that differ from TMDB's names -> low scores (0.1-0.25).
- No usable credits: still `unknown`, but the note says whether the file's
  length matches TMDB's runtime for the movie the name claims (within 3
  min), and `runtime_diff_min` is filled in for the report.
- Options: `--source`, `--target`, `--dry-run` (moves/saves nothing),
  `--no-move`, `--limit N`, `--redo`, `--report-only`, `--ocr`, `--langs`.
- Tested 2026-11-18 with real Tesseract on generated credit videos (also:
  white credits over a moving orange/cyan/yellow gradient -> confirmed
  via "end+bright"; no-credit 70 s file tagged as a 136 min movie ->
  unknown + "length does NOT match"):
  confirmed (+ .srt moved along), mislabeled folder -> mismatch renamed to
  the right movie, no credits -> unknown, existing copy -> not moved,
  rerun skips checked files, dry run moves nothing. EasyOCR not tested here.

## Save to GitHub (`tools/update.sh`, Mavrick's script)

- Runs `radio fingerprint` + `radio hashes` + `radio check` (only new files get work),
  then `git add -A`, commit "update", `git pull --rebase`, `git push`.
  Works from any folder. Relies on `.gitignore` to keep media and
  `mogul.local.toml` out. May become a mogul.py command later.

## Radio verify (`mogul.py radio verify`)

- Walks the radio library, re-hashes every file and matches it to its
  catalog entry by audio hashes (never by name). Moves nothing.
- Results: **OK**; **FILLED** (missing audio_blake3 added); **FOUND**
  (entry not marked imported, file is in the right folder → marked
  imported); **CHANGED** (same audio, whole file differs since scan, e.g.
  tags edited; `--update` records new whole-file hashes, size, mtime);
  **MISPLACED** (wrong folder/name, left alone); **EXTRA** (second library
  file with the same audio); **COLLISION**; **UNKNOWN** (not in catalog);
  **BAD** (unreadable audio); then **MISSING** (entries marked imported
  whose file wasn't found).
- `--dry-run` writes nothing. Report: `mogul_reports/radio-verify_*.json`.
- Run it after an import, and now and then as a health check of the NAS.

## Radio fingerprint (`mogul.py radio fingerprint`)

- Adds the fingerprint digest to every catalog entry that has none (e.g.
  scanned with `scan --no-fingerprint`, which is much faster for big
  batches: fingerprinting is CPU work that depends on audio *length*).
- Finds files through the catalog: imported entries in the library at
  `<folder_template>/<filename>`; others in `mogul_incoming/radio` by
  original filename. Only used if the size matches the catalog.
- Runs several files at once: `--jobs N` (default: CPU cores minus one).
- fpcalc gives up at the first damaged mp3 frame ("Header missing"), even
  when the rest of a 4-hour show is fine. When that happens the audio is
  decoded by ffmpeg instead (skipping bad frames, like a player) and piped
  into fpcalc; the digest comes out identical. The fingerprint block then
  gets `decode_errors` (how many errors ffmpeg reported), and the console
  says "skipped N damaged spot(s)". Useful later for picking clean copies.
- If that fails too (really broken audio), records
  `status.fingerprint_failed = {date, error}` and skips it next time;
  `--retry-failed` tries again. `--dry-run` lists what it would do.
- Catalog saved after every finished file. Report:
  `mogul_reports/radio-fingerprint_*.json`.
- Suggested flow for big batches: `scan --no-fingerprint` → `import` →
  `fingerprint` (can run overnight).

## Radio quarantine (`mogul.py radio quarantine`)

- Pulls bad recordings out of the library and the main catalog so they can
  be checked by hand. Default: every entry with `status.fingerprint_failed`,
  plus entries marked bad with `radio damaged --bad`.
  `--file NAME` (repeatable) picks library files by name instead.
- The file moves to `[radio] quarantine` (default `mogul_quarantine/radio`,
  gitignored), same show/yyyy/mm layout. The entry moves out of its month
  file into `mogul_json/radio/_quarantine.json` (schema
  `mogul.radio.quarantine`) with a `quarantine` block: date, reason, where
  it was (library/incoming, relative paths only) and a damage report
  (percent empty, biggest run of 512+ zero bytes and where, empty bytes at
  the start). Typical bad download: big empty stretch at the front.
- Scan reports quarantined audio as QUARANTINED and doesn't add it; import
  SKIPs it. So the same bad copy never gets re-cataloged.
- `--restore NAME` (or `--restore all`) moves the file back and reinserts the entry (clears
  `fingerprint_failed` so the fingerprint pass retries it). `--list` shows
  what's quarantined. `--dry-run` changes nothing. Nothing is deleted.

## Radio check (`mogul.py radio check`)

- Reads every cataloged file all the way through for damage, whether or
  not it fingerprinted (fpcalc can get through damage without failing,
  e.g. 2002-08-17). Code in `mogul_core/damage.py`, shared with
  `tools/damagemap.py` and quarantine's empty-bytes report.
- MP3s: mp3val resync offsets ("MPEG stream error, resynchronized") mapped
  to show times via ffprobe's frame list, grouped into stretches (spots
  within 10 s), with a rough "audio missing" (junk bytes glued onto a
  frame / average bytes per second). Other formats: ffmpeg decoder error
  count, no times. Every file: percent empty bytes + biggest empty gap.
  mp3val's wordy warnings are shortened (VBR header counts off, VBR
  without header, mixed MPEG versions); "no tags" is ignored.
- Saves `status.check = {date, tool, spots, stretches, first, last,
  missing_seconds, warnings, empty_percent, biggest_gap, readable/error}`
  (times in seconds). Spots or unreadable also set `status.damaged`
  (found_by "check"; keeps any verdict). Skips files already checked
  unless `--recheck`, so a long run can be stopped and resumed.
- `--quarantine` checks the quarantined files instead (saved as
  `quarantine.check` in `_quarantine.json`). `--jobs N` (default up to 4;
  disk-bound). `--dry-run` reports but saves nothing.
- Reports: `mogul_reports/radio-check_*.txt` (the one to read: counts,
  CAN'T BE READ, DAMAGED worst first with one-line summaries and
  verdicts, NOT FOUND; covers everything checked so far, not just this
  run) and `.json` (every stretch).
- **Real length vs header length:** an mp3's Xing header (and so
  mediainfo and the catalog's `physical.duration`) keeps the ORIGINAL
  length even after a piece goes missing or the end is cut off. check
  stores `real_duration` (mp3val's frame count x samples per frame / sample
  rate; matches ffprobe) and `header_missing_seconds` (header frames minus
  real frames; tested exact: a 40 s cut showed 40.0 s). That catches the
  "music then suddenly dialog" skips the spot estimate can't (a clean cut
  leaves no junk, just one broken frame at the seam) and truncated files
  (mp3val: "file is truncated"). Missing >= 1 s counts as DAMAGED.
- Speed: a clean 1-hour mp3 takes ~0.3 s, a damaged one ~2 s; the NAS
  read speed is the limit.

## Same-day comparison (`tools/sameday.py YYYY-MM-DD`)

- Lists every recording of a date (library, incoming, quarantine):
  format, bitrate, length (real length from check when there is one),
  how much shorter than the longest copy, notes, check summary, verdict;
  then pairwise fingerprint digest similarity. For picking the best copy
  and spotting copies with audio missing.
- Grouped by show (one section per show, its own "shorter than the
  longest"); similarity is compared within each show. Across shows it only
  prints pairs at 95%+ ("same recording under two show names? one may be
  misnamed": a re-encoded copy with the wrong show code; an exact copy is
  already caught by the hash). `--all` lists every cross-show pair.
  Measured 2008-08-27: different shows ~83%; same O&A day, 4:23 vs 3:50
  copies (probably full vs CF / FM vs XM) only 86.5% because the minutes
  stop lining up once commercials are cut.
- Not built yet: per-gap measurement by aligning two copies with the full
  fingerprint ("at 0:16:33, 47 s missing"); same alignment as splice repair.

## Listening list (`tools/listen.py`)

- After `radio check`: every damaged file not judged yet, worst first
  (unreadable, then most audio lost, then most spots), with library path,
  header length vs real length, and EVERY damaged stretch's show time.
  Stretch times come from the newest `radio-check_*.json` per file
  (the catalog only keeps first/last). `--all` includes judged ones,
  `--top N` limits.
- Writes `mogul_reports/listen.txt` and one Audacity label file per
  damaged file in `mogul_reports/audacity_labels/` (tab-separated
  start/end/text; labels start 2 s early; a label where the audio really
  ends when the header claims more). In Audacity: File > Import > Labels.
- Flow: `radio check` → `radio damaged --auto-ok` → `tools/listen.py` → listen → `radio damaged
  --ok/--keep/--bad` → `radio quarantine` (bad ones out, hashes kept,
  never re-added by scan).

## Radio damaged (`mogul.py radio damaged`)

- When fpcalc needs the ffmpeg fallback (scan or fingerprint pass), the
  entry gets `status.damaged = {date, decode_errors, found_by, checked}`.
- `radio damaged` lists them with the count and whether they've been
  checked; `--unchecked` shows only the ones not judged yet. Entries
  fingerprinted before the flag existed are found by
  `fingerprint.decode_errors`.
- After listening: `--ok NAME` (plays fine, stays), `--keep NAME`
  (playable but damaged, e.g. clicks/bloops; stays as the copy we have,
  wanted: a cleaner copy) or `--bad NAME` (`checked = {date, verdict}`).
  `quarantine` picks up verdict "bad" entries by default, as well as failed
  fingerprints. `--wanted` lists the "keep" ones (feeds a future
  bounty / wanted list). The list is sorted worst first.
- **Every damaged file stays marked damaged, whatever the verdict**, so
  when a clean copy turns up he knows which one to pull. `status.damaged.found`
  holds the one-line "what the system found", e.g. `4 broken spot(s) in 4
  stretch(es) between 1:04:31 and 4:06:44, ~0.0 s lost` or `only 0:36:05 of
  audio really there (header says 4:04:49, 3 h 29 min short); zeroed
  stretch of 51.9 MB at 47% through the file (about 1 h 53 min of audio)`.
  Set by `radio check`; `radio damaged` (any run) fills it in for entries
  checked before it existed. Damaged = broken spots, unreadable, an empty
  gap, or audio missing vs header (not just spots). Shown under each file
  in the `radio damaged` list.
- `--note TEXT` with `--ok/--keep/--bad` saves Mavrick's own words on
  the verdict (`checked.note`), shown in the list and listen.txt.
  A verdict never erases the damage record: `status.check` and
  `status.damaged` stay. ok = damaged but listenable, stays; keep = rough,
  stays, wanted list; bad = unlistenable / big chunks missing, quarantine.
- `--auto-ok` marks every not-yet-judged file that `radio check` timed
  with no more than `auto_ok_max_missing` (mogul.toml, default 0.5 s)
  lost, real length matching the header, and no empty gap, as ok
  (`checked = {date, verdict: ok, by: auto, rule, note}`), so listening goes to
  the real problems. `--max-missing N` overrides; `--dry-run` lists only.
  Also covers files flagged only by the fingerprint pass whose check came
  back whole (full length, no broken frames; 15 of them, mostly 2012:
  junk before the first / after the last frame); their found line says so.
  Count on 2026-11-12: 149 damaged = 134 found by check + those 15.
  Why: Mavrick listened to 2009-04-01 at 1:04:31 (4 spots, 0.0 s missing):
  a faint tap, a seam where pieces were joined. Many 2009 files look like
  this. Don't run it while `radio check` is running (both write the
  month files).
- Works on any library file, flagged or not (found_by "by hand"), e.g.
  2002-08-17_O&A_DFE66FEE: fingerprinted fine but has ~380 bad frames.
- `tools/damagemap.py FILE` shows *where* a file is damaged: mp3val's
  resync offsets mapped to show times via ffprobe's frame list, grouped
  into stretches, with a rough "audio likely missing" per stretch (junk
  bytes glued onto a frame / average bytes per second). Without mp3val it
  falls back to oversized frames (rough for VBR). Note: ffprobe glues junk
  onto the previous packet, so there are no byte gaps between packets.
- Repair without re-encoding is possible: `mp3val -f -nb FILE` drops the
  broken frames and fixes the Xing header (tested: digest identical, no
  decode errors left). But it changes the audio xxh64, so the fixed file
  no longer matches anyone else's copy of the original. Not built: if
  wanted later, a `repair` that keeps the original hashes on the entry
  ("repaired from") so other copies still match. `ffmpeg -c copy` does
  NOT fix it (bad frame is copied too).

## Radio specifics

### Incoming filenames

Pattern (in `mogul.toml`): `{code} {yyyy}-{mm}-{dd}[_{part}][ -- {notes}]`

- `O&A 1998-07-21.mp3`
- `O&A 1998-06-26 -- 1st WNEW show.mp3` (everything after ` -- ` is notes)
- `O&A 2005-03-14_02 -- Optional title.mp3` (part 2 of that day). Stored as
  `naming.part` (a number, null when absent). For multi-part days (pt1/pt2,
  hourly blocks); later these get linked as parts of one recording.
  Older entries have no `part` key: read it with `.get("part")`.

Show codes map to show names in `mogul.toml` under `[radio.shows]`
(`O&A`, `R&F`, `HSS`, more added as needed).

`tools/parsetest.py` shows how filenames are read (using the real parser and
templates) and the library name each would get, and flags problems: invalid
dates, unknown show codes, names that don't match the pattern.

### Usenet name shapes

`tools/fixnames.sh radio` (or a folder path, or no argument = current
folder; subfolders included; `-n` = preview) renames
`2008-10-01-O&A-CF64k.mp3`, `2008-10-30 Thu O&A CF64k.mp3`,
`2008-10-30-O&A CF64K.mp3` and `O&A 2008-08-04 Mon O&A CF64K.mp3` to
`O&A 2008-10-30 -- CF64k.mp3` (the rest of the name becomes notes).
`-p` (plain) drops the rest: `O&A 2008-08-04.mp3`. A weekday in the name
is checked against the date; on a mismatch the file is LEFT ALONE.
Never overwrites (name taken = skipped). Works for any show code (O&A,
R&F, HSS, O&A-CBS...): the code is taken from the name; a name whose two
codes disagree (`O&A ... R&F ...`) is LEFT ALONE.

### Par2 sets (`tools/par2sort.py`, Mavrick's script, one-off use)

`python3 tools/par2sort.py PAR2_PATH SEARCH_FOLDER [--dry-run]` reads the
file list inside .par2 sets (name, size, MD5 of the first 16 KB), finds
those files anywhere under SEARCH_FOLDER and moves them, plus the .par2
files, into a folder named after the set, so MultiPar/par2 sees them.
Damaged/partial files with the right name are moved too (flagged PARTIAL)
so par2 can repair them. `--exact-only`, `--leave-par2`, `--no-check`,
`--dest DIR`. Never overwrites. Not part of MOGUL itself; added 2026-11-14,
tested on a hand-built par2 set.

For the MOGUL flow use `radio validate` (above). The standalone tool:
`python3 tools/par2check.py [FOLDER] [--verify-only] [--extras]` runs par2
on every main .par2 under a folder (skips .volNN+NN.par2), repairing what it
can, and writes `par2check_<date>_<time>.txt` in that folder: OK / FIXED /
REPAIRABLE (verify-only) / CAN'T FIX (blocks short) / ERROR, with each bad
file's state. Uses par2's exit codes (0 ok, 1 repairable, 2 not). par2
keeps damaged originals as `NAME.1`. `--extras` also scans the set folder's
other files, so a renamed copy is found and renamed back. Tested with
par2cmdline 1.x built from source: ok, damaged, too damaged, missing,
renamed. Ctrl-C still writes the report. `--cleanup` (added at Mavrick's
request) deletes an OK/FIXED set's own par2 files (NAME.par2 +
NAME.volNN+NN.par2) and par2's NAME.1 backups of repaired files; a FIXED
set is re-verified first and nothing is removed if that fails. Never
touches audio. Note: duplicate downloads like `NAME (2).par2` have no
matching .vol files, so par2 sees no recovery blocks (shows CAN'T FIX);
Mavrick removes those before running; both now mark such a set COVERED
when another set in the folder vouched for its files. MultiPar can salvage chunks from
broken par2 files that par2cmdline can't: use it on the CAN'T FIX leftovers.

### Other filename shapes seen (handle later)

- RealMedia, e.g. `20070302rf.rm` (Ron and Fez 2007-03-02): date with no
  dashes + lowercase show code, not handled by fixnames.sh; rename by hand
  to `R&F 2007-03-02.rm`. `.rm`/`.ra` added to `[radio] extensions` and to
  `.gitignore` (2026-11-13). ffmpeg reads RealMedia and decodes the
  RealAudio codecs (cook, ra_144/288, sipr, atrac3), so hashing,
  fingerprint and check should work; not yet tested on a real file.

- Hourly parts: `2011-01-17 Mon-O&A-06h00m` (several files = one recording).
  The weekday doubles as a date check.

### Recordings vs episodes

- **Episode** = one broadcast (show + date).
- **Recording** = one file (or set of parts) of that episode.
- One episode can have many recordings: 128k vs 64k, full show (`FS`),
  commercial-free (`CF`), talk-only (`TO`, early music-radio era with the
  songs cut), hourly parts.

### Eras

Shows are organized into eras: continuous stretches under one station or
banner name.

- O&A **WNEW era**: first show 1998-06-26, ends 2002-08-22 (Infinity
  cancelled the show). 3–7pm weekdays, music-radio format, so ~40–70 minute
  talk-only files are normal.
- Earlier: WAAF Boston (from March 1995). Later: "Custody Battle" (temporary
  name, CBS → XM/Sirius move), The Virus XM era, "The Final Era" (after
  Anthony's firing).
- Weekend dates in a weekday era are a soft warning, not an error. Early on
  they may really have done weekend shows.

### Known oddities

- `O&A 1998-06-31` (not a real date). Renamed by Mavrick to
  `O&A 1998-07-01 -- Listed as 1998-06-31`. Date is a guess; on the
  bounty list for anyone who can prove the real date.
- `O&A 1998-06-27` is a Saturday, which may be legit.
- `O&A 2002-08-21.mp3` (Usenet batch, 2026-11-13) is byte-identical audio
  to `O&A 2002-08-15.mp3`. Mavrick listened: it's the 08-15 Sex for Sam
  show (Thu), so 08-15 is right and the "08-21" file is a mislabeled copy
  (goes to dupes). The real 2002-08-21 (Wed) was already in the library
  (mp3 + ogg, imported 2026-11-07), so nothing is missing. Mavrick added
  the note "Sex for Sam" by hand to the 08-15 entries (naming.notes is
  safe to edit by hand: not part of the library filename).
- Gap 2002-08-22 to fall 2004 is expected: off the air (paid to sit out by
  Infinity) until XM / The Virus. Not missing shows.

## Not built yet

- Undo for imports (the import reports have every from → to).
- Fixing MISPLACED files automatically.
- Recording other copies' whole-file hashes on an entry ("also seen as"),
  so someone else's tagged copy matches by full-file hash too.
- Quality views from the catalog (best copy per date, dates with only
  low-bitrate copies). No judging during import: every distinct recording
  is kept.

## File checks (planned)

- Tags buried mid-file (merged without stripping): `ID3` header at byte
  offsets other than 0; extra `Xing`/`Info` frames; `APETAGEX`/`LYRICS200`
  not at the end. Chained OGG streams (`ogginfo`).
- Holes from bad downloads: runs of 4 KB+ zero bytes. Found in the
  2010 batch: zeroed runs of exactly 4, 8, 16, 24 MiB = download pieces
  that never arrived (file was created full size, missing pieces stay
  zero). That's why those files are full size but much shorter.
- `tools/findtags.py FILE` finds buried ID3v2/ID3v1/APE/Lyrics3 tags and
  extra Xing/Info header frames (pieces glued without stripping), each
  with its show time. Tested on 3 pieces joined with `cat`. A glued file's
  first Xing header only covers the first piece, so the header length is
  SHORTER than the real one (e.g. 2008-09-15: header 17 min, real 230).
  Mavrick's theory: the seam spots (~0.2 s "lost" each, 2008/2013 groups)
  are buried tags. Not yet confirmed on his files.
- Decode errors: `ffmpeg -v error -i FILE -f null -`; `mp3val` for MP3s.
  (Done: `radio check`. Empty gaps are reported too. Buried tags and
  chained OGG streams are still to do.)
- Damaged copies should lose to clean ones when picking which duplicate
  to keep.

## Future ideas (not now)

- **Movie library index + background verify (Mavrick, 2026-11-20, "at
  some point, not immediately"):** grow `movie verify` into a pass over
  the whole movie library that records each file once (size, mtime,
  length, codec/resolution, probably a video hash, credits result) and
  remembers which files are already validated, so a re-run only looks at
  new or changed files. It flags suspect movies (mismatch, unknown,
  length doesn't match TMDB), then quietly pulls them out to a folder to
  verify by hand or replace. Same rules as everywhere: dry run, never
  delete, nothing overwritten. Decided 2026-11-20 (Mavrick): the records
  live in a local user-data folder that is NOT synced to git (planned
  name `mogul_userdata/`, gitignored, back it up like mogul_json; JSON
  as the record so hand verdicts survive a rebuild, SQLite only as an
  index). Trust rule: "confirmed" has been accurate so far, so confirmed
  = validated, done; everything else (identified, mismatch, weak,
  unknown) waits for Mavrick to confirm by hand, saved as a hand
  verdict. "Unchanged" check (Mavrick, 2026-11-20): store size + mtime
  (like rsync) and trust the saved hash/result while both match; only
  re-read a file when either differs (or on a forced re-check). MOGUL's
  own cross-drive moves use copy2/copytree, which keep mtime; a plain
  `cp` without `-p` doesn't, so such a copy just gets re-read once.
  Still open: whether pulling out is automatic or a separate step.

- **CBS/XM split era (O&A, ~2006-2009):** files come as separate feeds,
  coded `O&A-CBS` and `O&A-XM` in `[radio.shows]` (both map to "Opie and
  Anthony"; works today, sorts CBS before XM). Plan: a script to merge the
  two feeds of a day into one file plus a cue sheet, for an MKA with
  chapters later. Use the fingerprint to find where the feeds overlap so
  the cut points come out automatically. Keep the original files' hashes
  in the catalog (marked as merged) so other people's copies still match.

- **Bits / clips (community, via web UI later):** a bit = `{xxh64, start,
  end, title, tags, by}`. The xxh64 pins the exact audio, so timecodes are
  right for anyone with that file whatever its name. Use the fingerprint to
  find the offset between recordings of the same show (mp3/ogg, full/CF) so
  a bit marked on one copy shows on the others. Bits live in their own JSON
  files (per show/month), separate from the recording catalog. Overlapping
  submissions merge into one bit; the count acts as votes ("greatest bits").
  Same format feeds cue sheets and MKA chapters. Examples Mavrick gave:
  "Opie and Jimmy fight", "Anthony and Opie fight", Norton telling the
  "Draggin Wagon" caller to cancel XM, then "wait, don't cancel".
- **Internet Archive download / mirror:** a curated list (JSON in the repo)
  of known IA items Mavrick uploaded or vetted, each with size and file
  count. `mirror` pulls them into `mogul_incoming/radio` with the official
  `internetarchive` package, checks every file against IA's MD5 from
  `_files.xml` before scanning (retry on mismatch), can skip IA-made OGG
  derivatives, resumes after interruption, checks free disk space, and
  warns on big ones before starting, e.g.
  `[WARNING] THIS ARCHIVE IS 3.25TB [WARNING]` with a yes/no prompt.
  Skip files already owned: store md5/sha1 at scan time so IA's checksums
  can be matched against the catalog without downloading.
- **IA publish (`radio publish`, planned):** one IA item per library month
  folder, e.g. `mogul_library/radio/Ron and Fez/2008/10/` → item
  `MOGUL-RF-2008-10`, with every audio file plus that month's catalog JSON.
  IA identifiers only allow letters, numbers, `_`, `-`, `.` (no `&`, no
  spaces), so each show needs an IA-safe slug in `mogul.toml` (`O&A` → `OA`,
  `R&F` → `RF`); the filenames inside can keep `&`. IA guidance: max ~1,000
  files / 500 GB per item (1 TB hard limit); a month is far under that.
  Running updates are fine: `ia upload <same identifier> ...` adds or
  replaces files later. Consider `--no-derive` so IA doesn't add its own OGG
  copies. Item metadata: title like "Ron and Fez - October 2008",
  mediatype audio, date. Only library files go up, never dupes.
- **Mirror agreement (the "EULA" gag):** first run of `mirror` scrolls a
  huge fake-legalese wall that makes no sense, then offers "Press C to
  condense" which shows the short, funny, readable version (fan archive,
  don't sell it, check disk space, report mislabeled shows, the Opie
  SSD + signed WOW sticker offer). User types `agree`; saved to their
  `mogul.local.toml` so it's asked once. Nothing is sent anywhere.
- **Mirror health check:** a scheduled command (cron or systemd timer on
  protostar) that checks every published IA item still exists and still
  has every file with the expected checksum, using IA's metadata (no
  downloading). Reports e.g. "The following IA mirrors are removed:" /
  "files missing" / "checksum changed", and pushes it somewhere he'll see
  it (ntfy, Discord webhook or email). Removed items get marked in the
  index so `mirror` falls back to the secondary host. Later: secondary
  storage (Cloudflare R2 / Backblaze B2 / Wasabi; watch download/egress
  pricing, not just storage) with IA as primary.
- **Mirror index:** the list of items (`MOGUL-RF-2008-10`, `-11`, `-12`, ...)
  can be generated from the catalog itself (one per month file), published
  in the repo with file count and total size per item, so `mirror` can show
  the size warning before downloading.
- Per-hash "API" JSON per file, later filled with tags and history (who was
  on the show, etc.). Tags get stripped from files; a "rebuild tags" option
  writes them back when copying to a media player.
- Identify unknown or misdated episodes by fingerprint ("what is this
  file?"), including tracing worst-of/replay clips back to the original air
  date. Watch out for time-compressed replays (sped up 2–5%).
- Cue sheets / commercial-free cuts built by aligning a full show with its
  CF version, so only the full file needs keeping.
- **Music / commercial scanner (Mavrick's plan):** find where songs and
  commercials are inside a show, instead of trusting filename labels
  ("CF" can mean commercial free OR complete file). Ideas: commercials,
  promos and bumpers repeat across many days, so stretches whose
  fingerprint shows up in lots of different shows = ads/bumpers; songs can
  be named via AcoustID (same chromaprint fingerprint, free music
  database); a speech/music classifier (e.g. inaSpeechSegmenter) labels
  talk vs music vs noise. Results would measure what a copy really is
  (full vs commercial free vs talk-only) and explain length differences
  like 2008-08-27's 4:23 vs 3:50 copies. Feeds cue sheets / CF cuts.
- **Splice repair:** when a file is damaged only in one stretch (e.g.
  2002-08-17: clean to 2:43:47, 156 bad stretches to the end, ~9 s
  missing), any other copy covering that stretch (another source, a
  clip, a worst-of replay) could fill it. Align with the fingerprint,
  splice the clean part in, keep the original's hashes on the entry.
- MKA container as a "playable zip": audio + chapters + attachments
  (manifest, cover, original tags).
- **Fancy output (when MOGUL goes from "us figuring it out" to sharing it
  with others):** Mavrick wants the console output to look nicer; what
  "fancy" means isn't decided. Likely tool: the Python `rich` package
  (colors, live progress bars, tables, panels). Keep a plain mode for logs,
  cron and piping (auto when output isn't a terminal) so reports and
  scripts like update.sh still read cleanly. Keep result words (ADDED,
  DUPLICATE, DAMAGED...) the same so old habits/greps keep working.
  Mavrick's reference for "fancy": **Vopt** (old Golden Bow Windows
  defragmenter), whose display was the whole disk as a grid of small
  colored blocks shuffling live. MOGUL version: one block per show day,
  e.g. gray waiting, green clean, yellow damaged-but-ok, red bad, blue
  duplicate, filling in live during check/hashes/scan; the same grid as a
  collection map (one row per month) so missing days and damaged stretches
  show at a glance. Not until the ~900 GB of Usenet still to sort is done.
  Mavrick's screen layout: left ~2/3 = the block grid (data being
  processed); right ~1/3 = scrolling list of files as they're handled
  (with their result word); bottom strip = what it's doing, progress/ETA,
  and notes/warnings. Colors as above.
  **Opt-in only: a `--gui` flag** (decided by Mavrick), so the plain
  output stays the default and the fancy screen is only shown when asked.
- **Watch-folder daemon (once everything is done):** MOGUL runs as a
  background service watching a folder and organizes whatever lands there
  according to a config file. Startup warning, in his words: "this only
  works if the data exists already, files not found are untouched", i.e.
  it only acts on files that match the catalog (known hashes); anything
  unknown is left exactly where it is. Same rules as import: never
  deletes, dupes to a folder.
- Issues and bounty list (`mogul.py issues --bounty`).
- **Radarr lists from other sites (Mavrick 2026-11-25, "eventually"):**
  pull top / trending / popular movies (TMDB trending, maybe Trakt,
  Letterboxd, IMDb lists) into `radarr add` with the same junk filter.
  Also "different reports" for the radarr module (not decided yet).
- **Radarr change report (Mavrick 2026-11-25, "just ideas", may become a
  different process):** what he meant by "backup" was mainly a list of
  Radarr's movies as a file. export.json already is that (one per run,
  dated). Idea: compare two exports for a weekly "new movies / deleted /
  upgraded (quality changed) / file added" report.
- **One repo for everything** (decided 2026-11-12): every media type is a
  folder under `modules/`, sharing `mogul_core/`. No separate mogul-*
  repos, so there's no merge step later. Placeholder folders hold an
  `IDEAS.md` for writing ideas down; a module goes into `MEDIA_TYPES` in
  `mogul.py` when it has code. TikTok harvesting is being built in another
  session; it moves into `modules/tiktok/` when it's good enough (`git
  subtree add` if it's in its own repo, keeps history).
- Other modules: audiobooks (multi-file sets, "unclean" sets where one part
  is encoded differently), music (MusicBrainz), video.
- Eventual web UI and website, reading only the JSON/DB, never the media
  folders.
