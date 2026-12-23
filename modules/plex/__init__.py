"""Plex module: sends things MOGUL knows to Plex.

  mogul.py plex update     put your movie flags (mogul.py movie flag) on the
                           movies in Plex, as labels

Settings: [plex] in mogul.toml (address in mogul.local.toml).
Token: secrets.toml [plex] token.
"""

ACTIONS = {
    "update": "Send your movie flags (adult...) to Plex as labels, matched by TMDB number. "
              "Also picks up adult/explicit labels you put on in Plex. Safe to run any time; run it again after moving or rebuilding a library",
}


def run(action, args, config):
    from . import update
    return update.run(args, config)


def add_arguments(action, parser):
    parser.add_argument("--dry-run", action="store_true",
                        help="show what would change in Plex, change nothing")
    parser.add_argument("--library", action="append", metavar="NAME",
                        help="only this Plex movie library (repeatable; default: [plex] libraries, "
                             "else every movie library)")
