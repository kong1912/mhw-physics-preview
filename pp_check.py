#!/usr/bin/env python3
"""One-shot build check for an MHW mod .zip: orphan bones + JSON physics sim.

Usage:
  python pp_check.py ZIP [--out DIR] [--fast] [--simple] [--motions PATH]
                         [--slot SLOT] [--gender {f,m}] [--text] [--strict] [--keep]

Runs ``pp_orphans.check_zip_details`` in-process and ``pp_sim.py`` next to this
script as a subprocess (``--no-video --json`` plus forwarded options). Default
stdout is one schema-v1 JSON object:

  {"schema_version": 1,
   "tool": {"name": "pp_check", "version": "2.0.0"},
   "ok": bool,
   "orphans": {"zip": "...", "ok": bool, "issues": [...]},
   "sim": {"exit_code": int, "report": {...} | null,
           "stderr_tail": "..."},          # stderr_tail only when sim failed
   "summary": {"orphan_issues": int, "chains": int, "warnings": [codes]}}

``--text`` prints a short human summary instead. Exit 0 when the check ran
(including orphan findings without ``--strict``); 1 when the sim failed, or
with ``--strict`` when there is any orphan issue or the sim failed; 2 on bad
command line (argparse).
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

__version__ = "2.0.0"

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import pp_orphans

STDERR_TAIL_CHARS = 2000


def _sanitize_tag(zip_path: pathlib.Path) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", zip_path.stem).strip("._") or "mod"
    tag = f"check_{stem}"
    return tag[:80]


def _read_sim_report(out_dir: pathlib.Path, tag: str, stdout: str) -> dict | None:
    report_path = out_dir / f"{tag}_report.json"
    data = None
    if report_path.is_file():
        try:
            data = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = None
    if data is None:
        text = stdout.strip()
        candidates = [text]
        first = text.find("{")
        last = text.rfind("}")
        if first != -1 and last > first:
            candidates.append(text[first : last + 1])
        for cand in candidates:
            if not cand:
                continue
            try:
                obj = json.loads(cand)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                data = obj
                break
    if isinstance(data, dict) and data.get("schema_version") == 1:
        return data
    return None


def _warning_codes(report: dict | None) -> list[str]:
    if not report:
        return []
    warnings = report.get("warnings")
    if not isinstance(warnings, list):
        return []
    codes: list[str] = []
    for w in warnings:
        if isinstance(w, dict) and isinstance(w.get("code"), str):
            codes.append(w["code"])
    return codes


def _chain_count(report: dict | None) -> int:
    if not report:
        return 0
    counts = report.get("counts")
    if isinstance(counts, dict):
        val = counts.get("chains")
        if isinstance(val, int) and not isinstance(val, bool):
            return val
    chains = report.get("chains")
    if isinstance(chains, list):
        return len(chains)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pp_check.py",
        description="One-shot build check for a mod zip: orphan bones + JSON physics simulation.",
    )
    p.add_argument("zip", type=pathlib.Path, help="Mod .zip archive to check.")
    p.add_argument("--out", type=pathlib.Path, default=None, help="Directory for sim outputs (default: temp dir).")
    p.add_argument("--fast", action="store_true", help="Forward --fast to pp_sim.py.")
    p.add_argument("--simple", action="store_true", help="Forward --simple to pp_sim.py.")
    p.add_argument("--motions", type=pathlib.Path, default=None, help="Forward --motions PATH to pp_sim.py.")
    p.add_argument("--slot", default=None, help="Armor slot filter (e.g. pl030_0000).")
    p.add_argument("--gender", choices=["f", "m"], default=None, help="Equipment gender prefix.")
    p.add_argument("--text", action="store_true", help="Print a short human summary instead of JSON.")
    p.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 if there is any orphan issue (sim failure always exits 1).",
    )
    p.add_argument("--keep", action="store_true", help="Keep the temporary output directory (ignored with --out).")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    zip_path: pathlib.Path = args.zip
    if not zip_path.is_file():
        print(f"ERROR: file not found: {zip_path}", file=sys.stderr)
        return 1

    slot_filter = None
    if args.slot is not None:
        try:
            slot_filter = pp_orphans.normalize_slot(args.slot)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    tag = _sanitize_tag(zip_path)
    temp_dir = False
    if args.out is not None:
        out_dir = args.out
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            print(f"ERROR: cannot create output directory {out_dir}: {exc}", file=sys.stderr)
            return 1
    else:
        out_dir = pathlib.Path(tempfile.mkdtemp(prefix="pp_check_"))
        temp_dir = True

    try:
        try:
            orphans = pp_orphans.check_zip_details(zip_path, slot_filter=slot_filter)
        except Exception as exc:  # bad zip, I/O, parse errors
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

        sim_script = pathlib.Path(_HERE) / "pp_sim.py"
        report_path = out_dir / f"{tag}_report.json"
        # Avoid picking up a stale report from an earlier run with the same tag.
        if report_path.exists():
            try:
                report_path.unlink()
            except OSError:
                pass

        cmd = [
            sys.executable,
            str(sim_script),
            str(zip_path),
            str(out_dir),
            tag,
            "--no-video",
            "--json",
        ]
        if args.fast:
            cmd.append("--fast")
        if args.simple:
            cmd.append("--simple")
        if args.motions is not None:
            cmd.extend(["--motions", str(args.motions)])
        if args.slot is not None:
            cmd.extend(["--slot", args.slot])
        if args.gender is not None:
            cmd.extend(["--gender", args.gender])

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            exit_code = int(proc.returncode)
            stdout = proc.stdout or ""
            stderr = proc.stderr or ""
        except OSError as exc:
            exit_code = -1
            stdout = ""
            stderr = f"failed to run pp_sim.py: {exc}"

        report = _read_sim_report(out_dir, tag, stdout) if exit_code == 0 else None
        sim_ok = exit_code == 0 and report is not None
        if exit_code == 0 and report is None:
            # Sim exited 0 but produced no readable schema-v1 report.
            note = f"{sim_script.name} exited 0 but no readable schema-v1 report was produced"
            stderr = (stderr + "\n" + note) if stderr else note

        sim_obj: dict = {"exit_code": exit_code, "report": report}
        if not sim_ok:
            sim_obj["stderr_tail"] = stderr[-STDERR_TAIL_CHARS:]

        orphan_issues = len(orphans["issues"])
        ok = bool(orphans["ok"] and sim_ok)
        payload = {
            "schema_version": 1,
            "tool": {"name": "pp_check", "version": __version__},
            "ok": ok,
            "orphans": orphans,
            "sim": sim_obj,
            "summary": {
                "orphan_issues": orphan_issues,
                "chains": _chain_count(report),
                "warnings": _warning_codes(report),
            },
        }

        if args.text:
            print(f"pp_check {zip_path.name}")
            if orphans["ok"]:
                print("  orphans: OK")
            else:
                print(f"  orphans: {orphan_issues} issue(s)")
                for issue in orphans["issues"]:
                    print(f"    - [{issue['kind']}] {issue['message']}")
            if sim_ok:
                s = payload["summary"]
                warn = ", ".join(s["warnings"]) if s["warnings"] else "none"
                print(f"  sim: OK (exit 0), chains={s['chains']}, warnings={warn}")
            else:
                print(f"  sim: FAILED (exit {exit_code})")
                tail = sim_obj.get("stderr_tail", "").strip()
                if tail:
                    for line in tail.splitlines()[-5:]:
                        print(f"    {line}")
            print(f"  verdict: {'OK' if ok else 'ISSUES'}")
            if temp_dir and args.keep:
                print(f"  kept output dir: {out_dir}")
        else:
            print(json.dumps(payload, ensure_ascii=False))
            if temp_dir and args.keep:
                print(f"pp_check: kept output dir: {out_dir}", file=sys.stderr)

        if not sim_ok:
            return 1
        if args.strict and orphan_issues > 0:
            return 1
        return 0
    finally:
        if temp_dir and not args.keep:
            shutil.rmtree(out_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
