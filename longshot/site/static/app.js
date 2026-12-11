// The front page around the field: loading, URL state, the control strip, the legend line, the axes,
// the table view and the readout. It reads the pipeline's files from its own site and computes no
// probability: every chance it prints is a byte of the field file, every count a tally of its columns.
// Its words are the surface vocabulary of docs/design.md section 3: measured and estimated; a mission type's
// viability, Yes, No or a chance, counted as viable, estimated and not viable; diameter; Δv.
import { Field, glContext, ZMAX, MARK } from './field.js';

const $ = s => document.querySelector(s);
const form = $('#controls'), plot = $('#plot'), canvas = $('#field'), axes = $('#axes'), tip = $('#tip');
const legendBox = $('#legend'), tableBox = $('#table'), readout = $('#readout');
const E = form.elements;
const TYPES = { f32: Float32Array, u8: Uint8Array, u16: Uint16Array, i32: Int32Array, u32: Uint32Array };
// The mission types, their names and their conditions, from the manifest (export.mission_list): the app holds none.
// GATES[m]: [{ id, short, label, column }], a condition's byte column in the field file.
let MISSIONS = [], MISSION_NAME = {}, GATES = {};
const VIABILITY = 'Mission viability', YES = 'Yes', NO = 'No';
const PAGE = 50;
const title = document.title;
// S is the page's whole state; the URL holds it. dv 0: no cut-off. dir 0: the column's own direction.
const S = { view: 'chart', m: '', dv: 0, q: '', a: '', sort: '', dir: 0, page: 0 };
// n rocks in the field file; the asteroids with no brightness on file follow them as rows n..N-1 (the manifest's unplaced).
// keys: [key, designation, name, number] per rock. near: 1 where a row is under Max Δv and matches the search.
// full: 1 where it is also not ruled out by the mission chosen; the rest are faint.
let man, cols, n = 0, N = 0, field = null, keys = null, loose = [], index = null, hay = null, near, full, lost = '';
let listed = null, opener = null, loading = null, defaults = null, sel = -1, typing = false, typed = 0, named = false;
const cache = new Map();

const own = url => {
  if (new URL(url, document.baseURI).origin !== location.origin) throw new Error('not this site: ' + url);
  return fetch(url).then(r => r.ok ? r : Promise.reject(new Error(r.status + ' ' + url)));
};
const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const norm = s => s.normalize('NFD').toLowerCase().replace(/[^a-z0-9]/g, '');
const terms = row => row.slice(1, 4).filter(v => v != null && v !== '').map(v => norm(`${v}`)).join(' ');
const count = v => v.toLocaleString('en');
// An estimate to two significant figures (docs/design.md section 6), in metres with a comma separator.
// The same string as templates.py sig2: the four figures the pipeline wrote are restored first, since the
// field file holds 32-bit floats (1.55 arrives as 1.5499999), and a tie goes up on both sides.
const sig2 = v => {
  if (!v) return '0';
  v = +v.toPrecision(4);
  const d = 1 - Math.floor(Math.log10(Math.abs(v))), r = Math.round(v * 10 ** d) / 10 ** d;
  return d > 0 ? r.toFixed(d) : count(Math.round(r));
};
// An entry's URL (longshot/site/routes.py): /a/<key>, written to a/<key>.html.
const entryPath = key => `/a/${encodeURIComponent(key)}`;
const entryUrl = key => new URL(entryPath(key), location.origin);
const k = s => `<span class="k">${s}</span>`;                          // apparatus words: a label beside its value

// ---- the marks: one set for the legend and the table; style.css draws each (.g-measured ...) ----

// The classes are the site's (templates.glyph): limit is a bound's dashed outline, prior an estimate's dot, priorz
// that dot as the zoomed field draws it, pass a viable one's filled rock.
const G = Object.fromEntries(Object.entries({ measured: 'measured', bound: 'limit', estimated: 'prior', estimatedz: 'priorz', viable: 'pass' })
  .map(([mark, c]) => [mark, `<i class="g g-${c}" aria-hidden="true"></i>`]));
// The size row's two-bit state: 3 measured, 2 a bound, 1 estimated, 0 estimated with a source not checked. On the
// surface a bound is measured (a source gives it) and both of the others are estimated; the site shows no more.
const sizeState = r => cols.state[r] & 3;
const measured = r => sizeState(r) >= 2;
const glyphOf = r => G[!measured(r) ? 'estimated' : sizeState(r) === 3 ? 'measured' : 'bound'];

// ---- rows: the rocks, then the asteroids with no rock ------------------------------------------

const rowOf = r => r < n ? keys?.[r] : loose[r - n];
const keyOf = r => rowOf(r)?.[0] ?? '';
const nameOf = r => { const row = rowOf(r); return row ? row[2] || row[1] : ''; };
const dvOf = r => r < n ? cols.dv[r] : typeof loose[r - n]?.[4] === 'number' ? loose[r - n][4] : NaN;
// A viability by the pipeline's status code: 0 No, 1 estimated (a chance), 2 Yes. An asteroid with no rock is No for
// every mission type (docs/mvp.md section 5, unplaced).
const statusOf = (r, m) => r < n ? cols['status_' + m][r] : 0;
const chanceOf = (r, m) => r < n ? cols['p_' + m][r] / 255 : NaN;
// A chance as the entry prints it: the file's whole percentage (0 and 100 are <1% and >99%).
const pctText = p => p <= 0 ? '<1%' : p >= 100 ? '>99%' : p + '%';
const viabilityOf = (r, m) => { const s = statusOf(r, m); return s === 2 ? YES : s === 0 ? NO : pctText(cols['pct_' + m][r]); };
// A condition's byte (export.py): 255 Yes, 254 No, 253 not assessed, else the chance it is met, in percent.
const gateOf = (r, g) => r < n && cols[g.column] ? cols[g.column][r] : 253;
const gateText = v => v === 255 ? YES : v === 254 ? NO : v === 253 ? '' : pctText(v);
// A measured diameter to the precision the field file keeps (four figures at most), in metres.
const metres = v => count(+(+v).toPrecision(4));
const rowAt = key => index?.get(key) ?? -1;

// ---- start ----------------------------------------------------------------------------------

