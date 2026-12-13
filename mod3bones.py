#!/usr/bin/env python3
"""Read-only MHW .mod3 bone table parser.

Returns:
    dict[int, tuple[int, int | None, tuple[float, float, float], tuple[float, float, float]]]
    Mapping function_id -> (bone_index, parent_function_id, local_offset_xyz, world_pos_xyz).
"""

from __future__ import annotations

import argparse
import pathlib
import struct


def bones(path: str | pathlib.Path) -> dict[int, tuple[int, int | None, tuple[float, float, float], tuple[float, float, float]]]:
    with open(path, "rb") as fh:
        data = fh.read()
    return bones_from_bytes(data)


def bones_from_bytes(data: bytes) -> dict[int, tuple[int, int | None, tuple[float, float, float], tuple[float, float, float]]]:
    nb = struct.unpack_from("<H", data, 6)[0]
    boff = struct.unpack_from("<Q", data, 0x30)[0]
    raw = [struct.unpack_from("<HBBff3f", data, boff + 24 * i) for i in range(nb)]
    out: dict[int, tuple[int, int | None, tuple[float, float, float], tuple[float, float, float]]] = {}
    wp: list[tuple[float, float, float]] = []
    for i, (fid, par, _ch, _fv, _rad, x, y, z) in enumerate(raw):
        base = wp[par] if par != 255 else (0.0, 0.0, 0.0)
        wp.append((base[0] + x, base[1] + y, base[2] + z))
        out[fid] = (i, raw[par][0] if par != 255 else None, (x, y, z), wp[-1])
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mod3bones.py",
        description="Inspect the bone table of an MHW .mod3 file.",
    )
    parser.add_argument("mod3", type=pathlib.Path, help="Path to a .mod3 file.")
    args = parser.parse_args(argv)
    table = bones(args.mod3)
    print(f"{args.mod3.name}: {len(table)} bones")
    for fid, (idx, par, _off, pos) in sorted(table.items(), key=lambda kv: kv[1][0]):
        print(f"  [{idx:3d}] id={fid:4d} parent={str(par):>4s} world=({pos[0]:7.2f}, {pos[1]:7.2f}, {pos[2]:7.2f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
