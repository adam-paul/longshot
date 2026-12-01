# longshot

Name tentative. A site that shows what is and is not known about each near-Earth asteroid on JPL's NHATS list (a round trip of at most 450 days): what is in it as a range, how hard it would be, and which observation would settle the most. Its purpose is a fun way into the claudestronomy community (claudestronomy.com). Work is tracked in Linear, project longshot.

## Read first

- `DESIGN.md`: Adam's direction in his own words, what is decided, what is proposed, and what is open. It overrides the plan on anything about the site.
- `docs/mvp.md`: the build contract: layout, inputs, record format, field file, pages, URL state.
- `docs/design.md`: the rules for every page, component and word on the site.
- `docs/build-report.md`: what the build does, its numbers, what is weak, and the decisions waiting for Adam.
- `docs/method.md` and `docs/method-value.md`: the constants in `method/v0_1/*.toml` and where each comes from.
- `docs/plan.md`: the science. Section 1 is what the research found, 3.5 the release order, 6 what is decided, 7 what is unverified. Appendix A is the validation protocol, B the build notes, C the work packages.
- `docs/research/`: the evidence. Do not read it end to end. Where files disagree, `verify-*.md` and `summaries-verification.md` win over the first-round reports and `summaries-round1.md`. By part:
  - sources, coverage, what a snapshot holds: `catalogs.md`, `verify-coverage.md`
  - service limits, licences, dates: `verify-facts-venues.md`
  - size, spin and class from brightness: `verify-prior-null.md`, `verify-coverage.md`
  - orbit fitting: `verify-fit-repro.md`, `verify-nongrav.md`
  - observing windows: `verify-obs-window.md`
  - the price tag and what has been brought back: `value-inputs.md`, `capability.md` and their `verify-` files
  - site ideas: `presentation.md`, and the three concepts at the end of `summaries-review.md`
  - keeping the data current: `architecture/summaries-backbone.md`
- `data/research-data-*.tar.zst` (outside git): the snapshots, downloads, scripts and outputs behind the plan's numbers. Unpack with `mkdir -p data/research && zstd -dc data/research-data-<date>.tar.zst | tar -x -C data/research`. Paths in the research files and scripts that start `data/research/` point into that folder.
- Also in `data/` (outside git): `snapshots/<date>/` (JPL's bulk lists, one folder per pull), `sources/` (one folder per source: tables and fetched records, with their fetch logs), and `archive/` (superseded files; `docs/cleanup-*.md` lists them).

## Layout and commands

- `longshot/`: the pipeline (`ingest/`, `ledger.py`, `model.py` and its stages, `contract.py`, `export.py`) and the site generator (`site/gen.py`, `site/templates.py`, `site/static/`). `docs/mvp.md` section 2 lists every module.
- `method/v0_1/`: the method's constants with provenance; `tools/method_*.py` and `tools/value_*.py` derive and check them.
- `registry/`: the minted object keys (append only) and the hand-entered values.
- `tests/`, and `tools/`: the browser check, the synthetic field, fetchers, the table checksums.
- `build/` (intermediate records, logs, screenshots) and `dist/` (the site) are remade by every build and stay out of git.

```
uv run python -m longshot build                          # data on disk -> build/ and dist/, no network
uv run python -m longshot serve                          # dist/ on http://127.0.0.1:8000/
uv run python -m unittest discover -s tests -t .
uv run python tools/browser_check.py dist --gl gpu       # and --gl software; --shot <page>[@WxH] adds screenshots to build/screens/
uv run python tools/pack_inputs.py                       # after the build's data changes: bundle + inputs.lock
```

Deploying: the site reaches its host (a Cloudflare Worker serving `dist/`, `wrangler.jsonc`) only through `.github/workflows/deploy.yml`, on every push to master: it fetches the bundle `inputs.lock` names from the R2 bucket `longshot-inputs`, tests, builds and deploys. Never deploy from a machine. When the data a build reads changes, run `tools/pack_inputs.py`, upload the bundle it names to the bucket, and commit `inputs.lock`.

The build reads `data/research/` (unpacked, above), the snapshot folder `longshot/config.py` names, and `data/sources/`.

Principles of the data:

- Our own key for each asteroid: JPL's id changes when an asteroid is numbered.
- What was fetched, from where and when, is recorded apart from the values, as coverage and source metadata. It is never a state of a value.
- The app reads only the pipeline's output.
- Every page shows its data date, and observing windows are dated facts, never "open now".

## Rules

- AGENTS.md is the only context file. Never create CLAUDE.md, .claude/CLAUDE.md or CLAUDE.local.md, and never run `/init` or `/import`. It holds lasting rules and pointers, not the project's current state: that lives in Linear, `docs/build-report.md` and git.
- No message to an outside group and no public address until Adam says so.
- The stack is decided (`DESIGN.md` section 8): pre-built files, hand-written WebGL2, plain JavaScript and CSS, Python standard library. Ask before adding any dependency, in Python or JavaScript, and before choosing a host.
- Python goes through uv (`uv add`, lockfile committed), never `pip` or `uv pip install`, on a uv-managed interpreter (`uv venv --python 3.12`); the system Python cannot build environments reliably. The pipeline's package list is empty: standard library only. Say up front when something needs sudo.
- The build opens no outbound connection: it reads only what is on disk, so a build is reproducible (`serve` and the browser check only serve local files). Fetching is separate from the build and writes under `data/`.
- JPL allows one request at a time and requires a contact address in the User-Agent: no automated JPL call without one.
- Data stays out of git: the repository holds no upstream table. Any value from any source may appear on the site and in its data files; every source is cited once, with the citation it asks for, in the Sources section of the method page.
- Thresholds and bars are the numbers in `docs/plan.md` section 1.4 and Appendix A. They are proposals until Adam freezes them. After that, never change one, or the protocol, to pass a gate.
- Every number shown traces to a script output.
- Commit only when asked.

## Traps the research already hit

- A source being down, or not listing an object, is a fact about the fetch, not about the asteroid. Never present it as "not measured": the value is an estimate, and only sources actually read can say a value is absent.
- JPL's database (SBDB): the diameter field has taken no NEOWISE result since the 2019 compilation; rotation periods carry no quality grade (2011 AA37's 10 hours is graded unreliable in the lightcurve database); the bulk query rounds the fitted push values to two figures and drops the force law they assume.
- Sizes from brightness: measured sizes have a median 0.71 of the size at reflectivity 0.14, the usual assumption (1,630 objects). The sizes in the plan's Terms already include this. The two small mission targets measured since, 1998 KY26 and Kamoʻoalewa, came out 2–3 times smaller than assumed.
- The orbit fitter (GRSS): every `import grss` opens connections, and the first downloads about 4.3 GB and peaks at 7.3 GB of memory. Fit position-and-velocity states, fit both pushes jointly, never rescale its error bars from residuals, and clear JPL's own push values before a "gravity-only" fit.
- SsODNet works per object at about one request a second (about two hours for the whole list), and its bulk file has failed to download. A 404 means it does not list the object as of that date; new designations reach it with a lag.
- A periodic release (the lightcurve database, Pravec's table) cannot hold an asteroid discovered after its edition: compare the dates before treating its silence as absence.
- Rotation periods: Pravec's table holds periods that JPL, the lightcurve database and the literature cards lack. One turns in 2.35 hours below 5 km/s, so the plan's "every measured period under 5 km/s is faster than 2.2 hours" does not hold.
- Temporary folders outside the repository are cleared by a reboot. Write anything worth keeping under `data/` or into the repository.