async function start() {
  const base = new URL($('meta[name=field-manifest]').content, document.baseURI);
  man = await (await own(base)).json();
  // The field file is gzipped by the build (export.py): the host compresses by content type, and not this one.
  const packed = (await own(new URL(man.file, base))).body.pipeThrough(new DecompressionStream('gzip'));
  const buf = await new Response(packed).arrayBuffer();
  // The names come after the rocks: asked for first, they would share the line and hold up the first frame.
  const names = () => own(new URL(man.keys_file, base)).then(r => r.json());
  const wait = names().catch(names);                                    // once more before giving up
  wait.catch(() => {});                                                 // handled below, after the field is up
  n = man.n;
  loose = man.unplaced || [];
  N = n + loose.length;
  near = new Uint8Array(N).fill(1);
  full = new Uint8Array(N).fill(1);
  cols = {};
  for (const { name, type, offset } of man.columns) {                   // a view where the offset allows, else a copy
    const T = TYPES[type];
    cols[name] = offset % T.BYTES_PER_ELEMENT ? new T(buf.slice(offset, offset + n * T.BYTES_PER_ELEMENT)) : new T(buf, offset, n);
  }
  missionTypes();
  overviewEl = readout?.querySelector('.overview');                   // the index's place, kept should a summary replace it
  listen();
  const gl = canvas && glContext(canvas);
  if (gl) {
    field = new Field(canvas, gl, cols, n, { view: drawAxes, hover, pick: i => i >= 0 ? keys && select(keys[i][0], false) : S.a && select('', false) });
  } else {
    note('This browser has no WebGL2, so the chart is not drawn. The table lists every asteroid.');
    for (const c of E.view instanceof RadioNodeList ? E.view : [E.view]) if (c?.value === 'chart') c.disabled = true;
    if (zoomGroup) for (const b of zoomGroup.querySelectorAll('button')) b.disabled = true;
  }
  read(!gl);
  if (!gl && S.view !== 'table') { S.view = 'table'; write(true); }
  apply();
  try {
    keys = await wait;
    index = new Map([...keys.map((k, i) => [k[0], i]), ...loose.map((k, i) => [k[0], n + i])]);
    hay = [...keys.map(terms), ...loose.map(terms)];
  } catch {                                                             // the chart stays; nothing in it has a name
    lost = 'Names not loaded';
    Object.assign(E.q, { disabled: true, placeholder: lost });
    say(lost);
  }
  named = true;
  buildIndex();
  if (S.a && index && !index.has(S.a)) { S.a = ''; write(true); }       // a key this data does not hold
  apply();
  window.longshot = { field, state: S, manifest: man, keys, cols, rows: () => rows().slice(), select,   // for tools/browser_check.py
    index: () => ({ items: items.flatMap((it, k) => it.gap ? [] : it.h ? [[it.h, it.c]] : k === 0 ? [[sections[it.s].h, it.c], it.r] : [it.r]),
      rows: items.filter(isRow).length, drawn: ispace ? ispace.querySelectorAll('.ir').length : 0 }) };
}

// A line in the figure where the chart would be: no WebGL2, or the files did not load.
function note(text) {
  if (canvas) canvas.hidden = true;
  if (axes) axes.hidden = true;
  const p = document.createElement('p');
  p.className = 'plot-note';
  p.textContent = text;
  plot?.append(p);
}

// ---- state: the URL holds it ------------------------------------------------------------------

// A cut-off from the URL or the slider: within the slider's range, on its steps; at its top, none.
function ceiling(v) {
  const { min, max, step } = E.dv, s = +step || 0.1;
  if (!(v < +max)) return 0;
  v = +(Math.round(Math.max(+min, v) / s) * s).toFixed(3);
  return v < +max ? v : 0;
}
function read(table = false) {
  const p = new URLSearchParams(location.search), s = p.get('sort') || '';
  S.view = p.get('view') === 'table' || (table && !p.get('view')) ? 'table' : 'chart';
  S.m = MISSIONS.includes(p.get('m')) ? p.get('m') : '';
  S.dv = ceiling(parseFloat(p.get('dv')));
  S.q = p.get('q') || '';
  S.a = p.get('a') || '';
  S.sort = TCOLS[s.replace(/^-/, '')] ? s.replace(/^-/, '') : '';
  if (!tcols().includes(S.sort)) S.sort = '';                           // a column this mission hides: not kept in the address
  S.dir = S.sort ? (s[0] === '-' ? -1 : 1) : 0;
  S.page = Math.max(0, (parseInt(p.get('page'), 10) || 1) - 1);
  listed = null;
  write(true);                                                          // the address says what is shown
}
function write(replace) {
  const p = new URLSearchParams();
  if (S.a) p.set('a', S.a);
  if (S.m) p.set('m', S.m);
  if (S.dv) p.set('dv', S.dv);
  if (S.q) p.set('q', S.q);
  if (S.view === 'table') {
    p.set('view', 'table');
    if (S.sort) p.set('sort', (S.dir < 0 ? '-' : '') + S.sort);
    if (S.page) p.set('page', S.page + 1);
  }
  const url = location.pathname + (`${p}` && '?' + p) + location.hash;
  if (url === location.pathname + location.search + location.hash) return;
  // A browser may refuse a call that comes too often (WebKit: over 100 in 10 seconds). The page is right
  // without it, and the next call writes the whole state again.
  try { history[replace ? 'replaceState' : 'pushState'](null, '', url); } catch {}
}

// Everything on the page from S.
function apply() {
  setControl('view', S.view);
  setControl('m', S.m);
  E.dv.value = S.dv || E.dv.max;
  if (E.q.value !== S.q) E.q.value = S.q;
  showDv();
  field?.setMission(S.m);
  filter();
  view();
  sel = rowAt(S.a);
  field?.select(sel < n ? sel : -1);
  if (sel >= 0 && sel < n) field?.reveal(sel);
  if (named) show(S.a);                                                 // before the names load, a key cannot be checked
}
// A radio group named `name`. (Its value cannot be set to "" through the list.)
function setControl(name, value) {
  const el = E[name];
  if (!el) return;
  for (const c of el instanceof RadioNodeList ? el : [el]) c.checked = c.value === value;
}
// The slider's value; its label carries the unit, "Max Δv (km/s)".
const showDv = () => { const out = E['dv-value']; if (out) out.value = (S.dv || +E.dv.max).toFixed(1); };

function select(key, focus) {
  if (key && !S.a) { opener = document.activeElement; fromIndex = !!ilist?.contains(opener); }   // closing gives the focus back
  const was = S.a;
  S.a = key;
  write();
  sel = rowAt(key);
  field?.select(sel >= 0 && sel < n ? sel : -1);
  if (sel >= 0 && sel < n) field?.reveal(sel);
  show(key, focus);
  renderIndex();                                                       // the selected row's mark
  if (S.view === 'table') markRow();                                    // the rows stay, so the link that opened it can take the focus back
  // the focus goes back where it came from; an index row is drawn afresh, so to the closed asteroid's row if it is drawn
  const back = () => opener?.isConnected && opener !== document.body && opener.getClientRects().length ? opener
    : fromIndex ? focusRow(rowAt(was)) || ilist : null;
  if (!key && focus) (back() || (S.view === 'table' ? E.q : canvas))?.focus();
}

// ---- the filter: Max Δv, the search and the mission --------------------------------------------

// What a row must hold to match: the query in one of its designation, name or number, spaces and
// case aside; or, when no row holds that, each of the query's words somewhere in the three.
function matcher(text) {
  const q = norm(text), words = text.split(/\s+/).map(norm).filter(Boolean);
  if (!q || !hay) return null;
  const whole = h => h.includes(q);
  return hay.some(whole) ? whole : h => words.every(w => h.includes(w));
}
// A mission's ruled-out asteroids leave the filter like those over Max Δv: faint in the chart, not in the table.
function filter() {
  const match = matcher(S.q);
  for (let r = 0; r < N; r++) {
    near[r] = (!S.dv || dvOf(r) <= S.dv + 1e-6) && (!match || match(hay[r])) ? 1 : 0;
    full[r] = near[r] && (!S.m || statusOf(r, S.m) >= 1) ? 1 : 0;
  }
  if (field) { field.mask.set(full.subarray(0, n)); field.masked(); }
  listed = null;
  if (field && field.hot >= 0 && !field.mask[field.hot]) field.hover(-1);
  legend();
  queueIndex();                                                        // the readout's index follows every filter
}
// The rows the table lists: those in the filter. Sorted.
function rows() {
  if (listed) return listed;
  const out = [];
  for (let r = 0; r < N; r++) if (full[r]) out.push(r);
  const k = sortKey(), d = sortDir(), v = sortValues(k), dv = sortValues('dv');
  out.sort((a, b) => v[a] < v[b] ? -d : v[a] > v[b] ? d : dv[a] - dv[b]);
  return listed = out;
}
// A line under the search box: no match, no rock, names missing.
function say(text) {
  let msg = form.querySelector('.find-msg');
  if (!msg && text) {
    msg = Object.assign(document.createElement('p'), { className: 'find-msg' });
    msg.setAttribute('aria-live', 'polite');
    E.q.insertAdjacentElement('afterend', msg);
  }
  if (msg) msg.textContent = text || lost;
}
function matches(text) {
  const match = matcher(text), out = [];
  if (!match) return out;
  for (let r = 0; r < N; r++) if (match(hay[r])) out.push(r);
  return out;
}
// The match Enter opens: one whose designation, name or number is the query; else one that starts with it; else the first.
function best(text) {
  const q = norm(text);
  let pick = -1, least = 3;
  if (!q || !hay) return -1;
  const match = matcher(text);
  for (let r = 0; r < N; r++) {
    if (!match(hay[r])) continue;
    const t = hay[r].split(' '), s = t.includes(q) ? 0 : t.some(v => v.startsWith(q)) ? 1 : 2;
    if (s < least || (s === least && pick >= 0 && !full[pick] && full[r])) { least = s; pick = r; }
  }
  return pick;
}
function find() {
  const r = best(S.q);
  if (r < 0) { say(S.q.trim() && hay ? 'No match' : ''); return; }
  say(r < n ? '' : 'Not shown: no brightness on file');
  select(keyOf(r), true);
}
function suggest() {
  let list = E.q.list;
  if (!list) {
    list = Object.assign(document.createElement('datalist'), { id: 'q-list' });
    form.append(list);
    E.q.setAttribute('list', list.id);
  }
  list.innerHTML = S.view === 'table' ? '' : matches(S.q).slice(0, 12)
    .map(r => `<option value="${esc(nameOf(r))}">${rowOf(r)[2] ? esc(rowOf(r)[1]) : ''}</option>`).join('');
}

