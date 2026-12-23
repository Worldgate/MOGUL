"""Talking to a Plex Media Server.

Token: secrets.toml [plex] token, or the PLEX_TOKEN environment variable.
Address: [plex] url (set it in mogul.local.toml). The token is sent as a
header, never put in an address, so it can't end up in a log.
"""

import json
import os
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request

PAGE = 500


class PlexError(Exception):
    pass


def token(config):
    value = os.environ.get("PLEX_TOKEN")
    path = os.path.join(config.base, "secrets.toml")
    if not value and os.path.isfile(path):
        with open(path, "rb") as f:
            value = tomllib.load(f).get("plex", {}).get("token") or None
    if not value:
        raise SystemExit(
            "No Plex token found.\n"
            f"Add it to {path}:\n\n"
            "  [plex]\n"
            '  token = "your token here"\n\n'
            "To find it: in Plex Web, open any movie > ... > Get Info > View XML.\n"
            "The address of the page that opens ends in X-Plex-Token=YOURTOKEN.")
    return value


class Plex:
    def __init__(self, url, secret, timeout=120):
        self.url = url.rstrip("/")
        self.secret = secret
        self.timeout = timeout

    def call(self, method, path, params=None, headers=None):
        # Plex wants the names as they are (label[0].tag.tag), values encoded
        query = "&".join(f"{k}={urllib.parse.quote(str(v), safe='')}" for k, v in (params or {}).items())
        address = f"{self.url}{path}" + (f"?{query}" if query else "")
        head = {"X-Plex-Token": self.secret, "Accept": "application/json",
                "X-Plex-Client-Identifier": "mogul", "X-Plex-Product": "MOGUL", **(headers or {})}
        for attempt in range(3):
            try:
                req = urllib.request.Request(address, headers=head, method=method)
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read()
                return json.loads(raw).get("MediaContainer", {}) if raw.strip().startswith(b"{") else {}
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    raise SystemExit("Plex refused the token (401). Check secrets.toml [plex].")
                if e.code >= 500 and attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise PlexError(f"HTTP {e.code} {e.reason}")
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise SystemExit(f"Can't reach Plex at {self.url}: {getattr(e, 'reason', e)}\n"
                                 "Check [plex] url in mogul.local.toml.")

    def movie_libraries(self):
        """[(key, name)] of the movie libraries."""
        found = self.call("GET", "/library/sections").get("Directory", [])
        return [(d["key"], d["title"]) for d in found if d.get("type") == "movie"]

    def label_keys(self, library):
        """{label in lowercase: Plex's number for it} for a movie library."""
        found = self.call("GET", f"/library/sections/{library}/label", {"type": 1})
        return {d["title"].lower(): d["key"] for d in found.get("Directory", [])}

    def movies(self, library, label=None):
        """Every movie in a library (or only those with a label, by its
        number), a page at a time."""
        params = {"type": 1, "includeGuids": 1}
        if label is not None:
            params["label"] = label
        start = 0
        while True:
            page = self.call("GET", f"/library/sections/{library}/all", params,
                             {"X-Plex-Container-Start": str(start), "X-Plex-Container-Size": str(PAGE)})
            items = page.get("Metadata", [])
            total = int(page.get("totalSize", len(items)))
            for m in items:
                yield m, total
            start += len(items)
            if not items or start >= total:
                return

    def labels(self, rating_key):
        items = self.call("GET", f"/library/metadata/{rating_key}").get("Metadata", [])
        return [x["tag"] for x in items[0].get("Label", [])] if items else []

    def set_labels(self, library, rating_key, labels):
        """Replace the movie's labels with this list (Plex has no "add one";
        give it the old ones too)."""
        params = {"type": 1, "id": rating_key, "label.locked": 1}
        for i, text in enumerate(labels):
            params[f"label[{i}].tag.tag"] = text
        self.call("PUT", f"/library/sections/{library}/all", params)

    def remove_label(self, library, rating_key, label):
        self.call("PUT", f"/library/sections/{library}/all", {
            "type": 1, "id": rating_key, "label.locked": 1,
            "label[].tag.tag-": urllib.parse.quote(label)})
