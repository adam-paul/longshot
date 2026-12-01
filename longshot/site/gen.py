"""Records -> every HTML page of the site. Standard library only, no clock, no network.

    write_site(records, sources, out_dir, assets) -> [paths written]

records      ObjectRecord (or the same as plain dicts), one per reachable asteroid
sources      {id: Source} (or plain dicts)
assets       site-root-relative URLs: {"style", "app", "field_manifest"}, and optionally "font" (the
             B612 file; by default static/fonts/b612-regular.woff2, which this module copies there)
             and "preload", [(url, "module" | "fetch")]: files the front page will ask for, named in
             its head so they load side by side
tables       the method files (longshot.method.Method); read from method/v0_1 when not given

The generator computes no probability. It counts, sorts and formats. The order of
Observe next has its home elsewhere and is taken from there (observe.ranked).
Every source is cited once, on the Method page; an entry names the source beside each value.

Pages, by URL and file (longshot/site/routes.py): / in index.html (the field, with the named asteroids and the
counts for readers without scripts), /a/<key> in a/<key>.html, /observe in observe.html, /method in method.html. (The record of the site's own predictions is on
ice: Linear CAP-33.) The two missions are a
filter on the field and its table view, not pages.
"""
from __future__ import annotations

import dataclasses
import math
import re
import shutil
import types
from pathlib import Path
from urllib.parse import urlsplit

from longshot import export as export_mod
from longshot import method as method_mod
from longshot import observe as observe_mod
from longshot.ingest import nhats as nhats_mod

from longshot.types import Fact, ObjectRecord, Row

from . import routes
from . import templates as t


FONTS = Path(__file__).resolve().parent / "static" / "fonts"
FONT_FILES = ("b612-regular.woff2", "OFL.txt")       # the one font, and its licence beside it

_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_URL = re.compile(r"https?://\S+")

# The kinds of window that group list/observe.html, in the order observe.ranked puts them.
# Observe next's three groups, in NHATS's own terms: a dated observing window; lost, so only a survey could recover it;
# no window through 2045. Each heading carries its count, "Observable (1,393)".
TIER_HEADS = {"pointable": "Observable", "survey_only": "Survey recovery only", "none": "No window through 2045"}

NOT_CLAIMED = (
    "No point value in dollars. Every dollar figure is a range at dated list prices, before any cost, given after "
    "the probability that nothing counted is present.",
    "No metal detection. These data cannot distinguish a metal-rich asteroid from others.",
    "No water detection. Without a returned sample, an asteroid's page gives the fraction of similar asteroids "
    "with hydrated minerals.",
    "No composition beyond the class-based estimate for an asteroid without spectral or thermal observations.",
    "No real-time observability. An observing window is two dates, as of the data date.",
)


def _plain(x):
    return dataclasses.asdict(x) if dataclasses.is_dataclass(x) and not isinstance(x, type) else x


def _record(d: dict) -> ObjectRecord:
    """A plain record back into an ObjectRecord, for the pipeline's own rules (export.readout)."""
    rows = {name: Row(**{**row, "facts": [Fact(**f) for f in row.get("facts", [])]}) for name, row in d["rows"].items()}
    return ObjectRecord(**{**d, "rows": rows})


def _linked(text) -> str:
    """Escape a line of provenance and make each address in it a link, shown by its host."""
    out, at = [], 0
    text = "" if text is None else str(text)
    for m in _URL.finditer(text):
        url = m.group().rstrip(".,;)")
        out.append(t.esc(text[at:m.start()]))
        out.append(f'<a href="{t.esc(url)}" rel="noopener">{t.esc(urlsplit(url).hostname or url)}</a>')
        at = m.start() + len(url)
    out.append(t.esc(text[at:]))
    return "".join(out)


# ---------------------------------------------------------------- front page

def coverage_state(r: dict, rid: str) -> str:
    """A row's column in Method's coverage table: its state, or "none" where it holds no value and nothing is
    estimated (sunlight push is never estimated; an asteroid with no brightness has no estimate)."""
    row = r["rows"].get(rid) or {}
    state = row.get("state", "unchecked")
    if state in ("measured", "limit"):
        return state
    estimate = {"size": t.size_m(r) is not None, "spin": bool(row.get("prior")),
                "surface": bool(row.get("prior")) or bool((r.get("summary") or {}).get("class"))}.get(rid, False)
    if not estimate:
        return "none"
    return "prior"                                       # a source not checked: an estimate, as any other


def _counts(recs: list) -> dict:
    c = {rid: {s: 0 for s in COVERAGE} for rid in COVERAGE_ROWS}
    for r in recs:
        for rid in COVERAGE_ROWS:
            c[rid][coverage_state(r, rid)] += 1
    return c


# The coverage table on Method: the rows whose state varies (Δv and the orbit are measured for every asteroid), and
# the record layer's states as columns, with nothing at all counted apart, so each line adds up.
COVERAGE_ROWS = ("size", "spin", "surface", "push")
COVERAGE = {"measured": "Measured", "limit": "Bound", "prior": "Estimated", "none": "None"}


def _observable(recs: list) -> list:
    """The asteroids with an observation ranked, in the method's order (observe.ranked: the one home of it)."""
    by_key = {r["key"]: r for r in recs}
    have = [types.SimpleNamespace(key=r["key"], observe=r["observe"]) for r in recs if r.get("observe")]
    return [by_key[x.key] for x in observe_mod.ranked(have)]


def plotted_measured(r: dict) -> bool:
    """Whether the front page shows this asteroid's diameter as measured: the size row is measured or a bound."""
    return (r["rows"].get("size") or {}).get("state") in ("measured", "limit")


def legend(recs: list) -> str:
    """The legend before the field file loads, as app.js (legendHtml) writes it with All chosen in the chart: the
    total; Diameter, measured, estimated from brightness, or no brightness and so not drawn; then the Mission
    viability line, in place but unseen until a mission type is chosen (docs/design.md section 8). A bound is a
    measurement, and a row a source could not be checked for is an estimate (section 3)."""
    drawn = [r for r in recs if t.placed(r)]
    measured = sum(1 for r in drawn if plotted_measured(r))
    loose = len(recs) - len(drawn)
    item = lambda key, g, word, n, after="": (f'<li class="c" data-k="{key}">{g}{word}<span class="n">{t.count(n)}</span>'
                                              f'{after}</li>')
    unseen = lambda g, word: f'<li class="c">{g}{word}<span class="n"></span></li>'
    hide = ' aria-hidden="true"'
    return ('<ul>'
            f'<li data-k="shown" class="tot"><span class="n">{t.count(len(drawn))}</span> of '
            f'<span class="n">{t.count(len(recs))}</span> reachable asteroids</li>'
            '<li class="lrow"><span class="lab">Diameter</span><ul class="items">'
            + item("measured", t.glyph("measured"), "Measured", measured)
            + item("estimated", t.glyph("prior"), "Estimated from brightness", len(drawn) - measured)
            + item("loose", "", "No brightness", loose, '<span class="aft">(not drawn)</span>')
            + f'</ul></li><li class="lrow v"><span class="lab"{hide}>{t.VIABILITY}</span><ul class="items"{hide}>'
            + unseen(t.glyph("pass"), "Viable") + unseen("", "Estimated") + unseen("", "Not viable")
            + '</ul></li></ul>')