// ---- the legend line: what is shown, its two marks, and what is not shown, counted under the filter ----

// The counts under the filter. Shown is measured plus estimated (plus, in the table, the rows with no
// brightness); the asteroids over Max Δv or not matching the search are the rest of the total.
function tally() {
  const t = { shown: 0, measured: 0, estimated: 0, viable: 0, chance: 0, not: 0, loose: 0 };
  for (let r = 0; r < N; r++) {
    if (!near[r]) continue;
    if (r >= n) { t.loose++; continue; }                                // counted apart in every state, never as not viable
    if (!full[r]) { t.not++; continue; }
    t.shown++;
    if (measured(r)) t.measured++; else t.estimated++;
    if (S.m) { if (statusOf(r, S.m) === 2) t.viable++; else t.chance++; }
  }
  return t;
}
function legend() {
  if (!legendBox) return;
  const table = S.view === 'table', zoomed = !!field?.zoomed && !table, t = tally(), on = !!S.m;
  if (table && !on) t.shown += t.loose;                                 // the table lists them, with no diameter
  legendBox.innerHTML = legendHtml(t, { table, zoomed, on });
  legendBox.dataset.m = on ? '1' : '0';
}
// The legend is a key (docs/design.md section 8): the total, then a line per thing the marks say, each a grey label
// and its states with their counts. Diameter: how the height on the chart is known. Mission viability: with a mission
// type chosen; with All the line keeps its place, unseen and unread. Every item keeps one width whatever its count and
// every line is always there, so the legend, and the chart below it, never change height. gen.legend writes the same.
function legendHtml(t, { table, zoomed, on }) {
  const item = (key, g, word, v, after = '', shown = true) =>
    `<li class="c"${shown ? ` data-k="${key}"` : ''}>${g}${word}<span class="n">${shown ? count(v) : ''}</span>${after}</li>`;
  // a row: its label, then its items; the label keeps its own column, so a wrapped item stays under its row
  const row = (word, items, v = false) => {
    const hide = v && !on ? ' aria-hidden="true"' : '';
    return `<li class="lrow${v ? ' v' : ''}"><span class="lab"${hide}>${word}</span><ul class="items"${hide}>${items}</ul></li>`;
  };
  return '<ul>' +
    `<li data-k="shown" class="tot"><span class="n">${count(t.shown)}</span> of <span class="n">${count(N)}</span> reachable asteroids</li>` +
    row('Diameter',
      item('measured', G.measured, 'Measured', t.measured) +
      item('estimated', zoomed ? G.estimatedz : G.estimated, 'Estimated from brightness', t.estimated) +
      item('loose', '', 'No brightness', t.loose, table ? '' : '<span class="aft">(not drawn)</span>')) +
    row(VIABILITY,
      item('viable', table ? '' : G.viable, 'Viable', t.viable, '', on) +
      item('chance', '', 'Estimated', t.chance, '', on) +
      item('not', '', 'Not viable', t.not, '', on), true) + '</ul>';
}

// ---- chart / table ----------------------------------------------------------------------------

function view() {
  const table = S.view === 'table';
  if (plot) plot.hidden = table;
  if (tableBox) tableBox.hidden = !table;
  if (zoomGroup) zoomGroup.hidden = table;
  if (table) renderTable();
  legend();
  suggest();
  queueIndex();                                                        // in the table the index ignores the chart's zoom
}

// The table's columns: heading ("Quantity (unit)", the unit never in the cells), numeric, the direction a first
// click sorts, and what each row sorts by. missionTypes() adds a column per mission type, keyed by its id, and one
// per condition, keyed "<mission>-<condition>"; each knows its group (docs/design.md section 8, the table).
const TCOLS = {
  ast: { h: 'Asteroid', dir: 1, of: r => ((r < n ? cols.named[r] : rowOf(r)?.[2]) ? '0' : '1') + nameOf(r).toLowerCase() },   // names, then designations
  dv: { h: 'Δv (km/s)', num: true, dir: 1, of: r => { const v = dvOf(r); return isNaN(v) ? Infinity : v; } },
  size: { h: 'Diameter (m)', num: true, dir: -1, of: r => r < n ? cols.size_q50[r] : -1 },
};
// Yes first, then the chances, highest first, then No.
const missionKey = (r, m) => { const s = statusOf(r, m); return s === 2 ? 2 : s === 1 ? chanceOf(r, m) : s - 1; };
const gateKey = (r, g) => { const v = gateOf(r, g); return v === 255 ? 2 : v === 254 ? -1 : v === 253 ? -2 : v / 100; };
// The mission types from the manifest; without them (an older field file), from the control's own segments.
function missionTypes() {
  const listed = man.missions || [...(E.m instanceof RadioNodeList ? E.m : [])].filter(c => c.value)
    .map(c => ({ id: c.value, label: c.parentElement.textContent.trim(), gates: [] }));
  MISSIONS = listed.map(m => m.id).filter(m => cols['status_' + m]);
  for (const m of listed) {
    if (!MISSIONS.includes(m.id)) continue;
    MISSION_NAME[m.id] = m.label;
    GATES[m.id] = (m.gates || []).filter(g => cols[g.column]).map(g => ({ ...g, key: `${m.id}-${g.id}` }));
    TCOLS[m.id] = { h: m.label, card: `${m.label} viability`, dir: -1, of: r => missionKey(r, m.id), mission: m.id };
    for (const g of GATES[m.id]) TCOLS[g.key] = { h: g.short, note: g.label, card: g.label, dir: -1, of: r => gateKey(r, g), gate: g };
  }
}
const sorted = {};
// Each column's sort values, computed once (the names only once they have loaded).
const sortValues = k => {
  if (sorted[k] && !(k === 'ast' && !sorted[k].named && keys)) return sorted[k];
  const v = Array.from({ length: N }, (_, r) => TCOLS[k].of(r));
  v.named = !!keys;
  return sorted[k] = v;
};
// With no mission type, one viability column per type; with one chosen, its conditions and then its viability.
const tcols = () => ['ast', 'dv', 'size', ...(S.m ? [...GATES[S.m].map(g => g.key), S.m] : MISSIONS)];
// The heading over the viability columns: "Mission viability", or the chosen type's own.
const group = () => S.m ? `${MISSION_NAME[S.m]} viability` : VIABILITY;
const sortKey = () => S.sort && tcols().includes(S.sort) ? S.sort : (S.m || 'dv');
const sortDir = () => S.sort === sortKey() && S.dir ? S.dir : TCOLS[sortKey()].dir;

