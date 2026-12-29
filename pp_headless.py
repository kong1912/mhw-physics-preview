#!/usr/bin/env python3
"""Headless runner / JSON API for the MHW Physics Preview Blender add-on.

Run inside Blender (background):

    blender -b scene.blend -P pp_headless.py -- [options]

Options (after ``--``):
    --verify                 simulate + report only; print verify dict (``ok``, ...)
    --no-bake                alias of --verify (simulate + report, never writes keys)
    --json PATH              also write the JSON report to PATH (UTF-8, indent=2)
    --out DIR                if --json is not given: write <DIR>/physics_report.json
    --quiet                  do not print the JSON block when a JSON file was written
    --motion {real,routine,scene}
    --motions PATH           motions.json for real hunter motions
    --frames N               total frames at 60 fps (routine/scene; real uses 492)
    --knobs PATH             JSON object with damp_scale/grav_scale/follow_scale/pull_scale
    --damp-scale X  --grav-scale X  --follow-scale X  --pull-scale X
    --follow-fix {on,off}    default on
    --use-ccl {on,off}       default on
    --save-blend PATH        save the .blend (after a successful bake) to PATH

Stdout carries the result between ``MHWPP_JSON_BEGIN`` and ``MHWPP_JSON_END`` on one line
(compact JSON).  Exit codes (same as the CLI tools, see docs/REPORT_SCHEMA.md):
    0 success, 1 scene / user data error, 2 bad command line or internal error.

From another program the add-on API is simpler:

    import mhw_physics_preview as mp
    report = mp.bake_scene(bpy.context.scene, {"motion": "ROUTINE", "frames": 60})
    check = mp.verify_scene(bpy.context.scene)
    mp.clear_preview(bpy.context.scene)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback

_SCALE_KEYS = ("damp_scale", "grav_scale", "follow_scale", "pull_scale")


class _CliError(Exception):
    """Bad command line value (exit code 2)."""


def build_parser():
    p = argparse.ArgumentParser(
        prog="pp_headless.py",
        description="Headless bake / verify runner for the MHW Physics Preview Blender add-on.",
    )
    p.add_argument("--verify", action="store_true", help="simulate and report only; do not write keyframes")
    p.add_argument("--no-bake", action="store_true", help="simulate and report only; do not write keyframes")
    p.add_argument("--json", dest="json", default=None, metavar="PATH", help="write the JSON report to PATH")
    p.add_argument("--out", dest="out", default=None, metavar="DIR",
                   help="directory for physics_report.json when --json is not given")
    p.add_argument("--quiet", action="store_true", help="do not print the JSON block when a JSON file was written")
    p.add_argument("--motion", type=str.lower, choices=["real", "routine", "scene"], default=None)
    p.add_argument("--motions", default=None, metavar="PATH", help="motions.json path for real hunter motions")
    p.add_argument("--frames", type=int, default=None, metavar="N", help="total frames at 60 fps")
    p.add_argument("--knobs", default=None, metavar="PATH", help="JSON file with the four solver scales")
    p.add_argument("--damp-scale", dest="damp_scale", type=float, default=None)
    p.add_argument("--grav-scale", dest="grav_scale", type=float, default=None)
    p.add_argument("--follow-scale", dest="follow_scale", type=float, default=None)
    p.add_argument("--pull-scale", dest="pull_scale", type=float, default=None)
    p.add_argument("--follow-fix", dest="follow_fix", choices=["on", "off"], default="on")
    p.add_argument("--use-ccl", dest="use_ccl", choices=["on", "off"], default="on")
    p.add_argument("--save-blend", dest="save_blend", default=None, metavar="PATH",
                   help="save the scene to this .blend after a successful bake")
    return p


def _script_args():
    argv = sys.argv
    if "--" in argv:
        return argv[argv.index("--") + 1:]
    # Direct python-style invocation (outside Blender) falls back to sys.argv[1:].
    return argv[1:]


def _load_addon():
    import bpy

    repo = os.path.dirname(os.path.abspath(__file__))
    addon_root = os.path.join(repo, "blender_addon")
    if addon_root not in sys.path:
        sys.path.insert(0, addon_root)
    import mhw_physics_preview as mp

    if not hasattr(bpy.types.Scene, "mhw_physics_preview"):
        mp.register()
    return bpy, mp


def _overrides_from_args(args):
    ov = {}
    if args.motion:
        ov["motion"] = args.motion.upper()
    if args.motions is not None:
        ov["motions_path"] = args.motions
    if args.frames is not None:
        if args.frames < 1:
            raise _CliError("--frames must be at least 1")
        ov["frames"] = args.frames
    ov["follow_fix"] = args.follow_fix == "on"
    ov["use_ccl"] = args.use_ccl == "on"
    scales = {}
    for k in _SCALE_KEYS:
        v = getattr(args, k)
        if v is not None:
            scales[k] = v
    knobs = {}
    if args.knobs:
        path = os.path.abspath(bpy_path(args.knobs))
        if not os.path.isfile(path):
            raise _CliError(f"--knobs file not found: {args.knobs}")
        try:
            with open(path, encoding="utf-8") as fh:
                loaded = json.load(fh)
        except Exception as e:  # noqa: BLE001
            raise _CliError(f"--knobs file is not valid JSON: {e}") from None
        if not isinstance(loaded, dict):
            raise _CliError("--knobs file must contain a JSON object")
        knobs.update(loaded)
    knobs.update(scales)
    if knobs:
        ov["knobs"] = knobs
    return ov


def bpy_path(path):
    return os.path.expanduser(str(path))


def _run(args):
    bpy, mp = _load_addon()
    ov = _overrides_from_args(args)
    scene = bpy.context.scene
    if scene is None:
        raise _CliError("no active scene in this Blender session")
    verify_mode = bool(args.verify or args.no_bake)
    if verify_mode:
        res = mp.verify_scene(scene, ov)
    else:
        res = mp.bake_scene(scene, ov)
    if args.save_blend and not verify_mode and not res.get("errors"):
        path = os.path.abspath(bpy_path(args.save_blend))
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=path, check_existing=False, copy=True)
    return res


def _emit(res, json_path, quiet):
    wrote = False
    if json_path:
        path = os.path.abspath(json_path)
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(res, ensure_ascii=False, indent=2))
            fh.write("\n")
        wrote = True
    if not (quiet and wrote):
        sys.stdout.write("MHWPP_JSON_BEGIN\n")
        sys.stdout.write(json.dumps(res, ensure_ascii=False, separators=(",", ":")))
        sys.stdout.write("\nMHWPP_JSON_END\n")
    sys.stdout.flush()
    try:
        sys.stderr.flush()
    except Exception:
        pass


def main(argv=None):
    parser = build_parser()
    args_list = _script_args() if argv is None else list(argv)
    try:
        args = parser.parse_args(args_list)
    except SystemExit as e:
        code = e.code
        if code is None:
            return 0
        return int(code) if isinstance(code, int) else 2

    json_path = args.json
    if not json_path and args.out:
        json_path = os.path.join(args.out, "physics_report.json")

    try:
        res = _run(args)
    except _CliError as e:
        print(f"pp_headless: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001
        traceback.print_exc(file=sys.stderr)
        res = {
            "schema_version": 1,
            "tool": {"name": "mhw-physics-preview", "mode": "blender_addon"},
            "ok": False,
            "warnings": [],
            "errors": [{"code": "INTERNAL_ERROR", "message": f"{type(e).__name__}: {e}"}],
        }
        try:
            _emit(res, json_path, args.quiet)
        except Exception:
            traceback.print_exc(file=sys.stderr)
        return 2

    try:
        _emit(res, json_path, args.quiet)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc(file=sys.stderr)
        return 2

    if res.get("errors"):
        return 1
    if (args.verify or args.no_bake) and res.get("ok") is False:
        return 1
    return 0


if __name__ == "__main__":
    _code = main()
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    raise SystemExit(_code)