def counts_table(recs: list) -> str:
    """Method's completeness table: for each quantity an entry shows, how many asteroids are in each state."""
    counts = _counts(recs)
    head = "".join(f'<th class="num" scope="col">{w}</th>' for w in COVERAGE.values())
    body = "".join(
        f'<tr><th scope="row">{t.ROW_LABELS[rid]}</th>'
        + "".join(f'<td class="num" data-l="{COVERAGE[s]}">{t.count(counts[rid][s])}</td>' for s in COVERAGE)
        + "</tr>" for rid in COVERAGE_ROWS)
    return (f'<table class="tbl counts"><thead><tr><th scope="col">Quantity</th>{head}</tr></thead>'
            f'<tbody>{body}</tbody></table>')


def _named_item(r: dict, words: str) -> str:
    """One row of the readout's table: {key, dv} from export.readout, linked to its entry."""
    dv = r.get("dv")
    return (f'<tr><td><a href="{routes.entry(r["key"])}" data-key="{r["key"]}">{t.esc(words)}</a></td>'
            f'<td class="num">{f"{dv:.3f}" if dv is not None else ""}</td></tr>')


def index_page(recs, assets, data_date, method, readout=None) -> str:
    """`readout` is export.readout's {named, ...}: the asteroids the readout lists before one is chosen.

    Every element is one of docs/design.md section 8: the header, the control strip (view, mission, Max Δv,
    Find), the line above the chart, the zoom buttons, the chart and the readout."""
    drawn = sum(1 for r in recs if t.placed(r))
    # the ceiling's slider spans the data's own delta-v, to a tenth of a km/s
    dvs = [v for v in (t.delta_v(r) for r in recs) if v is not None] or [0.0, 12.0]
    lo, hi = math.floor(min(dvs) * 10) / 10, math.ceil(max(dvs) * 10) / 10
    named = (readout or {}).get("named") or []
    # a segment's hover note, where it has one: a mission type's summary (docs/design.md section 8)
    seg = lambda name, items, notes={}: "".join(
        f'<label{f" title={chr(34)}{t.esc(notes[v])}{chr(34)}" if notes.get(v) else ""}><input type="radio" name="{name}" '
        f'value="{v}"{" checked" if i == 0 else ""}><span>{w}</span></label>'
        for i, (v, w) in enumerate(items))
    preload = "".join(
        f'<link rel="modulepreload" href="{t.esc(url)}">\n' if kind == "module"
        else f'<link rel="preload" as="fetch" crossorigin href="{t.esc(url)}">\n'
        for url, kind in assets.get("preload", ()))
    extra = (f'<meta name="field-manifest" content="{t.esc(assets["field_manifest"])}">\n{preload}'
             '<noscript><style>#controls,.zoom,#field{display:none}</style></noscript>\n')
    dv = f'<abbr title="{t.esc(t.DV_TITLE)}">Δv</abbr>'
    body = (
        '<main class="app" id="app">\n'
        '<form class="strip" id="controls" action="/" method="get" onsubmit="return false">'
        '<div class="ctl view" role="radiogroup" aria-labelledby="l-view"><span class="lab" id="l-view">View</span>'
        f'<div class="seg">{seg("view", (("chart", "Chart"), ("table", "Table")))}</div></div>'
        '<div class="ctl mission" role="radiogroup" aria-labelledby="l-m"><span class="lab" id="l-m">Mission type</span>'
        f'<div class="seg">{seg("m", (("", "All"), *t.MISSION_LABELS.items()), t.MISSION_SUMMARIES)}</div></div>'
        f'<div class="ctl dv"><label class="lab" for="dv">Max {dv} (km/s)</label><div class="dvrow">'
        f'<input id="dv" name="dv" type="range" min="{lo:g}" max="{hi:g}" step="0.1" value="{hi:g}">'
        f'<output name="dv-value" for="dv">{hi:.1f}</output></div></div>'
        '<div class="ctl find"><label class="lab" for="q">Find</label>'
        '<input id="q" name="q" type="search" placeholder="Name, number or designation" autocomplete="off"></div>'
        '</form>\n'
        '<section class="fig" aria-labelledby="fig-title"><h1 id="fig-title" class="vh">Reachable asteroids</h1>'
        f'<div class="fig-head"><div id="legend" class="legend" data-m="0">{legend(recs)}</div>'
        '<div class="zoom" role="group" aria-label="Zoom">'
        '<button type="button" class="btn sq" name="zoom-out" form="controls" aria-label="Zoom out">−</button>'
        '<button type="button" class="btn sq" name="zoom-in" form="controls" aria-label="Zoom in">+</button>'
        '<button type="button" class="btn" name="zoom-reset" form="controls">Reset</button></div></div>'
        '<figure id="plot" class="plot">'
        f'<canvas id="field" tabindex="0" aria-label="Chart of {t.count(drawn)} asteroids: delta-v (Δv) of the cheapest '
        'round trip in km/s across, diameter in m up, on a log scale"></canvas>'
        '<div id="axes" aria-hidden="true"></div><div id="tip" hidden></div>'
        '<noscript><p class="noscript-fig">The chart and the table need JavaScript.</p></noscript></figure>'
        '<section id="table" class="tview" hidden aria-label="Reachable asteroids, as a table">'
        '<div class="tscroll"><table class="ftbl"><thead></thead><tbody></tbody></table></div>'
        '<div class="pager"><output name="rows" form="controls"></output>'
        '<button type="button" class="btn" name="page-prev" form="controls">Previous</button>'
        '<button type="button" class="btn" name="page-next" form="controls">Next</button></div></section>'
        '</section>\n'
        '<aside id="readout" class="readout" aria-label="Readout"><div class="overview">'
        '<table class="named"><thead><tr><th scope="col">Named asteroid</th>'
        f'<th scope="col" class="num">{dv} (km/s)</th></tr></thead>'
        f'<tbody>{"".join(_named_item(r, r["name"]) for r in named)}</tbody></table>'
        '</div></aside>\n'
        '</main>'
    )
    return (
        t.head(t.SITE, assets, 0, extra)
        + '<body data-page="field">\n'
        + t.header(0, data_date, routes.FIELD)
        + body + "\n"
        + t.footer(0, data_date, method)        # on a phone the header has no room for the date
        + f'<script type="module" src="{t.esc(assets["app"])}"></script>\n'
        + '</body>\n</html>\n'
    )


# ---------------------------------------------------------------- entries

def _observations(tables) -> dict:
    """{observation id: {label, plain}} from observe.toml: its technical name and its plain one."""
    return {o["id"]: {"label": o["label"], "plain": o.get("plain") or o["label"]} for o in tables.observe.get("observations", [])}


def entry_page(rec, sources, assets, data_date, method, observations=None, gates=None) -> str:
    head, _ = t.names(rec)
    title = head if head == rec["designation"] else f'{head}, {rec["designation"]}'
    return t.page(
        title=f'{title} | {t.SITE}', body=t.entry(rec, sources, observations, gates, data_date),
        kind="entry", depth=1, assets=assets, data_date=data_date, method=method)


# ---------------------------------------------------------------- what to observe next

