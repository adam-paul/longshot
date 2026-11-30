"""The site generator, run on the hand-made sample records.

    uv run python -m unittest tests.test_site
"""
from __future__ import annotations

import dataclasses
import html
import math
import re
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
import types

from longshot import export, method, observe, predictions
from longshot.site import gen, templates as t
from longshot.types import ROWS
from tests import sample_records as sample

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
CSS = (Path(gen.__file__).parent / "static" / "style.css").read_text(encoding="utf-8")
SUMMARY_LABELS = ["Diameter", "Spin", "Composition", "Mass", "Δv", "Surface mining", "Asteroid capture"]
# the summary's three sections (docs/design.md section 5); the last holds one row named for the observation, or None
SUMMARY_GROUPS = ["Properties", "Mission viability", "Next observation"]


class Node:
    def __init__(self, tag, attrs=(), parent=None):
        self.tag, self.attrs, self.parent, self.kids = tag, dict(attrs), parent, []

    @property
    def classes(self):
        return set((self.attrs.get("class") or "").split())

    def walk(self):
        yield self
        for k in self.kids:
            if isinstance(k, Node):
                yield from k.walk()

    def find(self, tag=None, cls=None, **attrs):
        return [n for n in self.walk()
                if (tag is None or n.tag == tag) and (cls is None or cls in n.classes)
                and all(n.attrs.get(k.replace("_", "-")) == v for k, v in attrs.items())]

    def text(self, skip=lambda n: False, gap=""):
        """The text inside, with `gap` between neighbouring pieces and skipped subtrees left out."""
        out = []
        for k in self.kids:
            if isinstance(k, str):
                out.append(k.replace("\u00a0", " "))          # a no-break space reads as a space
            elif skip(k):
                out.append(" ")
            else:
                out.append(k.text(skip, gap))
        return gap.join(out)


class Tree(HTMLParser):
    """Builds a tree and records every tag that closes out of turn or never closes."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.at = self.root
        self.errors = []

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.at)
        self.at.kids.append(node)
        if tag not in VOID:
            self.at = node

    def handle_startendtag(self, tag, attrs):
        self.at.kids.append(Node(tag, attrs, self.at))

    def handle_endtag(self, tag):
        if tag in VOID:
            self.errors.append(f"</{tag}> closes a void element")
        elif self.at.tag != tag:
            self.errors.append(f"</{tag}> at {self.getpos()} while <{self.at.tag}> is open")
        else:
            self.at = self.at.parent

    def handle_data(self, data):
        self.at.kids.append(data)

    def close(self):
        super().close()
        if self.at is not self.root:
            self.errors.append(f"<{self.at.tag}> never closed")


def parse(text: str) -> Tree:
    tree = Tree()
    tree.feed(text)
    tree.close()
    return tree


UNIT = r"(?:km/s|au/d²|au/Myr|kg/m³|m²/kg|km|min|mag|kg|m|h|s|d|t)(?![A-Za-z])"

# What a figure must not say of a row while a source for that row was not checked (docs/mvp.md section 8): that
# nothing is on file, as if every source had been asked.
SAYS_NOT_MEASURED = {
    "size": re.compile(r"no measured size|size (is )?not measured|no (diameter|size) on file", re.I),
    "spin": re.compile(r"no measured (period|spin)|(spin|period) (is )?not measured|no spin period on file", re.I),
}
# The words docs/design.md section 3 retires: none may appear on any page.
RETIRED = re.compile(r"\b(not measured|limit only|untested|would settle most|chance of passing|under 1%|over 99%|gates?|priors?|visitors?|survey-recovery|older than this object|U column|on disk|hand-entered|see entry|check first|our line|metal or rock)\b", re.I)


def observation(oid: str) -> str:
    """An observation's name as the method file gives it."""
    return {o["id"]: o["label"] for o in method.load().observe["observations"]}[oid]


def plain_observation(oid: str) -> str:
    """An observation's plain name, as the front page and an entry's summary give it."""
    return {o["id"]: o.get("plain") or o["label"] for o in method.load().observe["observations"]}.get(oid, oid)   # an id it does not list: as it is


def everything_in(n: Node) -> str:
    """A node's text and every attribute value under it: what a reader, or a screen reader, is given."""
    return " ".join([n.text(gap=" ")] + [str(v) for x in n.walk() for v in x.attrs.values() if v])


def srcs():
    return {k: dataclasses.asdict(s) for k, s in sample.SOURCES.items()}


class SiteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name)
        cls.written = gen.write_site(sample.RECORDS, sample.SOURCES, cls.out, sample.ASSETS, sample.PREDICTIONS)
        cls.pages = {p.relative_to(cls.out).as_posix(): p.read_text(encoding="utf-8")
                     for p in cls.written if p.suffix == ".html"}
        cls.trees = {name: parse(text) for name, text in cls.pages.items()}
        cls.by_key = {r.key: r for r in sample.RECORDS}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def entry(self, key) -> Node:
        (main,) = self.trees[f"a/{key}.html"].root.find("main", id="entry")
        return main

    def rows(self, key) -> dict[str, Node]:
        return {n.attrs["data-row"]: n for n in self.entry(key).find("section", cls="row")}

    def summary(self, key) -> dict[str, tuple[Node, Node, Node]]:
        """{label: (value cell, detail cell, state cell)} of an entry's summary list."""
        (table,) = self.entry(key).find("table", cls="sumlist")
        return {tr.find("th")[0].text(): tuple(tr.find("td")) for tr in table.find("tr") if "grp" not in tr.classes}

    def next_observation(self, key) -> tuple[str, Node]:
        """(the row's name, its detail cell): the one row under the summary's Next observation."""
        (table,) = self.entry(key).find("table", cls="sumlist")
        tr = table.find("tr")[-1]
        return tr.find("th")[0].text(), tr.find("td")[1]

    # ---- the set of pages

    def test_pages(self):
        want = {"index.html", "list/observe.html", "record.html", "method.html"}
        want |= {f"a/{r.key}.html" for r in sample.RECORDS}
        self.assertEqual(set(self.pages), want)
        # the missions are a filter on the field and its table view, not pages
        self.assertFalse(any(name.startswith("list/") and "observe" not in name for name in self.pages))
        fonts = sorted(p.relative_to(self.out).as_posix() for p in self.written if p.suffix != ".html")
        self.assertEqual(fonts, ["static/fonts/OFL.txt", "static/fonts/b612-regular.woff2"])
        self.assertEqual(len(self.written), len(want) + 2)

    def test_the_font_is_one_file_with_its_licence(self):
        font = self.out / "static/fonts/b612-regular.woff2"
        self.assertEqual(font.read_bytes(), (gen.FONTS / "b612-regular.woff2").read_bytes())
        self.assertEqual(font.read_bytes()[:4], b"wOF2")
        self.assertLess(font.stat().st_size, 16_000)
        self.assertIn("SIL Open Font License", (self.out / "static/fonts/OFL.txt").read_text(encoding="utf-8"))
        # every page asks for it early, beside the stylesheet that names it
        for name, tree in self.trees.items():
            (pre,) = tree.root.find("link", rel="preload", **{"as": "font"})
            depth = name.count("/")
            self.assertEqual(pre.attrs["href"], "../" * depth + "static/fonts/b612-regular.woff2", name)
            self.assertEqual((pre.attrs["type"], "crossorigin" in pre.attrs), ("font/woff2", True), name)
        # a build that places the font itself says so, and the generator leaves it alone
        with tempfile.TemporaryDirectory() as d:
            written = gen.write_site(sample.RECORDS, sample.SOURCES, d, dict(sample.ASSETS, font="static/f.woff2"))
            self.assertFalse(any(p.suffix == ".woff2" for p in written))
            self.assertIn('href="static/f.woff2"', (Path(d) / "index.html").read_text(encoding="utf-8"))

    def test_well_formed(self):
        for name, tree in self.trees.items():
            self.assertEqual(tree.errors, [], name)
            self.assertTrue(self.pages[name].startswith("<!doctype html>"), name)
            self.assertEqual(len(tree.root.find("title")), 1, name)
            ids = [n.attrs["id"] for n in tree.root.walk() if "id" in n.attrs]
            self.assertEqual(len(ids), len(set(ids)), f"{name}: an id is used twice")
            # a browser asks for /favicon.ico unless the page names an icon
            self.assertEqual([l.attrs["href"] for l in tree.root.find("link", rel="icon")], ["data:,"], name)

    def test_parser_catches_imbalance(self):
        self.assertTrue(parse("<div><p>x</div>").errors)
        self.assertTrue(parse("<div><span>x</span>").errors)
        self.assertEqual(parse('<div><br><svg><polygon points="0,0"/></svg></div>').errors, [])

    def test_byte_identical_across_runs(self):
        with tempfile.TemporaryDirectory() as again:
            written = gen.write_site(sample.RECORDS, sample.SOURCES, Path(again), sample.ASSETS, sample.PREDICTIONS)
            self.assertEqual([p.relative_to(again) for p in written],
                             [p.relative_to(self.out) for p in self.written])
            for p in written:
                self.assertEqual(p.read_bytes(), (self.out / p.relative_to(again)).read_bytes(), p.name)

    def test_record_order_does_not_change_pages(self):
        with tempfile.TemporaryDirectory() as again:
            gen.write_site(sample.RECORDS[::-1], sample.SOURCES, Path(again), sample.ASSETS, sample.PREDICTIONS)
            for name, text in self.pages.items():
                self.assertEqual((Path(again) / name).read_text(encoding="utf-8"), text, name)

    def test_plain_dicts_give_the_same_pages(self):
        with tempfile.TemporaryDirectory() as again:
            gen.write_site([dataclasses.asdict(r) for r in sample.RECORDS],
                           {k: dataclasses.asdict(s) for k, s in sample.SOURCES.items()},
                           Path(again), sample.ASSETS, sample.PREDICTIONS)
            for name, text in self.pages.items():
                self.assertEqual((Path(again) / name).read_text(encoding="utf-8"), text, name)

    def test_every_page_prints_the_data_date(self):
        for name, tree in self.trees.items():
            (body,) = tree.root.find("body")
            self.assertIn(sample.DATA_DATE, body.text(), name)
            (head,) = tree.root.find("header", cls="site")
            self.assertEqual(head.find("p", cls="date")[0].text(), f"Data {sample.DATA_DATE}", name)
            # on a phone the header has no room for it: the foot carries it, and only it
            (foot,) = tree.root.find("footer", cls="site-foot")
            self.assertEqual(foot.text(), f"Data {sample.DATA_DATE}", name)

    def test_no_page_says_open_now(self):
        for name, text in self.pages.items():
            self.assertNotIn("open now", text.lower(), name)
            self.assertNotRegex(text.lower(), r"chance now|\bnow\b open|\bopen\b now", name)

    def test_no_retired_word_on_any_page(self):
        """docs/design.md section 3: the vocabulary is closed. The words it replaces appear nowhere."""
        for name, tree in self.trees.items():
            (body,) = tree.root.find("body")
            said = " ".join([body.text(gap=" ")] + [str(v) for x in body.walk() for k, v in x.attrs.items()
                                                             if v and k in ("aria-label", "title", "placeholder", "alt")])
            self.assertIsNone(RETIRED.search(said), name)       # the pipeline's names stay in data attributes
        self.assertIsNotNone(RETIRED.search("Limit only"))          # the check catches what it is there to catch

    def test_no_project_reference_on_any_page(self):
        """No project file, script or internal id on a page (docs/design.md section 7)."""
        for name, tree in self.trees.items():
            text = tree.root.find("body")[0].text(gap=" ")
            for word in ("docs/", "data/", "tools/", "AGENTS.md", ".toml", ".py", "build/", "method/v0_1",
                         "sonter 1998", "keck 2012", " arm,"):
                self.assertNotIn(word, text, (name, word))
            self.assertNotRegex(text, r"\b[a-z]+_[a-z_]+\b", name)      # a snake_case id

    def test_prototype_is_said_once(self):
        for name, tree in self.trees.items():
            (body,) = tree.root.find("body")
            self.assertEqual(body.text().count("prototype"), 1, name)

    def test_unsafe_or_repeated_keys_are_refused(self):
        for key in ("../x", "a b", ""):
            bad = dataclasses.replace(sample.RECORDS[0], key=key)
            with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
                gen.write_site([bad], sample.SOURCES, d, sample.ASSETS)
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
            gen.write_site([sample.RECORDS[0], sample.RECORDS[0]], sample.SOURCES, d, sample.ASSETS)

    # ---- the header: each destination once

    def test_header(self):
        for name, tree in self.trees.items():
            (head,) = tree.root.find("header", cls="site")
            (mark,) = head.find("a", cls="mark")
            self.assertEqual(mark.text(), t.SITE)
            self.assertEqual(len(mark.find("svg", cls="rockmark")), 1)
            self.assertEqual(head.find("span", cls="proto")[0].text(), "prototype")
            for nav in head.find("nav"):
                self.assertEqual([a.text() for a in nav.find("a")], ["Field", "Observe next", "Record", "Method"], name)
        current = {name: [a.text() for a in tree.root.find("header")[0].find("a", aria_current="page")]
                   for name, tree in self.trees.items()}
        self.assertEqual(current["index.html"], ["Field", "Field"])            # the bar and the phone's menu
        self.assertEqual(current["list/observe.html"], ["Observe next"] * 2)
        self.assertEqual(current["a/s0000001.html"], [])

    def test_mission_names_are_never_links(self):
        """The two missions are a filter on the field, not pages: no mission name is a link anywhere."""
        for name, tree in self.trees.items():
            for a in tree.root.find("a"):
                self.assertNotIn(a.text().strip().lower(), [m.lower() for m in t.MISSION_LABELS.values()], name)
                self.assertNotRegex(a.attrs.get("href", ""), r"list/(surface|capture)", name)

    # ---- the front page and its contract with the field app

    def test_index_contract(self):
        root = self.trees["index.html"].root
        (form,) = root.find("form", id="controls")
        radios = lambda name: [i.attrs["value"] for i in form.find("input", name=name)]
        self.assertEqual(radios("view"), ["chart", "table"])
        self.assertEqual(radios("m"), ["", "surface", "capture"])
        self.assertIn("checked", form.find("input", name="view", value="chart")[0].attrs)
        self.assertIn("checked", form.find("input", name="m", value="")[0].attrs)
        self.assertEqual([s.text() for s in form.find("span") if s.parent.tag == "label"],
                         ["Chart", "Table", "All", "Surface mining", "Asteroid capture"])
        (dv,) = form.find("input", name="dv")
        # the slider spans the data's own delta-v, to a tenth: nothing typed into the generator
        dvs = [t.delta_v(dataclasses.asdict(r)) for r in sample.RECORDS]
        lo, hi = math.floor(min(v for v in dvs if v is not None) * 10) / 10, math.ceil(max(v for v in dvs if v is not None) * 10) / 10
        self.assertEqual({k: dv.attrs[k] for k in ("type", "min", "max", "step", "value")},
                         {"type": "range", "min": f"{lo:g}", "max": f"{hi:g}", "step": "0.1", "value": f"{hi:g}"})
        # the label carries the unit; the value is the number alone
        self.assertEqual(form.find("label", **{"for": "dv"})[0].text(), "Max Δv (km/s)")
        self.assertEqual(form.find("output", name="dv-value")[0].text(), f"{hi:.1f}")
        (q,) = form.find("input", name="q")
        self.assertEqual(q.attrs["type"], "search")
        self.assertEqual(form.find("label", **{"for": q.attrs["id"]})[0].text(), "Find")
        # the strip is the four controls of docs/design.md section 8, and nothing else
        self.assertEqual([sorted(d.classes - {"ctl"}) for d in form.kids if isinstance(d, Node)],
                         [["view"], ["mission"], ["dv"], ["find"]])
        self.assertEqual(form.find("output", name="count"), [])
        # the legend, the zoom group and the figure: no zoom factor
        self.assertEqual(len(root.find("div", id="legend")), 1)
        (zoom,) = root.find("div", cls="zoom")
        self.assertEqual([b.attrs["name"] for b in zoom.find("button")], ["zoom-out", "zoom-in", "zoom-reset"])
        self.assertTrue(all(b.attrs["form"] == "controls" for b in zoom.find("button")))
        self.assertEqual(zoom.find("output"), [])
        (plot,) = root.find("figure", id="plot")
        self.assertEqual(len(plot.find("canvas", id="field")), 1)
        self.assertEqual(len(plot.find("div", id="axes")), 1)
        self.assertIn("hidden", plot.find("div", id="tip")[0].attrs)
        (table,) = root.find("section", id="table")
        self.assertIn("hidden", table.attrs)
        self.assertEqual(len(table.find("table")), 1)
        (readout,) = root.find("aside", id="readout")
        self.assertEqual(readout.find("div", cls="overview")[0].parent, readout)
        (script,) = root.find("script", type="module")
        self.assertEqual(script.attrs["src"], sample.ASSETS["app"])
        (link,) = root.find("link", rel="stylesheet")
        self.assertEqual(link.attrs["href"], sample.ASSETS["style"])
        (meta,) = root.find("meta", name="field-manifest")
        self.assertEqual(meta.attrs["content"], sample.ASSETS["field_manifest"])
        # Enter in the search box must not reload the page while the app is still loading
        self.assertEqual(form.attrs["onsubmit"], "return false")

    def test_no_headline_sentence(self):
        """The owner: 'Do you commonly see websites with full sentences as headers like this?' The front page's
        words are labels, names, counts and units."""
        root = self.trees["index.html"].root
        (h1,) = root.find("h1")
        self.assertIn("vh", h1.classes)                       # for screen readers, not drawn
        text = root.find("main")[0].text(gap=" ")
        for said in ("within reach of a spacecraft", "nothing on file says", "Select a point", "asteroids are"):
            self.assertNotIn(said, text)
        for h in root.find("h2"):
            self.assertLessEqual(len(h.text().split()), 3, h.text())
        self.assertNotIn(".", "".join(h.text() for h in root.find("h2")))

    def test_legend_counts_the_rocks_drawn(self):
        """One line: the count shown, the two marks with theirs, then those with no rock. A bound is a measurement
        and a row not checked is an estimate, so the line has two states (docs/design.md section 3)."""
        legend = self.trees["index.html"].root.find("div", id="legend")[0]
        counts = {li.attrs["data-k"]: int(li.find("span", cls="n")[0].text()) for li in legend.find("li") if "data-k" in li.attrs}
        drawn = [r for r in sample.RECORDS if t.placed(dataclasses.asdict(r))]
        self.assertEqual(list(counts), ["shown", "measured", "estimated", "loose"])
        self.assertEqual(counts["shown"], len(drawn))
        # measured where the field file carries the measured value; a value it may not carry is shown as its estimate
        self.assertEqual(counts["measured"], sum(1 for r in drawn if gen.plotted_measured(dataclasses.asdict(r))))
        self.assertLessEqual(counts["measured"], sum(1 for r in drawn if r.rows["size"].state in ("measured", "limit")))
        self.assertEqual(counts["measured"] + counts["estimated"], counts["shown"])
        self.assertEqual(counts["loose"], len(sample.RECORDS) - len(drawn))
        # the shown count first, of every reachable asteroid, so the numbers close; then the Diameter row: its label,
        # then each mark's words and count
        rows = legend.find("li", cls="lrow")
        diameter, viability = rows
        self.assertEqual(legend.find("li", cls="tot")[0].text(gap=" ").split(),
                         f"{len(drawn)} of {len(sample.RECORDS)} reachable asteroids".split())
        self.assertEqual(diameter.find("span", cls="lab")[0].text(), "Diameter")
        self.assertEqual([" ".join(li.text(gap=" ").split()) for li in diameter.find("li", cls="c")],
                         [f"Measured {counts['measured']}", f"Estimated from brightness {counts['estimated']}", "No brightness 1 (not drawn)"])
        # the two marks the field and the entries use, and no other
        self.assertEqual({sorted(s.classes - {"g"})[0] for s in diameter.find("i", cls="g")}, {"g-prior", "g-measured"})
        # the viability row is there before a mission type is chosen, unseen and unread, so the chart keeps its height
        self.assertEqual(viability.find("span", cls="lab")[0].text(), "Mission viability")
        self.assertEqual([li.text() for li in viability.find("li", cls="c")], ["Viable", "Estimated", "Not viable"])
        self.assertEqual([viability.find(tag)[0].attrs.get("aria-hidden") for tag in ("span", "ul")], ["true", "true"])
        self.assertFalse(any("data-k" in li.attrs for li in viability.find("li", cls="c")))

    def test_readout_lists_only_the_named(self):
        """The readout's default is the named asteroids with their Δv: no typical example, no counts table
        (docs/design.md section 8; the counts are Method's)."""
        (over,) = self.trees["index.html"].root.find("div", cls="overview")
        # one table: the name and its Δv, the unit in the header and never in the cells (docs/design.md section 6)
        (named,) = over.find("table")
        self.assertEqual(named.classes, {"named"})
        self.assertEqual([th.text() for th in named.find("thead")[0].find("th")], ["Named asteroid", "Δv (km/s)"])
        want = export.readout(sample.RECORDS, method.load())
        links = named.find("a")
        self.assertEqual([(a.attrs["href"], a.attrs["data-key"], a.text()) for a in links],
                         [(f"a/{r['key']}.html", r["key"], r["name"]) for r in want["named"]])
        self.assertFalse(any("km/s" in tr.text() for tr in named.find("tbody")[0].find("tr")))
        # the pipeline's own list wins where the build hands it one
        page = gen.index_page([dataclasses.asdict(r) for r in sample.RECORDS], sample.ASSETS, sample.DATA_DATE, sample.METHOD,
                              {"named": [{"key": "s0000005", "name": "Samplea", "dv": 5.09}]})
        self.assertIn('<a href="a/s0000005.html" data-key="s0000005">Samplea</a>', page)
        self.assertNotIn("Typical", page)

    def test_method_counts_every_row_by_state(self):
        """The coverage table moved from the front page to Method: one line per row, each adding up to every record."""
        (table,) = self.trees["method.html"].root.find("table", cls="counts")
        self.assertEqual([th.text() for th in table.find("thead")[0].find("th")],
                         ["Row", "Measured", "Bound", "Estimated", "None"])
        lines = table.find("tbody")[0].find("tr")
        # Δv and the orbit are JPL's for every asteroid, so they are not counted: the four rows whose state varies
        self.assertEqual([tr.find("th")[0].text() for tr in lines], [t.ROW_LABELS[r] for r in gen.COVERAGE_ROWS])
        for row_id, tr in zip(gen.COVERAGE_ROWS, lines):
            cells = [int(td.text()) for td in tr.find("td")]
            self.assertEqual(cells, [sum(1 for r in sample.RECORDS if gen.coverage_state(dataclasses.asdict(r), row_id) == s)
                                     for s in gen.COVERAGE], row_id)
            self.assertEqual(sum(cells), len(sample.RECORDS))
            # a row counted as estimated has an estimate: sunlight push never does
            if row_id == "push":
                self.assertEqual(cells[2], 0)                    # the Estimated column

    # ---- entries

    def test_entry_stands_alone(self):
        anchors = {n.attrs["id"] for n in self.trees["method.html"].root.walk() if "id" in n.attrs}
        linked = set()
        for r in sample.RECORDS:
            root = self.trees[f"a/{r.key}.html"].root
            (main,) = root.find("main")
            self.assertEqual((main.attrs["id"], main.attrs["data-key"]), ("entry", r.key))
            self.assertEqual(root.find("script"), [], r.key)
            # the summary is what the front page's readout lifts: it carries the heading with it
            (summary,) = main.find("section", id="summary")
            self.assertEqual(summary.parent, main)
            self.assertEqual(summary.find("h1")[0].text(), r.name or r.designation)
            ident = {dt.text(): dt.parent.find("dd")[0].text() for dt in summary.find("dt") if dt.parent.parent.tag == "dl" and "ident" in dt.parent.parent.classes}
            # a number only where there is one; the orbit row says when it was first seen
            self.assertEqual(ident.get("Number"), str(r.number) if r.number else None)
            self.assertNotIn("First observed", ident)
            if r.name:
                self.assertEqual(ident["Designation"], r.designation)
            # the price tag is named for what it holds; with no observation ranked there is no section to repeat that
            self.assertEqual([a.text() for a in main.find("nav", cls="toc")[0].find("a")],
                             ["Data", "Difficulty", t.value_title(dataclasses.asdict(r))]
                             + (["Next observation"] if r.observe else []) + ["Mission viability", "Sources"])
            for a in main.find("nav", cls="toc")[0].find("a"):
                self.assertEqual(len(main.find(id=a.attrs["href"][1:])), 1)
            # links inside the liftable element: its own anchors, the outside world, and the method page,
            # which the readout resolves against the entry's address
            for a in main.find("a"):
                href = a.attrs["href"]
                self.assertRegex(href, r"^(#|https?://|\.\./method\.html#)", r.key)
                if href.startswith("../method.html#"):
                    self.assertIn(href.split("#")[1], anchors, f"{r.key}: method.html has no such anchor")
                    linked.add(href.split("#")[1])
        # every gate and every rung names where its fixed figures come from
        self.assertLessEqual({"g-surface-findable", "g-surface-size", "g-surface-spin", "g-capture-size",
                              "g-capture-mass", "rung-found_again", "rung-brought_back"}, linked)

    def test_summary_is_one_list(self):
        for r in sample.RECORDS:
            s = self.summary(r.key)
            want = SUMMARY_LABELS if r.summary.get("mass_t") else [x for x in SUMMARY_LABELS if x != "Mass"]
            obs = plain_observation(r.observe["best"]) if r.observe else "None"
            self.assertEqual(list(s), want + [obs[:1].upper() + obs[1:]], r.key)
            self.assertEqual(s[list(s)[-1]][0].text(), "", r.key)      # the next observation's row has no value
            groups = [tr.text() for tr in self.entry(r.key).find("table", cls="sumlist")[0].find("tr") if "grp" in tr.classes]
            self.assertEqual(groups, SUMMARY_GROUPS, r.key)
            # the surface's two states: a bound is measured, and not checked is estimated
            for name, row_id in (("Diameter", "size"), ("Spin", "spin"), ("Composition", "surface")):
                if s[name][0].text() not in ("None", "Not classified"):
                    want_word = t.SURFACE_WORDS[r.rows[row_id].state]
                    if row_id == "surface" and not any(f.used and f.label == "class" for f in r.rows["surface"].facts):
                        want_word = "Estimated"     # a reflectivity alone gives no class: the class is estimated
                    self.assertEqual(s[name][2].text(), want_word, (r.key, name))
                    self.assertIn(s[name][2].text(), ("Measured", "Estimated"))
            self.assertEqual(s["Δv"][2].text(), "", r.key)       # JPL's for every asteroid: no state mark
        a = self.summary("s0000001")
        self.assertEqual(a["Diameter"][0].text(), "3.1–13 m")
        self.assertEqual(a["Diameter"][1].text(), "90% range")
        self.assertEqual(a["Spin"][0].text(), "92.52 s")
        self.assertEqual(a["Spin"][1].text(), "time for one turn, Ondřejov photometry table")
        self.assertEqual(a["Δv"][0].text(), "4.620 km/s")
        self.assertEqual(a["Δv"][1].text(), "354 d round trip")
        # a viability is a value with its state: a chance is estimated, and says which conditions are still open;
        # No is measured, and says which conditions a measurement fails
        capture = [a["Asteroid capture"][i].text() for i in range(3)]
        self.assertEqual((capture[0], capture[2]), ("41%", "Estimated"))
        self.assertTrue(capture[1].startswith("needs "), capture[1])
        self.assertEqual((a["Surface mining"][0].text(), a["Surface mining"][2].text()), ("No", "Measured"))
        self.assertEqual(len(a["Surface mining"][2].find("i", cls="g-measured")), 1)
        self.assertEqual(a["Surface mining"][1].text(), "needs diameter ≥ 40 m and spin period ≥ 2.2 h")
        nxt = self.next_observation("s0000001")
        self.assertEqual(nxt[0], plain_observation("size"))     # its plain name on the surface, as the row's name
        self.assertIn("window 2027-02-10 to 2027-04-02", nxt[1].text())
        yes = self.summary("s0000005")["Surface mining"]
        self.assertEqual([yes[i].text() for i in range(3)], ["Yes", "", "Measured"])
        self.assertEqual(self.summary("s0000005")["Composition"][0].text(), "Carbon-rich")
        self.assertEqual(self.summary("s0000002")["Diameter"][1].text(), "50–85 m (±1σ), SsODNet")
        self.assertEqual(self.summary("s0000003")["Diameter"][0].text(), "≤ 200 m")          # a bound, measured
        self.assertEqual(self.summary("s0000003")["Diameter"][2].text(), "Measured")
        self.assertEqual(self.summary("s0000008")["Spin"][0].text(), "≥ 4 h")
        self.assertEqual(self.summary("s0000008")["Spin"][2].text(), "Measured")
        # an estimated spin: the chance with what it is the chance of, in the value; the time for one turn its detail
        self.assertEqual(self.summary("s0000009")["Spin"][0].text(), "94% under 2.2 h")
        self.assertEqual(self.summary("s0000009")["Spin"][1].text(), "time for one turn")
        # the lightcurve database's period prints like any other, with its source: never "On file"
        self.assertEqual(self.summary("s0000004")["Spin"][0].text(), "5.432 h")
        self.assertEqual(self.summary("s0000004")["Spin"][1].text(), f"time for one turn, {t.source_name(srcs(), 'lcdb')}")
        self.assertFalse(any(v[0].text() == "On file" for r in sample.RECORDS for v in self.summary(r.key).values()))
        # sources disagree: each period, the one the ledger uses first, and that the sources disagree
        self.assertEqual(self.summary("s0000003")["Spin"][0].text(), "2.02 h or 72.72 s")
        self.assertEqual(self.summary("s0000003")["Spin"][1].text(), "time for one turn; sources disagree")
        one = dataclasses.asdict(sample.RECORDS[2])
        one["rows"]["spin"]["facts"][1]["source"] = "lcdb"           # whichever source gives it, every period prints
        (spin,) = [i for i in t.summary_items(one, srcs()) if i[0] == "Spin"]
        self.assertEqual(tuple(re.sub(r"<[^>]+>", "", x) for x in spin[1:3]), ("2.02 h or 72.72 s", "time for one turn; sources disagree"))
        # the missions' verdicts are said once, under Missions: here only why nothing is ranked
        self.assertEqual(self.next_observation("s0000005")[1].text(), "viability rests on measurements for every mission type")
        # no brightness: nothing to estimate from, and no state is claimed
        f = self.summary("s0000006")
        self.assertEqual([f["Diameter"][i].text() for i in range(3)], ["None", "no brightness on file", ""])
        # Δv is spelled out where it is abbreviated
        (th,) = [th for th in self.entry("s0000001").find("table", cls="sumlist")[0].find("th") if th.text() == "Δv"]
        self.assertEqual(th.find("abbr")[0].attrs["title"], t.DV_TITLE)

    def test_density_has_its_own_block(self):
        """The ledger files a bulk density under the push row. The entry lists it in its own Data block after the
        push, since it is what a mass rests on; a computed one is listed, not used, and carries no mark."""
        rec = dataclasses.asdict(sample.RECORDS[0])
        note = t.DENSITY_NOTE
        rec["rows"]["push"]["facts"] += [
            {"label": "density", "value": 1194, "unit": "kg/m^3", "kind": "value", "source": "jpl-sbdb", "used": True},
            {"label": "density", "value": 1205, "unit": "kg/m^3", "kind": "value", "source": "ssodnet", "used": False,
             "quality": "computed"}]
        rec["rows"]["push"]["note"] = " ".join(x for x in (rec["rows"]["push"].get("note"), note) if x)
        root = parse(t.entry(rec, srcs())).root
        rows = {n.attrs["data-row"]: n for n in root.find("section", cls="row")}
        self.assertEqual(list(rows), list(ROWS) + ["density"])
        self.assertNotIn("Density", rows["push"].text())
        self.assertNotIn(note, rows["push"].text())
        dens = rows["density"]
        self.assertEqual(dens.find("h3")[0].text(), "Density")
        self.assertEqual(dens.find("div", cls="rh")[0].find("span", cls="st")[0].text(), "Measured")
        self.assertIn("1,194", dens.text())
        self.assertIn("not used", dens.text())
        self.assertIn(note, dens.text())
        # only a computed density on file: listed, no state mark, since none is used
        rec["rows"]["push"]["facts"] = [f for f in rec["rows"]["push"]["facts"] if f["source"] != "jpl-sbdb"]
        root = parse(t.entry(rec, srcs())).root
        (dens,) = [n for n in root.find("section", cls="row") if n.attrs["data-row"] == "density"]
        self.assertEqual(dens.find("div", cls="rh")[0].find("span", cls="st"), [])

    def test_six_rows_in_order_with_state(self):
        for r in sample.RECORDS:
            rows = self.entry(r.key).find("section", cls="row")
            dens = any((f.label or "").casefold() == "density" for f in r.rows["push"].facts)
            self.assertEqual([n.attrs["data-row"] for n in rows], list(ROWS) + (["density"] if dens else []), r.key)
            for n in rows:
                if n.attrs["data-row"] == "density":
                    continue        # test_density_has_its_own_block
                state = r.rows[n.attrs["data-row"]].state
                self.assertEqual(n.attrs["data-state"], state)
                tags = n.find("div", cls="rh")[0].find("span", cls="st")
                # no mark where it would answer nothing: Δv and the orbit are JPL's for every asteroid, and a sunlight
                # push that is not measured has no estimate
                if n.attrs["data-row"] in ("reach", "tracking") or (n.attrs["data-row"] == "push" and state in ("prior", "unchecked")):
                    self.assertEqual(tags, [], (r.key, n.attrs["data-row"]))
                else:
                    (tag,) = tags
                    self.assertEqual(tag.text(), t.STATE_WORDS[state])
                    self.assertIn(tag.text(), ("Measured", "Bound", "Estimated"))
                    self.assertIn(f"st-{state}", tag.classes)
                want = "Delta-v (Δv)" if n.attrs["data-row"] == "reach" else t.ROW_LABELS[n.attrs["data-row"]]
                self.assertEqual(n.find("h3")[0].text(), want)

    def test_unchecked_never_prints_as_nothing_on_file(self):
        """A row not checked is an estimate that names, on its entry, every source not checked. It never reads as
        if every source had been asked and held nothing, and never as a measurement."""
        seen = 0
        for r in sample.RECORDS:
            for row_id, n in self.rows(r.key).items():
                if r.rows[row_id].state != "unchecked":
                    continue
                seen += 1
                text = n.text()
                self.assertIsNone(RETIRED.search(text), (r.key, row_id))
                self.assertNotIn("Nothing on file", text, (r.key, row_id))
                self.assertNotIn("not checked", text.lower(), (r.key, row_id))     # the site does not list what it did not read
                tags = n.find("div", cls="rh")[0].find("span", cls="st")
                # an estimate where there is one; sunlight push has none, so it claims no state at all
                self.assertEqual([x.text() for x in tags], [] if row_id == "push" else ["Estimated"], (r.key, row_id))
            # the summary is the surface: an unchecked row is an estimate, with the estimate's mark, as is the mass
            # that rests on it. The source not checked is the entry's to name, below.
            s = self.summary(r.key)
            for name, row_id in (("Diameter", "size"), ("Spin", "spin"), ("Composition", "surface")):
                if r.rows[row_id].state == "unchecked":
                    self.assertEqual(s[name][2].text(), "Estimated", (r.key, name))
                    self.assertEqual([sorted(g.classes) for g in s[name][2].find("i")], [["g", "g-prior"]])
            if r.rows["size"].state == "unchecked" and "Mass" in s:
                self.assertEqual(s["Mass"][2].text(), "Estimated", r.key)
        self.assertGreaterEqual(seen, 6)

    def test_an_estimate_never_reads_as_a_measurement(self):
        """Measured is said, and its glowing outline drawn, only for a row a source gives a value for."""
        for r in sample.RECORDS:
            s = self.summary(r.key)
            for name, row_id in (("Diameter", "size"), ("Spin", "spin"), ("Composition", "surface")):
                state = r.rows[row_id].state
                cell = s[name][2]
                if state in ("prior", "unchecked"):
                    self.assertNotIn("Measured", cell.text(), (r.key, name))
                    self.assertEqual(cell.find("i", cls="g-measured"), [], (r.key, name))
                elif state == "measured" and row_id == "surface" and not any(f.used and f.label == "class" for f in r.rows["surface"].facts):
                    # a reflectivity alone gives no class: the class is estimated, or, with no brightness, not given
                    self.assertEqual(cell.text(), "" if s[name][0].text() == "Not classified" else "Estimated", (r.key, name))
                    self.assertEqual(cell.find("i", cls="g-measured"), [], (r.key, name))
                elif state == "measured":
                    self.assertEqual(cell.text(), "Measured", (r.key, name))
            for row_id, n in self.rows(r.key).items():
                if r.rows[row_id].state in ("prior", "unchecked"):
                    self.assertEqual(n.find("i", cls="g-measured"), [], (r.key, row_id))
            # the rock's glow is the measured row's alone
            fig = self.entry(r.key).find("figure")[0]
            self.assertEqual(bool(fig.find("polygon", cls="halo")), r.rows["size"].state == "measured", r.key)

    def test_the_figure_never_says_not_measured_of_an_unchecked_row(self):
        """The rock heads the summary. What it gives a screen reader follows the same rule as a row: an estimate,
        never "not measured", and no word of the source that could not be checked."""
        seen = 0
        for r in sample.RECORDS:
            (figure,) = self.entry(r.key).find("figure")
            said = everything_in(figure)
            unchecked = {row_id: r.rows[row_id].unchecked for row_id in ("size", "spin")
                         if r.rows[row_id].state == "unchecked"}
            for row_id, ids in unchecked.items():
                seen += 1
                self.assertIsNone(SAYS_NOT_MEASURED[row_id].search(said), (r.key, said))
                said_here = figure.find("svg")[0].attrs["aria-label"]
                self.assertNotIn("not checked", said_here, r.key)
                if row_id == "size":
                    self.assertIn(f"diameter estimated, median", said_here, r.key)
                else:
                    self.assertIn("spin period estimated", said_here, r.key)
            if "size" in unchecked:
                # an estimate's line: the same half-bright outline as any estimate, never dashed like a bound
                self.assertIn("s-prior", figure.classes)
                self.assertEqual(len(figure.find("polygon", cls="s-prior")), 1)
        self.assertGreaterEqual(seen, 3)
        # a row that was checked and holds nothing still says so
        self.assertIn("diameter estimated", self.entry("s0000001").find("svg")[0].attrs["aria-label"])
        self.assertIn("not turning: no spin period on file", self.entry("s0000008").find("svg")[0].attrs["aria-label"])
        # the check itself: it would catch the words it is there to catch
        self.assertIsNotNone(SAYS_NOT_MEASURED["spin"].search("not turning: no spin period on file"))
        self.assertIsNotNone(SAYS_NOT_MEASURED["size"].search("2099 QQ8, size not measured, typical outline"))

    def test_an_unchecked_source_is_not_shown(self):
        """The site does not list what it did not read: a row a source could not be checked for shows no line about
        it, and the ledger's sentences about that source are left out of the row's note, which keeps the rest."""
        rows = self.rows("s0000009")
        for row_id in ("size", "spin", "surface"):
            self.assertEqual(rows[row_id].find("p", cls="un"), [], row_id)
            self.assertEqual(rows[row_id].find("p", cls="note"), [], row_id)       # only the unchecked sentences were there
            self.assertNotIn("SsODNet", rows[row_id].text(), row_id)
        push = rows["push"]
        self.assertEqual(push.find("p", cls="note")[0].text(),
                         "JPL's bulk values are rounded to two figures and carry no force law.")
        for r in sample.RECORDS:
            for row_id, n in self.rows(r.key).items():
                self.assertEqual(n.find("p", cls="un"), [], (r.key, row_id))
                self.assertNotIn("not checked", n.text().lower(), (r.key, row_id))

    def test_unchecked_reasons(self):
        row = {"unchecked": ["ssodnet"], "note": "No fitted value reaches 3 sigma. No SsODNet card has been fetched."}
        self.assertEqual(t.unchecked_reasons(row), (["no card fetched"], "No fitted value reaches 3 sigma."))
        self.assertEqual(t.unchecked_reasons({"unchecked": ["a", "b"], "note": "Only one sentence."}),
                         (["", ""], "Only one sentence."))
        self.assertEqual(t.unchecked_reasons({"unchecked": ["a"], "note": None}), ([""], ""))

    def test_every_value_carries_its_unit(self):
        """A number carries its unit, in the value or, for a power of ten, in its label once."""
        checked = 0
        for r in sample.RECORDS:
            for row_id, row in r.rows.items():
                for f in row.facts:
                    f = dataclasses.asdict(f)
                    unit = t.UNITS.get(f["unit"], f["unit"])
                    if not t.is_num(f["value"]) or not unit:
                        continue
                    checked += 1
                    val, rng, extra = t._value(row_id, f)
                    k, shown = t.scale_for(row_id, f["label"], f["unit"], f["value"])
                    self.assertTrue(shown in val or shown in extra, (r.key, f["label"], val, extra))
                    if rng:
                        self.assertTrue(rng.endswith(" (±1σ)"), rng)
        self.assertGreater(checked, 20)
        val, rng, extra = t._value("push", {"label": "A2", "value": -2.9e-14, "lo": -2.919e-14, "hi": -2.881e-14, "unit": "au/d^2"})
        self.assertEqual((val, rng, extra), ("−2.9", "−2.919 to −2.881 (±1σ)", "10⁻¹⁴ au/d²"))
        page = self.rows("s0000001")["push"].text()
        self.assertIn("Drift, A2, 10⁻¹³ au/d²", page)
        self.assertIn("≤ 2.1", page)                     # a bound, written with its sign

    def test_lightcurve_database_values_print_like_any_other(self):
        # D: the only period is in the lightcurve database: printed, with its grade, and the rock turns at it
        d = self.pages["a/s0000004.html"]
        spin = self.rows("s0000004")["spin"].text()
        self.assertIn("5.432", spin)
        self.assertIn("2+", spin)
        self.assertIn(sample.SOURCES["lcdb"].name, spin)
        self.assertIn("animation-duration", d)
        # E: its value differs from JPL's: both print, each under its own source
        e = self.rows("s0000005")["spin"].text()
        self.assertIn("4.297 h", e)
        self.assertIn("4.29 h", e)
        # B: graded unreliable there: the period prints with its grade, and the row stays estimated
        b = self.rows("s0000002")["spin"].text()
        self.assertIn("grade 1+, unreliable", b)
        self.assertNotIn("Not shown", d + self.pages["a/s0000002.html"])

    def test_every_fact_names_its_source_and_a_shared_source_is_printed_once(self):
        for r in sample.RECORDS:
            for row_id, n in self.rows(r.key).items():
                facts = [dataclasses.asdict(f) for f in r.rows[row_id].facts]
                # every fact, from whichever source
                facts = [f for f in facts if f.get("label") not in t.HIDDEN_FACTS]
                tables = [tb for tb in n.find("table", cls="facts") if "est" not in tb.classes]
                lines = [tr for tb in tables for tr in tb.find("tr")]
                self.assertEqual(len(lines), len(facts), (r.key, row_id))
                for tb in tables:
                    trs = tb.find("tr")
                    after = [k for k in tb.parent.kids if isinstance(k, Node)]
                    nxt = after[after.index(tb) + 1] if after.index(tb) + 1 < len(after) else None
                    if nxt is not None and "srcline" in nxt.classes:
                        self.assertGreater(len(trs), 1)
                        self.assertTrue(all(tr.find("td", cls="s")[0].text() == "" for tr in trs))
                        self.assertEqual(len(nxt.find("a")), 1)
                    else:
                        for tr in trs:
                            self.assertEqual(len(tr.find("td", cls="s")[0].find("a")), 1, (r.key, row_id))

    def test_labels_and_grades_are_words(self):
        rows = self.rows("s0000009")
        labels = lambda n: [th.text() for th in n.find("th")]
        self.assertIn("Observed over", labels(rows["tracking"]))
        self.assertIn("Orbit condition code", labels(rows["tracking"]))   # the full term, not "orbit code"
        self.assertNotRegex(rows["tracking"].text(), r"[Oo]rbit code")
        self.assertEqual(labels(rows["push"])[0].split(",")[0], "Radiation pressure")
        self.assertEqual(labels(rows["push"])[1].split(",")[0], "Yarkovsky drift")
        self.assertEqual(labels(rows["size"])[0], "Absolute magnitude (H)")
        self.assertEqual(labels(rows["reach"])[0], "Δv, cheapest round trip")
        self.assertEqual(labels(rows["surface"])[0], "Reflectivity, estimated")
        # an upstream tag is printed in words
        self.assertIn("spacecraft", self.rows("s0000005")["size"].text())
        self.assertNotIn("SPACE", self.pages["a/s0000005.html"])
        self.assertEqual(t.label("spin", "period"), "spin period")
        # how a value was found, in words: no catalogue code, no scheme name, no period type (docs/design.md section 7)
        for tag, words in (("SPACE", "spacecraft"), ("NEATM", "thermal model"), ("TPM", "thermophysical model"),
                           ("Astrometry(O+R)", "fit to optical and radar positions"), ("Astrometry(O)", "fit to optical positions"),
                           ("Computed", "computed from other values"), ("Yarkovsky+SRP", "from drift and radiation pressure"),
                           ("Mahlke Spec VISNIR", "class from a visible and near-infrared spectrum"),
                           ("Bus-DeMeo Phot VIS", "class from visible colours"),
                           ("SMASSII", "from a visible spectrum"), ("thermal model, one band", "thermal model, one band"),
                           ("sidereal, SPACE", "spacecraft"), ("SAGE+Radar-3D", "shape model, radar shape model"),
                           ("thermal model, signal-to-noise 191.064", "thermal model, signal-to-noise 191"),
                           ("Phot five bands, X-complex", "from colours: five bands, X-complex")):
            self.assertEqual(t.grade("surface", tag), words)
        self.assertEqual(t.fact_note("synodic, LC"), "lightcurve")
        self.assertEqual(t.fact_note("sidereal, LCI"), "lightcurve inversion")
        self.assertEqual(t.grade("spin", "2-"), "grade 2−")
        self.assertEqual(t.grade("spin", None), "")

    def test_parentheses_are_conventional(self):
        """docs/design.md section 6: conventional parentheses everywhere. B612's own look square, so the font is
        used without them and the fallback draws them (the @font-face's unicode-range leaves out U+0028-0029)."""
        self.assertEqual(t.plain("Lee+2022 (2022A&A...661L...3L)"), "Lee+2022 (2022A&A...661L...3L)")
        self.assertEqual(t.source_name({"x": {"name": "Asteroid Lightcurve Database (LCDB)"}}, "x"),
                         "Asteroid Lightcurve Database (LCDB)")
        self.assertEqual(t.short_name({"x": {"name": "Asteroid Lightcurve Database (LCDB)"}}, "x"), "LCDB")
        self.assertIn("(±1σ)", self.rows("s0000002")["size"].text())
        self.assertIn("Absolute magnitude (H)", self.rows("s0000009")["size"].text())

    def test_a_fact_prints_the_ledgers_word_on_it(self):
        f = {"label": "A2", "value": -4.5e-14, "lo": None, "hi": None, "unit": "au/d^2", "kind": "value",
             "source": "jpl-sbdb", "ref": None, "quality": None, "used": True, "note": "signal-to-noise 191"}
        line = parse(t.facts_table("push", [f], srcs())).root
        self.assertEqual(line.find("td", cls="q")[0].text(), "signal-to-noise 191")
        self.assertEqual(parse(t.facts_table("push", [dict(f, note=None)], srcs())).root.find("td", cls="q")[0].text(), "")

    def test_rock(self):
        a = self.entry("s0000001").find("figure", cls="rockfig")[0]
        (g,) = a.find("g", cls="turn")
        self.assertEqual(g.attrs["style"], "animation-duration:92.52s")   # nothing capped
        self.assertEqual(len(g.find("polygon")), 3)                       # the size range as nested outlines
        self.assertEqual([sorted(p.classes) for p in g.find("polygon")], [["edge"], ["mid", "s-prior"], ["edge", "in"]])
        # the caption says what the outlines are; the summary beside it gives the figures
        self.assertEqual(a.find("figcaption")[0].text(), "Outlines: median estimate, and 90% range")
        self.assertEqual(len(a.find("g", cls="scale")), 1)
        # the glow means measured: a halo under the line of a measured size, and nowhere else
        measured = self.entry("s0000007").find("figure")[0]
        self.assertEqual([sorted(p.classes) for p in measured.find("polygon")],
                         [["halo"], ["edge"], ["mid", "s-measured"], ["edge", "in"]])
        self.assertEqual(measured.find("figcaption")[0].text(), "Outlines: measured, and ±1σ")
        for r in sample.RECORDS:
            fig = self.entry(r.key).find("figure")[0]
            self.assertEqual(bool(fig.find("polygon", cls="halo")), "s-measured" in fig.classes, r.key)
        limit = self.entry("s0000003").find("figure")[0].find("polygon")
        self.assertEqual([sorted(p.classes) for p in limit], [["mid", "s-limit"]])
        self.assertEqual(self.entry("s0000005").find("g", cls="turn")[0].attrs["style"], "animation-duration:15470s")
        # no usable period, no animation: graded too low, sources disagree, held back, only a bound, not checked
        for key, why in (("s0000002", "no spin period good enough to use"), ("s0000003", "sources disagree on the spin period"),
                         ("s0000008", "no spin period on file"),
                         ("s0000009", "spin period estimated")):
            fig = self.entry(key).find("figure")[0]
            self.assertEqual(fig.find("g", cls="turn"), [], key)
            self.assertIn(f"not turning: {why}", fig.find("svg")[0].attrs["aria-label"], key)
        # nothing to draw without a size
        none = self.entry("s0000006")
        self.assertEqual(none.find("figure")[0].find("svg"), [])
        self.assertEqual(none.find("figure")[0].text(), "No brightness on file, so no outline")

    def test_a_narrow_range_is_one_outline(self):
        # E: 484 to 496 m. Three outlines 2 px apart read as one bevelled line, so one is drawn
        # and the caption carries the range.
        e = self.entry("s0000005").find("figure")[0]
        self.assertEqual([sorted(p.classes) for p in e.find("polygon")], [["halo"], ["mid", "s-measured"]])
        self.assertEqual(e.find("figcaption")[0].text(), "Outline: measured")
        self.assertEqual(self.summary("s0000005")["Diameter"][1].text(), "484–496 m (±1σ), SsODNet")
        wide = dict(dataclasses.asdict(sample.RECORDS[6]))
        for lo, hi, outlines in ((7.9, 9.8, 2), (7.0, 8.75, 4)):         # either side of a ratio of 1.25, with the halo
            wide["rows"]["size"]["facts"][0].update(lo=lo, hi=hi)
            self.assertEqual(t.rock(wide, srcs()).count("<polygon"), outlines, (lo, hi))

    def test_rock_is_to_scale(self):
        # The scale bar's printed length over its drawn length gives metres per unit. The middle outline
        # is the field's outline for this key at half the size (8 m).
        fig = self.entry("s0000007").find("figure")[0]
        (scale,) = fig.find("g", cls="scale")
        metres = float(scale.find("text")[0].text().split(" ")[0])
        drawn = float(re.search(r"h([\d.]+)", scale.find("path")[0].attrs["d"])[1])
        mid = fig.find("polygon", cls="mid")[0]
        pts = [tuple(map(float, xy.split(","))) for xy in mid.attrs["points"].split()]
        want = [(x * 4.0 * drawn / metres, y * 4.0 * drawn / metres) for x, y in t.shape("s0000007")]
        self.assertEqual(len(pts), len(want))
        for (x, y), (wx, wy) in zip(pts, want):
            self.assertAlmostEqual(x, wx, delta=0.1)
            self.assertAlmostEqual(y, wy, delta=0.1)
        # as in the field, no point of an outline lies further out than half the size
        self.assertLessEqual(max((x * x + y * y) ** 0.5 for x, y in t.shape("s0000007")), 1.0)
        self.assertLessEqual(max(abs(c) for xy in pts for c in xy), t.ROCK_BOX / 2)

    def test_shape_is_fixed_by_key(self):
        self.assertEqual(t.shape("k1"), t.shape("k1"))
        self.assertEqual(len({tuple(t.shape(f"k{i}")) for i in range(40)}), 40)   # the turn differs even where the outline repeats
        for key in ("k1", "k2", "s0000001"):
            pts = t.shape(key)
            self.assertEqual(len(pts), 12)
            radii = [(x * x + y * y) ** 0.5 for x, y in pts]
            self.assertLessEqual(max(radii), 1.0 + 1e-9)
            self.assertGreater(min(radii), 0.4)
        # the site's mark is one of the field's rocks, chosen by a rule, not drawn by hand
        self.assertTrue(t.MARK_KEY.startswith(t.SITE))
        self.assertIn(t._points(t.shape(t.MARK_KEY), 9.5 / max((x * x + y * y) ** 0.5 for x, y in t.shape(t.MARK_KEY))),
                      t.rock_mark())

    def test_an_estimate_leads_with_its_range(self):
        size = self.rows("s0000001")["size"]
        (line,) = size.find("tr", cls="pr")
        self.assertEqual(line.find("th")[0].text(), "Diameter, estimated")
        self.assertEqual(line.find("td", cls="v")[0].text(), "3.1–13 m")     # the range is the value
        self.assertEqual(line.find("td", cls="r")[0].text(), "90% range")    # and it says what range it is
        self.assertNotIn("6.2", size.text())                                       # no single figure beside it
        surface = self.rows("s0000008")["surface"].find("tr", cls="pr")[0]
        self.assertEqual((surface.find("th")[0].text(), surface.find("td", cls="v")[0].text()),
                         ("Reflectivity, estimated", "5.0–45%"))       # two significant figures each end
        self.assertEqual(surface.find("td", cls="r")[0].text(), "90% range")
        # the shares and the spin's chances are tables, with the chances as percentages
        spin = self.rows("s0000009")["spin"].find("table", cls="odds")[0]
        self.assertEqual([[c.text() for c in tr.kids if isinstance(c, Node)] for tr in spin.find("tbody")[0].find("tr")],
                         [["2.2 h", "94%"], ["1 h", "94%"], ["10 min", "93%"]])
        shares = self.rows("s0000009")["surface"].find("table", cls="shares")[0]
        self.assertEqual([tr.find("td")[0].text() for tr in shares.find("tbody")[0].find("tr")], ["52%", "19%", "17%", "12%"])
        # and its scale draws the band, the middle as a tick, no point
        (gauge,) = size.find("div", cls="gauge")
        self.assertEqual((len(gauge.find("i", cls="est")), len(gauge.find("i", cls="pt"))), (1, 0))

    def test_a_reflectivity_implied_by_a_measured_size_says_so(self):
        # G: the size is measured, so the reflectivity drawn for it follows from that size and H.
        line = self.rows("s0000007")["surface"].find("tr", cls="pr")[0]
        self.assertEqual(line.find("td", cls="v")[0].text(), "30–140%")
        self.assertEqual(line.find("td", cls="r")[0].text(), "90% range, from its diameter and H")
        self.assertIn("over 100% is impossible", line.find("td", cls="q")[0].text())
        # the population's reflectivity carries no such flag
        self.assertEqual(self.rows("s0000008")["surface"].find("tr", cls="pr")[0].find("td", cls="q")[0].text(), "")

    def test_scales_draw_the_mission_thresholds_from_the_method(self):
        m = method.load()
        preset = {(mid, g["id"]): g["preset"] for mid in m.missions["order"] for g in m.missions[mid]["gates"]}
        size = self.rows("s0000001")["size"].find("div", cls="gauge")[0]
        self.assertEqual([g.text() for g in size.find("i", cls="gate")],
                         [f"{t.num(preset[('capture', 'size')])} m: asteroid capture",
                          f"{t.num(preset[('surface', 'size')])} m: surface mining"])
        spin = self.rows("s0000001")["spin"].find("div", cls="gauge")[0]
        self.assertEqual([g.text() for g in spin.find("i", cls="gate")], [f"{t.num(preset[('surface', 'spin')])} h: surface mining"])
        # both missions draw the orbit code at the same line: it is drawn once, by its own name
        track = self.rows("s0000001")["tracking"].find("div", cls="gauge")[0]
        self.assertEqual([g.text() for g in track.find("i", cls="gate")], [t.condition(m.missions["surface"]["gates"][0]["label"])])
        self.assertEqual(t.gate_lines(None), {})

    def test_prior_and_conflict_and_sources(self):
        self.assertEqual(len(self.rows("s0000004")["size"].find("i", cls="est")), 1)    # unchecked: typical range still drawn
        self.assertIn("factor of 100", self.rows("s0000003")["spin"].find("p", cls="conflict")[0].text())
        self.assertEqual(len(self.rows("s0000003")["spin"].find("i", cls="pt")), 2)   # both periods on the scale
        limit = self.rows("s0000008")["spin"]
        self.assertIn("≥ 4 h", limit.text())
        self.assertTrue(limit.find("i", cls="lim"))
        for r in sample.RECORDS:
            main = self.entry(r.key)
            listed = {tr.attrs["id"].removeprefix("src-") for tr in main.find("tr") if tr.attrs.get("id", "").startswith("src-")}
            for a in main.find("a"):
                if a.attrs["href"].startswith("#src-"):
                    self.assertIn(a.attrs["href"][5:], listed, r.key)
            for sid in listed:
                s = sample.SOURCES[sid]
                text = main.find("tr", id=f"src-{sid}")[0].text()
                self.assertIn(s.edition, text)
                self.assertNotIn(s.citation, text)              # citations are on Method, once
            # a source the record never reached for any row says so
            for sid in listed - set(r.sources):
                if any(sid in row.unchecked for row in r.rows.values()):
                    self.assertIn("Not checked", main.find("tr", id=f"src-{sid}")[0].text())
        # Method cites every source
        method = self.pages["method.html"]
        for s in sample.SOURCES.values():
            self.assertIn(s.citation, html.unescape(method))

    def test_a_source_fetched_over_several_days_says_so(self):
        one = {"retrieved": "2026-11-21"}
        self.assertEqual(t.fetched(one), "<time>2026-11-21</time>")
        want = "<time>2026-11-21</time> to <time>2026-11-25</time>"
        self.assertEqual(t.fetched({"retrieved": "2026-11-25", "retrieved_from": "2026-11-21"}), want)
        self.assertEqual(t.fetched({"retrieved": "2026-11-21", "retrieved_from": "2026-11-21"}), t.fetched(one))
        self.assertEqual(t.fetched({"retrieved": None}), "")
        s = {"ssodnet": dict(srcs()["ssodnet"], retrieved="2026-11-25", retrieved_from="2026-11-21")}
        self.assertIn(want, t.source_row("ssodnet", s))

    def test_blocks(self):
        a = self.entry("s0000001")
        text = a.text()
        for words in ("Finding it again", "Reaching it", "Working on it", "Finding anything in it", "Bringing any back",
                      "Prices: list prices of 2026-11-20", "Counting the zeros, three in four hold under $310 thousand of it."):
            self.assertIn(words, text)
        rungs = a.find("ol", cls="ladder")[0].find("li")
        self.assertEqual([li.attrs["data-status"] for li in rungs], [r["status"] for r in self.by_key["s0000001"].ladder])
        # a step carries no state mark: it is not a value, and its sentence says what it rests on
        self.assertEqual([li.find("span", cls="st") for li in rungs], [[]] * len(rungs))
        self.assertIn("No estimate", self.entry("s0000006").find("section", id="value")[0].text())
        # the mass is the summary's to say, once
        self.assertEqual(a.text().count("28–2,300"), 1)
        statuses = {m.attrs["data-status"] for r in sample.RECORDS for m in self.entry(r.key).find("div", cls="mission")}
        self.assertEqual(statuses, {"pass", "fail", "untested"})
        # with no sentences from the pipeline the chance of nothing comes first, and no single dollar figure
        b = self.entry("s0000002").find("section", id="value")[0].text()
        self.assertLess(b.index("Chance of no separable metal"), b.index("That metal at list prices"))
        self.assertIn("$20 million to $2.4 billion", b)
        # a mass range that crosses a million: "to", each end in its own scale
        self.assertIn("71,000 t to 3.6 million t", self.entry("s0000008").text())

    def test_the_records_sentences_go_to_the_block_they_are_about(self):
        """The chance of nothing first, in the record's own sentences; no grid of a hundred cells, whose shades
        would give brightness a second meaning (docs/design.md section 4)."""
        val = {"metal": {"p_nothing_lo": 0.3665, "p_nothing_hi": 0.427}, "iron_rich": {"p_lo": 0.01, "p_hi": 0.06},
               "water": {"p_nothing_lo": 0.9465, "p_nothing_hi": 0.965}}
        rec = dict(dataclasses.asdict(sample.RECORDS[0]))
        rec["value"] = dict(rec["value"], **val, statement_ids=["metal_none", "metal_under", "water_none", "metal_cap"])
        block = parse(t.value(rec)).root
        self.assertEqual(block.find("div", cls="units"), [])
        heads = [h.text() for h in block.find("h3")]
        self.assertEqual(heads, ["Platinum-group metal, in metal grains", "Water, bound in minerals"])
        said = [[li.text() for li in ul.find("li")] for ul in block.find("ul", cls="stm")]
        self.assertEqual(said[1], [rec["value"]["statements"][2]])         # sentences go to the block they are about
        self.assertNotIn("mean", t.value(rec).lower())

    def test_price_tables_are_the_records_own_table(self):
        """value.table is printed as it stands: its cells counted in 100, its rows and notes; no figure typed here."""
        table = {"metal": {"cells": [{"id": "none", "label": "None", "n": 37}, {"id": "none_or_some", "label": "None or some", "n": 6},
                                     {"id": "some", "label": "Some", "n": 51}, {"id": "iron_rich_or_not", "label": "Iron-rich or not", "n": 5},
                                     {"id": "iron_rich", "label": "Iron-rich", "n": 1}],
                           "rows": [{"id": "none", "label": "Hold none", "of100": "37 to 43", "kg": None, "usd": None},
                                    {"id": "under_q75", "label": "3 in 4 hold under", "of100": None, "kg": "400 kg", "usd": "$26 million"}]},
                 "water": {"cells": [{"id": "none", "label": "None", "n": 100}],
                           "rows": [{"id": "none", "label": "Hold none", "of100": "all 100", "tonnes": None}]},
                 "notes": ["Dollars count each metal only up to a tenth of a year's world mine supply."]}
        rec = dict(dataclasses.asdict(sample.RECORDS[0]))
        rec["value"] = dict(rec["value"], table=table, basis="USGS list prices")
        block = parse(t.value(rec)).root
        self.assertEqual(block.find("div", cls="units"), [])
        metal, water = block.find("table", cls="vt")
        # the unit in the header: dollars there, not in the cells; a figure the record carries only as text keeps its own
        self.assertEqual([th.text() for th in metal.find("thead")[0].find("th")], ["Holds", "Of 100", "Metal", "At list price ($)"])
        self.assertEqual([[c.text() for c in tr.kids if isinstance(c, Node) and c.tag in ("th", "td")] for tr in metal.find("tbody")[0].find("tr")],
                         [["Hold none", "37 to 43", "", ""], ["3 in 4 hold under", "", "400 kg", "26 million"]])
        # a column with nothing in it is left out
        self.assertEqual([c.text() for c in water.find("tbody")[0].find("td")], ["all 100"])
        # with the amounts as numbers, one unit for the column, in its header
        rows = [dict(table["metal"]["rows"][0], kg_n=None), dict(table["metal"]["rows"][1], kg_n=[400.0, 400.0]),
                {"id": "under_q95", "label": "Under", "of100": "95", "kg": "4 t", "usd": "$240 million", "kg_n": [4000.0, 4000.0]}]
        cells = parse(t._vtable("metal", rows)).root
        self.assertEqual([th.text() for th in cells.find("th") if th.attrs.get("scope") == "col"],
                         ["Holds", "Of 100", "Metal (kg)", "At list price ($)"])
        self.assertEqual([td.text() for td in cells.find("td")][4:], ["400", "26 million", "95", "4,000", "240 million"])
        notes = [p.text() for p in block.find("div", cls="foot-notes")[0].find("p")]
        self.assertEqual(notes, [table["notes"][0], "Prices: USGS list prices"])
        self.assertEqual(block.find("ul", cls="stm"), [])               # the table replaces the sentences
        # a returned sample replaces the class odds: the record's sentences, no table
        rec["value"] = dict(rec["value"], sample={"mission": "OSIRIS-REx"})
        self.assertEqual(parse(t.value(rec)).root.find("table", cls="vt"), [])

    def test_the_last_rung_prints_its_two_amounts(self):
        parts = [{"id": "grams", "label": "Grams", "word": "done", "text": "done three times, by space agencies."},
                 {"id": "more_than_grams", "label": "Kilograms or tonnes", "word": "proposed", "text": "proposed, never built."}]
        rung = {"rung": "brought_back", "status": "measured", "text": "Grams: done three times, by space agencies. "
                "Kilograms or tonnes: proposed, never built.", "parts": parts}
        li = parse(t.ladder([rung])).root.find("li")[0]
        rows = [[c.text() for c in tr.kids if isinstance(c, Node) and c.tag in ("th", "td")] for tr in li.find("tbody")[0].find("tr")]
        self.assertEqual(rows, [["Grams", "Done three times, by space agencies."], ["Kilograms or tonnes", "Proposed, never built."]])
        self.assertEqual(li.find("p"), [])                              # said once, not again as a sentence

    def test_an_untested_chance_is_never_printed_as_certain(self):
        i = self.entry("s0000009")
        said = [m.find("p", cls="verdict")[0].text() for m in i.find("div", cls="mission")]
        self.assertEqual(said, ["Viability <1% Estimated", "Viability >99% Estimated"])
        cells = [td for td in i.find("div", cls="mission")[0].find("td") if td.attrs.get("data-l") == "Met"]
        # measured, then 0 of 2,000 and 10 of 2,000: a chance carries the estimated mark, and says so to a screen reader
        self.assertEqual([td.text() for td in cells], ["Yes", "estimated, <1%", "estimated, 1%"])
        self.assertEqual([len(td.find("i", cls="g-prior")) for td in cells], [0, 1, 1])
        # a condition resting on a row a source could not be checked for is estimated, as any other
        basis = [td.text() for td in i.find("div", cls="mission")[0].find("td") if td.attrs.get("data-l") == "Basis"]
        self.assertEqual(basis, ["measured", "estimated", "estimated"])
        for r in sample.RECORDS:
            main = self.entry(r.key)
            said = [td.text() for td in main.find("td", cls="num") if td.parent.parent.parent.tag == "table"
                    and "gates" in td.parent.parent.parent.classes]
            said += [b.text() for b in main.find("p", cls="verdict")] + [td.text() for td in main.find("td", cls="v")]
            for x in said:
                self.assertNotRegex(x, r"^(0|100)%", r.key)

    def test_what_would_settle_it(self):
        # an observation that names its gate: a label and a value each, no sentence
        a = self.entry("s0000001").find("section", id="settle")[0]
        kv = a.find("dl")[0]
        pairs = dict(zip([dt.text() for dt in kv.find("dt")], [dd.text() for dd in kv.find("dd")]))
        self.assertEqual(pairs["Observation"], observation("size"))
        self.assertEqual(pairs["Decides"], "Diameter ≤ 10 m, for asteroid capture")     # its chance is under Missions, once
        self.assertEqual(pairs["Telescope"], "2 m telescope, or radar at the close pass")
        self.assertNotIn("2027-02-10", a.text())                 # when it can be observed is the tracking row's to say
        # nothing ranked: the summary gives the reason in a few words, and no section repeats it
        said = lambda key: self.next_observation(key)[1].text()
        for key, why in (("s0000005", "viability rests on measurements for every mission type"), ("s0000006", "orbit not good enough to find it again"),
                         ("s0000009", "no single observation would change a viability")):
            self.assertEqual(said(key), why)
            self.assertEqual(self.entry(key).find("section", id="settle"), [], key)
        both = dataclasses.asdict(sample.RECORDS[4])
        both["missions"]["surface"]["status"] = "fail"
        self.assertEqual(t.nothing_ranked(both), "viability rests on measurements for every mission type")
        gone = dict(dataclasses.asdict(sample.RECORDS[5]), gone={"date": "2099-02-15", "text": "It hit.", "evidence": "x"})
        self.assertEqual(t.nothing_ranked(gone), "it no longer exists")
        # and nothing on its entry treats it as still there: no turning rock, no estimate of what is in it
        was = dataclasses.asdict(next(r for r in sample.RECORDS if t.period_of(dataclasses.asdict(r), srcs())[0]))
        self.assertIn('class="turn"', t.rock(was, srcs()))
        self.assertNotIn("No estimate", t.value(was))
        was["gone"] = gone["gone"]
        self.assertNotIn('class="turn"', t.rock(was, srcs()))
        self.assertIn("not turning: it no longer exists", t.rock(was, srcs()))
        self.assertEqual(t.value(was), '<p class="none">No estimate: it no longer exists</p>')
        # its missions fail on one plain condition, and the reason is said once, in the summary's Gone row
        was["missions"] = {mid: {"status": "fail", "p": 0.0, "gates": [{"id": "findable", "label": "Orbit condition code ≤ 5",
                                                                         "status": "fail", "p": None, "basis": "measured",
                                                                         "text": "It hit."}]} for mid in ("surface", "capture")}
        block = parse(t.missions(was)).root
        self.assertEqual([th.text() for th in block.find("th") if th.attrs.get("scope") == "row"], ["Still exists"] * 2)
        self.assertNotIn("It hit.", block.text())

    def test_an_observation_names_no_source_it_did_not_read(self):
        rec = dataclasses.asdict(sample.RECORDS[0])
        rec["observe"]["unchecked"] = ["ssodnet"]
        block = parse(t.observe(rec, {"size": "Size or reflectivity measurement"}, srcs())).root
        self.assertNotIn("Not checked", [dt.text() for dt in block.find("dt")])
        page = parse(gen.observe_page([rec], srcs(), sample.ASSETS, sample.DATA_DATE, sample.METHOD,
                                      {"size": "Size or reflectivity measurement"})).root
        self.assertEqual(page.find("td", cls="chk"), [])
        self.assertNotIn("not checked", page.text().lower())

    def test_entry_size(self):
        sizes = {r.designation: len(self.pages[f"a/{r.key}.html"].encode()) for r in sample.RECORDS}
        print(f"\nentry pages: {min(sizes.values()):,} to {max(sizes.values()):,} bytes; "
              f"mean {sum(sizes.values()) // len(sizes):,}")
        self.assertLess(max(sizes.values()), 40_000)

    # ---- the observe list, the record, the method

    def test_observe_list(self):
        root = self.trees["list/observe.html"].root
        rows = [tr for tr in root.find("tbody")[0].find("tr") if "tier" not in tr.classes]
        want = [r.designation for r in observe.ranked([r for r in sample.RECORDS if r.observe])]
        self.assertEqual(sorted(want), ["2099 AA37", "2099 HT", "2099 NJ", "2099 OB5"])
        self.assertEqual([tr.find("a")[0].text() for tr in rows], want)
        self.assertEqual([tr.find("td")[0].text() for tr in rows], ["1", "2", "3", "4"])
        # the columns are named by position: style.css labels each on a phone
        cols = gen.OBSERVE_COLS
        self.assertEqual([th.text() for th in root.find("thead")[0].find("th")], list(cols))
        for i, c in enumerate(cols[2:], 3):         # the phone names each column by position, in the same words
            self.assertIn(f'.ltbl.obs td:nth-child({i})::before {{ content: "{c}"; }}', CSS)
        cells = {tr.find("a")[0].text(): dict(zip(cols, (td.text() for td in tr.find("td")))) for tr in rows}
        first = cells["2099 HT"]
        self.assertEqual((first["Window opens"], first["Window closes"], first["Peak brightness (mag)"]),
                         ("2027-02-20", "2027-04-11", "17.5"))
        self.assertEqual(first["Telescope"], "Small telescope, a few nights")
        self.assertEqual(first["Δv (km/s)"], "4.580")                   # to the metre per second, as everywhere
        self.assertEqual(cells["2099 NJ"]["Window opens"], "none listed")  # a missing value is its state, never blank
        # each row says what to measure, for which mission, and the condition the result is compared with;
        # the only heading rows are the window kinds
        self.assertEqual([tr for tr in root.find("tbody")[0].find("tr") if "run" in tr.classes], [])
        said = [(c["Measure"], c["Mission type"], c["Condition"]) for c in cells.values()]
        self.assertIn(("Diameter", "Asteroid capture", "≤ 10 m"), said)
        for measure, mission, cond in said:
            self.assertTrue(measure and mission and cond)
            self.assertNotIn(mission.lower(), cond.lower())     # the mission has its own column
        # the list is in the method's order and has no script: its headings are plain
        self.assertEqual(root.find("thead")[0].find("button"), [])
        self.assertEqual(root.find("script"), [])
        # no sentence above the table: the count and each group's, each a link to its group; the Field's Diameter key
        lead = root.find("p", cls="olead")[0]
        self.assertTrue(" ".join(lead.text(gap=" ").split()).startswith("4 asteroids"), lead.text(gap=" "))
        self.assertTrue(all(a.attrs["href"].startswith("#g-") for a in lead.find("a")))
        self.assertEqual(root.find("dl", cls="lmeta"), [])
        self.assertIn("Estimated from brightness (90% range)", root.find("p", cls="okey")[0].text())
        # the order is the Rank header's hover note, not a sentence on the page
        self.assertTrue(root.find("thead")[0].find("dfn")[0].attrs.get("title", "").startswith("The groups in order"))
        # a window kind heads its rows, with its count
        recs = [dataclasses.replace(r, observe=dict(r.observe, tier="pointable")) if r.observe else r for r in sample.RECORDS]
        page = parse(gen.observe_page([dataclasses.asdict(r) for r in recs], srcs(), sample.ASSETS, sample.DATA_DATE,
                                      sample.METHOD)).root
        # each group is its own table, its heading above its column headers
        (tier,) = page.find("h2", cls="tier")
        self.assertEqual("".join(tier.text(gap=" ").split()), "Observable(4)")
        (group,) = page.find("section", cls="ogroup")
        self.assertEqual(group.attrs["id"], "g-pointable")
        self.assertEqual([k.tag for k in group.kids if not isinstance(k, str)], ["h2", "table"])
        # a group's name is defined where it is first met, the link above the tables, not again on its heading
        (link,) = page.find("p", cls="olead")[0].find("a")
        self.assertTrue(link.attrs.get("title", "").startswith("JPL lists a window"), link.attrs)
        self.assertEqual(tier.find("dfn"), [])
        # in a group with no window to point in, no telescope: the state, not the group heading again
        lost = [dataclasses.replace(r, observe=dict(r.observe, tier="none")) if r.observe else r for r in sample.RECORDS]
        page = parse(gen.observe_page([dataclasses.asdict(r) for r in lost], srcs(), sample.ASSETS, sample.DATA_DATE,
                                      sample.METHOD)).root
        tel = [td.text() for td in page.find("td", cls="tel")]
        self.assertEqual(set(tel), {"none listed"})

    def test_lists_print_the_entrys_diameter(self):
        """A list prints the diameter the entry shows, from whichever source, after its state mark."""
        def cell(r):        # the mark's state in words, as a reader that does not see it hears it, then the text
            root = parse(gen.size_cell(dataclasses.asdict(r), srcs())).root
            return ", ".join(x for x in ([g.attrs.get("aria-label") for g in root.find("i", cls="g")] + [root.text()]) if x)
        by = {r.designation: cell(r) for r in sample.RECORDS}
        self.assertEqual(by["2099 AA37"], "Measured, 65")                       # SsODNet's, as on the entry
        self.assertEqual(by["2099 RQ36"], "Measured, 490")
        self.assertEqual(by["2099 KY26"], "Measured, 8")
        self.assertEqual(by["2099 NJ"], "Measured, ≤ 200")                      # a bound is measured
        self.assertEqual(by["2099 OB5"], "Estimated, 3.1–13")                   # our own range: as on the entry
        self.assertEqual(by["2099 CW266"], "none: no brightness on file")
        for r in sample.RECORDS:
            own = t.size_of(dataclasses.asdict(r), srcs())
            if own and own["state"] != "prior":
                self.assertIn(t.num(own["mid"], 3), cell(r), r.designation)

    def test_observe_order_is_the_methods(self):
        """Equal gains are common (1,736 of 1,956 rows shared one). The order printed, and so each rank, is
        observe.ranked's, whatever method/v0_1/observe.toml [rank] says: the generator has no order of its own."""
        base = {r.key: r for r in sample.RECORDS}
        def with_gain(key, gain, start, dv):
            r = base[key]
            window = {"start": start, "end": "2030-01-01", "peak_mag": 20.0, "pointable": True, "as_of": sample.DATA_DATE}
            rows = dict(r.rows, reach=sample._reach(dv, 360))
            return dataclasses.replace(r, rows=rows, observe=dict(r.observe, gain=gain, window=window if start else None))
        recs = [with_gain("s0000008", 0.5, "2029-06-01", 4.0),      # the cheapest to reach, and the latest window
                with_gain("s0000001", 0.5, "2027-01-01", 9.0),
                with_gain("s0000003", 0.5, None, 5.0),
                with_gain("s0000002", 0.5, "2027-01-01", 6.0),
                base["s0000004"]]
        want = [r.designation for r in observe.ranked([r for r in recs if r.observe])]
        by_dv = [r.designation for r in sorted((r for r in recs if r.observe), key=lambda r: r.rows["reach"].facts[0].value)]
        self.assertNotEqual(want, by_dv)                             # the old tie-break would print another order
        self.assertEqual(want[0], "2099 OB5")                        # earliest window; the key breaks the tie with AA37
        with tempfile.TemporaryDirectory() as d:
            gen.write_site(recs, sample.SOURCES, d, sample.ASSETS)
            body = parse((Path(d) / "list" / "observe.html").read_text(encoding="utf-8")).root.find("tbody")[0]
            rows = [tr for tr in body.find("tr") if not tr.classes & {"tier", "run"}]
            self.assertEqual([tr.find("a")[0].text() for tr in rows], want)
            self.assertEqual([tr.find("td")[0].text() for tr in rows], ["1", "2", "3", "4"])

    def test_record(self):
        root = self.trees["record.html"].root
        rows = root.find("tbody")[0].find("tr")
        self.assertEqual(len(rows), len(sample.PREDICTIONS))
        text = [tr.text() for tr in rows]
        self.assertIn("not yet", text[0])
        self.assertIn("81%", text[0])
        self.assertIn("2027-02-20 to 2027-04-11", text[0])
        self.assertIn("open", [td.text() for td in rows[0].find("td")])
        self.assertIn("inside: 9 of 14", text[2])
        self.assertEqual(rows[0].find("a")[0].attrs["href"], "a/s0000008.html")
        meta = {dt.text(): dt.parent.find("dd")[0].text() for dt in root.find("dl", cls="lmeta")[0].find("dt")}
        self.assertEqual(meta, {"Predictions": "3", "Frozen": "2", "Settled": "1"})
        # the page says what it is, once, with its terms: frozen, and a miss listed like a hit
        (intro,) = root.find("p", cls="intro")
        self.assertIn("freeze each one, with a date, before the observation", intro.text())     # active: the site acts
        self.assertIn("a miss the same way as a hit.", intro.text())
        self.assertEqual([th.text() for th in root.find("thead")[0].find("th")],
                         ["Prediction", "Chance", "Frozen", "Settled by", "When", "Outcome"])

    def test_record_prints_a_family_of_rules_as_one_grid(self):
        preds = predictions.predictions()
        m = method.load()
        bands, classes, spins = m.priors["bands"]["ids"], m.priors["class"]["ids"], m.priors["spin"]["ids"]
        page = gen.record_page(preds, set(), sample.ASSETS, sample.DATA_DATE, sample.METHOD)
        tree = parse(page)
        self.assertEqual(tree.errors, [])
        root = tree.root
        meta = {dt.text(): dt.parent.find("dd")[0].text() for dt in root.find("main")[0].find("dl")[0].find("dt")}
        self.assertEqual(meta, {"Predictions": str(len(preds)), "Frozen": "0", "Settled": "0"})
        grids = root.find("table", cls="grid")
        self.assertEqual(len(grids), 3)                                   # class, spin and diameter by band
        for grid, columns in zip(grids, (classes, spins)):
            self.assertEqual(len(grid.find("tbody")[0].find("tr")), len(bands))
            heads = grid.find("thead")[0].find("tr")[-1].find("th")
            self.assertEqual(heads[0].text(), "H (mag)")                 # the rows' column is headed, with its unit
            self.assertIn("absolute magnitude", heads[0].find("abbr")[0].attrs["title"])
            self.assertEqual(len(heads), len(columns) + 1)
        self.assertEqual(grids[1].find("th", cls="over")[0].text(), "Spin period under")
        # label headings, not sentences; the statement once, as a line under it; each chance keeps its id as an anchor
        heads = [h.text() for h in root.find("h2")]
        self.assertLessEqual({"Class, by brightness", "Spin, by brightness", "Diameter, by brightness"}, set(heads))
        # diameter by band: one range a band, its chance said once, the unit in the column head and not the cells
        size = grids[2]
        self.assertEqual([th.text() for th in size.find("thead")[0].find("th")], ["H (mag)", "Diameter, 90% range (m)"])
        self.assertEqual(len(size.find("tbody")[0].find("tr")), len(bands))
        for td in size.find("td"):
            self.assertRegex(td.text(), r"^[\d.]+–[\d.]+$")
        self.assertEqual(root.find("i"), [])
        self.assertEqual(page.count("for a reachable asteroid that gets a class"), 1)
        ids = {n.attrs["id"] for n in root.walk() if "id" in n.attrs}
        self.assertLessEqual({p["id"] for p in preds}, ids)
        by_id = {p["id"]: p for p in preds}
        (cell,) = root.find("td", id=f"rule-class-{bands[2]}-S")
        self.assertTrue(cell.text().startswith(t.pct(by_id[f"rule-class-{bands[2]}-S"]["p"])))
        self.assertEqual(cell.parent.find("th")[0].text(), "22–24")
        # the class columns in the site's words; the letters are the hover note (docs/design.md section 3)
        stony = grids[0].find("thead")[0].find("tr")[-1].find("th")[1]
        self.assertEqual(stony.text(), "Stony")
        self.assertEqual(stony.find("abbr")[0].attrs["title"], "classes S and Q")
        self.assertEqual(grids[1].find("thead")[0].find("tr")[-1].find("th")[1].text(), "2.2 h")       # the symbol, as entries write it
        # the spread between surveys, in brackets after the chance
        self.assertRegex(cell.text(), r"^\d+% \(\d+–\d+%\)$")
        # what settles a family is said once, beside its grid; nothing says "not yet frozen" 51 times
        settles = next(p["settles"] for p in preds if p.get("group") == "class")
        self.assertEqual(page.count(t.esc(t.cap(settles))), 1)
        self.assertNotIn("not yet", page)
        self.assertNotIn(">open<", page)
        # the rest are one to a line: the single asteroids
        self.assertEqual(len(root.find("table", cls="flat")[0].find("tbody")[0].find("tr")),
                         len(preds) - len(bands) * (len(classes) + len(spins) + 1))
        # a family with a frozen member goes back to one line each, with the column that says so
        frozen = [dict(p, frozen="2026-12-01") if p["id"] == f"rule-class-{bands[0]}-S" else p for p in preds]
        again = parse(gen.record_page(frozen, set(), sample.ASSETS, sample.DATA_DATE, sample.METHOD)).root
        self.assertEqual(len(again.find("table", cls="grid")), 2)
        self.assertIn("Frozen", [th.text() for th in again.find("table", cls="flat")[0].find("th")])

    def test_method(self):
        root = self.trees["method.html"].root
        text = root.find("main")[0].text()
        self.assertIn(f"Version {sample.METHOD}", text)
        for sid, s in sample.SOURCES.items():
            row = root.find("tr", id=f"src-{sid}")[0].text()
            self.assertIn(t.source_name(srcs(), sid), row)
            self.assertIn(s.edition, row)
            self.assertIn(s.citation, row)
        for line in gen.NOT_CLAIMED:
            self.assertIn(line, text)
        self.assertIn("A dollar figure is always a range", text)
        self.assertNotIn("No water for a small reachable asteroid", text)
        # the marks, with the words every page uses: the record layer's three states, and no "not checked"
        (states,) = root.find("section", id="states")
        marks, verdicts = states.find("table")
        self.assertEqual([tag.text() for tag in marks.find("span", cls="st")], ["Measured", "Bound", "Estimated"])
        self.assertNotIn("not checked", text.lower())
        self.assertEqual([tag.text() for tag in verdicts.find("span", cls="st")], ["Viable", "Estimated", "Not viable"])
        # delta-v is spelled out once
        self.assertEqual(text.count("Delta-v (Δv)"), 1)
        for a in root.find("nav", cls="toc")[0].find("a"):
            self.assertEqual(len(root.find(id=a.attrs["href"][1:])), 1)

    def test_method_gives_every_threshold_and_where_it_comes_from(self):
        """Every fixed figure an entry prints is on method.html with its source, read from method/v0_1."""
        m = method.load()
        root = self.trees["method.html"].root
        (main,) = root.find("main")
        text = main.text(gap=" ")
        for mid in m.missions["order"]:
            for g in m.missions[mid]["gates"]:
                (block,) = main.find("div", id=f"g-{mid}-{g['id']}")
                said = block.text()
                self.assertIn(t.condition(g["label"]), said)
                self.assertIn(t.num(g["preset"]), said)
                # the maintainer's provenance stays in the method file: a page cites only public sources
                self.assertNotIn(gen._public(g["source"]), said)
                self.assertIn(gen.KIND_WORDS.get(g["kind"], g["kind"]), said)    # "from the data", never "measured"
                for alt in g.get("alternatives", []):
                    self.assertIn(gen._public(alt["what"]), said)       # what only points into the project is left out
                if g.get("caveat"):
                    self.assertIn(gen._public(g["caveat"]), said)
        self.assertIn("No source states a minimum diameter for working a surface", text)
        # no path into the project, no file name, no brackets, kg/m³ written out
        for word in ("docs/", "data/", "tools/", "AGENTS.md", ".toml", ".py", "kg/m3", "build/"):
            self.assertNotIn(word, text, word)
        self.assertIn("top of that one design's range, not a limit", text)
        for words in ("160 m", "the smallest touched is Dimorphos",
                      "3.01 h", "1.82 h", "USGS Mineral Commodity Summaries 2026",
                      "Horan et al. 2003", "Shepard et al. 2015", "7,500 kg/m³", observation("lightcurve")):
            self.assertIn(words, text)
        # the research's own citation grades are not printed
        self.assertNotRegex(text, r"et al\. \d{4}, P\b|, P abstract|, S\.")
        # the sources of what has flown are named, not given as ids
        flown = main.find("ul", cls="srcs")[0].text()
        for word in ("Asteroid Redirect Mission", "Keck study, 2012", "Hayabusa2"):
            self.assertIn(word, flown)
        for rung in m.ladder["meta"]["order"]:
            self.assertEqual(len(main.find(id=f"rung-{rung}")), 1)
        # each topic is a section of its own, named in the rail (docs/design.md section 7)
        self.assertEqual([a.text() for a in main.find("nav", cls="toc")[0].find("a")], [b for _, b in gen.METHOD_TOC])
        for anchor in ("missions", "m-surface", "m-capture", "difficulty", "flown", "value", "observe", "density"):
            self.assertEqual(len(main.find(id=anchor)), 1, anchor)
        self.assertIn("https://pubs.usgs.gov/periodicals/mcs2026/mcs2026-platinum-group.pdf",
                      [a.attrs["href"] for a in main.find("a")])
        gate = dict(m.missions["surface"]["gates"][1], cite="Michel 2018, ASIME")
        said = parse(gen._gate("surface", gate)).root.text()
        self.assertIn("Michel 2018, ASIME", said)
        self.assertNotIn(gate["source"], said)

    def test_method_lists_what_counts_as_measured(self):
        """The ledger's thresholds live in method/v0_1/ledger.toml; the page prints each with its source."""
        m = method.load()
        (main,) = self.trees["method.html"].root.find("main")
        said = main.text(gap=" ")
        led = m.ledger
        self.assertEqual(len(main.find(id="ledger")), 1)
        self.assertEqual(len(main.find("div", id="l-period-min_grade")), 1)
        self.assertIn(led["period"]["min_grade_cite"], main.text())
        self.assertNotIn(gen._public(led["period"]["min_grade_source"]), main.text())
        self.assertIn(t.num(led["push"]["detection_sigma"]), main.find("div", id="l-push-detection_sigma")[0].text())
        self.assertIn("Lowest grade counted", said)                         # a label for a visitor, not a key
        self.assertNotIn(gen._public(led["push"]["source"]), main.text())          # provenance, not a citation
        self.assertIn(t.cap(led["fixed_tables"]["reason"]), said)
        for bad in led["known_bad"]:
            self.assertIn(gen._public(bad["why"]), said)
        made = dataclasses.replace(m, ledger={"radar": {"min_snr": 7.5, "kind": "judgement", "source": "a note", "cite": "Smith 2020"},
                                              "gone": [{"designation": "2099 TC3", "text": "It hit.", "source": "a file"}]})
        text = parse(gen._ledger(made)).root.text(gap=" ")
        for words in ("Radar, min snr", "7.5", "judgement", "Smith 2020", "Gone: 2099 TC3", "It hit."):
            self.assertIn(words, text)
        for words in ("a note", "a file"):                                     # provenance is not printed
            self.assertNotIn(words, text)
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(gen._ledger(types.SimpleNamespace(path=d)), "")


