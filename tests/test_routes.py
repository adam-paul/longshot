"""The site's URLs (longshot/site/routes.py): one clean URL per page, every other spelling redirected to it.

The local server answers as the host does, so a link checked locally works live.
Run: uv run python -m unittest tests.test_routes
"""
import functools
import http.client
import http.server
import tempfile
import threading
import unittest
from pathlib import Path

from longshot.site import routes


class RoutesCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        for name in ("index.html", "observe.html", "method.html", "a/k1.html", "static/app.0123456789ab.js"):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(name, encoding="utf-8")
        handler = functools.partial(type("H", (routes.CleanHandler,), {"log_message": lambda *a: None}), directory=str(root))
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1])
        c.request("GET", path)
        r = c.getresponse()
        body = r.read().decode()
        c.close()
        return r.status, r.getheader("Location"), body

    def test_each_page_answers_at_its_clean_url(self):
        for url, file in (("/", "index.html"), ("/observe", "observe.html"), ("/method", "method.html"),
                          ("/a/k1", "a/k1.html"), ("/?view=table", "index.html"),
                          ("/static/app.0123456789ab.js", "static/app.0123456789ab.js")):
            self.assertEqual(self.get(url), (200, None, file), url)

    def test_every_other_spelling_redirects_to_it(self):
        for url, status, to in (("/index.html", 307, "/"), ("/observe.html", 307, "/observe"),
                                ("/a/k1.html", 307, "/a/k1"), ("/method/", 307, "/method"),
                                ("/list/observe.html", 301, "/observe"), ("/field?m=capture", 301, "/?m=capture")):
            self.assertEqual(self.get(url)[:2], (status, to), url)

    def test_an_unknown_address_is_not_found(self):
        self.assertEqual(self.get("/nope")[0], 404)
        self.assertEqual(self.get("/a/k2")[0], 404)
        # with a 404.html in the site, that page is the answer, at any depth, as the host gives it
        (Path(self.tmp.name) / routes.NOT_FOUND).write_text("404.html", encoding="utf-8")
        try:
            self.assertEqual(self.get("/a/k2"), (404, None, "404.html"))
            self.assertEqual(self.get("/nope/deeper/still"), (404, None, "404.html"))
        finally:
            (Path(self.tmp.name) / routes.NOT_FOUND).unlink()

    def test_the_urls_and_their_files(self):
        self.assertEqual([routes.file_for(u) for u in (routes.FIELD, routes.OBSERVE, routes.METHOD, routes.entry("k1"))],
                         ["index.html", "observe.html", "method.html", "a/k1.html"])
        self.assertEqual(routes.redirects().splitlines()[1:],
                         ["/list/observe.html /observe 301", "/list/observe /observe 301", "/field / 301"])


if __name__ == "__main__":
    unittest.main()