def size_cell(rec, sources) -> str:
    """The diameter the entry shows. The row's state leads, as its mark, so an estimate never reads as a
    measurement, and a measured mark never stands beside an estimate's range."""
    s = t.size_of(rec, sources)
    state = (rec["rows"].get("size") or {}).get("state", "unchecked")
    mark = t.glyph(state, t.SURFACE_WORDS.get(state, state))
    if not s:
        return '<td class="num sz"><span>none: no brightness on file</span></td>'
    if s["state"] in ("measured", "limit"):
        text = t.BOUND_SIGN.get(s["kind"], "") + t.num(s["mid"], 3)
    else:
        text = t.estimate_span(s["lo"], s["hi"]) if s["lo"] else t.sig2(s["mid"])
    return f'<td class="num sz"><span>{mark}{t.esc(text)}</span></td>'


OBSERVE_COLS = ("Rank", "Asteroid", "Δv (km/s)", "Diameter (m)", "Mission type", "Measure", "Condition", "Telescope",
                "Window opens", "Window closes", "Peak brightness (mag)")
MAG = '<abbr title="magnitude in visible light, as JPL predicts it: a lower number is brighter">mag</abbr>'


def _short_scopes(tables) -> dict:
    """{a telescope's wording in a record (observe.needs): its short form for the Telescope column}, from observe.toml."""
    out = {}
    for table in ((tables.observe.get("needs") or {}).get(k) or {} for k in ("lightcurve", "size")):
        for tier in table.get("tiers", ()):
            if tier.get("short"):
                out[tier["label"]] = tier["short"]
        if table.get("fainter_short"):
            out[table["fainter"]] = table["fainter_short"]
    return out


def observe_page(recs, sources, assets, data_date, method, observations=None, tables=None) -> str:
    """The asteroids an observation would most inform, in three groups by their observing window, ranked within each.
    No sentence above the table: the group headings and the Rank column show the order; the Rank header's hover note
    says it; a line of counts links to the groups; the Diameter key is the Field's."""
    tables = tables or method_mod.load()
    shorts = _short_scopes(tables)
    window = tables.observe.get("window") or {}
    notes = {"pointable": window.get("observable") or "",
             "survey_only": t.cap(window.get("survey_only") or "").split(" (")[0],
             "none": window.get("none_note") or ""}
    ranked = _observable(recs)
    tiers = {}
    for r in ranked:
        tiers[r["observe"].get("tier")] = tiers.get(r["observe"].get("tier"), 0) + 1
    # a group's name is defined where it is first met, in the line of links above the tables; its heading is plain
    head_of = lambda tier, count_html: f'{TIER_HEADS[tier]} ({count_html})'
    groups, rows, tier = [], [], object()                # one table per group: (tier, its rows)
    for i, r in enumerate(ranked, 1):
        o = r["observe"]
        if o.get("tier") != tier:
            tier = o.get("tier")
            rows = []
            groups.append((tier, rows))
        measure, mission, cond = t.measure_and_condition(r)
        if not measure:         # no condition named: the observation's own name, and its text as the condition
            measure = t.obs_name(observations, o.get("best")) or o.get("label") or "none named"
            cond = o.get("text") or "none named"
            mission = t.MISSION_LABELS.get(o.get("mission"), "") or "none named"
        w = o.get("window") or {}
        start, end = (t.date(w["start"]), t.date(w["end"])) if w.get("start") and w.get("end") else ("", "")
        peak = f'{w["peak_mag"]:.1f}' if t.is_num(w.get("peak_mag")) else ""
        dv = t.delta_v(r)
        name = f' <span class="nm">{t.esc(r["name"])}</span>' if r.get("name") else ""
        # the aperture the window's peak brightness needs, as the field writes it; with no window to point in, none
        scope = "none listed" if o.get("tier") in ("survey_only", "none") else t.esc(shorts.get(o.get("needs"), t.cap(o.get("needs") or "")))
        if not start:                                   # no window: the state, not an empty cell
            start = end = "none listed"
            peak = peak or "none listed"
        # no per-cell labels: style.css names each column on a phone (.ltbl.obs td:nth-child)
        rows.append(
            f'<tr><td class="num rank">{i}</td><td class="ast"><a href="{routes.entry(r["key"])}">{t.esc(r["designation"])}</a>{name}</td>'
            f'<td class="num">{f"{dv:.3f}" if dv is not None else ""}</td>{size_cell(r, sources)}'
            f'<td>{t.esc(mission)}</td><td>{t.esc(measure)}</td><td>{t.esc(cond)}</td>'
            f'<td class="tel">{scope}</td><td class="num">{start}</td><td class="num">{end}</td>'
            f'<td class="num">{peak}</td></tr>')
    order = (tables.observe.get("rank") or {}).get("hover") or ""
    # a column's heading, with its hover note where it needs one
    heads = {
        "Rank": f'<dfn title="{t.esc(order)}">Rank</dfn>' if order else "Rank",
        "Δv (km/s)": f'<abbr title="{t.esc(t.DV_TITLE)}">Δv</abbr> (km/s)',
        "Telescope": '<dfn title="The aperture needed at the window\'s peak brightness. Space IR: a thermal-infrared space '
                     'telescope, such as JWST or NEO Surveyor. Polarimeter: a 1–2 m telescope with a polarimeter, at '
                     'several phase angles">Telescope</dfn>',
        "Peak brightness (mag)": f"Peak brightness ({MAG})",
    }
    head = "<tr>" + "".join(f'<th scope="col"{NUM if c in NUM_COLS else ""}>{heads.get(c, c)}</th>' for c in OBSERVE_COLS) + "</tr>"
    # each group: its heading, then its own table with its own column headers (sticky while its rows scroll)
    def group(tier, rows):
        heading = (f'<h2 class="tier">{head_of(tier, f"<span class=n>{t.count(tiers[tier])}</span>")}</h2>'
                   if tier in TIER_HEADS else "")
        caption = TIER_HEADS.get(tier, "Asteroids with an estimated viability")
        return (f'<section class="ogroup"{f" id={chr(34)}g-{tier}{chr(34)}" if tier in TIER_HEADS else ""}>{heading}'
                f'<table class="ltbl obs"><caption class="vh">{t.esc(caption)}, ranked</caption><thead>{head}</thead>'
                f'<tbody>{"".join(rows)}</tbody></table></section>')
    table = ("".join(group(k, rs) for k, rs in groups) if groups
             else '<p class="none">No asteroid with an estimated viability has an observation ranked</p>')
    # the count, then each group's, each a link to it: the page's contents in one line
    groups = "".join(f'<span><a href="#g-{k}"{f" title={chr(34)}{t.esc(notes[k])}{chr(34)}" if notes.get(k) else ""}>{TIER_HEADS[k]}</a> '
                     f'(<span class="n">{t.count(tiers[k])}</span>)</span>'
                     for k in TIER_HEADS if tiers.get(k))
    key = (f'<span class="lab">Diameter</span><span>{t.glyph("measured")}Measured</span>'
           f'<span>{t.glyph("prior")}Estimated from brightness (90% range)</span>')
    body = (
        '<main class="page wide"><div class="lhead"><h1>Observe next</h1></div>'
        f'<p class="olead"><span class="tot"><span class="n">{t.count(len(ranked))}</span> asteroids</span>{groups}</p>'
        f'<p class="okey">{key}</p>'
        f'{t.define(table)}</main>')
    return t.page(title=f"Observe next | {t.SITE}", body=body, kind="list", depth=0,
                  assets=assets, data_date=data_date, method=method, current=routes.OBSERVE)