class StyleTest(unittest.TestCase):
    """The look's hard rules, read off the stylesheet itself."""

    def test_no_hue(self):
        colours = re.findall(r"#[0-9a-fA-F]{3,8}\b", CSS)
        self.assertGreater(len(colours), 5)
        for c in colours:
            h = c[1:]
            parts = [h[i] * 2 for i in range(3)] if len(h) in (3, 4) else [h[i:i + 2] for i in (0, 2, 4)]
            self.assertEqual(len(set(parts)), 1, f"{c} is not a grey")
        self.assertIsNone(re.search(r"\b(rgb|hsl|oklch|lab)a?\(", CSS))

    def test_one_face_one_weight(self):
        self.assertEqual(CSS.count("@font-face"), 1)
        urls = re.findall(r"url\(([^)]*)\)", CSS)
        self.assertEqual([u for u in urls if not u.startswith('"data:image/svg+xml,')], ["fonts/b612-regular.woff2"])
        self.assertIn("font-display: swap", CSS)
        # B612's parentheses look square: the face leaves them to the fallback (docs/design.md section 6)
        (ranges,) = re.findall(r"unicode-range:\s*([^;]+);", CSS)
        spans = [tuple(int(x, 16) for x in r.strip().removeprefix("U+").split("-")) for r in ranges.split(",")]
        covered = lambda c: any(lo <= c <= (hi[0] if hi else lo) for lo, *hi in spans)
        self.assertFalse(covered(0x28) or covered(0x29))
        self.assertTrue(all(covered(ord(c)) for c in "Az09,.%–—’≤≥−σ²⁻"))
        self.assertIn('--sans: "B612", system-ui,', CSS)          # a system face while it loads, or if it never does
        self.assertEqual(set(re.findall(r"font-weight:\s*([^;}]+)", CSS)), {"400"})
        self.assertIn("font-synthesis: none", CSS)
        self.assertNotIn("monospace", CSS)

    def test_none_of_what_the_design_rules_out(self):
        for banned in ("box-shadow", "text-shadow", "@import", "blur("):
            self.assertNotIn(banned, CSS)
        self.assertEqual(set(re.findall(r"border-radius:\s*([^;]+);", CSS)), {"0"})
        # the glow means measured: only the measured mark carries it; a verdict never does
        self.assertEqual([x.strip() for x in re.findall(r"([^{}]+)\{[^}]*filter: var\(--glow\)", CSS)], [".g-measured"])
        self.assertNotIn("halo", t.rock_mark())

    def test_motion_and_states(self):
        self.assertIn("@media (prefers-reduced-motion: reduce) { .turn { animation: none; } }", CSS)
        # line style: dashed means a bound, and nothing else is dashed
        self.assertRegex(CSS, r"\.g-limit \{[^}]*stroke-dasharray")
        self.assertEqual(re.findall(r"([.#][\w-]+)[^{}]*\{[^}]*(?:stroke-dasharray|border-[a-z-]*: ?[^;]*dashed)", CSS),
                         [".g-limit", ".rockfig"])
        # an estimate's mark is half bright, the grey of --ink-2; not checked is drawn as an estimate
        self.assertRegex(CSS, r"\.g-prior \{[^}]*fill='%23a8a8a8'")
        self.assertNotIn("animation-duration", CSS)     # the period comes from the page, uncapped
        self.assertIn("[hidden] { display: none !important; }", CSS)

    def test_five_type_roles(self):
        """docs/design.md section 5: title, heading, body, label, small, and the body role in the serif for prose.
        Every font declaration names one; nothing sets a size of its own."""
        steps = dict(re.findall(r"--(t-[a-z]+): ([^;]+);", CSS))
        self.assertEqual(steps, {"t-title": "32px/36px var(--sans)", "t-heading": "20px/28px var(--sans)",
                                 "t-body": "16px/24px var(--sans)", "t-label": "14px/20px var(--sans)",
                                 "t-small": "12px/16px var(--sans)", "t-prose": "16px/24px var(--serif)"})
        fonts = re.findall(r"(?<![-\w])font:\s*([^;}]+)", CSS)
        self.assertGreater(len(fonts), 20)
        self.assertEqual({f.strip() for f in fonts if not re.fullmatch(r"var\(--t-[a-z]+\)", f.strip())}, {"inherit"})
        self.assertIsNone(re.search(r"font-size|letter-spacing|line-height:\s*\d", CSS.replace("line-height: 20px", "")))

    def test_two_text_inks(self):
        """docs/design.md section 4: white for content, grey for apparatus. The ground colour only inside the
        selected segment, and the edge colour only for disabled controls."""
        colours = set(re.findall(r"(?<![-\w])color:\s*([^;}]+)", CSS))
        self.assertEqual({c.strip() for c in colours}, {"var(--ink)", "var(--ink-2)", "var(--ground)", "var(--edge)", "inherit"})
        self.assertEqual([x.strip() for x in re.findall(r"([^{}]+)\{[^}]*(?<![-\w])color:\s*var\(--ground\)", CSS)],
                         [".seg input:checked + span"])
        self.assertTrue(all("disabled" in sel for sel in re.findall(r"([^{}]+)\{[^}]*(?<![-\w])color:\s*var\(--edge\)", CSS)))
        self.assertNotIn("--ink-3", CSS)
        self.assertNotIn("8a8a8a", CSS)

    def test_nothing_round(self):
        self.assertIn("::-webkit-slider-thumb", CSS)
        self.assertIn("::-moz-range-thumb", CSS)


