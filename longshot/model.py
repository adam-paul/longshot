"""The model, in order: draws and priors, missions, observe, value, ladder.

    records = model.run(ledger.build())
"""
from __future__ import annotations

from longshot import draws, ladder, missions, observe, value
from longshot import method as method_mod
from longshot.method import Method
from longshot.types import ObjectRecord

STAGES = (draws.apply_one, missions.apply_one, observe.apply_one, value.apply_one, ladder.apply_one)


def run_one(record: ObjectRecord, m: Method) -> ObjectRecord:
    if record.method != m.version:
        raise method_mod.MethodError(f"record {record.key} is for method {record.method}, the files are {m.version}")
    d = draws.for_record(record, m)
    for stage in STAGES:
        stage(record, d, m)
    return record


def run(records: list[ObjectRecord], m: Method | None = None) -> list[ObjectRecord]:
    """Fill prior, summary, missions, observe, value and ladder on every record, in place."""
    m = m or method_mod.load()
    for r in records:
        run_one(r, m)
    return records
