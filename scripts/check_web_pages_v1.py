"""
Open every page of the built web app in Chrome and check that it shows its content.

A page can build without a warning and still hang or crash in the browser. The Interaction
Explorer did so for six months. Needs Chrome or Edge, nothing else:

    cd web && npm ci && npm run build && cd ..
    python scripts/check_web_pages_v1.py
"""

from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "web" / "dist"
BASE = "/poe2-mcp/"  # as in web/vite.config.js

# Page -> text that is there only after its data was loaded and its code ran.
PAGES = {
    "index.html#/": ["Undying Hate Seed Calculator", "Unique Items"],
    "index.html#/calculator": ["Socket ", "Notable Distribution", "total"],
    "index.html#/interactions": ["1. Pick a skill", "more. Search to find them."],
    "uniques.html": ["Headhunter", "Boss drops", "mod lines"],
}


class Handler(SimpleHTTPRequestHandler):
    """The built files under the path they have on GitHub Pages, without a log."""

    def translate_path(self, path: str) -> str:
        return super().translate_path(path.replace(BASE, "/", 1))

    def log_message(self, *args: object) -> None:
        pass


def find_browser() -> Optional[str]:
    for name in ("google-chrome", "chromium", "chrome", "msedge"):
        if shutil.which(name):
            return shutil.which(name)
    for folder in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
        for tail in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
            path = Path(os.environ.get(folder, "")) / tail
            if path.is_file():
                return str(path)
    return None


def problems_of(browser: str, url: str, expected: List[str]) -> List[str]:
    """What is wrong with the page at url: missing texts and uncaught errors."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        done = subprocess.run(
            [browser, "--headless=new", "--disable-gpu", f"--user-data-dir={profile}"]
            + ["--no-first-run", "--enable-logging=stderr", "--virtual-time-budget=10000"]
            + ["--dump-dom", url],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
    body = re.sub(r"<(script|style)\b.*?</\1>", "", done.stdout, flags=re.DOTALL)
    text = html.unescape(re.sub(r"<[^>]+>", " ", body))
    found = [f"missing text: {words!r}" for words in expected if words not in text]
    found += [line for line in done.stderr.splitlines() if "CONSOLE" in line and "Uncaught" in line]
    return found


def main() -> int:
    browser = find_browser()
    if browser is None or not DIST.is_dir():
        print("Needs Chrome or Edge, and web/dist (cd web && npm run build)")
        return 2
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(DIST)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    failed = False
    for page, expected in PAGES.items():
        url = f"http://127.0.0.1:{server.server_port}{BASE}{page}"
        found = problems_of(browser, url, expected)
        failed = failed or bool(found)
        print(f"{'FAIL' if found else 'ok  '} {page}", *found, sep="\n       " if found else "")
    server.shutdown()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
