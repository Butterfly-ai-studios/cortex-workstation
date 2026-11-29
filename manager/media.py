#!/usr/bin/env python3
"""
Media helpers for the Manager (stdlib only).

Music: "play <something>" searches the configured music folders for a
matching audio file and plays it with the OS default player; if nothing
matches locally, a Spotify search opens in the default browser (works
when Boss is logged into Spotify there). Fun, small, and failure-proof:
every path degrades to a friendly message, never a traceback.
"""

import os
import urllib.parse
import webbrowser

AUDIO_EXTENSIONS = (".mp3", ".wav", ".flac", ".m4a", ".ogg", ".wma", ".aac")
DEFAULT_QUERY = "chill"


def _default_music_dirs():
    home = os.path.expanduser("~")
    candidates = [os.path.join(home, "Music")]
    return [d for d in candidates if os.path.isdir(d)]


def find_track(query, music_dirs=None):
    """Find an audio file whose name contains the query (case-insensitive).

    Returns the full path of the first match, or None.
    """
    query = (query or "").strip().lower()
    if not query:
        return None
    dirs = music_dirs or _default_music_dirs()
    for base in dirs:
        for root, _dirs, files in os.walk(base):
            for name in sorted(files):
                if not name.lower().endswith(AUDIO_EXTENSIONS):
                    continue
                if query in name.lower():
                    return os.path.join(root, name)
    return None


def play_music(query, music_dirs=None):
    """Play music. Returns a friendly result dict, never raises."""
    query = (query or "").strip() or DEFAULT_QUERY
    try:
        track = find_track(query, music_dirs)
        if track:
            played = _play_local(track)
            if played:
                return {
                    "ok": True,
                    "what": os.path.basename(track),
                    "how": "local",
                    "message": "Playing '%s' from your music library."
                               % os.path.basename(track),
                }
        url = ("https://open.spotify.com/search/"
               + urllib.parse.quote(query))
        if webbrowser.open(url):
            return {
                "ok": True,
                "what": query,
                "how": "spotify",
                "message": "No local match for '%s' -- opened Spotify search "
                           "in your browser instead." % query,
            }
        return {
            "ok": False,
            "error": "couldn't find '%s' locally and the browser wouldn't open"
                    % query,
        }
    except Exception as e:  # noqa: BLE001 -- music must never crash the chat
        return {"ok": False, "error": "music hiccup: %s" % str(e)[:200]}


def _play_local(path):
    """Open an audio file with the OS default player. Returns bool."""
    try:
        if os.name == "nt" and hasattr(os, "startfile"):
            os.startfile(path)  # noqa: SLF001 -- Windows default player
            return True
        import subprocess
        opener = "open" if sys_platform() == "darwin" else "xdg-open"
        subprocess.Popen([opener, path],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def sys_platform():
    import sys
    return sys.platform