let tbl, pager;
function tableShell() {
  if (tbl || !tableBox) return;
  tbl = tableBox.querySelector('table');
  if (!tbl) {
    tableBox.insertAdjacentHTML('beforeend', '<div class="tscroll"><table class="ftbl"><caption class="vh">Reachable asteroids</caption><thead></thead><tbody></tbody></table></div>');
    tbl = tableBox.querySelector('table');
  }
  if (!tbl.tHead) tbl.createTHead();
  if (!tbl.tBodies.length) tbl.createTBody();
  pager = tableBox.querySelector('.pager');
  if (!pager) {
    tableBox.insertAdjacentHTML('beforeend', '<div class="pager"><output name="rows"></output><button type="button" class="btn" name="page-prev">Previous</button><button type="button" class="btn" name="page-next">Next</button></div>');
    pager = tableBox.querySelector('.pager');
  }
  // the pager's controls: named, and either in the form or in the pager
  const named = name => E[name] || pager.querySelector(`[name="${name}"]`);
  pager = { rows: named('rows'), prev: named('page-prev'), next: named('page-next') };
  tbl.tHead.addEventListener('click', e => {
    const b = e.target.closest('button[data-sort]');
    if (!b) return;
    const k = b.dataset.sort;
    S.dir = sortKey() === k ? -sortDir() : TCOLS[k].dir;
    S.sort = k; S.page = 0; listed = null;
    write(true); renderTable();
    tbl.tHead.querySelector(`button[data-sort="${k}"]`)?.focus();
  });
  const turn = by => () => {
    S.page += by;
    write(true); renderTable();
    tableBox.querySelector('.tscroll')?.scrollTo?.(0, 0);
    const [was, other] = by < 0 ? [pager.prev, pager.next] : [pager.next, pager.prev];
    if (was.disabled && !other.disabled) other.focus();                // the end of the list: focus is not dropped to the page
  };
  pager.prev.addEventListener('click', turn(-1));
  pager.next.addEventListener('click', turn(1));
}
// A viability or a condition: Yes or No, measured, so no mark; or a chance with the estimate's dot.
function valueCell(text, estimated) {
  return estimated ? `<span class="vc">${G.estimated}<span class="vh">estimated, </span>${text}</span>` : `<span class="vc">${text}</span>`;
}
function missionCell(r, m) { return valueCell(viabilityOf(r, m), statusOf(r, m) === 1); }
function gateCell(r, g) { const v = gateOf(r, g); return valueCell(gateText(v), v <= 100); }
// The diameter with its mark: a measured one as its value, an estimate as its 90% interval (the legend says which).
// A row with no rock has no brightness to estimate from.
function sizeCell(r) {
  if (r >= n) return 'no brightness on file';
  return `<span class="sz">${glyphOf(r)}<span class="vh">${measured(r) ? 'measured' : 'estimated, 90% interval'}, </span>` +
    (measured(r) ? metres(cols.size_q50[r]) : `${sig2(cols.size_q05[r])}–${sig2(cols.size_q95[r])}`) + '</span>';
}
function markRow() {
  for (const tr of tbl?.tBodies[0]?.rows || []) tr.classList.toggle('sel', !!S.a && tr.dataset.k === S.a);
}
function renderTable() {
  tableShell();
  if (!tbl) return;
  const all = rows(), total_ = all.length, pages = Math.max(1, Math.ceil(total_ / PAGE));
  if (S.page >= pages) { S.page = pages - 1; write(true); }
  const cs = tcols(), k = sortKey(), d = sortDir(), base = cs.filter(c => !TCOLS[c].mission && !TCOLS[c].gate);
  // two header rows: the asteroid's own columns span both; the viability columns sit under their group's heading
  const th = (c, span) => `<th scope="col"${span ? ' rowspan="2"' : ''} class="${TCOLS[c].num ? 'num' : ''}${TCOLS[c].mission || TCOLS[c].gate ? ' vcol' : ''}"` +
    `${c === k ? ` aria-sort="${d > 0 ? 'ascending' : 'descending'}"` : ''}><button type="button" data-sort="${c}">` +
    `${TCOLS[c].note ? `<dfn title="${esc(TCOLS[c].note)}">${esc(TCOLS[c].h)}</dfn>` : esc(TCOLS[c].mission && S.m ? 'Overall' : TCOLS[c].h)}</button></th>`;
  const grouped = cs.length - base.length;
  tbl.tHead.innerHTML = '<tr>' + base.map(c => th(c, grouped)).join('') +
    (grouped ? `<th scope="colgroup" colspan="${grouped}" class="grp">${esc(group())}</th></tr><tr>` + cs.slice(base.length).map(c => th(c)).join('') : '') + '</tr>';
  let h = '';
  for (const r of all.slice(S.page * PAGE, S.page * PAGE + PAGE)) {
    const row = rowOf(r), key = keyOf(r), dv = dvOf(r);
    h += `<tr data-k="${esc(key)}"${key && key === S.a ? ' class="sel"' : ''}>`;
    for (const c of cs) {
      if (c === 'ast') h += `<td class="ast">${row ? `<a href="${entryPath(key)}">${esc(row[2] || row[1])}</a>${row[2] ? `<span class="nm">${esc(row[1])}</span>` : ''}` : ''}</td>`;
      else if (c === 'dv') h += `<td class="num dvc${isNaN(dv) ? ' none' : ''}" data-l="${TCOLS.dv.h}">${isNaN(dv) ? 'not on file' : dv.toFixed(3)}</td>`;
      else if (c === 'size') h += `<td class="num szc" data-l="${TCOLS.size.h}">${sizeCell(r)}</td>`;
      else h += `<td class="mis" data-l="${esc(TCOLS[c].card)}">${TCOLS[c].gate ? gateCell(r, TCOLS[c].gate) : missionCell(r, c)}</td>`;
    }
    h += '</tr>';
  }
  if (!total_) h = `<tr class="empty"><td colspan="${cs.length}">${S.q.trim() && matches(S.q).length ? 'None under these filters' : 'No asteroid matches'}</td></tr>`;
  tbl.tBodies[0].innerHTML = h;
  pager.rows.value = total_ ? `Rows ${count(S.page * PAGE + 1)}–${count(Math.min(total_, S.page * PAGE + PAGE))} of ${count(total_)}` : 'No rows';
  pager.prev.disabled = S.page <= 0;
  pager.next.disabled = S.page >= pages - 1;
  legend();
}

// ---- the readout: the named list by default; a selected asteroid's summary, lifted from its entry ----