class FormatTest(unittest.TestCase):
    def test_num(self):
        self.assertEqual(t.num(7229), "7,229")
        self.assertEqual(t.num(0.0257), "0.0257")
        self.assertEqual(t.num(92.5234), "92.52")
        self.assertEqual(t.num(-4.6e-14), "−4.6 × 10⁻¹⁴")
        self.assertEqual(t.num(9.99996e-14), "1 × 10⁻¹³")
        self.assertEqual(t.num(0), "0")
        self.assertEqual(t.num(None), "")
        self.assertEqual(t.num(float("nan")), "")
        self.assertEqual(t.num(True), "")

    def test_pct_never_rounds_to_certainty(self):
        self.assertEqual(t.pct(0.004), "<1%")
        self.assertEqual(t.pct(0.0049), "<1%")
        self.assertEqual(t.pct(0.005), "1%")           # 10 of 2,000 draws: it was printed as 0%
        self.assertEqual(t.pct(0.0051), "1%")
        self.assertEqual(t.pct(0.025), "3%")           # halves round up, not to the even digit
        self.assertEqual(t.pct(0.997), ">99%")
        self.assertEqual(t.pct(0.995), ">99%")
        self.assertEqual(t.pct(0.9949), "99%")
        self.assertEqual(t.pct(0), "0%")
        self.assertEqual(t.pct(1), "100%")
        self.assertEqual(t.pct(0.415), "42%")
        self.assertEqual(t.pct(0.29), "29%")
        for n in range(0, 2001):                       # every share 2,000 draws can give
            p = n / 2000
            self.assertRegex(t.pct(p), r"^(<1|>99|\d+)%$")
            if 0 < n < 2000:
                self.assertNotIn(t.pct(p), ("0%", "100%"), n)

    def test_a_chance_from_draws_is_never_0_or_100(self):
        self.assertEqual(t.chance(0), "<1%")
        self.assertEqual(t.chance(0.0), "<1%")
        self.assertEqual(t.chance(1), ">99%")
        self.assertEqual(t.chance(0.005), "1%")
        self.assertEqual(t.chance(0.41), "41%")
        self.assertEqual(t.chance(None), "")
        for n in range(0, 2001):
            self.assertNotIn(t.chance(n / 2000), ("0%", "100%"), n)

    def test_units(self):
        self.assertEqual(t.scale_for("spin", "period", "h", 0.0257), (60 * 60, "s"))
        self.assertEqual(t.scale_for("spin", "period", "h", 0.1784)[1], "min")
        self.assertEqual(t.scale_for("spin", "period", "h", 10.0), (1.0, "h"))
        self.assertEqual(t.scale_for("tracking", "observed over", "d", 0.01), (1.0, "d"))
        self.assertEqual(t.scale_for("size", "diameter", "m", 1600), (0.001, "km"))
        self.assertEqual(t.scale_for("surface", "albedo", "", 0.11), (100.0, "%"))
        self.assertEqual(t.span(-1.9e-13, -0.94e-13, "au/d²"), "−1.9 × 10⁻¹³ to −9.4 × 10⁻¹⁴\u00a0au/d²")
        self.assertEqual(t.usd(1.4e7), "$14\u00a0million")
        self.assertEqual(t._seconds(36000), "36000s")

    def test_amount_puts_both_ends_in_one_scale(self):
        # docs/design.md section 6: "to" where the ends differ in their scale word, never a faked scale for the dash
        self.assertEqual(t.amount(71000, 3.6e6, "t"), "71,000\u00a0t to 3.6\u00a0million\u00a0t")
        self.assertEqual(t.amount(5.8e7, 1.4e8, "t"), "58–140\u00a0million\u00a0t")
        self.assertEqual(t.amount(26, 190, "t"), "26–190\u00a0t")
        self.assertEqual(t.amount(4e8, 2.1e9, "kg"), "400\u00a0million\u00a0kg to 2.1\u00a0billion\u00a0kg")
        self.assertEqual(t.estimate_span(0.83, 3.0, "m"), "0.83–3.0\u00a0m")     # two figures each end, as the table prints it
        self.assertEqual(t.usd_range(31000, 39000), "$31–39\u00a0thousand")
        self.assertEqual(t.usd_range(1.8e6, 1.9e9), "$1.8\u00a0million to $1.9\u00a0billion")
        self.assertEqual(t.span(23.88, 24.5, "mag"), "23.88–24.50\u00a0mag")      # both ends to the same decimals
        self.assertEqual(t.span(0.83, 3, "m", 2), "0.83–3\u00a0m")
        self.assertEqual(t.span(0.84, 3.1, "m", 2), "0.84–3.1\u00a0m")      # an estimate keeps two figures each end

    def test_unreliable(self):
        self.assertTrue(t.unreliable("1"))
        self.assertTrue(t.unreliable("1+"))
        self.assertTrue(t.unreliable("1-"))
        self.assertFalse(t.unreliable("2-"))
        self.assertFalse(t.unreliable("3"))
        self.assertFalse(t.unreliable(None))
        self.assertFalse(t.unreliable("NEATM"))

    def test_rel(self):
        self.assertEqual(t.rel("static/style.css", 1), "../static/style.css")
        self.assertEqual(t.rel("static/style.css", 0), "static/style.css")
        self.assertEqual(t.rel("/static/style.css", 1), "/static/style.css")
        self.assertEqual(t.rel("https://example.org/s.css", 1), "https://example.org/s.css")

    def test_timeline_starts_at_the_data_date(self):
        tl = parse(t.timeline("2027-02-12", "2027-07-15", "2026-11-24")).root
        self.assertEqual(tl.find("i", cls="d0")[0].text(), "Data date 2026-11-24")
        self.assertEqual(tl.find("i", cls="win")[0].text(), "Window 2027-02-12 to 2027-07-15")
        # a year mark too close to the data date's label goes unlabelled
        self.assertEqual([y.text() for y in tl.find("i", cls="yr") if "d0" not in y.classes], ["", "2028"])
        self.assertEqual(t.timeline("x", "y", "2026-11-24"), "")



