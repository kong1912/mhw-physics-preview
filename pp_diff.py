#!/usr/bin/env python3
"""Compare two schema-v1 physics preview reports (A/B diff).

Usage:
  python pp_diff.py OLD_REPORT.json NEW_REPORT.json [--json]

Text mode prints a per-chain delta table (sorted by |dswing_deg|, then
|dcontact_frames|, then |dinside_cm|), a short regression list and a verdict
line. ``--json`` prints only the diff JSON described in docs/REPORT_SCHEMA.md.

Diff JSON chain shape (documented contract):
  ``chains`` contains every ``key`` present in either report, sorted in the
  same order as the text table. ``status`` is ``same`` / ``changed`` /
  ``added`` / ``removed``. Each entry always has the fixedsix-key ``deltas``
  object: ``swing_deg``, ``moved_cm``, ``inside_cm``, ``settle_s``,
  ``contact_frames``, ``max_push_cm``. A delta is ``new - old`` when both
  sides have a numeric value, otherwise ``null`` (so added/removed chains and
  missing/null metrics have ``null`` for every undefined delta). ``changed``
  means at least one extracted metric differs between the two reports
  (including a number vs null). ``flags`` is empty for added/removed chains
  and otherwise lists matching regression flags before improved flags in the
  fixed order below. ``regressions`` has one readable line per regression
  flag; ``summary.regressions`` is ``len(regressions)``. ``verdict`` is
  ``regression`` if any regression flag exists, else ``improved`` if any
  improved flag exists, else ``neutral``.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

__version__ = "2.0.0"

REGRESSION_FLAGS = (
    "new_collision",
    "more_pushes",
    "deeper_push",
    "more_swing",
    "more_inside",
    "slower_settle",
)
IMPROVED_FLAGS = (
    "no_collision",
    "fewer_pushes",
    "less_swing",
    "less_inside",
    "faster_settle",
)
DELTA_KEYS = (
    "swing_deg",
    "moved_cm",
    "inside_cm",
    "settle_s",
    "contact_frames",
    "max_push_cm",
)


def _num(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _extract(chain: dict) -> dict[str, float | None]:
    metrics = chain.get("metrics")
    if not isinstance(metrics, dict):
        metrics = {}
    coll = metrics.get("collision")
    if not isinstance(coll, dict):
        coll = {}
    return {
        "swing_deg": _num(metrics.get("swing_deg")),
        "moved_cm": _num(metrics.get("moved_cm")),
        "inside_cm": _num(metrics.get("inside_cm")),
        "settle_s": _num(metrics.get("settle_s")),
        "contact_frames": _num(coll.get("contact_frames")),
        "max_push_cm": _num(coll.get("max_push_cm")),
    }


def _load_report(path: pathlib.Path) -> dict:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path}: report must be a JSON object")
    sv = data.get("schema_version")
    if isinstance(sv, bool) or sv != 1:
        raise ValueError(f"{path}: unsupported schema_version {sv!r} (expected 1)")
    chains = data.get("chains")
    if not isinstance(chains, list):
        raise ValueError(f"{path}: missing or invalid 'chains' array")
    by_key: dict[str, dict] = {}
    for i, ch in enumerate(chains):
        if not isinstance(ch, dict):
            raise ValueError(f"{path}: chains[{i}] is not an object")
        key = ch.get("key")
        if not isinstance(key, str) or not key:
            raise ValueError(f"{path}: chains[{i}] has no string 'key'")
        if "metrics" in ch and not isinstance(ch["metrics"], dict):
            raise ValueError(f"{path}: chains[{i}] ('{key}') has invalid 'metrics'")
        by_key[key] = ch
    return by_key


def _compute_deltas(old: dict | None, new: dict | None) -> dict[str, float | int | None]:
    deltas: dict[str, float | int | None] = {}
    for k in DELTA_KEYS:
        if old is None or new is None or old[k] is None or new[k] is None:
            deltas[k] = None
        else:
            deltas[k] = new[k] - old[k]
    return deltas


def _flags(old: dict | None, new: dict | None, d: dict) -> list[str]:
    if old is None or new is None:
        return []
    reg: list[str] = []
    imp: list[str] = []

    ocf, ncf, dcf = old["contact_frames"], new["contact_frames"], d["contact_frames"]
    if ocf is not None and ncf is not None:
        if ocf == 0 and ncf > 0:
            reg.append("new_collision")
        if ocf > 0 and ncf == 0:
            imp.append("no_collision")
    if dcf is not None:
        if dcf >= 2:
            reg.append("more_pushes")
        if dcf <= -2:
            imp.append("fewer_pushes")

    dmp = d["max_push_cm"]
    if dmp is not None and dmp >= 0.5:
        reg.append("deeper_push")

    osw, nsw, dsw = old["swing_deg"], new["swing_deg"], d["swing_deg"]
    if osw is not None and nsw is not None and dsw is not None:
        if dsw > 0 and dsw >= 5.0 and nsw > osw * 1.2:
            reg.append("more_swing")
        if dsw < 0 and dsw <= -5.0 and nsw < osw * 0.8:
            imp.append("less_swing")

    din = d["inside_cm"]
    if din is not None:
        if din >= 1.0:
            reg.append("more_inside")
        if din <= -1.0:
            imp.append("less_inside")

    dset = d["settle_s"]
    if dset is not None:
        if dset >= 0.3:
            reg.append("slower_settle")
        if dset <= -0.3:
            imp.append("faster_settle")

    return reg + imp


def _regression_message(key: str, flag: str, old: dict, new: dict) -> str:
    if flag in ("new_collision", "more_pushes"):
        return (
            f"{key}: {flag} ({_int(old['contact_frames'])} -> "
            f"{_int(new['contact_frames'])} contact frames)"
        )
    if flag == "deeper_push":
        return (
            f"{key}: {flag} ({_fmt(old['max_push_cm'], 2)} -> "
            f"{_fmt(new['max_push_cm'], 2)} cm max push)"
        )
    if flag == "more_swing":
        return (
            f"{key}: {flag} ({_fmt(old['swing_deg'], 1)} -> "
            f"{_fmt(new['swing_deg'], 1)} deg swing)"
        )
    if flag == "more_inside":
        return (
            f"{key}: {flag} ({_fmt(old['inside_cm'], 1)} -> "
            f"{_fmt(new['inside_cm'], 1)} cm inside)"
        )
    if flag == "slower_settle":
        return (
            f"{key}: {flag} ({_fmt(old['settle_s'], 2)} -> "
            f"{_fmt(new['settle_s'], 2)} s settle)"
        )
    return f"{key}: {flag}"


def _fmt(value: float | None, prec: int = 2) -> str:
    if value is None:
        return "-"
    return f"{value:.{prec}f}"


def _int(value: float | None) -> str:
    if value is None:
        return "-"
    return str(int(round(value)))


def _fmt_delta(value: float | int | None, prec: int = 2) -> str:
    if value is None:
        return "-"
    if prec == 0:
        return f"{int(round(value)):+d}"
    return f"{value:+.{prec}f}"


def _clean_delta(key: str, value: float | None):
    if value is None:
        return None
    if key == "contact_frames":
        return int(round(value))
    return round(value, 4)


def build_diff(old_data: dict[str, dict], new_data: dict[str, dict], old_name: str, new_name: str) -> dict:
    entries: list[dict] = []
    regressions: list[str] = []
    found_reg = False
    found_imp = False
    all_keys = sorted(set(old_data) | set(new_data))

    for key in all_keys:
        old_raw = old_data.get(key)
        new_raw = new_data.get(key)
        old = _extract(old_raw) if old_raw is not None else None
        new = _extract(new_raw) if new_raw is not None else None
        if old is None:
            status = "added"
        elif new is None:
            status = "removed"
        elif old == new:
            status = "same"
        else:
            status = "changed"

        raw_deltas = _compute_deltas(old, new)
        chain_flags = _flags(old, new, raw_deltas)
        for flag in chain_flags:
            if flag in REGRESSION_FLAGS:
                found_reg = True
            elif flag in IMPROVED_FLAGS:
                found_imp = True

        deltas = {k: _clean_delta(k, raw_deltas[k]) for k in DELTA_KEYS}
        entries.append(
            {
                "key": key,
                "status": status,
                "deltas": deltas,
                "flags": chain_flags,
                "_old": old,
                "_new": new,
            }
        )

    def _abs_or_neg(value):
        return abs(value) if value is not None else -1.0

    entries.sort(
        key=lambda e: (
            -_abs_or_neg(e["deltas"]["swing_deg"]),
            -_abs_or_neg(e["deltas"]["contact_frames"]),
            -_abs_or_neg(e["deltas"]["inside_cm"]),
            e["key"],
        )
    )

    for entry in entries:
        old = entry["_old"]
        new = entry["_new"]
        if old is None or new is None:
            continue
        for flag in entry["flags"]:
            if flag in REGRESSION_FLAGS:
                regressions.append(_regression_message(entry["key"], flag, old, new))

    if found_reg:
        verdict = "regression"
    elif found_imp:
        verdict = "improved"
    else:
        verdict = "neutral"

    chains_out = [
        {
            "key": e["key"],
            "status": e["status"],
            "deltas": e["deltas"],
            "flags": e["flags"],
        }
        for e in entries
    ]
    summary = {
        "chains_old": len(old_data),
        "chains_new": len(new_data),
        "added": sum(1 for e in entries if e["status"] == "added"),
        "removed": sum(1 for e in entries if e["status"] == "removed"),
        "changed": sum(1 for e in entries if e["status"] == "changed"),
        "regressions": len(regressions),
    }
    return {
        "schema_version": 1,
        "old": old_name,
        "new": new_name,
        "summary": summary,
        "verdict": verdict,
        "chains": chains_out,
        "regressions": regressions,
        "_entries": entries,
    }


def _print_text(diff: dict) -> None:
    entries = diff["_entries"]
    header = [
        "key",
        "status",
        "swing old->new (d)",
        "moved d",
        "inside d",
        "contact d",
        "max_push d",
        "settle d",
        "flags",
    ]
    rows: list[list[str]] = []
    for e in entries:
        old = e["_old"]
        new = e["_new"]
        d = e["deltas"]
        osw = old["swing_deg"] if old else None
        nsw = new["swing_deg"] if new else None
        swing_cell = (
            f"{_fmt(osw, 1)}->{_fmt(nsw, 1)} "
            f"({_fmt_delta(d['swing_deg'], 1)})"
        )
        rows.append(
            [
                e["key"],
                e["status"],
                swing_cell,
                _fmt_delta(d["moved_cm"], 1),
                _fmt_delta(d["inside_cm"], 1),
                _fmt_delta(d["contact_frames"], 0),
                _fmt_delta(d["max_push_cm"], 2),
                _fmt_delta(d["settle_s"], 2),
                ",".join(e["flags"]) if e["flags"] else "-",
            ]
        )

    widths = [len(h) for h in header]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def _line(cells: list[str]) -> str:
        return "  ".join(cells[i].ljust(widths[i]) for i in range(len(cells))).rstrip()

    print(_line(header))
    print(_line(["-" * w for w in widths]))
    for row in rows:
        print(_line(row))

    print("")
    print("Regressions:")
    if diff["regressions"]:
        for item in diff["regressions"]:
            print(f"  - {item}")
    else:
        print("  (none)")
    s = diff["summary"]
    print(
        f"Chains: old={s['chains_old']} new={s['chains_new']} "
        f"changed={s['changed']} added={s['added']} removed={s['removed']}"
    )
    print(f"Verdict: {diff['verdict']}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pp_diff.py",
        description="Compare two schema-v1 physics preview reports (A/B).",
    )
    p.add_argument("old", type=pathlib.Path, help="Old (baseline) schema-v1 report JSON.")
    p.add_argument("new", type=pathlib.Path, help="New schema-v1 report JSON.")
    p.add_argument("--json", action="store_true", help="Print only the diff JSON object.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        old_data = _load_report(args.old)
        new_data = _load_report(args.new)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    diff = build_diff(old_data, new_data, args.old.name, args.new.name)
    if args.json:
        payload = {
            "schema_version": diff["schema_version"],
            "old": diff["old"],
            "new": diff["new"],
            "summary": diff["summary"],
            "verdict": diff["verdict"],
            "chains": diff["chains"],
            "regressions": diff["regressions"],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_text(diff)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