async function show(key, focus) {
  if (!readout || (readout.dataset.key || '') === key) { if (focus && key) readout.querySelector('h2')?.focus(); return; }
  loading?.abort();
  if (!defaults) defaults = [...readout.childNodes];
  if (!readout.dataset.key && ilist) listTop = ilist.scrollTop;          // leaving the index: where it was scrolled to
  readout.dataset.key = key;
  if (!key) {
    readout.replaceChildren(...defaults);
    document.title = title;
    if (ilist) { ilist.scrollTop = listTop; renderIndex(); }            // back where the visitor left it
    return;
  }
  const r = rowAt(key), row = r >= 0 ? rowOf(r) : null, url = entryUrl(key);
  // Until the entry's summary arrives: the name, and the number and designation beside it where the name is not the designation.
  const box = document.createElement('div');
  box.className = 'selected';
  box.innerHTML = `<div class="sel-head"><div><h2 tabindex="-1">${esc(row ? row[2] || row[1] : '')}</h2></div>` +
    '<button type="button" class="btn" data-close>Close</button></div><div class="sel-body"></div>';
  // Full details comes with the summary, below it: never alone at the top, then pushed down as the summary arrives
  const go = () => box.insertAdjacentHTML('beforeend',
    `<div class="sel-go"><a class="btn btn-solid" data-open href="${esc(url.href)}">Full details for ${esc(row ? row[2] || row[1] : '')}</a></div>`);
  box.querySelector('[data-close]').onclick = () => select('', true);
  readout.replaceChildren(box);
  readout.scrollTop = 0;
  if (focus) box.querySelector('h2').focus();
  const body = box.querySelector('.sel-body'), ctl = loading = new AbortController();
  try {
    // prefetched on hover, the summary is here already and fills the readout in this same step
    const got = cache.get(key) || await loadEntry(key);
    if (ctl.signal.aborted) return;
    body.innerHTML = got.html;
    go();
    // The summary opens with the asteroid's name: Close joins that line, and the placeholder heading goes.
    const head = body.querySelector('.ehead') || body.querySelector('h2')?.parentElement, h2 = body.querySelector('h2');
    if (head && h2) {
      h2.tabIndex = -1;
      const placeholder = box.querySelector('.sel-head'), held = placeholder.contains(document.activeElement);
      head.append(box.querySelector('[data-close]'));
      placeholder.remove();
      if (held || (focus && document.activeElement === document.body)) h2.focus();
    } else if (!row) box.querySelector('.sel-head h2').textContent = got.name;
    document.title = got.title || title;
  } catch (err) {
    if (ctl.signal.aborted) return;
    body.innerHTML = '<p class="none">Summary not loaded</p>';
    go();                                                              // the asteroid's page may still open
  }
}

// An asteroid's summary, lifted from its page: from the cache, or fetched once however many ask for it.
const pending = new Map();
function loadEntry(key) {
  if (cache.has(key)) return Promise.resolve(cache.get(key));
  if (pending.has(key)) return pending.get(key);
  const url = entryUrl(key);
  const job = (async () => {
    const res = await fetch(url);
    if (!res.ok) throw new Error(res.status);
    const doc = new DOMParser().parseFromString(await res.text(), 'text/html');
    const main = doc.getElementById('entry'), summary = main?.querySelector('#summary');
    if (!summary) throw new Error('no summary');
    for (const at of ['href', 'src']) {                                   // resolved against the entry's own address, and its anchors are its own
      for (const el of summary.querySelectorAll(`[${at}]`)) el.setAttribute(at, new URL(el.getAttribute(at), url).href);
    }
    for (const h of summary.querySelectorAll('h1')) {                     // the page's heading is the readout's second level
      const h2 = doc.createElement('h2');
      for (const { name, value } of h.attributes) h2.setAttribute(name, value);
      h2.append(...h.childNodes);
      h.replaceWith(h2);
    }
    const got = { html: summary.outerHTML, title: doc.title, name: main.querySelector('h1')?.textContent.trim() || '' };
    cache.set(key, got);
    return got;
  })();
  pending.set(key, job);
  job.catch(() => {}).finally(() => pending.delete(key));
  return job;
}
// A rock or a row the pointer rests on, or a row the focus is on: its summary fetched ahead, so a click shows it at once.
let ahead = 0;
function prefetch(r) {
  clearTimeout(ahead);
  if (r < 0 || r >= n || !keys) return;
  const key = keys[r][0];
  if (!cache.has(key)) ahead = setTimeout(() => loadEntry(key).catch(() => {}), 120);   // a rest, not a pointer passing over
}

// ---- the index: the readout's home, every asteroid the chart shows, by Δv (CAP-32) -------------------

