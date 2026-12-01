"""Pack the files a build reads into one bundle, for the deploy workflow.

    uv run python tools/pack_inputs.py

The build reads data/ (outside git). CI cannot see that folder, so it builds from a bundle of exactly the
files the build reads, kept in the R2 bucket named below. This script:

  1. packs those files (paths from longshot/config.py) into data/bundles/inputs-<data date>-<hash>.tar.xz,
     with fixed timestamps and owners, so the same inputs always give the same bytes and the same name;
  2. writes the bundle's name and SHA-256 to inputs.lock at the repository root.

Then upload the bundle to the bucket (Cloudflare dashboard, R2, the bucket, Upload) and commit inputs.lock.
The push deploys a site built from that bundle; the lock is what ties a commit to its data.

The research snapshot's date is read from the research archive's file name (longshot/ingest/_common.py), and
CI has no archive, so the bundle carries the date in data/research/RETRIEVED.
"""
import hashlib
import io
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from longshot import config  # noqa: E402
from longshot.ingest import _common, lcdb  # noqa: E402

BUCKET = "longshot-inputs"
LOCK = ROOT / "inputs.lock"
OUT = config.DATA / "bundles"


def inputs() -> list[Path]:
    """Every file the build reads under data/, sorted."""
    roots = [
        config.SNAPSHOT,                        # JPL's two lists for the data date
        config.SSODNET_CARDS,                   # the research snapshot's SsODNet cards and their _status.tsv
        config.LCDB_DIR / "x" / lcdb.SUMMARY,   # the lightcurve database summary, extracted
        config.SPITZER_CSV.parent,
        config.DATA / "sources",                # Pravec's table, SsODNet cards fetched since, their journals
    ]
    files = []
    for r in roots:
        if not r.exists():
            raise SystemExit(f"missing input: {r}")
        files += [r] if r.is_file() else [p for p in r.rglob("*") if p.is_file()]
    return sorted(set(files))


def _info(name: str, size: int) -> tarfile.TarInfo:
    t = tarfile.TarInfo(name)
    t.size, t.mtime, t.mode, t.uid, t.gid, t.uname, t.gname = size, 0, 0o644, 0, 0, "", ""
    return t


def pack() -> tuple[Path, str]:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz", preset=9) as tar:
        for p in inputs():
            data = p.read_bytes()
            tar.addfile(_info(p.relative_to(ROOT).as_posix(), len(data)), io.BytesIO(data))
        stamp = (_common.research_retrieved() + "\n").encode()
        tar.addfile(_info("data/research/RETRIEVED", len(stamp)), io.BytesIO(stamp))
    raw = buf.getvalue()
    digest = hashlib.sha256(raw).hexdigest()
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"inputs-{config.DATA_DATE}-{digest[:12]}.tar.xz"
    path.write_bytes(raw)
    return path, digest


def main() -> int:
    path, digest = pack()
    old = LOCK.read_text(encoding="utf-8").strip() if LOCK.exists() else ""
    new = f"{path.name} {digest}"
    LOCK.write_text(new + "\n", encoding="utf-8")
    print(f"bundle   {path} ({path.stat().st_size:,} bytes)")
    print(f"sha256   {digest}")
    if old == new:
        print("inputs.lock unchanged: the bucket already holds this bundle")
    else:
        print(f"inputs.lock now names it. Upload {path.name} to the R2 bucket {BUCKET},\n"
              "then commit inputs.lock; the push deploys a site built from it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