NUM = ' class="num"'
NUM_COLS = {"Rank", "Δv (km/s)", "Diameter (m)", "Window opens", "Window closes", "Peak brightness (mag)"}


# ---------------------------------------------------------------- the method page
#
# A reference page in the field's own terms (docs/design.md section 7): every section a table or two in the label
# face, one size; a heading per topic; citations in the small face, collected once under Sources. The plain words
# the rest of the site uses are mapped to the standard terms in the Legend.

_public = t.public_text      # a line from a method file as a visitor reads it (templates.public_text)


# The method files are written in the site's plain words; Method prints the standard terms (the Legend's Terms).
_STANDARD = (("Reflectivity", "Geometric albedo"), ("reflectivity", "geometric albedo"),
             ("Spin period", "Rotation period"), ("spin period", "rotation period"),
             ("spin condition", "rotation criterion"), ("diameter condition", "diameter criterion"),
             ("every condition", "every criterion"), ("a condition", "a criterion"), ("the condition", "the criterion"),
             ("joint draws", "joint Monte Carlo samples"), ("the share of", "the fraction of"))


def _std(text: str) -> str:
    for a, b in _STANDARD:
        text = text.replace(a, b)
    return text


def _pub(text) -> str:
    return t.esc(_std(_public(text)))


def _untag(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html)


def _tbl(head, rows, cls: str = "", num=()) -> str:
    """A Method table. `head`: the column headings (None for a table of labelled lines); `rows`: lists of cells
    (escaped html), the first the row's heading, or {"id": anchor, "cells": [...]}. `num`: right-aligned columns."""
    hd = ("<thead><tr>" + "".join(f'<th scope="col"{NUM if i in num else ""}>{h}</th>' for i, h in enumerate(head))
          + "</tr></thead>") if head else ""
    body = []
    for row in rows:
        rid, cells = (row.get("id"), row["cells"]) if isinstance(row, dict) else (None, row)
        tds = "".join(f'<td{NUM if i in num else ""}'
                      + (f' data-l="{t.esc(_untag(head[i]))}"' if head else "") + f">{c}</td>"
                      for i, c in enumerate(cells[1:], 1))
        body.append(f'<tr{f" id={chr(34)}{t.esc(rid)}{chr(34)}" if rid else ""}><th scope="row">{cells[0]}</th>{tds}</tr>')
    return f'<table class="tbl mt{" " + cls if cls else ""}">{hd}<tbody>{"".join(body)}</tbody></table>'


def _cite(text) -> str:
    return f'<p class="cite">{_linked(text)}</p>' if text else ""


# How the method set a figure. "measured" is the state word for an asteroid's value, so a constant computed from
# the data is "Derived".
PROVENANCE = {"quoted": "Literature", "measured": "Derived", "judgement": "Adopted"}


def _prov(kind, cite: str = "") -> str:
    word = PROVENANCE.get(kind, t.cap(_public(kind))) if kind else ""
    return t.esc(word) + (f": {_pub(cite)}" if word and cite else _pub(cite) if cite else "")


def _qty(value, unit: str = "") -> str:
    short = t.UNITS.get(unit or "")
    shown = t.count(value) if isinstance(value, int) else t.num(value) if t.is_num(value) else _public(value)
    return t.esc(t.with_unit(shown, short) if short else shown)


# The site's plain words and the standard terms they stand for (docs/design.md section 2).
TERMS_MAP = (
    ("Reflectivity", "Geometric albedo, p<sub>V</sub>"),
    ("Spin period", "Rotation period"),
    ("Class", "Taxonomic class"),
    ("Brightness, H", "Absolute magnitude, H"),
    ("Sunlight push", "Non-gravitational parameters A1 (radial) and A2 (transverse); Yarkovsky drift, da/dt"),
    ("Chance", "Probability: the fraction of Monte Carlo samples that meet a criterion"),
    ("90% range", "90% interval: the 5th to 95th percentile of the samples"),
    ("Bound", "Upper or lower limit"),
    ("Lightcurve grade", "LCDB quality code U"),
    ("Orbit condition code", "Orbit condition code (OCC): JPL's orbit-uncertainty rating, 0 (best) to 9 (worst)"),
    ("Delta-v (Δv)", "Total Δv of the minimum-Δv round trip, as NHATS computes it"),
)
MARKS = (
    ("measured", "A value from a source, with the uncertainty the source states"),
    ("limit", "An upper or lower limit from a source (≤ or ≥)"),
    ("prior", "No value from a source. Estimated from the absolute magnitude H and the measured population at similar H"),
)
VERDICTS = (
    ("pass", "Every criterion is met by a measurement"),
    ("untested", "At least one criterion rests on an estimate. Given as the probability that every criterion is met"),
    ("fail", "A measurement fails at least one criterion"),
)
PROVENANCE_SAID = (
    ("Literature", "Quoted from a cited source"),
    ("Derived", "Computed by the method from the data"),
    ("Adopted", "Chosen by the method within the range considered"),
)
# Words Method uses that the Legend does not map, defined in a hover note where each first appears.
METHOD_TERMS = (
    ("chondrite", "A stony meteorite containing chondrules. Ordinary chondrites (H, L, LL) differ in metal content."),
    ("g/t", "Grams per tonne: parts per million by mass."),
    ("spin barrier", "The rotation period, about 2.2 h, below which few asteroids larger than about 150 m are "
                     "observed; attributed to cohesionless rubble piles."),
    ("tumbling", "Non-principal-axis rotation."),
    ("Tholen class", "A taxonomic class in the Tholen (1984) scheme, which splits X into P, M and E by albedo."),
    ("USGS", "United States Geological Survey."),
    ("ASIME", "Asteroid Science Intersections with In-Space Mine Engineering, a 2018 workshop."),
    ("C-type", "An asteroid of taxonomic class C."),
)


def _data(recs, data_date, method, tables) -> str:
    c = nhats_mod.CONSTRAINTS
    return _tbl(None, [
        ["Data date", t.date(data_date)],
        ["Sample", f"{t.count(len(recs))} near-Earth asteroids on JPL's NHATS list"],
        ["Selection (NHATS)", t.esc(f"Δv ≤ {c['dv_kms']} km/s; mission duration ≤ {c['duration_d']} d; stay ≥ "
                                    f"{c['stay_d']} d; launch {c['launch'][0]}–{c['launch'][1]}")],
        ["Method", f"Version {t.esc(method)}, provisional"],
        ["Monte Carlo samples", f"{t.count(tables.n_draws)} per asteroid"],
    ], "mkv")