// The asteroids in the filters (Max Δv, the mission type, Find) and, in the chart, in view at its zoom: Named, then
// Others, each by Δv, cheapest first, as the readout's named list was. A virtual list: every item is ROW px tall, so
// the scroll position says which items to draw, and only those (about 30) are in the page, whatever the count; the
// row that has the focus is always drawn, so the focus never drops out of the list. Hovering a row rings its rock in
// the chart; hovering a rock marks its row; a row is a link to the asteroid, which the page's link handler opens in
// the readout. The arrow keys, Page Up and Down, Home and End move the focus through it.
const ROW = 30;                                                       // style.css .ir and .isec: the same height
// The one blank between the sections is half a row (style.css .igap): every item after it sits SHAVE px higher.
const SHAVE = ROW / 2;
let gapK = -1;                                                         // the blank's item, or -1 with one section
const yOf = k => k * ROW - (gapK >= 0 && k > gapK ? SHAVE : 0);         // an item's top, in the list's coordinates
const kAt = y => Math.floor((gapK >= 0 && y >= yOf(gapK + 1) ? y + SHAVE : y) / ROW);   // the item at a height
let overviewEl = null, ilist = null, ihead = null, iwin = null, ikeep = null, ispace = null, items = [], posOf = null, order = null;
let sections = [];                                                     // [{h, c}]: each section's name and count
let listTop = 0, lastView = '', queued = false, fromIndex = false, version = 0, drawn = '', focusR = -1;
const inView = r => {
  if (!field || S.view !== 'chart' || field.z <= 1.001) return true;
  const V = field.V, dv = cols.dv[r], ly = field.ly[r];
  return dv >= V.x0 && dv <= V.x1 && ly >= V.y0 && ly <= V.y1;
};
// The items: rows {r, p, c, s} (the row, its place in its section, the section's size, the section) and, before every
// section but the first, a blank {gap, s} that ends the section before it, then its heading {h, c, s}. Every item is ROW
// tall, the blank too. The first section's heading is the pinned one at the top of the list, which always names the
// section scrolled into.
function indexItems() {
  order ||= Array.from({ length: n }, (_, i) => i).sort((a, b) => cols.dv[a] - cols.dv[b] || (keyOf(a) < keyOf(b) ? -1 : 1));
  const named = [], others = [];
  for (const r of order) if (full[r] && inView(r)) (cols.named[r] ? named : others).push(r);
  const out = [];
  posOf = new Int32Array(n).fill(-1);
  sections = [];
  gapK = -1;
  for (const [h, rs] of [['Named asteroids', named], ['Asteroid designation', others]]) {
    if (!rs.length) continue;
    const s = sections.push({ h, c: rs.length }) - 1;
    if (s) { gapK = out.length; out.push({ gap: true, s: s - 1 }, { h, c: rs.length, s }); }
    rs.forEach((r, p) => { posOf[r] = out.length; out.push({ r, p: p + 1, c: rs.length, s }); });
  }
  return out;
}
// A section's heading, as the pinned header and the in-list one both read: its name and count, and the column's unit.
const sectionHead = (h, c) => `<span>${h} (<span class="n">${count(c)}</span>)</span><span>${dvHead}</span>`;
let dvHead = 'Δv (km/s)';
function buildIndex() {
  if (!overviewEl || !keys || ilist) return;
  dvHead = overviewEl.querySelector('thead th.num')?.innerHTML || dvHead;
  const held = overviewEl.contains(document.activeElement) ? document.activeElement.getAttribute('data-key') : null;
  // the scroll box holds the pinned heading (sticky, so it shares the rows' width and scrollbar) and the list
  overviewEl.innerHTML = '<div class="ilist" tabindex="-1"><div class="ihead isec" role="heading" aria-level="3"></div>' +
    '<div class="ispace" role="list" aria-label="Asteroids the chart shows, by Δv (km/s), cheapest first"><div class="iwin"></div><div class="ikeep"></div></div></div>';
  ilist = overviewEl.querySelector('.ilist'); [ihead, ispace] = ilist.children; [iwin, ikeep] = ispace.children;
  ilist.addEventListener('scroll', () => requestAnimationFrame(renderIndex), { passive: true });
  new ResizeObserver(() => renderIndex()).observe(ilist);              // a taller box, a turned phone: more rows to draw
  const rowOfEvent = e => e.target.closest?.('.ir');
  ilist.addEventListener('mouseover', e => { const row = rowOfEvent(e); if (row && field && S.view === 'chart') field.hover(+row.dataset.i); });
  ilist.addEventListener('mouseleave', () => field?.hover(-1));
  ilist.addEventListener('focusin', e => {
    const row = rowOfEvent(e);
    focusR = row ? +row.dataset.i : -1;
    prefetch(focusR);
    // the keyboard's focus rings the rock too; the tip stays silent, since the row has just been read out
    if (row && field && S.view === 'chart' && e.target.matches?.(':focus-visible')) { tip?.setAttribute('aria-hidden', 'true'); field.hover(focusR); }
  });
  ilist.addEventListener('focusout', e => {
    if (ilist.contains(e.relatedTarget)) return;
    focusR = -1;
    tip?.removeAttribute('aria-hidden');
    field?.hover(-1);
  });
  ilist.addEventListener('keydown', stepIndex);
  updateIndex();
  if (held != null) (focusRow(rowAt(held)) || ilist).focus({ preventScroll: true });   // the focus was on a static link
}
function updateIndex() {
  if (!ilist) return;
  items = indexItems();
  version++;
  renderIndex();
}
function queueIndex() {
  if (queued || !ilist) return;
  queued = true;
  requestAnimationFrame(() => { queued = false; updateIndex(); });
}
const focusRow = r => r >= 0 ? ispace?.querySelector(`.ir[data-i="${r}"] a`) : null;
const isRow = it => it.r !== undefined;
function itemHtml(k) {
  const it = items[k];
  if (it.gap) return '<div class="igap" aria-hidden="true"></div>';
  if (it.h) return `<div class="isec" role="listitem"><span role="heading" aria-level="3" class="isec-h">${sectionHead(it.h, it.c)}</span></div>`;
  const r = it.r, row = keys[r];
  return `<div class="ir${field && r === field.hot ? ' hot' : ''}${r === sel ? ' sel' : ''}" role="listitem" aria-setsize="${it.c}" ` +
    `aria-posinset="${it.p}" data-i="${r}"><a href="${entryPath(row[0])}"><span class="nm">${esc(row[2] || row[1])}</span>` +
    `<span class="vh">, Δv </span><span class="num">${cols.dv[r].toFixed(3)}</span><span class="vh"> km/s</span></a></div>`;
}
function renderIndex() {
  if (!ilist || !ilist.isConnected) return;
  ispace.style.height = yOf(items.length) + 'px';                     // first, so the browser clamps the scroll to it
  // the rows show below the pinned heading, one ROW tall: the list's own coordinates start under it
  const top = ilist.scrollTop, h = Math.max(ROW, (ilist.clientHeight || 640) - ROW);
  // the pinned heading names the section scrolled into
  const at = items[Math.min(items.length - 1, kAt(top))], sec = sections[at ? at.s : 0];
  const said = sec ? sectionHead(sec.h, sec.c) : `<span>Asteroids (<span class="n">0</span>)</span><span>${dvHead}</span>`;
  if (ihead.innerHTML !== said) ihead.innerHTML = said;
  const first = Math.max(0, Math.min(kAt(top) - 8, items.length - 1)), last = Math.min(items.length, kAt(top + h) + 9);
  const keep = focusR >= 0 && posOf ? posOf[focusR] : -1, kept = keep >= 0 && (keep < first || keep >= last) ? keep : -1;
  // the same rows, the same list, the same selection and the same row kept: nothing to redraw
  const now = `${first} ${last} ${version} ${sel} ${kept}`;
  if (now === drawn) return;
  drawn = now;
  const had = ispace.contains(document.activeElement) ? +document.activeElement.closest('.ir')?.dataset.i : -1;
  iwin.style.transform = `translateY(${yOf(first)}px)`;
  let html = '';
  for (let k = first; k < last; k++) html += itemHtml(k);
  if (!items.length) html = `<p class="none">${field && S.view === 'chart' && field.z > 1.001 ? 'None in view' : 'None under these filters'}</p>`;
  iwin.innerHTML = html;
  // the focused row, scrolled out of the window: still drawn, in its place, so the focus stays in the list
  ikeep.style.top = kept >= 0 ? yOf(kept) + 'px' : '0';
  ikeep.innerHTML = kept >= 0 ? itemHtml(kept) : '';
  if (had >= 0) (focusRow(had) || ilist).focus({ preventScroll: true });   // redrawn: the focus kept
}
// The keys move the focus through the rows: up and down one, a page, the first, the last.
function stepIndex(e) {
  const row = e.target.closest?.('.ir');
  if (!row || e.altKey || e.ctrlKey || e.metaKey) return;
  const view = ilist.clientHeight - ROW, page = Math.max(1, Math.floor(view / ROW) - 1), k = posOf[+row.dataset.i];
  const by = { ArrowDown: 1, ArrowUp: -1, PageDown: page, PageUp: -page }[e.key];
  let to = e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1 : by ? k + by : -1;
  if (to < 0 && !by && e.key !== 'Home') return;
  to = Math.max(0, Math.min(items.length - 1, to));
  const dir = to > k || e.key === 'Home' ? 1 : -1;                     // past a section's blank and heading
  while (to >= 0 && to < items.length && !isRow(items[to])) to += dir;
  if (to < 0 || to >= items.length) to = k;
  e.preventDefault();
  const y = yOf(to);                                                   // in the list's coordinates, under the pinned heading
  if (y < ilist.scrollTop) ilist.scrollTop = y;
  else if (y + ROW > ilist.scrollTop + view) ilist.scrollTop = y + ROW - view;
  const target = focusR = items[to].r;                                  // the redraw may move the focus, and focusR with it
  renderIndex();
  focusRow(target)?.focus({ preventScroll: true });
}
// The rock under the pointer, marked in the index where its row is drawn.
function markHot(i) {
  if (!ispace) return;
  for (const e of ispace.querySelectorAll('.ir.hot')) e.classList.remove('hot');
  if (i >= 0) ispace.querySelector(`.ir[data-i="${i}"]`)?.classList.add('hot');
}

// ---- the tip --------------------------------------------------------------------------------

// The rock under the pointer: its name, Δv and diameter, and with a mission type its viability. A measured diameter
// is its value; an estimate is its 90% interval, and says so; so is an estimated viability.
function hover(i) {
  markHot(i);                                                          // the index marks the rock under the pointer
  prefetch(i);
  if (!tip) return;
  tip.hidden = i < 0 || i === sel;                                       // the selected rock has its tags and the readout
  if (tip.hidden) return;
  const row = keys?.[i];
  // a name and its value white; units and addenda (the state, the range) grey, as the readout (docs/design.md section 5)
  const unit = x => `<span class="u">${x}</span>`;
  const size = measured(i) ? `${metres(cols.size_q50[i])} ${unit('m')} ${k(sizeState(i) === 2 ? 'measured, a bound' : 'measured')}`
    : `${sig2(cols.size_q05[i])}–${sig2(cols.size_q95[i])} ${unit('m')} ${k('90% interval, estimated')}`;
  tip.innerHTML = (row ? `<div class="tn">${esc(row[2] || row[1])}</div>` : '') +
    `<div>Δv ${cols.dv[i].toFixed(3)} ${unit('km/s')}</div><div>Diameter ${size}</div>` +
    (S.m ? `<div>Viability ${viabilityOf(i, S.m)}${statusOf(i, S.m) === 1 ? ' ' + k('estimated') : ''}</div>` : '');
  // beside the rock, on whichever side has room; anchored on that side so it never narrows to fit
  const x = field.sx(i), y = field.sy(i), flip = x > field.w - 300;
  Object.assign(tip.style, { position: 'absolute', top: y + 'px', whiteSpace: 'nowrap', transform: 'translateY(-50%)',
    left: flip ? 'auto' : x + 12 + 'px', right: flip ? field.w - x + 12 + 'px' : 'auto' });
}