class MissionNames(unittest.TestCase):
    """docs/design.md section 3: one name and one summary per mission type, the method file's, everywhere."""

    def test_the_pages_name_the_mission_types_as_the_method_does(self):
        from longshot import method as method_mod
        mis = method_mod.load().missions
        self.assertEqual(list(t.MISSION_LABELS), mis["order"])
        for mid in mis["order"]:
            self.assertEqual(t.MISSION_LABELS[mid], mis[mid]["label"])
            self.assertEqual(t.MISSION_SUMMARIES[mid], mis[mid]["summary"])
            self.assertIsNone(re.search(r"\d", mis[mid]["label"] + mis[mid]["summary"]), "a threshold in a name or summary")
            self.assertTrue(all(g.get("short") for g in mis[mid]["gates"]), "every condition has a short heading")

    def test_viability_is_yes_no_or_a_chance(self):
        self.assertEqual(t.viability({"status": "pass", "p": 1.0}), ("pass", "Yes", "measured"))
        self.assertEqual(t.viability({"status": "fail", "p": 0.0}), ("fail", "No", "measured"))
        self.assertEqual(t.viability({"status": "untested", "p": 0.35}), ("untested", "35%", "prior"))
        self.assertEqual(t.viability({"status": "untested", "p": 0.9999})[1], "&gt;99%")
        gates = [{"label": "Orbit code ≤ 5", "status": "pass"}, {"label": "Diameter ≥ 30 m", "status": "untested"},
                 {"label": "Spin period ≥ 2.2 h", "status": "fail"}]
        self.assertEqual(t.needs({"gates": gates}, "fail"), "needs spin period ≥ 2.2 h")
        self.assertEqual(t.needs({"gates": gates}, "untested"), "needs diameter ≥ 30 m")
        self.assertEqual(t.needs({"gates": gates}, "pass"), "")


if __name__ == "__main__":
    unittest.main()