def _legend() -> str:
    marks = [[t.state_tag(s), t.esc(w)] for s, w in MARKS]
    verdicts = [[t.state_tag(s), t.esc(w)] for s, w in VERDICTS]
    return (_tbl(None, marks, "mkv marks")
            + '<h3 id="legend-viability">Mission viability</h3>' + _tbl(None, verdicts, "mkv marks")
            + '<h3 id="terms">Terms</h3>'
            + _tbl(["On the site", "Standard term"], [[t.esc(a), b] for a, b in TERMS_MAP], "mkv")
            + '<h3 id="provenance">Provenance of a figure</h3>'
            + _tbl(None, [[t.esc(a), t.esc(b)] for a, b in PROVENANCE_SAID], "mkv"))


def _uncertainty(recs, tables) -> str:
    return (_tbl(None, [
        ["Measured value", "±1σ, as the source states it"],
        ["Estimated value", "90% interval of the Monte Carlo samples"],
        ["Mass", "90% interval of the samples of diameter and bulk density"],
        ["Probability", f"Fraction of the {t.count(tables.n_draws)} samples that meet the criterion; "
                        "&lt;1% and &gt;99% at the extremes"],
    ], "mkv")
        + '<h3 id="completeness">Completeness</h3>' + counts_table(recs))


NOT_CRITERIA = {"delta_v": "Δv", "class": "taxonomic class", "tumbling": "tumbling", "spin": "rotation period"}


def _density_extremes(m) -> tuple:
    found = []
    def walk(tbl):
        if isinstance(tbl, dict):
            if t.is_num(tbl.get("lo")) and t.is_num(tbl.get("hi")):
                found.append((tbl["lo"], tbl["hi"]))
            for sub in tbl.values():
                walk(sub)
    walk(m.priors.get("density") or {})
    return (min(lo for lo, _ in found), max(hi for _, hi in found)) if found else (None, None)


def _missions(m) -> str:
    mis, out = m.missions, []
    for mid in mis["order"]:
        spec = mis[mid]
        rows = []
        for g in spec["gates"]:
            short = t.UNITS.get(g.get("unit") or "") or ""
            rng = g.get("range") if isinstance(g.get("range"), list) and len(g["range"]) == 2 else None
            considered = t.esc(t.span(rng[0], rng[1], short) if short else f"{t.num(rng[0])}–{t.num(rng[1])}") if rng else ""
            basis = "".join(f'<li>{t.esc(t.with_unit(t.num(a["value"]), short))}: {_pub(a.get("what"))}</li>'
                            for a in g.get("alternatives", []) if t.is_num(a.get("value")) and _public(a.get("what")))
            rows.append({"id": f"g-{mid}-{g['id']}", "cells": [
                t.esc(_std(t.condition(_public(g["label"])))), considered,
                (f"<ul>{basis}</ul>" if basis else "") + (_pub(g["cite"]) if g.get("cite") else ""),
                _prov(g.get("kind"))]})
        skipped = [NOT_CRITERIA.get(k, _public(k).replace("_", " ")) for k in (spec.get("not_gated") or {})
                   if k not in ("kind", "source")]
        out.append(f'<h3 id="m-{mid}">{t.MISSION_LABELS.get(mid, _pub(mid))}</h3>'
                   f'<p class="def">{_pub(spec.get("summary"))}</p>'
                   + _tbl(["Criterion", "Range considered", "Basis", "Provenance"], rows, "crit")
                   + (f'<p class="def">Not criteria: {t.esc(", ".join(skipped))}.</p>' if skipped else ""))
    return "".join(out) + _rules(m)


def _rules(m) -> str:
    rules = m.missions.get("rules") or {}
    decide = rules.get("decide") or {}
    sigma, factor = decide.get("sigma"), decide.get("no_range_factor")
    grade = (m.ledger.get("period") or {}).get("min_grade")
    lo, hi = _density_extremes(m)
    low_albedo = (rules.get("size") or {}).get("min_implied_reflectivity")
    rows = []
    if t.is_num(sigma) and t.is_num(factor):
        rows.append(["A measurement decides", f"When it clears the threshold by {t.num(sigma)}σ of its stated "
                     f"uncertainty, or by a factor of {t.num(factor)} where none is stated"])
    rows.append(["Otherwise", "Probability: the fraction of samples that meet the criterion"])
    rows.append(["Viability", "Viable if every criterion is met; not viable if any is failed; otherwise the "
                 "fraction of samples that meet every criterion"])
    if grade:
        rows.append(["Rotation period", t.esc(f"Decides at LCDB quality code U ≥ {_public(str(grade))}, or as a "
                                              "published period with no quality code")])
    if t.is_num(lo) and t.is_num(hi):
        rows.append(["Mass", t.esc(f"Met if the measured diameter's upper end at {t.count(int(hi))} kg/m³ gives a "
                                   f"mass under the limit; failed if its lower end at {t.count(int(lo))} kg/m³ "
                                   "gives a mass over it")])
    if t.is_num(low_albedo):
        rows.append(["Diameter rejected", f"When it implies a geometric albedo p<sub>V</sub> &lt; {t.num(low_albedo)}"])
    return '<h3 id="m-rules">Decision rules</h3>' + _tbl(None, rows, "mkv")


PUSH_NAMES = {"A1": "A1 (radial)", "A2": "A2 (transverse)", "A3": "A3 (normal)", "drift_au_per_myr": "Yarkovsky drift, da/dt"}
PROP_SAID = {"diameter_m": ("diameter", "m"), "albedo": ("geometric albedo", "")}


def _quality(m) -> str:
    led = m.ledger
    period, push = led.get("period") or {}, led.get("push") or {}
    spitzer, refl = led.get("spitzer") or {}, led.get("reflectivity") or {}
    named = lambda xs: "; ".join(PUSH_NAMES.get(x, x) for x in xs or [])
    rows = [
        {"id": "l-period-min_grade", "cells": ["Rotation period: minimum LCDB quality code U",
            t.esc(_public(str(period.get("min_grade")))), _prov(period.get("min_grade_kind"), period.get("min_grade_cite"))]},
        {"id": "l-period-scale", "cells": ["LCDB quality code U",
            "3: unambiguous. 2: may be wrong by up to 30% or by an integer ratio. 1: may be wrong", _prov("quoted")]},
        {"id": "l-period-tolerance", "cells": ["Rotation periods agree within",
            t.esc(t.pct(period.get("tolerance"))), _prov(period.get("tolerance_kind"))]},
        {"id": "l-period-ungraded", "cells": ["Rotation period with no quality code",
            t.esc(f"Used, unless a graded source gives the same period with U < {_public(str(period.get('min_grade')))}"),
            _prov(period.get("ungraded_kind"))]},
        {"id": "l-period-copy_of_a_limit", "cells": ["Ungraded period equal to another source's limit",
            "Treated as a copy of the limit; not used", _prov(period.get("copy_of_a_limit_kind"))]},
        {"id": "l-period-superseded", "cells": ["Ungraded period citing a reference newer than a fixed table",
            "Used alongside the table's graded period, as a conflict", _prov(period.get("superseded_kind"))]},
        {"id": "l-push-detection_sigma", "cells": ["Non-gravitational parameter: detection threshold",
            t.esc(f"{t.num(push.get('detection_sigma'))}σ"), _prov(push.get("kind"))]},
        {"id": "l-push-counts", "cells": ["Non-gravitational parameters used", t.esc(named(push.get("counts"))),
            _prov(push.get("kind"))]},
        {"id": "l-push-listed_only", "cells": ["Listed, not used", t.esc(named(push.get("listed_only"))),
            _prov(push.get("kind"))]},
        {"id": "l-spitzer-min_snr", "cells": ["Spitzer thermal fit: minimum signal-to-noise",
            t.esc(t.num(spitzer.get("min_snr"))), _prov(spitzer.get("kind"))]},
        {"id": "l-reflectivity-max", "cells": ["Geometric albedo: maximum accepted", t.esc(t.num(refl.get("max"))),
            _prov(refl.get("kind"))]},
    ]
    # the exceptions: values set aside, and bodies no longer in space
    bad = {}
    for b in led.get("known_bad") or []:
        word, unit = PROP_SAID.get(b["prop"], (b["prop"].replace("_", " "), ""))
        what = f'{word} {t.with_unit(t.count(int(b["value"])) if unit else t.num(b["value"]), unit)}'
        e = bad.setdefault(b["designation"], {"what": [], "reason": b.get("reason") or b.get("why"), "kind": b.get("kind")})
        e["what"].append(what)
    exc = [[t.esc(d), t.esc("Not used: " + "; ".join(e["what"])), _pub(t.cap(e["reason"])), _prov(e["kind"])]
           for d, e in bad.items()]
    exc += [[t.esc(g["designation"]), "Fails every criterion; no observation ranked; no resource estimate",
             _pub(t.cap(g.get("reason") or g.get("text"))), _prov(g.get("kind"), g.get("cite"))]
            for g in led.get("gone") or []]
    return (_tbl(["Criterion", "Value", "Provenance"], rows, "crit3")
            + (('<h3 id="exceptions">Exceptions</h3>'
                + _tbl(["Asteroid", "Treatment", "Reason", "Provenance"], exc, "exc")) if exc else ""))


