#!/usr/bin/env python3
"""Offline Monster Hunter: World .ctc / .ccl chain physics previewer.

Runs a lightweight position-based approximation of MHW's .ctc chain solver
outside the game so modders can visually compare hair and cloth behavior and
inspect numerical metrics before testing in game.

NOTE: This is NOT Capcom's proprietary solver. It reads the same per-chain and
per-node parameters stored in .ctc / .ccl files (gravity in cm/s^2, damping,
TransForce follow, spring pull-back, cone/oval/hinge bend limits, node radius,
and per-piece .ccl capsules/spheres; each piece collides only with its own .ccl).
Since version 2.0.0 the simulation and metrics run through the shared pure-numpy
core ``blender_addon/mhw_physics_preview/mhw_ctc_core.py`` (same solver as the
Blender add-on). Always verify final physics directly in game.

Body motion:
  - If motions.json is present (dumped from your own unpacked co00_00.lmt via
    pp_lmt_dump.py) and --simple / PP_SIMPLE=1 is not set, uses real hunter
    motion clips (idle, run x2, idle, 180-deg turn, idle, evade roll, settle).
  - Otherwise falls back cleanly to a built-in procedural routine (arms down ->
    stand -> run 4.5 m/s -> hard stop -> 180-deg turn -> forward roll -> settle).

Outputs (<out_dir>):
  - <tag>.mp4         : front | side split view following the hips (orange = hair,
                        blue = cloth, grey = static parts, red dots = chain joint
                        penetrating the body proxy)
  - <tag>_report.txt  : per-chain table (tip swing, displacement, body-proxy
                        penetration depth/frame, face-box frames, settle time,
                        and behind-shoulder frames)
  - <tag>_report.json : schema v1 machine-readable report (--json)
  - <tag>_contact.png : 4x2 key-frame contact sheet (--contact-sheet)
  - <tag>_restcheck.json : rest-pose clearance check (--rest-check --json)

Usage:
  python pp_sim.py <character.zip> <out_dir> <tag> [options]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

import numpy as np
from PIL import Image, ImageDraw, ImageFont

__version__ = "2.0.0"

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
_ADDON_DIR = os.path.join(_HERE, "blender_addon", "mhw_physics_preview")
if _ADDON_DIR not in sys.path:
    sys.path.insert(0, _ADDON_DIR)

import mhw_ctc_core as core
from mod3bones import bones_from_bytes
from mod3w import Mod3

PIECES = ("helm", "body", "arm", "wst", "leg")
SLOT_RE = re.compile(r"(^|/)nativepc/pl/([fm])_equip/pl(\d{3}_\d{4})/")

# Body proxy capsules on hunter skeleton bones (for reporting "inside the body"
# metrics and drawing red warning dots; NOT used as physics collision).
PROXY = core.PROXY

FACE_BOX_ABS_X = 5.5
FACE_BOX_Y = (-2.0, 12.0)
FACE_BOX_Z = (7.5, 15.0)

SHEET_TIMES = (0.5, 1.0, 2.2, 3.5, 4.75, 6.2, 7.5)
SHEET_COLS, SHEET_ROWS = 2, 4  # 2 cols x 4 rows of front|side tiles = 1920 px wide
SHEET_W, SHEET_H, SHEET_S = 480, 720, 2.6  # normal (non-fast) frame size (one view)
SHEET_TILE_W = SHEET_W * 2  # front | side tile


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_slot(raw: str) -> str:
    s = raw.strip().lower()
    if s.startswith("pl"):
        s = s[2:]
    m = re.fullmatch(r"(\d{1,3})_(\d{1,4})", s)
    if not m:
        raise ValueError(f"Invalid slot ID {raw!r}; expected e.g. pl030_0000 or 030_0000")
    return f"{int(m.group(1)):03d}_{int(m.group(2)):04d}"


def _scan_slots(zf: zipfile.ZipFile) -> dict[tuple[str, str], set[str]]:
    """Map (gender, slot_id) -> set of path prefixes before nativePC/."""
    found: dict[tuple[str, str], set[str]] = {}
    for name in zf.namelist():
        stripped = name.replace("\\", "/").lstrip("/")
        m = SLOT_RE.search(stripped.lower())
        if not m:
            continue
        prefix = stripped[: m.start(1)]
        if prefix and not prefix.endswith("/"):
            prefix += "/"
        found.setdefault((m.group(2), m.group(3)), set()).add(prefix)
    return found


def detect_slot_with_prefix(zf: zipfile.ZipFile, slot_arg: str | None, gender_arg: str | None) -> tuple[str, str, str]:
    """Like detect_slot, also returns the wrapper folder prefix before nativePC/."""
    found = _scan_slots(zf)
    keys = sorted(found)

    def pick_prefix(g: str, s: str) -> str:
        prefs = sorted(found.get((g, s), {""}), key=lambda p: (p != "", len(p), p))
        return prefs[0]

    if slot_arg is not None:
        want_slot = normalize_slot(slot_arg)
        matches = [(g, s) for g, s in keys if s == want_slot and (gender_arg is None or g == gender_arg)]
        if len(matches) == 1:
            g, s = matches[0]
            return g, s, pick_prefix(g, s)
        if len(matches) > 1:
            raise ValueError(f"Slot pl{want_slot} exists for both f_equip and m_equip; pass --gender f or --gender m.")
        if gender_arg is not None:
            return gender_arg, want_slot, ""
        raise ValueError(f"Slot pl{want_slot} not found in zip (found: {sorted(keys)}).")

    if gender_arg is not None:
        keys = [(g, s) for g, s in keys if g == gender_arg]

    if len(keys) == 1:
        g, s = keys[0]
        return g, s, pick_prefix(g, s)
    if not keys:
        raise ValueError("No nativePC/pl/<f|m>_equip/plNNN_NNNN/ armor slot found in zip.")
    listed = ", ".join(f"{g}_equip/pl{s}" for g, s in sorted(keys))
    raise ValueError(f"Multiple armor slots found in zip ({listed}); pass --slot plNNN_NNNN.")


def detect_slot(zf: zipfile.ZipFile, slot_arg: str | None, gender_arg: str | None) -> tuple[str, str]:
    g, s, _prefix = detect_slot_with_prefix(zf, slot_arg, gender_arg)
    return g, s


def parse_seq_text(text: str) -> list[tuple[int, int]]:
    seq: list[tuple[int, int]] = []
    for item in text.split(","):
        item = item.strip()
        if not item:
            continue
        if ":" not in item:
            raise ValueError(f"Invalid motion sequence {text!r}; expected ENTRY:FRAMES pairs like 1:60,204:52")
        a, b = item.split(":", 1)
        try:
            e, n = int(a.strip()), int(b.strip())
        except ValueError:
            raise ValueError(f"Invalid motion sequence {text!r}; expected ENTRY:FRAMES pairs like 1:60,204:52") from None
        if e <= 0 or n <= 0:
            raise ValueError(f"Invalid motion sequence {text!r}; entry and frame counts must be positive integers")
        seq.append((e, n))
    if not seq:
        raise ValueError(f"Invalid motion sequence {text!r}; expected ENTRY:FRAMES pairs like 1:60,204:52")
    return seq


def resolve_ffmpeg(cli_ffmpeg: str | None) -> str | None:
    if cli_ffmpeg:
        if os.path.isfile(cli_ffmpeg):
            return cli_ffmpeg
        found = shutil.which(cli_ffmpeg)
        if found:
            return found
        return None
    env_ff = os.environ.get("FFMPEG")
    if env_ff:
        if os.path.isfile(env_ff):
            return env_ff
        found = shutil.which(env_ff)
        if found:
            return found
    return shutil.which("ffmpeg")


def _caption_font():
    try:
        return ImageFont.load_default(size=18)
    except TypeError:
        return ImageFont.load_default()


class CliPiece:
    """Piece adapter for mhw_ctc_core (documented piece interface)."""

    def __init__(self, part, BB, par, off, rest, order, chains, caps, V, W, Vf, Wf, Nf, F):
        self.part = part
        self.key = part
        self.BB = BB
        self.par = par
        self.off = off
        self.rest = rest
        self.order = order
        self.chains = chains
        self.caps = caps
        self.V = V
        self.W = W
        self.Vf = Vf
        self.Wf = Wf
        self.Nf = Nf
        self.F = F
        # render / diagnostics tables (filled after parsing)
        self.blist = sorted(BB)
        self.BI = None
        self.BW = None
        self.RS = None
        self.col = None
        self.face_idx = None
        self.face_V = None
        self.face_BI = None
        self.face_BW = None
        self.face_lab = None
        self.face_keys = []
        self.pen_sets = None
        self._RW2 = None
        self._PW2 = None
        self._allBIW = None

    def fk(self, root, L, simW=None):
        RW = {}
        PW = {}
        for k in self.order:
            pr = self.par[k]
            if pr is None or pr not in self.BB:
                RW[k] = L.get(k, np.eye(3))
                PW[k] = self.rest[k] + root
                continue
            if simW is not None and k in simW:
                RW[k], PW[k] = simW[k]
                continue
            RW[k] = RW[pr] @ L.get(k, np.eye(3))
            PW[k] = PW[pr] + RW[pr] @ self.off[k]
        return RW, PW

    def chain_world(self, c, RW, PW):
        out = {}
        ids = c["ids"]
        pr_id = self.par.get(ids[0])
        prR = RW[pr_id] if pr_id in RW else np.eye(3)
        for j, bid in enumerate(ids):
            if j < len(ids) - 1:
                R = core.align(prR @ c["restdir"][j], c["pos"][j + 1] - c["pos"][j]) @ prR
            else:
                R = prR
            out[bid] = (R, c["pos"][j])
            prR = R
        return out


def _skinset(pc: CliPiece, idx):
    W_ = [pc.Wf[i] for i in idx]
    bpos = {b: i for i, b in enumerate(pc.blist)}
    K_ = max([len(w) for w in W_] + [1])
    BI_ = np.zeros((len(W_), K_), int)
    BW_ = np.zeros((len(W_), K_))
    for i, w in enumerate(W_):
        for k_, (b, x) in enumerate(w):
            BI_[i, k_] = bpos.get(b, 0)
            BW_[i, k_] = x
    return BI_, BW_


def _skin_vals(V, pc: CliPiece, BI_, BW_, RW2, PW2, normals=None):
    if len(V) == 0:
        return np.zeros((0, 3)), (np.zeros((0, 3)) if normals is not None else None)
    RA = np.array([RW2[b] for b in pc.blist])
    PA = np.array([PW2[b] for b in pc.blist])
    out = np.zeros((len(V), 3))
    nout = np.zeros((len(V), 3)) if normals is not None else None
    for k_ in range(BI_.shape[1]):
        bi = BI_[:, k_]
        loc = V - pc.RS[bi]
        w = BW_[:, k_ : k_ + 1]
        out += w * (np.einsum("nij,nj->ni", RA[bi], loc) + PA[bi])
        if normals is not None:
            nout += w * np.einsum("nij,nj->ni", RA[bi], normals)
    return out, nout


def _skin(pc: CliPiece, idx, BI_, BW_, RW2, PW2, normals=None):
    return _skin_vals(pc.Vf[idx], pc, BI_, BW_, RW2, PW2, normals)


def _compose_frame(pieces, data, pics, tag, t, W, H, S_px, extra_caption=None):
    hip = np.zeros(3)
    for pc in pieces:
        if 13 in pc.BB:
            hip = data[pc.key]["PW"][13]
            break
    img = Image.new("RGB", (W * 2, H), (32, 32, 38))
    px = np.array(img)
    allp = np.concatenate([p for p, _c in pics]) if pics else np.zeros((0, 3))
    allc = np.concatenate([c for _p, c in pics]) if pics else np.zeros((0, 3), np.uint8)
    rel = allp - hip
    for view in (0, 1):
        if view == 0:
            X, Y, D = -rel[:, 0], rel[:, 1], rel[:, 2]
        else:
            X, Y, D = rel[:, 2], rel[:, 1], -rel[:, 0]
        u = (W / 2 + X * S_px).astype(int) + view * W
        v = (H * 0.42 - Y * S_px).astype(int)
        o = np.argsort(D)
        ok = (u >= view * W + 1) & (u < (view + 1) * W - 1) & (v >= 1) & (v < H - 1)
        o = o[ok[o]]
        for du in (0, 1):
            for dv in (0, 1):
                px[v[o] + dv, u[o] + du] = allc[o]

    img = Image.fromarray(px)
    dr = ImageDraw.Draw(img)
    for pc in pieces:
        PW_d = data[pc.key]["PW"]
        for c in pc.chains:
            for j in range(1, len(c["pos"])):
                p_j = c["pos"][j]
                inside = 0.0
                for a_, b_, r_cap in PROXY:
                    if a_ in PW_d and b_ in PW_d:
                        dd, _ = core.segd(p_j, PW_d[a_], PW_d[b_])
                        inside = max(inside, r_cap - dd)
                if inside > 1.5:
                    rel_j = p_j - hip
                    for view, (X_j, Y_j) in enumerate(((-rel_j[0], rel_j[1]), (rel_j[2], rel_j[1]))):
                        x_px = W / 2 + X_j * S_px + view * W
                        y_px = H * 0.42 - Y_j * S_px
                        dr.ellipse([x_px - 3, y_px - 3, x_px + 3, y_px + 3], fill=(240, 40, 40))
    dr.text((8, 8), f"{tag}  t={t:.2f}s  front | side", fill=(230, 230, 230))
    if extra_caption:
        dr.text((8, 26), extra_caption, fill=(255, 255, 255), font=_caption_font())
    return img


def contact_sheet_frames(nframes: int) -> list[int]:
    picks = [min(nframes, int(ts * core.FPS)) for ts in SHEET_TIMES]
    picks.append(nframes)
    uniq = sorted(set(max(0, int(fr)) for fr in picks))
    if len(uniq) > 8:
        uniq = uniq[:7] + [uniq[-1]]
    return uniq


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pp_sim.py",
        description="Offline MHW .ctc/.ccl chain physics previewer (outputs <tag>.mp4 and <tag>_report.txt).",
    )
    p.add_argument("zip_path", type=pathlib.Path, help="Input character/armor mod .zip archive.")
    p.add_argument("out_dir", type=pathlib.Path, help="Output directory for <tag>.mp4 and <tag>_report.txt.")
    p.add_argument("tag", help="Output filename prefix (creates <tag>.mp4 and <tag>_report.txt).")
    p.add_argument(
        "--slot",
        default=None,
        help="Target armor slot inside zip (e.g. pl030_0000). Auto-detected if the zip has a single slot.",
    )
    p.add_argument(
        "--gender",
        choices=["f", "m"],
        default=None,
        help="Equipment gender prefix (auto-detected if omitted).",
    )
    p.add_argument(
        "--motions",
        type=pathlib.Path,
        default=None,
        help="Path to motions.json dumped by pp_lmt_dump.py (or set PP_MOTIONS env var; defaults to sibling motions.json).",
    )
    p.add_argument(
        "--ffmpeg",
        default=None,
        help="Path to ffmpeg executable (or set FFMPEG env var; defaults to PATH lookup).",
    )
    p.add_argument(
        "--knobs",
        type=pathlib.Path,
        default=None,
        help="Path to solver calibration JSON (defaults to sibling pp_knobs.json).",
    )
    p.add_argument(
        "--simple",
        action="store_true",
        help="Use built-in procedural motion instead of motions.json (same as PP_SIMPLE=1).",
    )
    p.add_argument(
        "--fast",
        action="store_true",
        help="Fast preview mode: full 60fps simulation with lighter 30fps preview video rendering (same as PP_FAST=1).",
    )
    p.add_argument(
        "--no-video",
        action="store_true",
        help="Skip rendering frames and ffmpeg encoding; write only <tag>_report.txt and any diagnostic JSONs.",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Also write <out_dir>/<tag>_report.json (schema v1 machine-readable report).",
    )
    p.add_argument(
        "--follow-fix",
        action="store_true",
        help="Use the follow-fix solver mode: keep body carry out of joint speed (same as PP_FOLLOW_FIX=1).",
    )
    p.add_argument(
        "--trace-json",
        action="store_true",
        help="Write <out_dir>/<tag>_trace.json per-frame chain trace (same as PP_TRACE=1).",
    )
    p.add_argument(
        "--pen",
        metavar="PART:ch0,ch1",
        default=None,
        help="Penetration diagnostics for selected chains (same as PP_PEN); requires a body piece. Writes <tag>_pen.json.",
    )
    p.add_argument(
        "--seq",
        metavar="E:N,E:N",
        default=None,
        help="Real motion clip sequence override, e.g. 1:60,204:52 (same as PP_SEQ).",
    )
    p.add_argument(
        "--rest-check",
        action="store_true",
        help="Only run the rest-pose capsule clearance check, print RESTCHK lines and exit (same as PP_RESTCHK). "
        "With --json also writes <out_dir>/<tag>_restcheck.json.",
    )
    p.add_argument(
        "--contact-sheet",
        action="store_true",
        help="Also write <out_dir>/<tag>_contact.png: 4x2 grid of key-frame front|side renders. Needs no ffmpeg; works with --no-video.",
    )
    p.add_argument(
        "--version",
        action="version",
        version=f"pp_sim.py (mhw-physics-preview) {__version__}",
    )
    return p


def _run(args) -> int:
    if not args.zip_path.is_file():
        print(f"ERROR: Mod zip not found: {args.zip_path}", file=sys.stderr)
        return 1

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_dir = str(args.out_dir)
    tag = args.tag

    fast_mode = bool(args.fast or os.environ.get("PP_FAST") == "1")
    no_video = bool(args.no_video or os.environ.get("PP_NO_VIDEO") == "1")
    restchk_only = bool(args.rest_check or os.environ.get("PP_RESTCHK"))
    contact_sheet = bool(args.contact_sheet)
    follow_fix = bool(args.follow_fix or os.environ.get("PP_FOLLOW_FIX") == "1")
    trace_enabled = bool(args.trace_json or os.environ.get("PP_TRACE"))
    headtrace_enabled = bool(os.environ.get("PP_HEADTRACE"))
    warnings: list[dict] = []

    try:
        pen_every = int(os.environ.get("PP_PENEVERY", "1"))
    except ValueError:
        raise ValueError("PP_PENEVERY must be an integer") from None
    if pen_every < 1:
        raise ValueError("PP_PENEVERY must be >= 1")

    ffmpeg_exe = None
    if not no_video and not restchk_only:
        ffmpeg_exe = resolve_ffmpeg(args.ffmpeg)
        if not ffmpeg_exe:
            print(
                "ERROR: ffmpeg not found. Install ffmpeg on PATH, pass --ffmpeg <path>, "
                "set the FFMPEG environment variable, or pass --no-video for report-only mode.",
                file=sys.stderr,
            )
            return 1

    knobs_path = args.knobs if args.knobs is not None else pathlib.Path(_HERE) / "pp_knobs.json"
    raw_knobs = {}
    if knobs_path.is_file():
        try:
            with open(knobs_path, encoding="utf-8") as fk_json:
                raw_knobs = json.load(fk_json)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid knobs JSON in {knobs_path}: {exc}") from None
    if not isinstance(raw_knobs, dict):
        raise ValueError(f"Invalid knobs JSON in {knobs_path}: expected a JSON object")
    knobs = core.normalize_knobs(raw_knobs)

    # Motion source resolution: --motions > PP_MOTIONS > sibling motions.json
    motions_env = os.environ.get("PP_MOTIONS")
    explicit_motions = args.motions is not None or bool(motions_env)
    if args.motions is not None:
        mot_path = args.motions
    elif motions_env:
        mot_path = pathlib.Path(motions_env)
    else:
        mot_path = pathlib.Path(_HERE) / "motions.json"

    seq_text = args.seq if args.seq is not None else os.environ.get("PP_SEQ")
    seq_override = parse_seq_text(seq_text) if seq_text else None
    use_simple = bool(args.simple or os.environ.get("PP_SIMPLE") == "1")
    use_real = (not use_simple) and mot_path.is_file()

    rm = None
    if use_real:
        if seq_override is not None:
            seq = seq_override
        elif os.environ.get("PP_RELEASE"):
            try:
                rel_frames = int(float(os.environ.get("PP_RELEASE_T", "6")) * core.FPS)
            except ValueError:
                raise ValueError("PP_RELEASE_T must be a number of seconds") from None
            if rel_frames <= 0:
                raise ValueError("PP_RELEASE_T must give a positive number of frames")
            seq = [(1, rel_frames)]
        else:
            seq = [(int(e), int(n)) for e, n in core.SEQ]
        try:
            rm = core.RealMotion(str(mot_path), seq)
        except (ValueError, KeyError, OSError) as exc:
            raise ValueError(f"Could not load motions file {mot_path}: {exc}") from None
        nframes = rm.frames - 1
        if nframes < 0:
            raise ValueError(f"Motion sequence in {mot_path} has no frames")
        roll_window, settle_start = core.real_sequence_timing(rm.frames, rm.segs)
        pose_fn = rm
        print(f"Motion: real MHW keyframes from {mot_path} ({rm.frames} frames)", flush=True)
    else:
        nframes = core.ROUTINE_FRAMES
        roll_window, settle_start = core.ROUTINE_ROLL_WINDOW, core.ROUTINE_SETTLE_T
        _routine_cache: dict[float, tuple] = {}

        def pose_fn(t):
            res = _routine_cache.get(t)
            if res is None:
                if len(_routine_cache) > 16:
                    _routine_cache.clear()
                res = _routine_cache[t] = core.routine_pose(t)
            return res
        if use_simple:
            print(f"Motion: built-in procedural routine (--simple, {nframes + 1} frames)", flush=True)
        else:
            if explicit_motions:
                print(f"WARNING: motions file not found: {mot_path}; falling back to the built-in procedural routine.", flush=True)
                warnings.append(
                    core.warning("MOTIONS_FALLBACK", f"explicit motions file not found ({mot_path.name}); used the built-in routine")
                )
            else:
                warnings.append(core.warning("MOTIONS_FALLBACK", "motions.json not found; used the built-in routine"))
            print(
                f"Motion: {mot_path.name} not found; using built-in procedural routine "
                f"({nframes + 1} frames). Dump real MHW clips with pp_lmt_dump.py to enable game motions.",
                flush=True,
            )

    tmp_dir = tempfile.mkdtemp(prefix="mhw_pp_")
    tilt_wrapped = False
    orig_step_chain = None
    try:
        with zipfile.ZipFile(args.zip_path, "r") as zf:
            gender, slot_id, prefix = detect_slot_with_prefix(zf, args.slot, args.gender)
            if prefix:
                warnings.append(
                    core.warning("ZIP_SLOT_PREFIX", f"zip files sit under wrapper folder '{prefix}' before nativePC/")
                )
            print(f"Slot: {gender}_equip/pl{slot_id} ({args.zip_path.name})", flush=True)
            by_lower = {n.replace("\\", "/").lstrip("/").lower(): n for n in zf.namelist()}

            def rd(rel_path: str) -> bytes | None:
                key = by_lower.get(rel_path.lower())
                return zf.read(key) if key else None

            pieces: list[CliPiece] = []
            for part in PIECES:
                base = prefix + f"nativePC/pl/{gender}_equip/pl{slot_id}/{part}/mod/{gender}_{part}{slot_id}."
                m3 = rd(base + "mod3")
                if not m3:
                    continue
                BB = bones_from_bytes(m3)
                par = {k: v[1] for k, v in BB.items()}
                off = {k: np.array(v[2], float) for k, v in BB.items()}
                rest = {k: np.array(v[3], float) for k, v in BB.items()}
                depth: dict[int, int] = {}

                def dep(k: int) -> int:
                    if k in depth:
                        return depth[k]
                    depth[k] = 0 if par[k] is None or par[k] not in BB else dep(par[k]) + 1
                    return depth[k]

                order = sorted(BB, key=dep)

                chains = []
                ctc = rd(base + "ctc")
                if ctc and len(ctc) > 80:
                    nch, _nn = struct.unpack_from("<II", ctc, 16)
                    nb = 80 + nch * 80
                    k_idx = 0
                    for i in range(nch):
                        co = 80 + i * 80
                        n_nodes = ctc[co]
                        g_val = struct.unpack_from("<f", ctc, co + 36)[0]
                        d_val, f_val, p_val = struct.unpack_from("<3f", ctc, co + 48)
                        nodes = []
                        for j in range(n_nodes):
                            no = nb + (k_idx + j) * 112
                            nodes.append(
                                dict(
                                    id=struct.unpack_from("<H", ctc, no + 72)[0],
                                    typ=ctc[no + 68],
                                    lim=struct.unpack_from("<f", ctc, no + 84)[0],
                                    oval=struct.unpack_from("<f", ctc, no + 88)[0],
                                    rad=struct.unpack_from("<f", ctc, no + 80)[0],
                                )
                            )
                        k_idx += n_nodes
                        if nodes and all(x["id"] in BB for x in nodes):
                            ids = [x["id"] for x in nodes]
                            restdir = [rest[ids[j + 1]] - rest[ids[j]] for j in range(len(ids) - 1)]
                            length = [float(np.linalg.norm(v)) for v in restdir]
                            chains.append(
                                dict(
                                    ids=ids,
                                    restdir=restdir,
                                    len=length,
                                    nodes=nodes,
                                    g=g_val,
                                    d=d_val,
                                    f=f_val,
                                    p=p_val,
                                    index=i,
                                    label=f"ch{i}",
                                )
                            )

                caps = []
                ccl = rd(base + "ccl")
                if ccl and len(ccl) > 16:
                    for i in range(struct.unpack_from("<I", ccl, 8)[0]):
                        r = ccl[16 + i * 64 : 16 + (i + 1) * 64]
                        a_id, b_id = struct.unpack_from("<HH", r, 4)
                        if a_id in BB and b_id in BB:
                            caps.append(
                                dict(
                                    a=a_id,
                                    b=b_id,
                                    sph=r[8] == 0,
                                    oa=np.array(struct.unpack_from("<3f", r, 16)),
                                    ob=np.array(struct.unpack_from("<3f", r, 32)),
                                    r=struct.unpack_from("<f", r, 44)[0],
                                )
                            )

                m = Mod3(m3)
                idx2id = {v[0]: k_ for k_, v in BB.items()}
                V = []
                W = []
                NV = []
                FC = []
                for me in m.meshes:
                    if me["lod"] not in (1, 65535):
                        continue
                    if os.environ.get("PP_OBJF"):
                        mo = m.meshOffset + me["i"] * 80
                        fb, fcnt = struct.unpack_from("<II", m.d, mo + 28)
                        vb = struct.unpack_from("<I", m.d, mo + 16)[0]
                        I_ = np.array(
                            struct.unpack_from(f"<{fcnt}H", m.d, m.facesOffset + fb * 2),
                            np.int64,
                        ).reshape(-1, 3) - vb
                        I_ = I_[(I_ >= 0).all(1) & (I_ < me["vcount"]).all(1)]
                        I_ = I_[(I_[:, 0] != I_[:, 1]) & (I_[:, 1] != I_[:, 2]) & (I_[:, 0] != I_[:, 2])]
                        FC.append(I_ + len(V))
                    for a_off, _wo, _nw, slots_w, _bits in m.verts(me):
                        V.append(struct.unpack_from("<3f", m.d, a_off))
                        W.append(
                            [
                                (idx2id.get(bi, 0), x)
                                for bi, x in Mod3.weights(slots_w)
                                if x is not None and abs(x) > 0.01
                            ]
                        )
                        NV.append(struct.unpack_from("<3b", m.d, a_off + 12))

                pieces.append(
                    CliPiece(
                        part=part,
                        BB=BB,
                        par=par,
                        off=off,
                        rest=rest,
                        order=order,
                        chains=chains,
                        caps=caps,
                        V=np.array(V, float),
                        W=W,
                        Vf=np.array(V, float),
                        Wf=W,
                        Nf=np.array(NV, float),
                        F=np.concatenate(FC) if FC else np.zeros((0, 3), np.int64),
                    )
                )
                print(
                    f"  [{part:4s}] bones={len(BB):3d} chains={len(chains):2d} caps={len(caps):2d} verts={len(V)}",
                    flush=True,
                )

        if not pieces:
            print("ERROR: No valid .mod3 pieces loaded from zip.", file=sys.stderr)
            return 1

        # Down-sample vertices for rendering; build vectorized skinning tables
        max_draw_verts = 6000 if fast_mode else 22000
        rng = np.random.default_rng(0)
        for pc in pieces:
            n = len(pc.V)
            keep = rng.choice(n, size=min(n, max_draw_verts), replace=False) if n else np.zeros(0, int)
            pc.V = pc.V[keep]
            pc.W = [pc.W[i] for i in keep]
            pc.blist = sorted(pc.BB)
            bpos = {b: i for i, b in enumerate(pc.blist)}
            Kw = max([len(w) for w in pc.W] + [1])
            BI = np.zeros((len(pc.W), Kw), int)
            BW = np.zeros((len(pc.W), Kw))
            for i, w in enumerate(pc.W):
                for k_, (b, x) in enumerate(w):
                    BI[i, k_] = bpos.get(b, 0)
                    BW[i, k_] = x
            pc.BI, pc.BW = BI, BW
            pc.RS = np.array([pc.rest[b] for b in pc.blist])
            simids = {x["id"] for c in pc.chains for x in c["nodes"]}
            hairroot = {
                x["id"]
                for c in pc.chains
                for x in c["nodes"]
                if pc.rest[c["nodes"][0]["id"]][1] > pc.rest.get(3, np.zeros(3))[1] - 2
            }
            pc.col = (
                np.array(
                    [
                        (235, 140, 40)
                        if sum(x for b, x in w if b in hairroot) > 0.5
                        else (90, 150, 230)
                        if sum(x for b, x in w if b in simids) > 0.5
                        else (175, 175, 180)
                        for w in pc.W
                    ],
                    np.uint8,
                )
                if len(pc.W)
                else np.zeros((0, 3), np.uint8)
            )

        body_pc = next((p for p in pieces if p.part == "body"), None)

        # ---- diagnostics configuration (--pen / PP_PEN, PP_OBJF, PP_HEADTRACE)
        pen_spec = args.pen if args.pen is not None else os.environ.get("PP_PEN")
        PEN_KEYS: list[str] = []
        PEN_PART = None
        pen_pc = None
        if pen_spec:
            if ":" not in pen_spec:
                raise ValueError(f"Invalid --pen/PP_PEN value {pen_spec!r}; expected PART:ch0,ch1 (e.g. body:ch0,ch1)")
            part_, lst = pen_spec.split(":", 1)
            part_ = part_.strip()
            names = [x.strip() for x in lst.split(",") if x.strip()]
            if not part_ or not names:
                raise ValueError(f"Invalid --pen/PP_PEN value {pen_spec!r}; expected PART:ch0,ch1 (e.g. body:ch0,ch1)")
            for nm in names:
                if not re.fullmatch(r"ch\d+", nm):
                    raise ValueError(f"Invalid --pen/PP_PEN chain {nm!r}; expected names like ch0,ch1")
            if body_pc is None:
                raise ValueError("--pen/PP_PEN requires a 'body' piece in the zip")
            pen_pc = next((p for p in pieces if p.part == part_), None)
            if pen_pc is None:
                have = ", ".join(p.part for p in pieces)
                raise ValueError(f"--pen/PP_PEN piece {part_!r} not found in zip (pieces: {have})")
            PEN_PART = part_
            PEN_KEYS = [f"{part_} {nm}" for nm in names]
            try:
                y_lo, y_hi = (float(v) for v in os.environ.get("PP_PEN_Y", "8,50").split(","))
            except ValueError:
                raise ValueError("PP_PEN_Y must look like y_lo,y_hi (e.g. 8,50)") from None

        objf_frames: list[int] = []
        if os.environ.get("PP_OBJF"):
            try:
                objf_frames = [int(x) for x in os.environ["PP_OBJF"].split(",")]
            except ValueError:
                raise ValueError("PP_OBJF must be a comma-separated list of frame numbers") from None
            if body_pc is None:
                raise ValueError("PP_OBJF requires a 'body' piece in the zip")
        if headtrace_enabled and body_pc is None:
            raise ValueError("PP_HEADTRACE requires a 'body' piece in the zip")

        PEN: dict[str, list] = {}
        TRACE: dict[str, list] = {}
        HEADTR: dict[str, list] = {}
        HEADTRACE_PATH = os.environ.get("PP_HEADTRACE")

        if PEN_KEYS:
            assert pen_pc is not None and body_pc is not None
            for pc in pieces:
                if pc is body_pc:
                    simb = {x["id"] for c in pc.chains for x in c["nodes"]}
                    Vr = pc.Vf
                    okb = (
                        np.array([sum(x for b, x in w if b in simb) < 0.05 for w in pc.Wf])
                        & (Vr[:, 1] > y_lo)
                        & (Vr[:, 1] < y_hi)
                        & (np.abs(Vr[:, 0]) < 40)
                    )
                    idx = np.nonzero(okb)[0]
                    Pi = Vr[idx]
                    Ni = pc.Nf[idx] / np.maximum(np.linalg.norm(pc.Nf[idx], axis=1, keepdims=True), 1e-9)
                    G_: dict[tuple[int, int, int], list[int]] = {}
                    for i_, p_ in enumerate(Pi):
                        G_.setdefault(tuple((p_ // 2).astype(int)), []).append(i_)
                    cov = np.zeros(len(Pi), bool)
                    Ns = np.zeros_like(Ni)
                    for i_, p_ in enumerate(Pi):
                        c_ = (p_ // 2).astype(int)
                        nb_arr = np.array(
                            [
                                j
                                for dx in (-1, 0, 1)
                                for dy in (-1, 0, 1)
                                for dz in (-1, 0, 1)
                                for j in G_.get((c_[0] + dx, c_[1] + dy, c_[2] + dz), ())
                            ]
                        )
                        if len(nb_arr):
                            q = Pi[nb_arr] - p_
                            a_proj = q @ Ni[i_]
                            lat = np.linalg.norm(q - a_proj[:, None] * Ni[i_], axis=1)
                            cov[i_] = ((a_proj > 0.15) & (a_proj < 2.0) & (lat < 0.8)).any()
                            close = nb_arr[(np.linalg.norm(q, axis=1) < 1.5) & (Ni[nb_arr] @ Ni[i_] > 0.0)]
                        else:
                            cov[i_] = False
                            close = nb_arr
                        Ns[i_] = Ni[close].sum(0) if len(close) else 0.0
                    if os.environ.get("PP_PEN_ALL"):
                        cov[:] = False
                    idx = idx[~cov]
                    Ns = Ns[~cov]
                    pc.pen_idx = idx
                    pc.pen_BI, pc.pen_BW = _skinset(pc, idx)
                    pc.pen_N = Ns / np.maximum(np.linalg.norm(Ns, axis=1, keepdims=True), 1e-9)
                    R0 = Vr[idx]
                    reg = np.zeros(len(idx), int)
                    ax = np.abs(R0[:, 0])
                    reg[R0[:, 2] < -3] = 3
                    reg[(R0[:, 1] > 33) & (ax > 7) & (ax < 16)] = 1
                    reg[ax >= 16] = 2
                    reg[(R0[:, 1] > 41) & (ax < 7)] = 4
                    pc.pen_reg = reg
                    print("PEN body surface verts", len(idx), flush=True)
                    if os.environ.get("PP_DUMPSURF"):
                        dom = np.array([max(pc.Wf[i], key=lambda t: t[1])[0] for i in idx])
                        np.savez(os.environ["PP_DUMPSURF"], P=R0, N=pc.pen_N, bone=dom, reg=reg)
                if pc is pen_pc:
                    b2c_ = {x["id"]: f"{pc.part} ch{c['index']}" for c in pc.chains for x in c["nodes"]}
                    sets: dict[str, list[int]] = {}
                    for i, w in enumerate(pc.Wf):
                        acc = {}
                        for b, x in w:
                            if b in b2c_:
                                acc[b2c_[b]] = acc.get(b2c_[b], 0.0) + x
                        if acc:
                            k_ = max(acc, key=acc.get)
                            if k_ in PEN_KEYS and acc[k_] > 0.3:
                                sets.setdefault(k_, []).append(i)
                    rng_ = np.random.default_rng(1)
                    pc.pen_sets = {
                        k: (np.array(v) if len(v) <= 300 else np.sort(rng_.choice(np.array(v), 300, replace=False)))
                        for k, v in sets.items()
                    }
                    pc.pen_BIW = {k: _skinset(pc, v) for k, v in pc.pen_sets.items()}
                    print("PEN strand verts", {k: len(v) for k, v in sets.items()}, flush=True)

        if (fast_mode or no_video) and PEN_KEYS:
            for pc in pieces:
                pc.chains = [c for c in pc.chains if f"{pc.part} ch{c['index']}" in PEN_KEYS]

        # ---- face-frames vertex sets from the FULL vertex list (finding B4 fix)
        for pc in pieces:
            if not pc.chains:
                continue
            b2c = {x["id"]: f"{pc.part} ch{c['index']}" for c in pc.chains for x in c["nodes"]}
            chain_keys = [f"{pc.part}:{c['label']}" for c in pc.chains]
            labels_by_key = {f"{pc.part} ch{c['index']}": ci for ci, c in enumerate(pc.chains)}
            idx_lists: list[list[int]] = [[] for _ in pc.chains]
            for i, w in enumerate(pc.Wf):
                acc: dict[str, float] = {}
                for b, x in w:
                    k_ = b2c.get(b)
                    if k_ is not None:
                        acc[k_] = acc.get(k_, 0.0) + x
                if not acc:
                    continue
                k_ = max(acc, key=acc.get)
                if acc[k_] > 0.5:
                    idx_lists[labels_by_key[k_]].append(i)
            all_idx: list[int] = []
            lab: list[int] = []
            for ci, lst in enumerate(idx_lists):
                if lst:
                    all_idx.extend(lst)
                    lab.extend([ci] * len(lst))
            pc.face_keys = chain_keys
            if all_idx:
                idx_arr = np.array(all_idx, np.int64)
                pc.face_idx = idx_arr
                pc.face_V = pc.Vf[idx_arr]
                pc.face_lab = np.array(lab, np.int64)
                pc.face_BI, pc.face_BW = _skinset(pc, idx_arr)

        # ---- optional PP_RELEASE initial chain tilt ("part:deg" research hook)
        if os.environ.get("PP_RELEASE") and ":" in os.environ["PP_RELEASE"]:
            part_r, deg_r = os.environ["PP_RELEASE"].split(":", 1)
            try:
                a_r = math.radians(float(deg_r))
            except ValueError:
                raise ValueError("PP_RELEASE must look like PART:DEGREES (e.g. body:45)") from None
            root0, L0 = pose_fn(0.0)
            tilt_specs = {}
            for pc in pieces:
                if pc.part != part_r:
                    continue
                RW0, PW0 = pc.fk(root0, L0)
                hipc = PW0[1] if 1 in PW0 else np.zeros(3)
                for c in pc.chains:
                    o = np.array(PW0[c["ids"][0]], float)
                    out_v = o - hipc
                    out_v[1] = 0.0
                    nrm = float(np.linalg.norm(out_v))
                    if nrm < 1e-9:
                        continue
                    out_v = out_v / nrm
                    ax_v = np.cross(np.array([0.0, -1.0, 0.0]), out_v)
                    ax_v = ax_v / (float(np.linalg.norm(ax_v)) + 1e-9)
                    x, y, z = ax_v
                    cc, ss = math.cos(a_r), math.sin(a_r)
                    Rm = np.array(
                        [
                            [cc + x * x * (1 - cc), x * y * (1 - cc) - z * ss, x * z * (1 - cc) + y * ss],
                            [y * x * (1 - cc) + z * ss, cc + y * y * (1 - cc), y * z * (1 - cc) - x * ss],
                            [z * x * (1 - cc) - y * ss, z * y * (1 - cc) + x * ss, cc + z * z * (1 - cc)],
                        ]
                    )
                    tilt_specs[id(c)] = Rm
            if tilt_specs:
                pending_tilt = dict(tilt_specs)
                orig_step_chain = core._step_chain

                def _step_chain_with_tilt(c, p, *a, **kw):
                    Rm = pending_tilt.pop(id(c), None)
                    if Rm is not None:
                        o = c["pos"][0].copy()
                        c["pos"][1:] = o + (c["pos"][1:] - o) @ Rm.T
                        c["prev"] = c["pos"].copy()
                    return orig_step_chain(c, p, *a, **kw)

                core._step_chain = _step_chain_with_tilt
                tilt_wrapped = True

        # ---- rest-clearance check path (--rest-check / PP_RESTCHK)
        if restchk_only:
            CAPD: dict = {}
            if os.environ.get("PP_BIND"):
                root, L_map = np.zeros(3), {}
            else:
                try:
                    pp_t = float(os.environ.get("PP_T", "0.0"))
                except ValueError:
                    raise ValueError("PP_T must be a number of seconds") from None
                root, L_map = pose_fn(pp_t)
            checks: list[dict] = []
            for pc in pieces:
                RW, PW = pc.fk(root, L_map)
                for c in pc.chains:
                    ids = c["ids"]
                    tgt = [PW[ids[0]]]
                    Rc = RW[pc.par[ids[0]]]
                    for j in range(1, len(ids)):
                        tgt.append(tgt[-1] + Rc @ c["restdir"][j - 1])
                    hits = []
                    for ci, cp in enumerate(pc.caps):
                        A = PW[cp["a"]] + RW[cp["a"]] @ cp["oa"]
                        Bp = A if cp["sph"] else PW[cp["b"]] + RW[cp["b"]] @ cp["ob"]
                        for j in range(1, len(ids)):
                            dd, _ = core.segd(tgt[j], A, Bp)
                            pen = (
                                cp["r"]
                                + 0.5 * c["nodes"][j]["rad"]
                                - dd
                                + float(os.environ.get("PP_RESTMARGIN", "0"))
                            )
                            if pen > 0:
                                hits.append([ci, j, round(float(pen), 2), round(float(dd), 2)])
                    if hits:
                        print(f"RESTCHK {pc.part} {c['label']}", hits)
                        checks.append({"piece": pc.part, "chain": c["label"], "hits": hits})
                    if os.environ.get("PP_CAPDUMP"):
                        CAPD.setdefault(pc.part, {"caps": [], "chains": {}, "bones": {}})["chains"][
                            c["label"]
                        ] = [[float(v) for v in x] + [float(c["nodes"][j_]["rad"])] for j_, x in enumerate(tgt)]
                if os.environ.get("PP_CAPDUMP"):
                    D_ = CAPD.setdefault(pc.part, {"caps": [], "chains": {}, "bones": {}})
                    for cp in pc.caps:
                        A = PW[cp["a"]] + RW[cp["a"]] @ cp["oa"]
                        Bp = A if cp["sph"] else PW[cp["b"]] + RW[cp["b"]] @ cp["ob"]
                        D_["caps"].append(
                            [[float(v) for v in A], [float(v) for v in Bp], float(cp["r"]), int(cp["a"]), int(cp["b"])]
                        )
                    D_["bones"] = {int(k): [float(v) for v in PW[k]] for k in PW}
            if os.environ.get("PP_CAPDUMP"):
                with open(os.environ["PP_CAPDUMP"], "w", encoding="utf-8") as fc_out:
                    json.dump(CAPD, fc_out)
            if PEN_KEYS:
                assert pen_pc is not None and body_pc is not None
                RWb, PWb = body_pc.fk(root, L_map)
                Bv, Bn = _skin(body_pc, body_pc.pen_idx, body_pc.pen_BI, body_pc.pen_BW, RWb, PWb, body_pc.pen_N)
                Bn /= np.maximum(np.linalg.norm(Bn, axis=1, keepdims=True), 1e-9)
                names = ["chest", "shoulder", "upper arm", "back", "neck"]
                for pc in pieces:
                    if pc.pen_sets is None:
                        continue
                    RW, PW = pc.fk(root, L_map)
                    for c in pc.chains:
                        key = f"{pc.part} ch{c['index']}"
                        if key not in PEN_KEYS:
                            continue
                        ids = c["ids"]
                        tgt = [PW[ids[0]]]
                        Rc = RW[pc.par[ids[0]]]
                        for j in range(1, len(ids)):
                            tgt.append(tgt[-1] + Rc @ c["restdir"][j - 1])
                        out_s = []
                        for q_ in tgt:
                            d_arr = np.linalg.norm(Bv - q_, axis=1)
                            j_min = int(d_arr.argmin())
                            out_s.append(f"{float((q_ - Bv[j_min]) @ Bn[j_min]):+.1f}({names[body_pc.pen_reg[j_min]]})")
                        print(f"SURF {key} joints above body surface cm:", " ".join(out_s))
                        if os.environ.get("PP_SURFN"):
                            Rp = RW[pc.par[ids[0]]]
                            ns = []
                            for q_ in tgt:
                                dd_ = np.linalg.norm(Bv - q_, axis=1)
                                nn = Bn[np.argsort(dd_)[:12]].mean(0)
                                nn /= np.linalg.norm(nn)
                                ns.append((Rp.T @ nn).round(3).tolist())
                            print(f"SURFN {key} {json.dumps(ns)}")
                    for ci, cp in enumerate(pc.caps):
                        A = PW[cp["a"]] + RW[cp["a"]] @ cp["oa"]
                        Bp = A if cp["sph"] else PW[cp["b"]] + RW[cp["b"]] @ cp["ob"]
                        ds = np.array([core.segd(v, A, Bp)[0] for v in Bv[::3]])
                        j_min = int(ds.argmin())
                        print(
                            f"BUMPER {ci:2d} r {cp['r']:.2f} | nearest body surface {ds[j_min]:.2f} cm "
                            f"from its axis ({names[body_pc.pen_reg[::3][j_min]]}) -> sticks out {cp['r'] - ds[j_min]:.2f} cm"
                        )
                    if os.environ.get("PP_NEED"):
                        need = {}
                        b2c_ = {x["id"]: f"{pc.part} ch{c['index']}" for c in pc.chains for x in c["nodes"]}
                        for key in PEN_KEYS:
                            vs = np.array([i for i, w in enumerate(pc.Wf) if sum(x for b, x in w if b2c_.get(b) == key) > 0.05])
                            if not len(vs):
                                continue
                            Hv, _ = _skin(pc, vs, *_skinset(pc, vs), RW, PW)
                            pen = np.zeros(len(vs))
                            jn = np.zeros(len(vs), int)
                            for c0 in range(0, len(vs), 200):
                                h = Hv[c0 : c0 + 200]
                                dd = np.linalg.norm(h[:, None, :] - Bv[None, :, :], axis=2)
                                j0 = dd.argmin(1)
                                sd = ((h - Bv[j0]) * Bn[j0]).sum(1)
                                pen[c0 : c0 + 200] = np.where((sd < 0) & (dd[np.arange(len(h)), j0] < 2.5), -sd, 0.0)
                                jn[c0 : c0 + 200] = j0
                            need[key] = dict(v=vs, pen=pen, bindN=body_pc.pen_N[jn], bindP=pc.Vf[vs])
                            print(f"NEED {key} {len(vs)} verts, {int((pen > 0.05).sum())} under, max {pen.max():.2f}")
                        np.save(os.environ["PP_NEED"], need, allow_pickle=True)
                    for key in PEN_KEYS:
                        if key not in pc.pen_sets:
                            continue
                        Hv, _ = _skin(pc, pc.pen_sets[key], *pc.pen_BIW[key], RW, PW)
                        dd = np.linalg.norm(Hv[:, None, :] - Bv[None, :, :], axis=2)
                        j0 = dd.argmin(1)
                        sd = ((Hv - Bv[j0]) * Bn[j0]).sum(1)
                        pen = np.where((sd < 0) & (dd[np.arange(len(Hv)), j0] < 2.5), -sd, 0.0)
                        i_ = int(pen.argmax())
                        nid = {
                            x["id"]: j
                            for c in pc.chains
                            if f"{pc.part} ch{c['index']}" == key
                            for j, x in enumerate(c["nodes"])
                        }
                        hist: dict = {}
                        for vi, pv in zip(pc.pen_sets[key], pen):
                            if pv > 0.05:
                                b_ = max(pc.Wf[vi], key=lambda t: t[1])[0]
                                hist[nid.get(b_, f"b{b_}")] = max(hist.get(nid.get(b_, f"b{b_}"), 0), round(float(pv), 2))
                        if hist or os.environ.get("PP_SPREAD"):
                            print("   under-body verts by strand node (deepest cm):", hist)
                        if os.environ.get("PP_SPREAD"):
                            allv = [i for i, w in enumerate(pc.Wf) if any(b in nid for b, _x in w)]
                            for jn_i in sorted(set(nid.values())):
                                vv = np.array(
                                    [pc.Vf[i] for i in allv if nid.get(max(pc.Wf[i], key=lambda t: t[1])[0]) == jn_i]
                                )
                                if len(vv):
                                    print(
                                        f"   node {jn_i}: {len(vv)} verts  "
                                        f"x {vv[:, 0].min():.1f}..{vv[:, 0].max():.1f}  "
                                        f"y {vv[:, 1].min():.1f}..{vv[:, 1].max():.1f}  "
                                        f"z {vv[:, 2].min():.1f}..{vv[:, 2].max():.1f}"
                                    )
                        print(
                            f"RESTMESH {key} deepest vertex {pen[i_]:.2f} cm under body "
                            f"({names[body_pc.pen_reg[j0[i_]]]}), {int((pen > 0.05).sum())} of {len(Hv)} sample verts under"
                        )
            if args.json:
                rc_path = os.path.join(out_dir, f"{tag}_restcheck.json")
                with open(rc_path, "w", encoding="utf-8", newline="\n") as frc:
                    json.dump(
                        {
                            "schema_version": 1,
                            "tool": {"name": core.TOOL_NAME, "version": __version__},
                            "checks": checks,
                        },
                        frc,
                        indent=2,
                        ensure_ascii=False,
                    )
                    frc.write("\n")
            return 0

        # ---- simulation via shared core + per-frame extras
        render_stride = 2 if fast_mode else 1
        out_fps = core.FPS // render_stride
        W_, H_, S_px = (360, 540, 1.95) if fast_mode else (480, 720, 2.6)
        rendered_idx = 0
        sheet_frames = contact_sheet_frames(nframes) if contact_sheet else []
        sheet_frames_set = set(sheet_frames)
        sheet_imgs: dict[int, Image.Image] = {}

        face_frames: dict[str, int] = {}
        fv0: dict[str, int] = {}
        for pc in pieces:
            for c in pc.chains:
                face_frames[f"{pc.part}:{c['label']}"] = 0
        trace_prev: dict[str, tuple[int, dict[int, int]]] = {}

        def frame_callback(f: int, t: float, data: dict) -> None:
            nonlocal rendered_idx
            draw_video = (not no_video) and (f % render_stride == 0)
            draw_sheet = contact_sheet and (f in sheet_frames_set) and (f not in sheet_imgs)
            for pc in pieces:
                d = data[pc.key]
                RW, PW, RW2, PW2 = d["RW"], d["PW"], d["RW2"], d["PW2"]
                Rh, Ph = RW.get(4), PW.get(4)

                if trace_enabled or headtrace_enabled:
                    for c in pc.chains:
                        ids = c["ids"]
                        key_sp = f"{pc.part} {c['label']}"
                        if trace_enabled:
                            st = c.get("_st")
                            cur_cf = int(st["contact_frames"]) if st else 0
                            prev_cf, prev_cols = trace_prev.get(key_sp, (0, {}))
                            cur_cols = {int(ci): int(v["frames"]) for ci, v in (st["colliders"].items() if st else ())}
                            touched = (
                                sorted(ci for ci, fr_ in cur_cols.items() if fr_ > prev_cols.get(ci, 0))
                                if cur_cf > prev_cf
                                else []
                            )
                            trace_prev[key_sp] = (cur_cf, cur_cols)
                            if 2 in RW and 6 in PW and 10 in PW:
                                tip = c["pos"][-1]
                                Rc = RW[pc.par[ids[0]]]
                                tgt_tip = PW[ids[0]] + Rc @ sum(c["restdir"], np.zeros(3))
                                tl = RW[2].T @ (tip - PW[2])
                                rl = RW[2].T @ (tgt_tip - PW[2])
                                sh = min(
                                    (RW[2].T @ (PW[6] - PW[2]))[2],
                                    (RW[2].T @ (PW[10] - PW[2]))[2],
                                )
                                gap = (
                                    float(
                                        np.linalg.norm(
                                            c["pos"][0] - (PW[4] + RW[4] @ (pc.rest[ids[0]] - pc.rest[4]))
                                        )
                                    )
                                    if 4 in PW
                                    else 0.0
                                )
                                TRACE.setdefault(key_sp, []).append(
                                    [round(float(v), 2) for v in list(tl) + list(rl)]
                                    + [round(float(sh), 2)]
                                    + [touched]
                                    + [round(gap, 2)]
                                )
                        if (
                            headtrace_enabled
                            and Rh is not None
                            and pc.rest[ids[0]][1] > pc.rest.get(3, np.zeros(3))[1] - 2
                        ):
                            Rc = RW[pc.par[ids[0]]]
                            tgt = [PW[ids[0]]]
                            for j in range(1, len(ids)):
                                tgt.append(tgt[-1] + Rc @ c["restdir"][j - 1])
                            HT = HEADTR.setdefault(key_sp, [])
                            HT.append(
                                [
                                    [round(float(v), 3) for v in (Rh.T @ (c["pos"][j] - Ph))]
                                    + [round(float(v), 3) for v in (Rh.T @ (tgt[j] - Ph))]
                                    + [float(c["nodes"][j]["rad"])]
                                    for j in range(len(ids))
                                ]
                            )

                # face-box frames from the FULL vertex list (independent of video/fast)
                if 4 in RW and pc.face_idx is not None and len(pc.face_idx):
                    out, _ = _skin_vals(pc.face_V, pc, pc.face_BI, pc.face_BW, RW2, PW2)
                    loc = (out - PW[4]) @ RW[4]
                    box = (
                        (np.abs(loc[:, 0]) < FACE_BOX_ABS_X)
                        & (loc[:, 1] > FACE_BOX_Y[0])
                        & (loc[:, 1] < FACE_BOX_Y[1])
                        & (loc[:, 2] > FACE_BOX_Z[0])
                        & (loc[:, 2] < FACE_BOX_Z[1])
                    )
                    if box.any():
                        counts = np.bincount(pc.face_lab[box], minlength=len(pc.face_keys))
                    else:
                        counts = np.zeros(len(pc.face_keys), int)
                    for ci, fk_ in enumerate(pc.face_keys):
                        n_ = int(counts[ci])
                        if f == 60:
                            fv0[fk_] = n_
                        if f > 60 and fv0.get(fk_, 0) <= 3 and n_ > 8:
                            face_frames[fk_] = face_frames.get(fk_, 0) + 1

                if PEN_KEYS or objf_frames:
                    pc._RW2, pc._PW2 = RW2, PW2

            pics = None
            if draw_video or draw_sheet:
                pics = []
                for pc in pieces:
                    if len(pc.V):
                        d = data[pc.key]
                        out_v, _ = _skin_vals(pc.V, pc, pc.BI, pc.BW, d["RW2"], d["PW2"])
                        pics.append((out_v, pc.col))

            if draw_sheet:
                sheet_imgs[f] = _compose_frame(
                    pieces,
                    data,
                    pics,
                    tag,
                    t,
                    SHEET_W,
                    SHEET_H,
                    SHEET_S,
                    extra_caption=f"f={f} t={t:.2f}s",
                )

            if draw_video:
                img = _compose_frame(pieces, data, pics, tag, t, W_, H_, S_px)
                img.save(os.path.join(tmp_dir, f"f{rendered_idx:04d}.png"))
                rendered_idx += 1

            if PEN_KEYS and f % pen_every == 0:
                assert pen_pc is not None and body_pc is not None
                bp = body_pc
                hp = pen_pc
                Bv, Bn = _skin(
                    bp,
                    bp.pen_idx,
                    bp.pen_BI,
                    bp.pen_BW,
                    data[bp.key]["RW2"],
                    data[bp.key]["PW2"],
                    bp.pen_N,
                )
                Bn /= np.maximum(np.linalg.norm(Bn, axis=1, keepdims=True), 1e-9)
                hp_RW2, hp_PW2 = data[hp.key]["RW2"], data[hp.key]["PW2"]
                for k_ in PEN_KEYS:
                    if k_ not in hp.pen_sets:
                        continue
                    Hv, _ = _skin(hp, hp.pen_sets[k_], *hp.pen_BIW[k_], hp_RW2, hp_PW2)
                    best: tuple = (0.0, -1)
                    lo_, hi_ = Hv.min(0) - 3, Hv.max(0) + 3
                    near_ = np.nonzero(((Bv >= lo_) & (Bv <= hi_)).all(1))[0]
                    if not len(near_):
                        PEN.setdefault(k_, []).append([0.0, -1])
                        continue
                    Bvn = Bv[near_]
                    for c0 in range(0, len(Hv), 100):
                        h = Hv[c0 : c0 + 100]
                        dd = np.linalg.norm(h[:, None, :] - Bvn[None, :, :], axis=2)
                        j0 = dd.argmin(1)
                        dmin = dd[np.arange(len(h)), j0]
                        j_idx = near_[j0]
                        sd = ((h - Bv[j_idx]) * Bn[j_idx]).sum(1)
                        pen = np.where((sd < 0) & (dmin < 2.5), -sd, 0.0)
                        i_ = int(pen.argmax())
                        if pen[i_] > best[0]:
                            best = (
                                float(pen[i_]),
                                int(bp.pen_reg[j_idx[i_]]),
                                int(hp.pen_sets[k_][c0 + i_]),
                                int(j_idx[i_]),
                            )
                    vi_ = best[2] if len(best) > 2 else -1
                    nb_ = -1
                    if vi_ >= 0:
                        b_ = max(hp.Wf[vi_], key=lambda t: t[1])[0]
                        nb_ = next(
                            (
                                j2
                                for c in hp.chains
                                if f"{hp.part} ch{c['index']}" == k_
                                for j2, x in enumerate(c["nodes"])
                                if x["id"] == b_
                            ),
                            100 + b_,
                        )
                    cj = next(c for c in hp.chains if f"{hp.part} ch{c['index']}" == k_)["pos"][1:]
                    dj = np.linalg.norm(cj[:, None, :] - Bv[None, :, :], axis=2)
                    jj = dj.argmin(1)
                    jsd = [round(float((cj[q] - Bv[jj[q]]) @ Bn[jj[q]]), 2) for q in range(len(cj))]
                    PEN.setdefault(k_, []).append(
                        [round(best[0], 3), best[1], nb_, jsd]
                        + (
                            [[round(float(x), 1) for x in bp.Vf[bp.pen_idx[best[3]]]]]
                            if len(best) > 3
                            else []
                        )
                    )

            if objf_frames and f in objf_frames:
                assert body_pc is not None
                if pen_spec and ":" in pen_spec:
                    okeys = set(pen_spec.split(":", 1)[1].split(","))
                else:
                    okeys = set((os.environ.get("PP_PEN", "x:").split(":")[1].split(",")))
                lines = []
                vo = 0
                groups: dict[int, list] = {}
                for pc in pieces:
                    if pc.part not in ("body", "arm", "wst") or not len(pc.F):
                        continue
                    allidx = np.arange(len(pc.Vf))
                    if pc._allBIW is None:
                        pc._allBIW = _skinset(pc, allidx)
                    BIa, BWa = pc._allBIW
                    Va, _ = _skin(pc, allidx, BIa, BWa, pc._RW2, pc._PW2)
                    b2c_ = {x["id"]: c["index"] for c in pc.chains for x in c["nodes"]}
                    cls = np.zeros(len(Va), int)
                    if pc.part == "arm":
                        for i_, w in enumerate(pc.Wf):
                            acc = {}
                            for b, x in w:
                                if b in b2c_:
                                    acc[b2c_[b]] = acc.get(b2c_[b], 0.0) + x
                            cls[i_] = (
                                2
                                if acc and str(max(acc, key=acc.get)) in okeys and max(acc.values()) > 0.3
                                else 1
                            )
                    if os.environ.get("PP_OBJCLS"):
                        simb_ = {x["id"] for c in pc.chains for x in c["nodes"]}
                        if pc.part == "wst":
                            cls[:] = 3
                        elif pc.part == "body":
                            cls[np.array([sum(x for b, x in w if b in simb_) > 0.5 for w in pc.Wf])] = 4
                    lines += [f"v {v[0]:.3f} {v[1]:.3f} {v[2]:.3f}" for v in Va]
                    fcls = cls[pc.F].max(1)
                    if pc.part == "arm":
                        fcls = np.where(fcls == 0, 1, fcls)
                    for k2 in (0, 1, 2, 3, 4):
                        groups.setdefault(k2, []).append(pc.F[fcls == k2] + vo + 1)
                    vo += len(Va)
                for k2, nm in ((0, "body"), (1, "hair"), (2, "strand"), (3, "skirt"), (4, "coat")):
                    lines.append(f"o {nm}")
                    lines += [
                        f"f {t_[0]} {t_[1]} {t_[2]}"
                        for t_ in np.concatenate(groups.get(k2, [np.zeros((0, 3), int)]))
                    ]
                with open(os.path.join(out_dir, f"{tag}_f{f:04d}.obj"), "w", encoding="utf-8") as fobj:
                    fobj.write("\n".join(lines))
                if os.environ.get("PP_FOOT"):
                    bpf = body_pc
                    ia = np.arange(len(bpf.Vf))
                    if bpf._allBIW is None:
                        bpf._allBIW = _skinset(bpf, ia)
                    BIf, BWf = bpf._allBIW
                    Vf_, _ = _skin(bpf, ia, BIf, BWf, bpf._RW2, bpf._PW2)
                    dom = np.array([max(w, key=lambda t: t[1])[0] if w else -1 for w in bpf.Wf])
                    sel = np.isin(dom, [15, 16, 17, 19, 20, 21])
                    remap = -np.ones(len(sel), int)
                    remap[np.nonzero(sel)[0]] = np.arange(sel.sum())
                    FF_ = remap[bpf.F]
                    FF_ = FF_[(FF_ >= 0).all(1)]
                    with open(os.path.join(out_dir, f"{tag}_foot_f{f:04d}.json"), "w", encoding="utf-8") as ffoot:
                        json.dump(
                            {
                                "V": Vf_[sel].round(3).tolist(),
                                "bone": dom[sel].tolist(),
                                "rest": bpf.Vf[sel].round(3).tolist(),
                                "F": FF_.tolist(),
                                "J": {
                                    str(b): bpf._PW2[b].tolist()
                                    for b in (14, 15, 16, 17, 18, 19, 20, 21)
                                    if b in bpf._PW2
                                },
                                "J0": {
                                    str(b): bpf.rest[b].tolist()
                                    for b in (14, 15, 16, 17, 18, 19, 20, 21)
                                    if b in bpf.rest
                                },
                                "BR": {str(k): np.asarray(v).tolist() for k, v in bpf._RW2.items()},
                                "BP": {str(k): np.asarray(v).tolist() for k, v in bpf._PW2.items()},
                                "B0": {str(k): np.asarray(v).tolist() for k, v in bpf.rest.items()},
                            },
                            ffoot,
                        )
                bp_ = body_pc
                if 3 in bp_._PW2:
                    with open(os.path.join(out_dir, f"{tag}_f{f:04d}.json"), "w", encoding="utf-8") as fmeta:
                        json.dump(
                            {
                                "chest": bp_._PW2[3].tolist(),
                                "R": bp_._RW2[3].tolist(),
                                "hip": bp_._PW2[13].tolist(),
                            },
                            fmeta,
                        )

            if f % 60 == 0:
                print(f"frame {f}/{nframes}", flush=True)

        result = core.simulate(
            pieces,
            nframes,
            knobs=knobs,
            routine=True,
            pose_fn=pose_fn,
            follow_fix=follow_fix,
            frame_callback=frame_callback,
            roll_window=roll_window,
            settle_start=settle_start,
        )
        chains_out = result["chains"]
        for r in chains_out:
            r["metrics"]["face_frames"] = int(face_frames.get(r["key"], 0))

        mp4_path = os.path.join(out_dir, f"{tag}.mp4")
        if not no_video:
            assert ffmpeg_exe is not None
            subprocess.run(
                [
                    ffmpeg_exe,
                    "-y",
                    "-loglevel",
                    "error",
                    "-framerate",
                    str(out_fps),
                    "-i",
                    os.path.join(tmp_dir, "f%04d.png"),
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-crf",
                    "24",
                    mp4_path,
                ],
                check=True,
            )

        contact_path = None
        if contact_sheet:
            n_tiles = len(sheet_frames)
            rows = max(1, min(SHEET_ROWS, math.ceil(n_tiles / SHEET_COLS))) if n_tiles else 1
            sheet = Image.new("RGB", (SHEET_COLS * SHEET_TILE_W, rows * SHEET_H), (20, 20, 24))
            for i, fr in enumerate(sheet_frames):
                im = sheet_imgs.get(fr)
                if im is None:
                    continue
                sheet.paste(im, ((i % SHEET_COLS) * SHEET_TILE_W, (i // SHEET_COLS) * SHEET_H))
            contact_path = os.path.join(out_dir, f"{tag}_contact.png")
            sheet.save(contact_path)

        report_path = os.path.join(out_dir, f"{tag}_report.txt")
        with open(report_path, "w", encoding="utf-8") as fo:
            fo.write(
                f"{tag}  (offline preview only -- not an exact game match; "
                f"slot={gender}_equip/pl{slot_id}; "
                f"knobs={json.dumps(dict(damp=knobs['damp_scale'], grav=knobs['grav_scale'], pull=knobs['pull_scale'], follow=knobs['follow_scale']))})\n"
            )
            fo.write(
                "chain        n  grav  damp follow pull  maxbend | "
                "swing  moved  inside(cm,frame)  face-frames  settle(s)  behind-shoulder-frames\n"
            )
            for r in chains_out:
                key_txt = f"{r['piece']} {r['chain']}"
                s_ = r["metrics"]
                p_ = r["params"]
                settle_s = "-" if s_["settle_s"] is None else f"{s_['settle_s']:.2f}"
                fo.write(
                    f"{key_txt:<11s} {r['n']:2d} {p_['gravity']:6.0f}  {p_['damping']:.2f}  {p_['follow']:.2f}  {p_['spring']:.2f}  "
                    f"{p_['max_bend_deg']:5.1f} | {s_['swing_deg']:5.1f}  {s_['moved_cm']:5.1f}  "
                    f"{s_['inside_cm']:4.1f} @{s_['inside_frame']:<4d}  {s_['face_frames']:4d}  {settle_s:>6s}  "
                    f"{s_['behind_shoulder_frames']}\n"
                )

        print(f"REPORT: {report_path}")
        if not no_video:
            print(f"VIDEO:  {mp4_path}")
        if contact_path:
            print(f"CONTACT: {contact_path}")

        if args.json:
            motion_inputs = {
                "source": "real" if rm is not None else "routine",
                "file": mot_path.name if rm is not None else None,
                "file_sha256": sha256_file(mot_path) if rm is not None else None,
                "frames": int(nframes + 1),
                "fps": int(core.FPS),
                "sequence": [[int(e), int(n)] for e, n in rm.seq] if rm is not None else None,
            }
            inputs = {
                "source": args.zip_path.name,
                "source_sha256": sha256_file(args.zip_path),
                "slot": f"{gender}_equip/pl{slot_id}",
                "motion": motion_inputs,
                "knobs": dict(knobs),
                "follow_fix": bool(follow_fix),
                "use_ccl": True,
                "blender_version": None,
                "blender_api": None,
            }
            pieces_info = [
                {
                    "part": pc.part,
                    "chains": len(pc.chains),
                    "colliders": len(pc.caps),
                    "verts": int(len(pc.Vf)),
                    "skinned": True,
                }
                for pc in pieces
            ]
            report = core.make_report(
                mode="cli",
                version=__version__,
                inputs=inputs,
                pieces_info=pieces_info,
                chains=chains_out,
                warnings=warnings,
                counts={"fps": int(core.FPS)},
            )
            json_path = os.path.join(out_dir, f"{tag}_report.json")
            with open(json_path, "w", encoding="utf-8", newline="\n") as fj:
                json.dump(report, fj, indent=2, ensure_ascii=False)
                fj.write("\n")
            print(f"JSON:  {json_path}")

        if trace_enabled:
            with open(os.path.join(out_dir, f"{tag}_trace.json"), "w", encoding="utf-8") as ftr:
                json.dump(TRACE, ftr)
        if headtrace_enabled:
            assert body_pc is not None
            RWb, PWb = body_pc.fk(np.zeros(3), {})
            with open(HEADTRACE_PATH, "w", encoding="utf-8") as fht:
                json.dump(
                    {"chains": HEADTR, "bind_R4": RWb[4].tolist(), "bind_P4": PWb[4].tolist(), "fps": core.FPS},
                    fht,
                )
        if PEN_KEYS:
            with open(os.path.join(out_dir, f"{tag}_pen.json"), "w", encoding="utf-8") as fpen:
                json.dump(PEN, fpen)

        return 0
    finally:
        if tilt_wrapped and orig_step_chain is not None:
            core._step_chain = orig_step_chain
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except subprocess.CalledProcessError as exc:
        print(f"ERROR: ffmpeg failed (exit {exc.returncode})", file=sys.stderr)
        return 1
    except (ValueError, KeyError, OSError, zipfile.BadZipFile, struct.error) as exc:
        msg = str(exc) or exc.__class__.__name__
        print(f"ERROR: {msg}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
