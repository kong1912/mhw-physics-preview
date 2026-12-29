#!/usr/bin/env python3
"""Check MHW character/armor mod .zip archives for orphaned physics bones.

An orphaned physics bone is a PartPhysics / custom physics bone (by default
bone ID >= 300) that carries significant vertex weights in a piece's .mod3 but
does not appear in any chain of that piece's .ctc file. In game, orphaned
physics bones on PartPhysics pieces can collapse or stretch into flat sheets.
A piece with weighted physics bones but no .ctc is reported as
``missing_ctc``; blank placeholder pieces with no such weights stay silent.

Auto-detects any plNNN_NNNN armor slot(s) (f_equip / m_equip) inside each zip,
including mods whose files sit under a wrapper folder before ``nativePC/``.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import pathlib
import re
import struct
import sys
import zipfile

__version__ = "2.0.0"

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from mod3bones import bones_from_bytes
from mod3w import Mod3

DEFAULT_PIECES = ("body", "arm", "wst", "leg")
ALL_PIECES = ("helm", "body", "arm", "wst", "leg")
# Matches anywhere in a normalized (lowercased, forward-slash) archive name so
# wrapper folders before nativePC/ are handled too.
SLOT_RE = re.compile(r"nativePC/pl/([fm])_equip/pl(\d{3}_\d{4})/", re.IGNORECASE)
NO_SLOT_MESSAGE = "no matching nativePC/pl/<f|m>_equip/plNNN_NNNN/ slot found"


def normalize_slot(raw: str) -> str:
    s = raw.strip().lower()
    if s.startswith("pl"):
        s = s[2:]
    m = re.fullmatch(r"(\d{1,3})_(\d{1,4})", s)
    if not m:
        raise ValueError(f"Invalid slot ID {raw!r}; expected format like pl030_0000 or 030_0000")
    return f"{int(m.group(1)):03d}_{int(m.group(2)):04d}"


def _norm_name(name: str) -> str:
    return name.replace("\\", "/").lstrip("/").lower()


def detect_slot_entries(zf: zipfile.ZipFile) -> list[tuple[str, str, str]]:
    """Return sorted unique ``(gender, slot_id, prefix)`` entries.

    ``prefix`` is everything before ``nativePC/`` in the normalized name (empty
    for a plain mod zip, ``"wrappername/"`` for a wrapped zip).
    """
    found: set[tuple[str, str, str]] = set()
    for name in zf.namelist():
        norm = _norm_name(name)
        m = SLOT_RE.search(norm)
        if m:
            found.add((m.group(1).lower(), m.group(2), norm[: m.start()]))
    return sorted(found)


def detect_slots(zf: zipfile.ZipFile) -> list[tuple[str, str]]:
    return sorted({(g, s) for g, s, _prefix in detect_slot_entries(zf)})


def check_zip_details(
    zip_path: pathlib.Path | str,
    slot_filter: str | None = None,
    min_bone_id: int = 300,
    min_weight: float = 0.05,
    include_helm: bool = False,
) -> dict:
    """Check one zip and return the structured result dict.

    Shape: ``{"zip": <basename>, "ok": bool, "issues": [...]}`` where each
    issue is one of:
      * ``{"piece": part, "kind": "orphan_bones", "message": str,
         "bones": [{"bone_id": int, "verts": int, "max_weight": float}]}``
      * ``{"piece": part, "kind": "missing_ctc", "message": str,
         "bones": [{"bone_id": int, "verts": int, "max_weight": float}]}``
        (only when the .mod3 actually carries weighted physics bones; a blank
        placeholder piece with no such weights is silent)
      * ``{"piece": None, "kind": "no_slot", "message": str}``
    """
    zp = pathlib.Path(zip_path)
    with zipfile.ZipFile(zp, "r") as zf:
        by_lower: dict[str, str] = {}
        for n in zf.namelist():
            by_lower[_norm_name(n)] = n
        entries = detect_slot_entries(zf)
        if slot_filter is not None:
            entries = [e for e in entries if e[1] == slot_filter]
        if not entries:
            return {
                "zip": zp.name,
                "ok": False,
                "issues": [{"piece": None, "kind": "no_slot", "message": NO_SLOT_MESSAGE}],
            }

        pieces = ALL_PIECES if include_helm else DEFAULT_PIECES
        multi = len(entries) > 1
        issues: list[dict] = []
        for gender, slot_id, prefix in entries:
            slot_tag = f"{gender}_equip/pl{slot_id}"
            for part in pieces:
                base = f"{prefix}nativepc/pl/{gender}_equip/pl{slot_id}/{part}/mod/{gender}_{part}{slot_id}."
                mod3_key = by_lower.get(base + "mod3")
                ctc_key = by_lower.get(base + "ctc")
                if not mod3_key:
                    continue
                msg_prefix = f"{slot_tag}/{part}" if multi else part

                d = zf.read(mod3_key)
                b_table = bones_from_bytes(d)
                idx2id = {v[0]: k for k, v in b_table.items()}

                in_chain: set[int] = set()
                if ctc_key:
                    c = zf.read(ctc_key)
                    if len(c) > 80:
                        nch, nn = struct.unpack_from("<II", c, 16)
                        nb = 80 + nch * 80
                        in_chain = {
                            struct.unpack_from("<H", c, nb + j * 112 + 72)[0]
                            for j in range(nn)
                        }

                orphans: collections.Counter[int] = collections.Counter()
                max_weight_by_bone: dict[int, float] = {}
                m = Mod3(d)
                for me in m.meshes:
                    if me["lod"] not in (1, 65535):
                        continue
                    for _a, _wo, _nw, slots_w, _bits in m.verts(me):
                        for b_idx, w_val in Mod3.weights(slots_w):
                            bid = idx2id.get(b_idx)
                            if (
                                bid is not None
                                and bid >= min_bone_id
                                and bid not in in_chain
                                and w_val > min_weight
                            ):
                                orphans[bid] += 1
                                prev = max_weight_by_bone.get(bid)
                                if prev is None or w_val > prev:
                                    max_weight_by_bone[bid] = w_val

                if orphans:
                    ids = sorted(orphans)
                    total = sum(orphans.values())
                    bones = [
                        {
                            "bone_id": bid,
                            "verts": int(orphans[bid]),
                            "max_weight": round(float(max_weight_by_bone[bid]), 3),
                        }
                        for bid in ids
                    ]
                    if not ctc_key:
                        issues.append(
                            {
                                "piece": part,
                                "kind": "missing_ctc",
                                "message": (
                                    f"{msg_prefix}: .mod3 has {len(ids)} physics bone(s) "
                                    f"but no .ctc (all unbound, {total} weighted verts)"
                                ),
                                "bones": bones,
                            }
                        )
                    else:
                        issues.append(
                            {
                                "piece": part,
                                "kind": "orphan_bones",
                                "message": (
                                    f"{msg_prefix}: {len(ids)} physics bone(s) outside every chain, "
                                    f"{total} weighted verts (ids {ids[:12]})"
                                ),
                                "bones": bones,
                            }
                        )
        return {"zip": zp.name, "ok": not issues, "issues": issues}


def check_zip(
    zp: pathlib.Path,
    slot_filter: str | None = None,
    min_bone_id: int = 300,
    min_weight: float = 0.05,
    include_helm: bool = False,
) -> tuple[bool, list[str]]:
    result = check_zip_details(
        zp,
        slot_filter=slot_filter,
        min_bone_id=min_bone_id,
        min_weight=min_weight,
        include_helm=include_helm,
    )
    return bool(result["ok"]), [issue["message"] for issue in result["issues"]]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pp_orphans.py",
        description=(
            "Check MHW character/armor mod .zip archives for weighted physics bones "
            "missing from .ctc chains, including weighted physics bones with no .ctc file."
        ),
    )
    p.add_argument("zips", nargs="+", type=pathlib.Path, help="One or more mod .zip files to check.")
    p.add_argument(
        "--slot",
        default=None,
        help="Optional armor slot filter (e.g. pl030_0000 or 030_0000). Auto-detects all slots if omitted.",
    )
    p.add_argument(
        "--min-bone-id",
        type=int,
        default=300,
        help="Minimum bone ID treated as a custom/PartPhysics bone (default: 300).",
    )
    p.add_argument(
        "--min-weight",
        type=float,
        default=0.05,
        help="Minimum vertex weight threshold to flag an orphaned bone (default: 0.05).",
    )
    p.add_argument(
        "--include-helm",
        action="store_true",
        help="Also scan the helm piece (skipped by default because HelmFace facial bones use IDs 300+).",
    )
    p.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 1 if any orphaned or unbound weighted physics bones are detected.",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Print one schema-v1 JSON report object to stdout instead of text lines.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    slot_filter = None
    if args.slot is not None:
        try:
            slot_filter = normalize_slot(args.slot)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

    any_issues = False
    results: list[dict] = []
    for zp in args.zips:
        if not zp.is_file():
            print(f"ERROR: file not found: {zp}", file=sys.stderr)
            return 1
        if args.json:
            result = check_zip_details(
                zp,
                slot_filter=slot_filter,
                min_bone_id=args.min_bone_id,
                min_weight=args.min_weight,
                include_helm=args.include_helm,
            )
            results.append(result)
            if not result["ok"]:
                any_issues = True
        else:
            ok, findings = check_zip(
                zp,
                slot_filter=slot_filter,
                min_bone_id=args.min_bone_id,
                min_weight=args.min_weight,
                include_helm=args.include_helm,
            )
            if not ok:
                any_issues = True
            msg = "; ".join(findings) if findings else "OK (every weighted physics bone is in a chain)"
            print(f"{zp.name[:45]:<45s} {msg}")

    if args.json:
        payload = {
            "schema_version": 1,
            "tool": {"name": "pp_orphans", "version": __version__},
            "ok": not any_issues,
            "results": results,
        }
        print(json.dumps(payload, ensure_ascii=False))

    return 1 if (args.strict and any_issues) else 0


if __name__ == "__main__":
    raise SystemExit(main())