# What each difficulty step is judged on, in the field's terms; the thresholds follow.
STEP_BASIS = {
    "found_again": "Orbit condition code, and the observing windows NHATS lists",
    "reached": "Minimum round-trip Δv and mission duration, from NHATS",
    "workable": "Diameter and rotation period, against the thresholds below",
    "anything_in_it": "Composition: taxonomic class, geometric albedo, and any returned sample",
    "brought_back": "Diameter and rotation period, against the sample-return precedents",
}
_LADDER_UNITS = (("_min", "min"), ("_h", "h"), ("_m", "m"))


def _difficulty(m) -> str:
    lad = m.ladder
    steps = [{"id": f"rung-{r}", "cells": [_pub(t.RUNG_LABELS.get(r, r)), t.esc(STEP_BASIS.get(r, ""))]}
             for r in lad["meta"]["order"]]
    th, lines = lad["thresholds"], []
    for key, value in th.items():
        if not t.is_num(value):
            continue
        unit = next((u for end, u in _LADDER_UNITS if key.endswith(end)), "")
        stems = [key] + [key.rsplit("_", n)[0] for n in (1, 2)]
        basis = next((th[s + "_basis"] for s in stems if s + "_basis" in th), "")
        lines.append([t.esc(t.with_unit(t.num(value), unit)), _pub(t.cap(basis))])
    spin = lad["spin_limit"]
    for name in ("light_rock", "dense_rock"):
        rho = spin.get(f"{name}_kg_m3")
        if t.is_num(rho):
            lines.append([t.esc(t.with_unit(t.num(spin[f"{name}_limit_h"]), "h")),
                          f"Critical rotation period of a cohesionless sphere of bulk density {t.count(int(rho))} kg/m³"])
    for value, note in ((spin.get("screening_line_h"), spin.get("screening_line_note")),
                        (spin.get("published_bar_h"), spin.get("published_bar_note"))):
        if t.is_num(value):
            lines.append([t.esc(t.with_unit(t.num(value), "h")), _pub(t.cap(note))])
    return (_tbl(["Step", "Determined by"], steps, "mkv")
            + '<h3 id="ladder-lines">Thresholds</h3>' + _tbl(["Threshold", "Basis"], lines, "mkv thr"))


def _precedents(m) -> str:
    facts = m.ladder.get("fact", [])
    def g(x):
        return f"&lt; {t.num(float(x) * 1000)} mg"
    returned = []
    for f in facts:
        if f.get("kind") != "sample_return":
            continue
        got = g(f["returned_g_upper"]) if f.get("returned_g_upper") else t.esc(f.get("returned") or "")
        returned.append([t.esc(f["mission"]), t.esc(f.get("agency") or ""), t.esc(f.get("asteroid") or ""),
                         t.esc(t.num(float(f["asteroid_size_m"]))), t.esc(t.num(float(f["asteroid_period_h"]))),
                         f"{got}, {t.esc(f.get('return_year') or '')}", t.esc(f.get("cost") or "")])
    other = []
    for f in facts:
        if f.get("kind") == "in_position":
            what = f"Arrived {f.get('arrived')}; {_public(f.get('sampling') or '')}"
        elif f.get("kind") == "contact":
            what = t.cap(_public(f.get("what") or ""))
        else:
            continue
        other.append([t.esc(f["mission"]), t.esc(f.get("agency") or ""), t.esc(f.get("asteroid") or ""),
                      t.esc(t.num(float(f["asteroid_size_m"]))), t.esc(what)])
    proposals = [[t.esc(FLOWN_NAMES.get(f["id"], f["id"])), t.esc(str(f.get("year") or "")),
                  _pub(t.cap(f.get("statement") or ""))]
                 for f in facts if f.get("kind") == "proposal"]
    companies = next((f for f in facts if f.get("kind") == "commercial_record"), None)
    as_of = next((f.get("as_of") for f in facts if f.get("as_of")), "")
    return (f'<p class="def">As of {t.date(as_of)}.</p>'
            + _tbl(["Mission", "Agency", "Asteroid", "Diameter (m)", "Rotation period (h)", "Returned", "Cost"],
                   returned, "mdata", num={3, 4})
            + '<h3 id="flown-contact">Other spacecraft at an asteroid</h3>'
            + _tbl(["Mission", "Agency", "Asteroid", "Diameter (m)", "Status"], other, "mdata", num={3})
            + '<h3 id="flown-proposals">Proposals to return tonnes</h3>'
            + _tbl(["Proposal", "Year", "Description"], proposals, "mdata")
            + (f'<p class="def">{_pub(companies["statement"])}</p>' if companies else ""))


MATERIAL_NAMES = {"carbonaceous": "Carbonaceous chondrite (CM)", "iron_rich": "Iron-rich", "none": "No metal counted"}


def _material(v, key) -> str:
    mat = (v.get("material") or {}).get(key) or {}
    return MATERIAL_NAMES.get(key) or t.cap(_public(mat.get("label") or key))


