"""Is this movie file broken? Quick test without decoding the whole movie.

  1. Read the header: does it open, is there video, how long is it.
  2. Play a few seconds at several spots spread through the movie.
  3. Find where the video really stops, if it stops before it should
     (cut-off downloads).

A spot only counts as dead if it fails twice AND the file can still be read
from the disk, so a NAS hiccup is never mistaken for a broken movie (that
raises StorageError instead). Small glitches between the spots are missed;
only decoding the whole movie finds those.
"""

import json
import os
import re
import subprocess

# messages that mean real damage. Others ("missing reference picture"...) are
# normal when starting in the middle of a movie.
DAMAGE_RE = re.compile(r"error while decoding|invalid nal|invalid data found|corrupt|"
                       r"damaged|slice mismatch|ac-tex|cabac decode", re.IGNORECASE)
DISC_IMAGES = {".iso", ".img", ".ifo", ".vob"}


class StorageError(Exception):
    """The file couldn't be read: drive or network trouble, not a bad movie."""


def clock(seconds):
    s = int(max(seconds, 0))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def readable(path):
    """Raise StorageError unless the start, middle and end can be read."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            for spot in (0, size // 2, max(size - 65536, 0)):
                f.seek(spot)
                f.read(65536)
    except OSError as e:
        raise StorageError(f"can't read {path}: {e}")


def run_tool(cmd, timeout, path):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise StorageError(f"{cmd[0]} got no answer in {timeout} s for {path}")


def header(path):
    """What ffprobe says about the file, or None if it won't open."""
    r = run_tool(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json",
                  str(path)], 180, path)
    try:
        info = json.loads(r.stdout or "{}")
    except ValueError:
        info = {}
    streams = info.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    fmt = info.get("format") or {}

    def seconds(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return 0.0

    def lang(s):
        return (s.get("tags") or {}).get("language", "und")

    if not fmt:
        return None
    return {
        "duration": seconds(fmt.get("duration")),
        "video_index": video["index"] if video else None,
        "facts": {
            "minutes": round(seconds(fmt.get("duration")) / 60, 1),
            "container": fmt.get("format_name"),
            "video": video.get("codec_name") if video else None,
            "width": video.get("width") if video else None,
            "height": video.get("height") if video else None,
            "bitrate": int(seconds(fmt.get("bit_rate"))) or None,
            "audio": [{"codec": s.get("codec_name"), "channels": s.get("channels"),
                       "language": lang(s)} for s in streams if s.get("codec_type") == "audio"],
            "subtitles": [lang(s) for s in streams if s.get("codec_type") == "subtitle"],
        },
    }


def play(path, index, at, length=3):
    """Decode a few seconds from `at`. Returns (frames, real damage seen)."""
    r = run_tool(["ffmpeg", "-nostdin", "-v", "error", "-nostats", "-progress", "pipe:1",
                  "-ss", f"{max(at, 0):.2f}", "-i", str(path), "-map", f"0:{index}",
                  "-t", str(length), "-f", "null", "-"], 300, path)
    frames = [int(x) for x in re.findall(r"^frame=\s*(\d+)", r.stdout, re.M)]
    return (frames[-1] if frames else 0), bool(DAMAGE_RE.search(r.stderr))


def test(path, spots=10, short_minutes=5):
    """{"broken": reason or None, "note": text or None, "facts": {...}}, plus
    "unsure": text when it plays but somebody should have a look."""
    readable(path)
    info = header(path)
    if info is None:
        readable(path)
        return {"broken": "won't open (not a readable video file)", "note": None, "facts": {}}
    facts, dur, index = info["facts"], info["duration"], info["video_index"]
    if index is None:
        return {"broken": "has no video in it", "note": None, "facts": facts}
    if dur <= 0:
        frames, _ = play(path, index, 0)
        readable(path)
        why = "no length in the file" + ("" if frames else ", and nothing plays")
        return {"broken": why, "note": None, "facts": facts}

    def alive(at):
        """Does it play here (or just after)?"""
        if play(path, index, at)[0]:
            return True
        ok = play(path, index, min(at + 5, max(dur - 5, 0)), 5)[0] > 0
        if not ok:
            readable(path)
        return ok

    # does the video go all the way to the end?
    end, note = dur, None
    if dur > 120 and not alive(dur - 60):
        low, high = 0.0, dur - 60          # plays at low, dead at high
        if not alive(0):
            return {"broken": "nothing plays, not even the start", "note": None, "facts": facts}
        while high - low > 15:
            mid = (low + high) / 2
            low, high = (mid, high) if alive(mid) else (low, mid)
        end = low
        missing = (dur - end) / 60
        facts["video_stops_at"] = clock(end)
        if missing >= short_minutes or missing >= dur / 60 * 0.05:
            return {"broken": f"video stops at {clock(end)}, but the file says it's {clock(dur)} long",
                    "note": None, "facts": facts}
        note = f"video ends {missing:.1f} min before the file does"

    dead, damaged = [], []
    for i in range(spots):
        at = end * (i + 0.5) / spots
        frames, bad = play(path, index, at)
        if not frames and not alive(at):
            dead.append(clock(at))
        elif bad:
            damaged.append(clock(at))
    if dead:
        return {"broken": f"dead spot at {', '.join(dead)}", "note": None, "facts": facts}
    if damaged and len(damaged) >= max(spots / 2, 1):
        # It plays at every spot, so it isn't called broken: TV recordings often
        # complain wherever you jump in, then play fine.
        return {"broken": None, "note": note, "facts": facts,
                "unsure": f"it plays, but with errors at {len(damaged)} of {spots} spots tested "
                          f"({', '.join(damaged[:5])}). Common in TV recordings; play it to be sure"}
    if damaged:
        text = f"some damage at {', '.join(damaged)}"
        note = f"{note}; {text}" if note else text
    return {"broken": None, "note": note, "facts": facts}
