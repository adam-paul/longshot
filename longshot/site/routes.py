"""The site's URLs, and the files that answer them.

A page is written as a file (index.html, observe.html, method.html, a/<key>.html) and addressed without its
extension: /, /observe, /method, /a/<key>. One URL per page; every other spelling redirects to it.

The host does this itself (wrangler.jsonc, html_handling "auto-trailing-slash"): it serves /x from x.html and
redirects /x.html and /index.html to the clean URL. MOVED, the addresses that no longer name a file, goes to
it in dist/_redirects. An address that names nothing gets 404.html with status 404 (wrangler.jsonc,
not_found_handling "404-page"). `longshot serve` and the browser check answer the same way through
CleanHandler, so a link that works locally works live.
"""
from __future__ import annotations

import http.server
import posixpath
import urllib.parse
from pathlib import Path

FIELD = "/"
OBSERVE = "/observe"
METHOD = "/method"
NOT_FOUND = "404.html"      # the file, relative to dist/, that answers an address naming nothing


def entry(key: str) -> str:
    return f"/a/{key}"


# Addresses that once named a page and now name none: permanent redirects.
MOVED = {
    "/list/observe.html": OBSERVE,
    "/list/observe": OBSERVE,
    "/field": FIELD,
}


def file_for(url_path: str) -> str:
    """The file, relative to dist/, that a page URL is written to: "/" -> "index.html", "/a/k" -> "a/k.html"."""
    return "index.html" if url_path == FIELD else url_path.lstrip("/") + ".html"


def redirects() -> str:
    """dist/_redirects: the moved addresses. The host redirects .html spellings itself."""
    lines = ["# Written by the build (longshot/site/routes.py). Read by the host, never served."]
    lines += [f"{old} {new} 301" for old, new in MOVED.items()]
    return "\n".join(lines) + "\n"


def where(path: str, root: Path) -> tuple[int, str] | None:
    """(status, location) when `path` (no query) is not the page's URL, as the host answers it; else None."""
    if path in MOVED:
        return 301, MOVED[path]
    if path == "/index.html":
        return 307, FIELD
    if path.endswith(".html") and (root / path.lstrip("/")).is_file():
        return 307, path[: -len(".html")]
    if path != "/" and path.endswith("/") and (root / (path.strip("/") + ".html")).is_file():
        return 307, path.rstrip("/")
    return None


class CleanHandler(http.server.SimpleHTTPRequestHandler):
    """A static server that answers the site's URLs as the host does."""

    def send_head(self):
        split = urllib.parse.urlsplit(self.path)
        moved = where(urllib.parse.unquote(split.path), Path(self.directory))
        if moved:
            status, location = moved
            self.send_response(status)
            self.send_header("Location", location + (f"?{split.query}" if split.query else ""))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        return super().send_head()

    def send_error(self, code, message=None, explain=None):
        page = Path(self.directory) / NOT_FOUND
        if code != 404 or not page.is_file():
            return super().send_error(code, message, explain)
        body = page.read_bytes()
        self.send_response(404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def translate_path(self, path):
        local = super().translate_path(path)
        clean = urllib.parse.unquote(urllib.parse.urlsplit(path).path)
        if clean != "/" and not posixpath.splitext(clean)[1] and not Path(local).exists():
            html = Path(local + ".html")
            if html.is_file():
                return str(html)
        return local