// ---- the axes: ticks, titles, the Max Δv line and the crosshair, as HTML and SVG over the canvas ----

const FONT = '12px B612, system-ui, sans-serif';
const X_TITLE = 'Δv, cheapest round trip (km/s)', Y_TITLE = 'Diameter (m)';
let ctx2d, grid, zoomGroup, zoomOut, zoomIn, zoomReset, wasZoomed = false;
const textWidth = s => (ctx2d ||= Object.assign(document.createElement('canvas').getContext('2d'), { font: FONT })).measureText(s).width;

function xTicks(f) {
  const V = f.V, span = V.x1 - V.x0, want = f.M.phone ? 5 : 9, steps = [0.05, 0.1, 0.2, 0.25, 0.5, 1, 2];
  const st = steps.find(s => span / s <= want) ?? 2, dec = st >= 1 ? 0 : st === 0.25 || st === 0.05 ? 2 : 1, out = [];
  for (let k = Math.ceil(V.x0 / st - 1e-9); k * st <= V.x1 + 1e-9; k++) out.push({ v: k * st, t: (k * st).toFixed(dec) });
  return { major: out, minor: st / 2 };
}
function yTicks(f) {
  const V = f.V, dec = V.y1 - V.y0, major = [], minor = [];
  if (dec < 0.35) {   // under a third of a decade in view: round values on linear steps
    const lo = 10 ** V.y0, hi = 10 ** V.y1, want = f.M.phone ? 4 : 6;
    let st = 1;
    for (let e = Math.floor(Math.log10(hi - lo)) - 1; ; e++) {
      const ok = [1, 2, 5].map(m => m * 10 ** e).filter(s => (hi - lo) / s <= want);
      if (ok.length) { st = ok[0]; break; }
    }
    for (let s = Math.ceil(lo / st) * st; s <= hi + 1e-9; s += st) {
      const v = +s.toPrecision(6);
      major.push({ v, t: v < 1 ? String(+v.toFixed(2)) : count(+v.toFixed(st < 1 ? 1 : 0)) });
      if (v + st / 2 <= hi) minor.push(v + st / 2);
    }
    return { major, minor };
  }
  const lab = dec > 1.8 ? [1, 3] : dec > 0.7 ? [1, 2, 5] : [1, 2, 3, 4, 5, 6, 7, 8, 9];
  for (let d = Math.floor(V.y0) - 1; d <= Math.ceil(V.y1); d++) for (let k = 1; k <= 9; k++) {
    const s = k * 10 ** d, l = Math.log10(s);
    if (l < V.y0 - 1e-9 || l > V.y1 + 1e-9) continue;
    if (lab.includes(k)) major.push({ v: s, t: s < 1 ? String(+s.toFixed(2)) : count(Math.round(s)) }); else minor.push(s);
  }
  return { major, minor };
}

function drawAxes(f) {
  const M = f.M, W = f.w, H = f.h, PW = f.pw, PH = f.ph, L = M.l, T = M.t, R = L + PW, B = T + PH;
  const X = xTicks(f), Y = yTicks(f), round = v => Math.round(v) + 0.5, inX = x => x >= L && x <= R, inY = y => y >= T && y <= B;
  // The selection's tags: on the axes, so in the axes' units with none written: the plotted Δv and diameter.
  const s = sel >= 0 && sel < n ? sel : -1, sx = s >= 0 ? f.sx(s) : 0, sy = s >= 0 ? f.sy(s) : 0;
  const xs = s >= 0 ? cols.dv[s].toFixed(3) : '', ys = s >= 0 ? (measured(s) ? metres : sig2)(cols.size_q50[s]) : '', xw = textWidth(xs) + 10;
  const tagX = s >= 0 && inX(sx), tagY = s >= 0 && inY(sy);

  // behind the rocks: gridlines
  let g = '';
  for (const t of X.major) { const x = round(f.px(t.v)); if (inX(x)) g += `M${x} ${T}V${B}`; }
  for (const t of Y.major) { const y = round(f.py(Math.log10(t.v))); if (inY(y)) g += `M${L} ${y}H${R}`; }
  grid.setAttribute('viewBox', `0 0 ${W} ${H}`);
  grid.innerHTML = `<path d="${g}" style="stroke:var(--grid,#202020);stroke-width:1;fill:none"/>`;

  // over the rocks: the frame and its ticks, pointing in on all four sides
  let t = '';
  const xt = (v, len) => { const x = round(f.px(v)); if (inX(x)) t += `M${x} ${B}v${-len}M${x} ${T}v${len}`; };
  const yt = (v, len) => { const y = round(f.py(Math.log10(v))); if (inY(y)) t += `M${L} ${y}h${len}M${R} ${y}h${-len}`; };
  for (const k of X.major) { xt(k.v, 7); xt(k.v + X.minor, 4); }
  for (const k of Y.major) yt(k.v, 7);
  for (const v of Y.minor) yt(v, 4);
  let svg = `<rect x="${L + 0.5}" y="${T + 0.5}" width="${PW - 1}" height="${PH - 1}" style="fill:none;stroke:var(--edge,#5e5e5e)"/>` +
    `<path d="${t}" style="fill:none;stroke:var(--edge,#5e5e5e)"/>`;
  let html = '';
  const span = (cls, style, text) => { html += `<span class="${cls}" style="${style}">${esc(text)}</span>`; };

  // Max Δv: a bound, so dashed; labelled with its value. The asteroids beyond it are faint.
  const cx = S.dv ? f.px(S.dv) : Infinity;
  if (S.dv && inX(cx)) {
    const x = round(cx), lab = `Max Δv ${S.dv.toFixed(1)} km/s`, w = textWidth(lab);
    svg += `<path d="M${x} ${T}V${B}" style="stroke:var(--ink-2,#a8a8a8);stroke-dasharray:4 3"/>`;
    span('ax-note', `left:${x + 6 + w + 10 > R ? x - 6 - w - 6 : x + 6}px;top:${T + 6}px`, lab);
  }
  // the selected rock: a crosshair to both axes
  if (s >= 0) {
    const cy = v => Math.min(B, Math.max(T, v)), cxp = v => Math.min(R, Math.max(L, v));
    // the lines stop short of the rock's widest reach at this zoom (it grows with zoom, and turns), plus a gap
    const gap = MARK.sel * f.s + MARK.glow + 2;
    let c = '';
    if (inY(sy)) c += `M${L} ${round(sy)}H${cxp(sx - gap)}`;
    if (tagX) c += `M${round(sx)} ${cy(sy + gap)}V${B}`;
    svg += `<path d="${c}" style="fill:none;stroke:var(--edge,#5e5e5e)"/>`;
  }

  // tick labels; a label the selection's axis tag would cover is left out
  for (const k of X.major) {
    const x = f.px(k.v);
    if (!inX(x) || (tagX && Math.abs(x - sx) < (textWidth(k.t) + xw) / 2 + 4)) continue;
    span('ax-t', `left:${x}px;top:${B + 6}px;transform:translateX(-50%)`, k.t);
  }
  for (const k of Y.major) {
    const y = f.py(Math.log10(k.v));
    if (!inY(y) || (tagY && Math.abs(y - sy) < 17)) continue;
    span('ax-t', `right:${W - L + 8}px;top:${y - 8}px`, k.t);
  }
  span('ax-title', `left:${L + PW / 2}px;top:${H - 22}px;transform:translateX(-50%)`, X_TITLE);
  span('ax-title', `left:${M.phone ? 10 : 14}px;top:${T + PH / 2}px;transform:translate(-50%,-50%) rotate(-90deg)`, Y_TITLE);
  if (tagY) span('ax-tag', `right:${W - L + 2}px;top:${sy - 9}px`, ys);
  if (tagX) span('ax-tag', `left:${sx}px;top:${B + 5}px;transform:translateX(-50%)`, xs);

  axes.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true">${svg}</svg>${html}`;
  const seen = `${f.V.x0} ${f.V.x1} ${f.V.y0} ${f.V.y1}`;
  if (seen !== lastView) { lastView = seen; queueIndex(); }             // zoomed or panned: the index holds what is in view

  // the zoom buttons, and the legend's estimated mark once the dots turn into outlines
  const z = f.z;
  if (zoomOut) zoomOut.disabled = z <= 1.001;
  if (zoomReset) zoomReset.disabled = z <= 1.001;
  if (zoomIn) zoomIn.disabled = z >= ZMAX - 0.01;
  if (f.zoomed !== wasZoomed) { wasZoomed = f.zoomed; legend(); }
  if (tip && !tip.hidden && f.hot >= 0) hover(f.hot);
}