def _resources(m) -> str:
    v = m.value
    counted = v.get("counted") or {}
    factor = ((v.get("size") or {}).get("diameter_factor") or [None])[0]
    scope = [[w, _pub(t.cap(counted[k]))] for w, k in (("Metal counted", "metal"), ("Metal not counted", "metal_not_counted"),
             ("Water counted", "water"), ("Excluded", "left_out")) if counted.get(k)]
    if t.is_num(factor):
        said = "1/3" if abs(factor - 1 / 3) < 1e-3 else t.num(factor)
        scope.append(["Diameter, low scenario", f"{said} of the estimated diameter: 1998 KY26 and Kamoʻoalewa measured "
                      "2–3 times smaller than their H-based estimates"])
    content = []
    for key, mat in (v.get("material") or {}).items():
        if not isinstance(mat, dict):
            continue
        if isinstance(mat.get("grade_ppm"), dict):
            content.append([t.esc(_material(v, key)), t.esc(t.span(mat["grade_ppm"]["lo"], mat["grade_ppm"]["hi"], "g/t")),
                            "Platinum-group metals, bulk"])
        elif mat.get("grade_table") in (v.get("grade_table") or {}):
            pts = v["grade_table"][mat["grade_table"]]
            content.append([t.esc(_material(v, key)), t.esc(t.span(pts[0][1], pts[-1][1], "g/t")),
                            "Platinum-group metals in the metal phase; upper values (Cannon et al. 2023)"])
        if isinstance(mat.get("water_fraction"), dict):
            w = mat["water_fraction"]
            content.append([t.esc(_material(v, key)), t.esc(t.span(w["lo"] * 100, w["hi"] * 100, "%")), "Water, by mass"])
    bands = v.get("bands") or {}
    dark, bright = bands.get("dark_below"), bands.get("bright_from")
    band_said = {"any": "Any", "dark": f"&lt; {t.num(dark)}", "mid": f"{t.num(dark)}–{t.num(bright)}",
                 "bright": f"≥ {t.num(bright)}"}
    shares = lambda xs: "–" if not xs else (t.pct(xs[0]) if len(set(xs)) == 1 else " / ".join(t.pct(x) for x in xs))
    kinds = []
    for cls, table in (v.get("kinds") or {}).items():
        for band, rows in (table or {}).items():
            if not isinstance(rows, list):
                continue
            for r in rows:
                kinds.append([t.esc(t.cap(cls)), band_said.get(band, t.esc(band)), t.esc(_material(v, r["material"])),
                              t.esc(shares(r.get("share"))), t.esc(shares(r.get("hydrated"))) if r.get("hydrated") else ""])
    prices, market = v.get("prices") or {}, v.get("market") or {}
    caps = market.get("cap_kg") or {}
    price_rows = [[t.esc(el), t.esc(t.usd_range(row[0], row[-1]).replace("$", "")),
                   t.esc(t.count(int(caps[el]))) if t.is_num(caps.get(el)) else "Not capped"]
                  for el, row in (prices.get("usd_per_kg") or {}).items() if isinstance(row, list) and row]
    unpriced = counted.get("unpriced")
    years = prices.get("years") or []
    share = market.get("cap_share_of_supply")
    den = []
    def walk(name, tbl):
        if not isinstance(tbl, dict):
            return
        if t.is_num(tbl.get("lo")) and t.is_num(tbl.get("hi")):
            den.append([t.esc(name), t.esc(t.span(tbl["lo"], tbl["hi"], "")), _pub(t.cap(tbl["when"])) if tbl.get("when") else "Any albedo"])
        for key, sub in tbl.items():
            if isinstance(sub, dict):
                walk(f"{name}, {key.replace('_', ' ')}", sub)
    for cls, tbl in (m.priors.get("density") or {}).items():
        walk(t.cap(cls), tbl)
    return (_tbl(None, scope, "mkv")
            + '<h3 id="value-content">Content by meteorite analogue</h3>'
            + _tbl(["Analogue", "Content", "Of"], content, "mkv")
            + '<h3 id="value-shares">Analogues by taxonomic class</h3>'
            + _tbl(["Class", "Geometric albedo", "Analogue", "Share", "Hydrated"], kinds, "mdata")
            + '<p class="cite">Where shares differ: low / central / high scenario.</p>'
            + '<h3 id="value-prices">Prices and supply cap</h3>'
            + _tbl(["Metal", "Price ($/kg)", "Supply cap (kg)"], price_rows, "mdata", num={1, 2})
            + (f'<p class="cite">Price: USGS annual average, lowest to highest year, {years[0]}–{years[-1]}. Supply cap: '
               f'{t.pct(share)} of annual world mine supply; metal above it is counted in kilograms, unpriced.'
               + (f' {t.esc(unpriced)}: no list price; counted in kilograms only.' if unpriced else "") + "</p>"
               if years and t.is_num(share) else "")
            + '<h3 id="density">Bulk density by taxonomic class</h3>'
            + _tbl(["Class", "Bulk density (kg/m³)", "Applies when"], den, "mdata", num={1}))


def _observing(m) -> str:
    obs = m.observe
    rows = []
    for o in obs.get("observations", []):
        need = (obs.get("needs") or {}).get(o["id"]) or {}
        tiers = [f'V ≤ {t.num(x["max_mag"])}: {_public(x["label"])}' for x in need.get("tiers", [])]
        if need.get("fainter"):
            tiers.append(f'fainter: {_public(need["fainter"])}')
        rows.append([_pub(o["label"]), _pub(t.cap(o.get("gives"))), t.esc("; ".join(tiers))])
    gain, rank, window = obs.get("gain") or {}, obs.get("rank") or {}, obs.get("window") or {}
    defs = []
    if rank.get("said"):
        defs.append(["Ranking", _pub(t.cap(rank["said"]))])
    if gain.get("formula"):
        defs.append({"id": "gain", "cells": [f'Expected information gain ({t.esc(gain.get("unit") or "bits")})',
            f'<span class="f">{_formula(gain["formula"])}</span><br>'
            f'<var>p</var>: {_pub(gain.get("p"))}. <var>q</var>: {_pub(gain.get("q"))}. {_formula(gain.get("entropy") or "")}']})
    for key in ("pointable", "survey_only", "none"):
        said = window.get("observable" if key == "pointable" else key)
        if _public(said):
            defs.append([t.esc(TIER_HEADS.get(key, key)), _pub(t.cap(_public(said)))])
    return (_tbl(["Observation", "Constrains", "Aperture needed, by V magnitude"], rows, "crit3")
            + '<h3 id="observe-defs">Definitions</h3>' + _tbl(None, defs, "mkv"))


def _formula(text) -> str:
    """A formula from a method file in the reference layer's notation: italic symbols, true minus signs,
    subscripts, a centred dot for a product."""
    s = t.esc(text)
    s = s.replace("H2(", "<var>H</var><sub>2</sub>(").replace("log2(", "log<sub>2</sub>(")
    s = re.sub(r"(?<![\w>/])(gain|[pqx])(?![\w<])", r"<var>\1</var>", s)
    return s.replace(" * ", " · ").replace(" - ", " − ").replace("= -", "= −").replace("(-", "(−")


# The facts of ladder.toml that name no mission, by their public names.
FLOWN_NAMES = {"companies": "Asteroid-mining companies", "sonter_1998": "Sonter 1998", "keck_2012": "Keck study, 2012",
               "arm": "Asteroid Redirect Mission"}
