#!/usr/bin/env python3
"""Dump vanilla hunter motions from an MHW .lmt file into motions.json for pp_sim.py.

Requires Blender (4.3–4.4) with the MHW-FreeKinetics add-on enabled:
  https://github.com/Dimcirui/MHW-FreeKinetics

Run inside headless Blender against your own unpacked game files
(e.g. <UNPACKED_CHUNKS>/hm/common/mot/co00_00/co00_00.lmt):

  # List every motion entry (frame count, root travel, speed, yaw)
  blender -b -P pp_lmt_dump.py -- <UNPACKED_CHUNKS>/hm/common/mot/co00_00/co00_00.lmt list lmt_index.json

  # Dump the default pp_sim.py motion clips (idle=1, run=204, 180-turn=129, evade roll=140)
  blender -b -P pp_lmt_dump.py -- <UNPACKED_CHUNKS>/hm/common/mot/co00_00/co00_00.lmt dump motions.json 1,129,140,204

Do NOT redistribute motions.json: it contains keyframe data extracted from
Monster Hunter: World game archives.
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import pathlib
import sys


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pp_lmt_dump.py",
        description=(
            "Dump hunter motion keyframes from an MHW .lmt file into JSON for pp_sim.py "
            "(run via: blender -b -P pp_lmt_dump.py -- <lmt> <list|dump> <out.json> [ids])."
        ),
    )
    p.add_argument("lmt", type=pathlib.Path, help="Path to unpacked .lmt file (e.g. co00_00.lmt).")
    p.add_argument("mode", choices=["list", "dump"], help="'list' prints summary metadata; 'dump' writes full keyframes.")
    p.add_argument("output", type=pathlib.Path, help="Output JSON path (e.g. motions.json).")
    p.add_argument(
        "ids",
        nargs="?",
        default=None,
        help="Optional comma-separated motion entry IDs (e.g. 1,129,140,204).",
    )
    return p


def _yaw_deg(q: list[float]) -> float:
    x, y, z, w = q
    return math.degrees(math.atan2(2.0 * (w * y + x * z), 1.0 - 2.0 * (y * y + x * x)))


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]

    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        lmt_mod = importlib.import_module("MHW_FreeKinetics.struct.Lmt")
    except ModuleNotFoundError as exc:
        print(
            "ERROR: Could not import MHW_FreeKinetics.struct.Lmt. "
            "Run this script inside Blender 4.3–4.4 with the MHW-FreeKinetics add-on installed "
            "(https://github.com/Dimcirui/MHW-FreeKinetics).",
            file=sys.stderr,
        )
        print(f"Details: {exc}", file=sys.stderr)
        return 1

    ids = {int(x) for x in args.ids.split(",") if x.strip()} if args.ids else None
    lmt = (
        lmt_mod.LMT.parseFileSectional(str(args.lmt), set(ids), False, False)
        if ids
        else lmt_mod.LMT.parseFile(str(args.lmt))
    )

    res: dict[int, dict[str, object]] = {}
    for act in lmt.ActionHeaders:
        act_bones = getattr(act, "bones", None)
        if not act_bones:
            continue
        tracks = []
        for b in act_bones:
            ks = [
                (
                    int(k.frame),
                    [
                        float(k.vec[0]),
                        float(k.vec[1]),
                        float(k.vec[2]),
                        float(k.vec[3]) if len(k.vec) > 3 else 0.0,
                    ],
                )
                for k in b.keyframes
            ]
            if not ks:
                ks = [(0, [float(x) for x in b.basis])]
            tracks.append(dict(usage=int(b.usage), bone=int(b.boneId), keys=ks))

        entry: dict[str, object] = dict(frames=int(getattr(act, "frameCount", 0)), tracks=tracks)
        if args.mode == "list":
            def trk(u: int, bn: int):
                return next((t for t in tracks if t["usage"] == u and t["bone"] == bn), None)

            rt = trk(4, -1) or trk(1, 0)
            hip = trk(1, 0)
            rr = trk(3, -1)
            span = math.dist(rt["keys"][0][1][:3], rt["keys"][-1][1][:3]) if rt else 0.0
            ys = [k[1][1] for k in hip["keys"]] if hip else [0.0]
            yd = (_yaw_deg(rr["keys"][-1][1]) - _yaw_deg(rr["keys"][0][1])) if rr else 0.0
            n_frames = int(entry["frames"])
            entry = dict(
                frames=n_frames,
                travel=round(span, 1),
                speed=round(span / max(1, n_frames) * 60.0, 1),
                hip_min=round(min(ys), 1),
                hip_max=round(max(ys), 1),
                yaw=round(yd, 1),
            )
        res[int(act.id)] = entry

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as fh:
        json.dump(res, fh)
    print(f"LMT_DONE {len(res)} entries -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