// ---- input ----------------------------------------------------------------------------------

function listen() {
  if (plot && canvas) {
    canvas.insertAdjacentHTML('beforebegin', '<svg class="grid" aria-hidden="true"></svg>');   // the gridlines, behind the rocks
    grid = canvas.previousElementSibling;
  }
  // the zoom group: buttons in the form, named zoom-out, zoom-in and zoom-reset
  zoomOut = E['zoom-out']; zoomIn = E['zoom-in']; zoomReset = E['zoom-reset'];
  zoomGroup = zoomIn?.parentElement !== form && zoomIn?.parentElement?.contains(zoomOut) ? zoomIn.parentElement : null;
  zoomOut?.addEventListener('click', () => field?.zoom(0.5));
  zoomIn?.addEventListener('click', () => field?.zoom(2));
  zoomReset?.addEventListener('click', () => field?.home());

  // What was typed, into the address: the first write of a run of typing is a new entry in the history, the
  // rest of the run rewrites it. The run ends when the box is left ('change').
  const commitTyped = () => { clearTimeout(typed); typed = 0; write(typing); typing = true; };
  form.addEventListener('input', e => {
    const name = e.target.name;
    // The page follows every step; the address is written when the step is over: a slide when it is let go
    // ('change', below), typing after a pause. Never once per step.
    if (name === 'dv') { S.dv = ceiling(+E.dv.value); showDv(); S.page = 0; filter(); if (S.view === 'table') renderTable(); }
    else if (name === 'q') {
      S.q = E.q.value; S.page = 0; filter(); suggest();
      say(S.q.trim() && hay && !matches(S.q).length ? 'No match' : '');
      if (S.view === 'table') renderTable();
      clearTimeout(typed);
      typed = setTimeout(commitTyped, 300);
    } else if (name === 'm') mission(E.m.value);
    else if (name === 'view') setView(E.view.value);
  });
  form.addEventListener('change', e => {
    if (e.target.name === 'dv') write();                                // one slide, one entry in the history
    if (e.target.name === 'q') { if (typed) commitTyped(); typing = false; }
    // a name picked from the suggestions opens it
    if (e.target.name === 'q' && S.view === 'chart' && hay && matches(S.q).some(r => nameOf(r) === S.q)) find();
  });
  form.addEventListener('submit', e => { e.preventDefault(); find(); });
  addEventListener('popstate', () => { read(); apply(); });

  // A link to an entry opens its summary here; a modified click, or Full details, goes to the page.
  document.addEventListener('click', e => {
    const a = e.target.closest?.('a[href]');
    if (!a || a.hasAttribute('data-open') || a.origin !== location.origin || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const hit = a.pathname.match(/^\/a\/([^/.]+)(?:\.html)?$/), key = hit && decodeURIComponent(hit[1]);
    if (!key || (index && !index.has(key)) || a.hash) return;
    e.preventDefault();
    if (!S.a) a.focus({ preventScroll: true });                        // a click does not focus a link everywhere: Close comes back here
    select(key, true);
  });
  if (tip && !tip.hasAttribute('role')) tip.setAttribute('role', 'status');
  if (canvas) {
    canvas.tabIndex = 0;
    let tabbing = false;                                               // the chart's ring shows only when Tab brought the focus, not Escape or a click
    document.addEventListener('keydown', e => { tabbing = e.key === 'Tab'; }, true);
    document.addEventListener('pointerdown', () => { tabbing = false; }, true);
    canvas.addEventListener('focus', () => canvas.classList.toggle('tabbed', tabbing));
    canvas.addEventListener('blur', () => canvas.classList.remove('tabbed'));
    if (!canvas.hasAttribute('aria-label')) canvas.setAttribute('aria-label', 'Asteroids by delta-v (Δv) and diameter. Plus and minus zoom, arrow keys pan, Shift and an arrow key move between asteroids, Enter opens one.');
    canvas.addEventListener('keydown', e => {
      if (!field || e.ctrlKey || e.metaKey || e.altKey) return;                    // the browser's own: zoom, back, new tab
      const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
      if (d && (e.shiftKey || field.z <= 1.001)) {                     // move between rocks; at home there is nothing to pan
        const from = field.hot >= 0 ? field.hot : sel >= 0 && sel < n ? sel : -1;
        const i = from < 0 ? field.pick(field.M.l + field.pw / 2, field.M.t + field.ph / 2, 1e5) : field.step(from, d[0], d[1]);
        if (i >= 0) { field.reveal(i); field.hover(i); }
      } else if (d) field.pan(-d[0] * 40, -d[1] * 40);
      else if (e.key === 'Enter' && field.hot >= 0 && keys) select(keys[field.hot][0], true);
      else if (e.key === '+' || e.key === '=') field.zoom(2);
      else if (e.key === '-' || e.key === '_') field.zoom(0.5);
      else if (e.key === '0') field.home();
      else return;
      e.preventDefault();
    });
  }
  document.addEventListener('keydown', e => {                          // Escape closes the summary, not while typing in a control
    if (e.key === 'Escape' && S.a && !e.target.closest?.('input, select, textarea')) select('', true);
  });
}
function mission(m) {
  S.m = MISSIONS.includes(m) ? m : '';
  S.page = 0; S.sort = ''; S.dir = 0; listed = null;                  // a mission sorts by its own chance first
  setControl('m', S.m);
  field?.setMission(S.m);
  filter();                                                             // its not viable leave the filter
  if (S.view === 'table') renderTable();
  if (tip && !tip.hidden && field?.hot >= 0) hover(field.hot);
  write();
}
function setView(v) {
  S.view = v === 'table' ? 'table' : 'chart';
  setControl('view', S.view);
  if (S.view === 'chart' && field?.hot >= 0) field.hover(-1);
  view();
  write();
}

start().catch(err => { console.error(err); if (!field) note('The chart did not load.'); });