# A source's publisher, by the host of its address: a link is cited by its public name, never by a bare host.
PUBLISHERS = {
    "science.nasa.gov": "NASA", "nasa.gov": "NASA", "jpl.nasa.gov": "NASA JPL", "ntrs.nasa.gov": "NASA Technical Reports",
    "ssd-api.jpl.nasa.gov": "JPL Small-Body Database", "planetary.org": "The Planetary Society", "phys.org": "Phys.org",
    "curation.isas.jaxa.jp": "JAXA sample curation", "global.jaxa.jp": "JAXA", "www8.cao.go.jp": "Cabinet Office of Japan",
    "cao.go.jp": "Cabinet Office of Japan", "cnsa.gov.cn": "China National Space Administration", "arxiv.org": "arXiv",
    "en.wikipedia.org": "Wikipedia", "astroforge.com": "AstroForge", "karmanplus.com": "Karman+",
    "nss.org": "National Space Society", "kiss.caltech.edu": "Keck Institute for Space Studies",
    "pubs.usgs.gov": "USGS Mineral Commodity Summaries",
}


def _publisher(url: str) -> str:
    host = (urlsplit(url).hostname or url).removeprefix("www.")
    return PUBLISHERS.get(host) or PUBLISHERS.get(".".join(host.split(".")[-2:])) or host


def _cited_links(text) -> list[str]:
    """Each address in a line of provenance as a link named by its publisher; a second page of one publisher is
    'NASA, page 2'."""
    out, seen, count = [], set(), {}
    for m in _URL.finditer("" if text is None else str(text)):
        url = m.group().rstrip(".,;)")
        if url in seen:
            continue
        seen.add(url)
        who = _publisher(url)
        count[who] = count.get(who, 0) + 1
        said = who if count[who] == 1 else f"{who}, page {count[who]}"
        out.append(f'<a href="{t.esc(url)}" rel="noopener">{t.esc(said)}</a>')
    return out


def _references(m) -> str:
    """Every publication the page cites, once: the resource model's, the density table's, the exceptions', and the
    pages behind each precedent mission, named by publisher."""
    v = m.value
    refs = [_pub(c) for c in ((v.get("exports") or {}).get("basis") or {}).get("sources", [])]
    den = (m.priors.get("density") or {}).get("cite")
    if den:
        refs.append(_pub(den) + " (bulk density)")
    refs += [_pub(g["cite"]) + f' ({t.esc(g["designation"])})' for g in (m.ledger.get("gone") or []) if g.get("cite")]
    prices = v.get("prices") or {}
    if prices.get("url"):
        refs.append(f'{_pub(prices.get("cite") or "")}: {", ".join(_cited_links(prices["url"]))}')
    for f in m.ladder.get("fact", []):
        if f.get("id") and f.get("source") and _URL.search(str(f["source"])):
            name = f.get("mission") or FLOWN_NAMES.get(f["id"]) or t.cap(f["id"].replace("_", " "))
            refs.append(f'<span id="f-{t.esc(f["id"])}">{t.esc(name)}, as of {t.date(f.get("as_of"))}: '
                        f'{", ".join(_cited_links(f.get("source")))}</span>')
    return f'<ul class="refs">{"".join(f"<li>{r}</li>" for r in refs)}</ul>'


METHOD_TOC = (("about", "Data and sample"), ("states", "Legend"), ("uncertainty", "Uncertainty"),
              ("missions", "Mission criteria"), ("ledger", "Data quality criteria"), ("difficulty", "Difficulty steps"),
              ("flown", "Sample-return precedents"), ("value", "Resource model"), ("observe", "Observation priority"),
              ("not-claimed", "Limitations"), ("sources", "Sources"))


def method_page(recs, sources, assets, data_date, method, tables=None) -> str:
    tables = tables or method_mod.load()
    toc = "".join(f'<li><a href="#{a}">{b}</a></li>' for a, b in METHOD_TOC)
    sec = lambda sid, body: f'<section class="sec" id="{sid}"><h2>{dict(METHOD_TOC)[sid]}</h2>{body}</section>'
    secs = (
        sec("about", _data(recs, data_date, method, tables))
        + sec("states", _legend())
        + sec("uncertainty", _uncertainty(recs, tables))
        + sec("missions", _missions(tables))
        + sec("ledger", _quality(tables))
        + sec("difficulty", _difficulty(tables))
        + sec("flown", _precedents(tables))
        + sec("value", _resources(tables))
        + sec("observe", _observing(tables))
        + sec("not-claimed", '<ul class="lim">' + "".join(f"<li>{t.esc(s)}</li>" for s in NOT_CLAIMED) + '</ul>')
        + sec("sources", '<h3 id="data-sources">Data sources</h3>' + t.sources_table(sorted(sources), sources)
              + '<h3 id="references">References</h3>' + _references(tables)))
    body = (f'<main class="page doc"><div class="lhead"><h1>Method</h1></div>'
            f'<details class="toc-m"><summary>On this page</summary><ul>{toc}</ul></details>'
            f'<div class="body"><nav class="toc" aria-label="On this page"><ul>{toc}</ul></nav>'
            f'<div class="secs">{t.define(secs, METHOD_TERMS)}</div></div></main>')
    return t.page(title=f"Method | {t.SITE}", body=body, kind="method", depth=0, assets=assets,
                  data_date=data_date, method=method, current=routes.METHOD)


# ---------------------------------------------------------------- entry point

def write_site(records, sources, out_dir, assets, *, data_date=None, method=None,
               tables=None) -> list[Path]:
    """Write every page under out_dir, and the font, and return the paths, in a fixed order."""
    recs = [_plain(r) for r in records]
    srcs = {sid: _plain(s) for sid, s in dict(sources).items()}
    for name in ("style", "app", "field_manifest"):
        if name not in assets:
            raise ValueError(f"assets is missing {name!r}")
    if data_date is None or method is None:
        if not recs:
            raise ValueError("no records: pass data_date and method")
        dates = sorted({r["data_date"] for r in recs})
        if len(dates) > 1:
            raise ValueError(f"records carry more than one data date: {dates}")
        data_date = data_date or dates[0]
        method = method or recs[0]["method"]
    keys = set()
    for r in recs:
        if not _KEY.fullmatch(r["key"]):
            raise ValueError(f"object key is not safe as a file name: {r['key']!r}")
        if r["key"] in keys:
            raise ValueError(f"duplicate object key: {r['key']!r}")
        keys.add(r["key"])
    tables = tables or method_mod.load()
    t.SPIN_SHARES = t.spin_lines(tables.priors["spin"]["thresholds_h"])
    observations = _observations(tables)
    gates = t.gate_lines(tables.missions)

    out = Path(out_dir)
    readout = assets.get("readout") or export_mod.readout([_record(r) for r in recs], tables)
    pages = [(routes.file_for(routes.FIELD), index_page(recs, assets, data_date, method, readout))]
    pages += [(routes.file_for(routes.entry(r["key"])), entry_page(r, srcs, assets, data_date, method, observations, gates))
              for r in sorted(recs, key=lambda r: r["key"])]
    pages += [
        (routes.file_for(routes.OBSERVE), observe_page(recs, srcs, assets, data_date, method, observations, tables)),
        (routes.file_for(routes.METHOD), method_page(recs, srcs, assets, data_date, method, tables)),
    ]
    written = []
    for name, text in pages:
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        written.append(path)
    if "font" not in assets:                    # the stylesheet names it beside itself: static/fonts/
        for name in FONT_FILES:
            path = out / "static" / "fonts" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FONTS / name, path)
            written.append(path)
    return written
