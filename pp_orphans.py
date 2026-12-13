#!/usr/bin/env python3
"""Check MHW character/armor mod .zip archives for orphaned physics bones.

An orphaned physics bone is a PartPhysics / custom physics bone (by default
bone ID >= 300) that carries significant vertex weights in a piece's .mod3 but
does not appear in any chain of that piece's .ctc file. In game, orphaned
physics bones on PartPhysics pieces can collapse or stretch into flat sheets.

Auto-detects any plNNN_NNNN armor slot(s) (f_equip / m_equip) inside each zip.
"""

from __future__ import annotations

import argparse
import collections
import os
import pathlib
import re
import struct
import sys
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from mod3bones import bones_from_bytes
from mod3w import Mod3

DEFAULT_PIECES = ("body", "arm", "wst", "leg")
ALL_PIECES = ("helm", "body", "arm", "wst", "leg")
SLOT_RE = re.compile(r"^nativePC/pl/([fm])_equip/pl(\d{3}_\d{4})/", re.IGNORECASE)


def normalize_slot(raw: str) -> str:
    s = raw.strip().lower()
    if s.startswith("pl"):
        s = s[2:]
    m = re.fullmatch(r"(\d{1,3})_(\d{1,4})", s)
    if not m:
        raise ValueError(f"Invalid slot ID {raw!r}; expected format like pl030_0000 or 030_0000")
    return f"{int(m.group(1)):03d}_{int(m.group(2)):04d}"


def detect_slots(zf: zipfile.ZipFile) -> list[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for name in zf.namelist():
        m = SLOT_RE.match(name.replace("\\", "/").lstrip("/"))
        if m:
            found.add((m.group(1).lower(), m.group(2)))
    return sorted(found)


def check_zip(
    zp: pathlib.Path,
    slot_filter: str | None = None,
    min_bone_id: int = 300,
    min_weight: float = 0.05,
    include_helm: bool = False,
) -> tuple[bool, list[str]]:
    with zipfile.ZipFile(zp, "r") as zf:
        by_lower = {n.replace("\\", "/").lstrip("/").lower(): n for n in zf.namelist()}
        slots = detect_slots(zf)
        if slot_filter is not None:
            slots = [(g, s) for g, s in slots if s == slot_filter]
        if not slots:
            return False, ["no matching nativePC/pl/<f|m>_equip/plNNN_NNNN/ slot found"]

        pieces = ALL_PIECES if include_helm else DEFAULT_PIECES
        findings: list[str] = []
        for gender, slot_id in slots:
            slot_tag = f"{gender}_equip/pl{slot_id}"
            for part in pieces:
                base = f"nativepc/pl/{gender}_equip/pl{slot_id}/{part}/mod/{gender}_{part}{slot_id}."
                mod3_key = by_lower.get(base + "mod3")
                ctc_key = by_lower.get(base + "ctc")
                if not mod3_key or not ctc_key:
                    continue

                d = zf.read(mod3_key)
                c = zf.read(ctc_key)
                b_table = bones_from_bytes(d)
                idx2id = {v[0]: k for k, v in b_table.items()}

                in_chain: set[int] = set()
                if len(c) > 80:
                    nch, nn = struct.unpack_from("<II", c, 16)
                    nb = 80 + nch * 80
                    in_chain = {
                        struct.unpack_from("<H", c, nb + j * 112 + 72)[0]
                        for j in range(nn)
                    }

                orphans: collections.Counter[int] = collections.Counter()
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

                if orphans:
                    prefix = f"{slot_tag}/{part}" if len(slots) > 1 else part
                    findings.append(
                        f"{prefix}: {len(orphans)} physics bone(s) outside every chain, "
                        f"{sum(orphans.values())} weighted verts (ids {sorted(orphans)[:12]})"
                    )
        return len(findings) == 0, findings


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pp_orphans.py",
        description="Check MHW character/armor mod .zip archives for weighted physics bones missing from .ctc chains.",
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
        help="Exit with code 1 if any orphaned physics bones are detected.",
    )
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
    for zp in args.zips:
        if not zp.is_file():
            print(f"ERROR: file not found: {zp}", file=sys.stderr)
            return 1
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

    return 1 if (args.strict and any_issues) else 0


if __name__ == "__main__":
    raise SystemExit(main())
