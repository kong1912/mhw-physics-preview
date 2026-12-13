#!/usr/bin/env python3
"""Offline Monster Hunter: World .ctc / .ccl chain physics previewer.

Runs a lightweight position-based approximation of MHW's .ctc chain solver
outside the game so modders can visually compare hair and cloth behavior and
inspect numerical metrics before testing in game.

NOTE: This is NOT Capcom's proprietary solver. It reads the same per-chain and
per-node parameters stored in .ctc / .ccl files (gravity in cm/s^2, damping,
TransForce follow, spring pull-back, cone/oval/hinge bend limits, node radius,
and per-piece .ccl capsules/spheres; each piece collides only with its own .ccl).
Always verify final physics directly in game.

Body motion:
  - If motions.json is present (dumped from your own unpacked co00_00.lmt via
    pp_lmt_dump.py) and --simple / PP_SIMPLE=1 is not set, uses real hunter
    motion clips (idle, run x2, idle, 180-deg turn, idle, evade roll, settle).
  - Otherwise falls back cleanly to a built-in procedural routine (arms down ->
    stand -> run 4.5 m/s -> hard stop -> 180-deg turn -> forward roll -> settle).

Outputs (<out_dir>):
  - <tag>.mp4        : front | side split view following the hips (orange = hair,
                       blue = cloth, grey = static parts, red dots = chain joint
                       penetrating the body proxy)
  - <tag>_report.txt : per-chain table (tip swing, displacement, body-proxy
                       penetration depth/frame, face-box frames, settle time,
                       and behind-shoulder frames)

Usage:
  python pp_sim.py <character.zip> <out_dir> <tag> [options]
"""

from __future__ import annotations

import argparse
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
from PIL import Image, ImageDraw

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from mod3bones import bones_from_bytes
from mod3w import Mod3

PIECES = ("helm", "body", "arm", "wst", "leg")
SLOT_RE = re.compile(r"^nativePC/pl/([fm])_equip/pl(\d{3}_\d{4})/", re.IGNORECASE)

# Body proxy capsules on hunter skeleton bones (for reporting "inside the body"
# metrics and drawing red warning dots; NOT used as physics collision).
PROXY = [
    (1, 2, 11.0),
    (2, 3, 11.5),
    (3, 4, 5.0),
    (6, 7, 4.5),
    (7, 8, 3.8),
    (10, 11, 4.5),
    (11, 12, 3.8),
    (13, 14, 9.0),
    (13, 18, 9.0),
    (14, 15, 7.0),
    (18, 19, 7.0),
    (15, 16, 4.5),
    (19, 20, 4.5),
]


def Rx(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]])


def Ry(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])


def Rz(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def align(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    a = a / (np.linalg.norm(a) + 1e-9)
    b = b / (np.linalg.norm(b) + 1e-9)
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    if c < -0.9999:
        return Rx(math.pi)
    vx = np.array([[0.0, -v[2], v[1]], [v[2], 0.0, -v[0]], [-v[1], v[0], 0.0]])
    return np.eye(3) + vx + vx @ vx / (1.0 + c)


def sm(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3.0 - 2.0 * x)


def qmat(q) -> np.ndarray:
    x, y, z, w = q
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


def sample_keys(keys, f: float, quat: bool) -> np.ndarray:
    t = 0
    prev = None
    for i, (d, v) in enumerate(keys):
        if f <= t or i == len(keys) - 1 or d == 0:
            if prev is None or f >= t:
                return np.array(v, dtype=float)
        nt = t + d
        if f < nt or i == len(keys) - 1:
            a = np.array(v, dtype=float)
            b = np.array(keys[min(i + 1, len(keys) - 1)][1], dtype=float)
            u = (f - t) / max(1, d)
            if quat and float(a @ b) < 0:
                b = -b
            return a * (1.0 - u) + b * u
        prev = v
        t = nt
    return np.array(keys[-1][1], dtype=float)


def segd(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> tuple[float, np.ndarray]:
    ab = b - a
    length_sq = float(ab @ ab)
    u = 0.0 if length_sq == 0.0 else min(1.0, max(0.0, float((p - a) @ ab) / length_sq))
    q = a + u * ab
    return float(np.linalg.norm(p - q)), q


def normalize_slot(raw: str) -> str:
    s = raw.strip().lower()
    if s.startswith("pl"):
        s = s[2:]
    m = re.fullmatch(r"(\d{1,3})_(\d{1,4})", s)
    if not m:
        raise ValueError(f"Invalid slot ID {raw!r}; expected e.g. pl030_0000 or 030_0000")
    return f"{int(m.group(1)):03d}_{int(m.group(2)):04d}"


def detect_slot(zf: zipfile.ZipFile, slot_arg: str | None, gender_arg: str | None) -> tuple[str, str]:
    found: set[tuple[str, str]] = set()
    for name in zf.namelist():
        m = SLOT_RE.match(name.replace("\\", "/").lstrip("/"))
        if m:
            found.add((m.group(1).lower(), m.group(2)))

    if slot_arg is not None:
        want_slot = normalize_slot(slot_arg)
        matches = [(g, s) for g, s in sorted(found) if s == want_slot and (gender_arg is None or g == gender_arg)]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f"Slot pl{want_slot} exists for both f_equip and m_equip; pass --gender f or --gender m.")
        if gender_arg is not None:
            return gender_arg, want_slot
        raise ValueError(f"Slot pl{want_slot} not found in zip (found: {sorted(found)}).")

    if gender_arg is not None:
        found = {(g, s) for g, s in found if g == gender_arg}

    if len(found) == 1:
        return next(iter(found))
    if not found:
        raise ValueError("No nativePC/pl/<f|m>_equip/plNNN_NNNN/ armor slot found in zip.")
    listed = ", ".join(f"{g}_equip/pl{s}" for g, s in sorted(found))
    raise ValueError(f"Multiple armor slots found in zip ({listed}); pass --slot plNNN_NNNN.")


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


def pose_simple(t: float) -> tuple[np.ndarray, dict[int, np.ndarray]]:
    L: dict[int, np.ndarray] = {}
    arms = sm(t / 1.0)
    run = sm((t - 1.5) / 0.25) * (1.0 - sm((t - 3.0) / 0.15))
    vrun = 450.0
    ts = np.linspace(0.0, min(t, 3.4), 200)
    dist = 0.0
    if t > 1.5:
        sp = [sm((x - 1.5) / 0.25) * (1.0 - sm((x - 3.0) / 0.15)) for x in ts]
        dist = vrun * (np.trapezoid(sp, ts) if hasattr(np, "trapezoid") else np.trapz(sp, ts))
    ph = 2.0 * math.pi * 2.6 * t
    yaw = math.pi * sm((t - 4.6) / 0.28)
    roll = sm((t - 5.9) / 0.75)
    rdist = 160.0 * roll
    root = np.array([0.0, 0.0, dist]) + np.array([math.sin(yaw), 0.0, math.cos(yaw)]) * rdist
    root[1] += 4.0 * run * abs(math.sin(ph)) - 45.0 * math.sin(math.pi * roll) * (0.0 < roll < 1.0)
    L[0] = Ry(yaw)
    L[13] = Rx(2.0 * math.pi * roll + 0.25 * run)
    sw = run * math.sin(ph)
    L[6] = Rz(math.radians(-72.0 * arms)) @ Rx(0.6 * sw)
    L[10] = Rz(math.radians(72.0 * arms)) @ Rx(-0.6 * sw)
    L[7] = Rx(-0.5 * run)
    L[11] = Rx(-0.5 * run)
    L[14] = Rx(-0.7 * sw)
    L[18] = Rx(0.7 * sw)
    L[15] = Rx(0.9 * run * max(0.0, math.sin(ph)))
    L[19] = Rx(0.9 * run * max(0.0, -math.sin(ph)))
    if 0.0 < roll < 1.0:
        k = math.sin(math.pi * roll)
        L[14] = Rx(-1.6 * k)
        L[18] = Rx(-1.6 * k)
        L[15] = Rx(2.2 * k)
        L[19] = Rx(2.2 * k)
        L[3] = Rx(0.6 * k)
    return root, L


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
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.zip_path.is_file():
        print(f"ERROR: Mod zip not found: {args.zip_path}", file=sys.stderr)
        return 1

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_dir = str(args.out_dir)
    tag = args.tag

    fast_mode = bool(args.fast or os.environ.get("PP_FAST") == "1")
    no_video = bool(args.no_video or os.environ.get("PP_NO_VIDEO") == "1")
    restchk_only = bool(os.environ.get("PP_RESTCHK"))
    pen_every = int(os.environ.get("PP_PENEVERY", "1"))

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
    if knobs_path.is_file():
        with open(knobs_path, encoding="utf-8") as fk_json:
            knobs = json.load(fk_json)
    else:
        knobs = {}
    KD = float(knobs.get("damp_scale", 0.35))
    KG = float(knobs.get("grav_scale", 1.0))
    KP = float(knobs.get("pull_scale", 1.0))
    KF = float(knobs.get("follow_scale", 1.0))

    FPS = 60
    SUB = 2
    DT = 1.0 / (FPS * SUB)
    T_END = 9.0
    NF = int(T_END * FPS)

    # Motion source resolution: --motions > PP_MOTIONS > sibling motions.json
    motions_env = os.environ.get("PP_MOTIONS")
    if args.motions is not None:
        mot_path = args.motions
    elif motions_env:
        mot_path = pathlib.Path(motions_env)
    else:
        mot_path = pathlib.Path(_HERE) / "motions.json"

    use_simple = bool(args.simple or os.environ.get("PP_SIMPLE") == "1")
    use_real = (not use_simple) and mot_path.is_file()

    if use_real:
        seq = [(1, 60), (204, 52), (204, 52), (1, 50), (129, 55), (1, 40), (140, 53), (1, 130)]
        if os.environ.get("PP_RELEASE"):
            seq = [(1, int(float(os.environ.get("PP_RELEASE_T", "6")) * 60))]
        if os.environ.get("PP_SEQ"):
            seq = [tuple(int(v) for v in x.split(":")) for x in os.environ["PP_SEQ"].split(",")]

        with open(mot_path, encoding="utf-8") as fm:
            mj = json.load(fm)
        TR = {
            int(e): {(t["usage"], t["bone"]): t["keys"] for t in v["tracks"] if t["bone"] < 247}
            for e, v in mj.items()
        }
        HIPREF = sample_keys(TR[1][(1, 0)], 0, False)[:3]
        SEGS = []
        accP = np.zeros(3)
        accR = np.eye(3)
        f0 = 0
        for e, n in seq:
            T_map = TR[e]
            rt = T_map.get((4, -1))
            rr = T_map.get((3, -1))
            p0 = sample_keys(rt, 0, False)[:3] if rt else np.zeros(3)
            q0 = qmat(sample_keys(rr, 0, True)) if rr else np.eye(3)
            SEGS.append((f0, e, n, accP.copy(), accR.copy(), p0, q0))
            pe = sample_keys(rt, n, False)[:3] if rt else np.zeros(3)
            qe = qmat(sample_keys(rr, n, True)) if rr else np.eye(3)
            h0 = sample_keys(T_map[(1, 0)], 0, False)[:3] if (1, 0) in T_map else HIPREF
            he = sample_keys(T_map[(1, 0)], n, False)[:3] if (1, 0) in T_map else HIPREF
            dh = np.array([he[0] - h0[0], 0.0, he[2] - h0[2]])
            accP = accP + accR @ (pe - p0) + accR @ dh
            accR = accR @ qe @ q0.T
            f0 += n
        T_END = f0 / 60.0
        NF = f0 - 1
        ROLL_WIN = next(((s[0] / 60.0, (s[0] + s[2]) / 60.0) for s in SEGS if s[1] == 140), (99.0, 99.0))
        SETTLE_T = min(ROLL_WIN[1] + 0.1, T_END)

        def pose(t: float):
            fr = t * 60.0
            seg = SEGS[0]
            for s in SEGS:
                if fr >= s[0]:
                    seg = s
            f0_, e_, n_, P0, R0, p0_, q0_ = seg
            f_loc = min(n_, fr - f0_)
            T_map = TR[e_]
            L_out: dict[int, np.ndarray] = {}
            rt = T_map.get((4, -1))
            rr = T_map.get((3, -1))
            p_cur = sample_keys(rt, f_loc, False)[:3] if rt else np.zeros(3)
            q_cur = qmat(sample_keys(rr, f_loc, True)) if rr else np.eye(3)
            Rroot = R0 @ q_cur @ q0_.T
            Proot = P0 + R0 @ (p_cur - p0_)
            for (u, b), ks in T_map.items():
                if u == 0 and b >= 0:
                    L_out[b] = qmat(sample_keys(ks, f_loc, True))
            hip_cur = sample_keys(T_map[(1, 0)], f_loc, False)[:3] if (1, 0) in T_map else HIPREF
            h0_cur = sample_keys(T_map[(1, 0)], 0, False)[:3] if (1, 0) in T_map else HIPREF
            L_out[0] = Rroot @ L_out.get(0, np.eye(3))
            root_pos = Proot + Rroot @ np.array(
                [hip_cur[0] - h0_cur[0], hip_cur[1] - HIPREF[1], hip_cur[2] - h0_cur[2]]
            )
            return root_pos, L_out

        print(f"Motion: real MHW keyframes from {mot_path} ({NF + 1} frames)", flush=True)
    else:
        ROLL_WIN = (5.85, 6.75)
        SETTLE_T = 6.7
        pose = pose_simple
        if use_simple:
            print(f"Motion: built-in procedural routine (--simple, {NF + 1} frames)", flush=True)
        else:
            print(
                f"Motion: {mot_path.name} not found; using built-in procedural routine "
                f"({NF + 1} frames). Dump real MHW clips with pp_lmt_dump.py to enable game motions.",
                flush=True,
            )

    tmp_dir = tempfile.mkdtemp(prefix="mhw_pp_")
    try:
        with zipfile.ZipFile(args.zip_path, "r") as zf:
            try:
                gender, slot_id = detect_slot(zf, args.slot, args.gender)
            except ValueError as exc:
                print(f"ERROR: {exc}", file=sys.stderr)
                return 1

            print(f"Slot: {gender}_equip/pl{slot_id} ({args.zip_path.name})", flush=True)
            by_lower = {n.replace("\\", "/").lstrip("/").lower(): n for n in zf.namelist()}

            def rd(rel_path: str) -> bytes | None:
                key = by_lower.get(rel_path.lower())
                return zf.read(key) if key else None

            pieces = []
            for part in PIECES:
                base = f"nativePC/pl/{gender}_equip/pl{slot_id}/{part}/mod/{gender}_{part}{slot_id}."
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
                            chains.append(dict(i=i, g=g_val, d=d_val, f=f_val, p=p_val, nodes=nodes))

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
                    dict(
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
            n = len(pc["V"])
            keep = rng.choice(n, size=min(n, max_draw_verts), replace=False) if n else np.zeros(0, int)
            pc["V"] = pc["V"][keep]
            pc["W"] = [pc["W"][i] for i in keep]
            pc["blist"] = sorted(pc["BB"])
            bpos = {b: i for i, b in enumerate(pc["blist"])}
            Kw = max([len(w) for w in pc["W"]] + [1])
            BI = np.zeros((len(pc["W"]), Kw), int)
            BW = np.zeros((len(pc["W"]), Kw))
            for i, w in enumerate(pc["W"]):
                for k_, (b, x) in enumerate(w):
                    BI[i, k_] = bpos.get(b, 0)
                    BW[i, k_] = x
            pc["BI"], pc["BW"] = BI, BW
            pc["RS"] = np.array([pc["rest"][b] for b in pc["blist"]])
            simids = {x["id"] for c in pc["chains"] for x in c["nodes"]}
            hairroot = {
                x["id"]
                for c in pc["chains"]
                for x in c["nodes"]
                if pc["rest"][c["nodes"][0]["id"]][1] > pc["rest"].get(3, np.zeros(3))[1] - 2
            }
            b2c = {x["id"]: f"{pc['part']} ch{c['i']}" for c in pc["chains"] for x in c["nodes"]}
            pc["vchain"] = []
            for w in pc["W"]:
                acc: dict[str, float] = {}
                for b, x in w:
                    if b in b2c:
                        acc[b2c[b]] = acc.get(b2c[b], 0.0) + x
                k_ = max(acc, key=acc.get) if acc else None
                pc["vchain"].append(k_ if k_ and acc[k_] > 0.5 else None)
            pc["col"] = (
                np.array(
                    [
                        (235, 140, 40)
                        if sum(x for b, x in w if b in hairroot) > 0.5
                        else (90, 150, 230)
                        if sum(x for b, x in w if b in simids) > 0.5
                        else (175, 175, 180)
                        for w in pc["W"]
                    ],
                    np.uint8,
                )
                if len(pc["W"])
                else np.zeros((0, 3), np.uint8)
            )

        PEN_KEYS: list[str] = []
        PEN: dict[str, list] = {}
        TRACE: dict[str, list] = {}
        HEADTR: dict[str, list] = {}

        def _skinset(pc, idx):
            W_ = [pc["Wf"][i] for i in idx]
            bpos = {b: i for i, b in enumerate(pc["blist"])}
            K_ = max([len(w) for w in W_] + [1])
            BI_ = np.zeros((len(W_), K_), int)
            BW_ = np.zeros((len(W_), K_))
            for i, w in enumerate(W_):
                for k_, (b, x) in enumerate(w):
                    BI_[i, k_] = bpos.get(b, 0)
                    BW_[i, k_] = x
            return BI_, BW_

        if os.environ.get("PP_PEN"):
            part_, lst = os.environ["PP_PEN"].split(":")
            PEN_KEYS = [f"{part_} ch{x}" for x in lst.split(",")]
            y_lo, y_hi = (float(v) for v in os.environ.get("PP_PEN_Y", "8,50").split(","))
            for pc in pieces:
                if pc["part"] == "body":
                    simb = {x["id"] for c in pc["chains"] for x in c["nodes"]}
                    Vr = pc["Vf"]
                    okb = (
                        np.array([sum(x for b, x in w if b in simb) < 0.05 for w in pc["Wf"]])
                        & (Vr[:, 1] > y_lo)
                        & (Vr[:, 1] < y_hi)
                        & (np.abs(Vr[:, 0]) < 40)
                    )
                    idx = np.nonzero(okb)[0]
                    Pi = Vr[idx]
                    Ni = pc["Nf"][idx] / np.maximum(np.linalg.norm(pc["Nf"][idx], axis=1, keepdims=True), 1e-9)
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
                        q = Pi[nb_arr] - p_
                        a_proj = q @ Ni[i_]
                        lat = np.linalg.norm(q - a_proj[:, None] * Ni[i_], axis=1)
                        cov[i_] = ((a_proj > 0.15) & (a_proj < 2.0) & (lat < 0.8)).any()
                        close = nb_arr[(np.linalg.norm(q, axis=1) < 1.5) & (Ni[nb_arr] @ Ni[i_] > 0.0)]
                        Ns[i_] = Ni[close].sum(0)
                    if os.environ.get("PP_PEN_ALL"):
                        cov[:] = False
                    idx = idx[~cov]
                    Ns = Ns[~cov]
                    pc["pen_idx"] = idx
                    pc["pen_BI"], pc["pen_BW"] = _skinset(pc, idx)
                    pc["pen_N"] = Ns / np.maximum(np.linalg.norm(Ns, axis=1, keepdims=True), 1e-9)
                    R0 = Vr[idx]
                    reg = np.full(len(idx), 4)
                    ax = np.abs(R0[:, 0])
                    reg[:] = 0
                    reg[R0[:, 2] < -3] = 3
                    reg[(R0[:, 1] > 33) & (ax > 7) & (ax < 16)] = 1
                    reg[ax >= 16] = 2
                    reg[(R0[:, 1] > 41) & (ax < 7)] = 4
                    pc["pen_reg"] = reg
                    print("PEN body surface verts", len(idx), flush=True)
                    if os.environ.get("PP_DUMPSURF"):
                        dom = np.array([max(pc["Wf"][i], key=lambda t: t[1])[0] for i in idx])
                        np.savez(os.environ["PP_DUMPSURF"], P=R0, N=pc["pen_N"], bone=dom, reg=reg)
                if pc["part"] == part_:
                    b2c_ = {x["id"]: f"{pc['part']} ch{c['i']}" for c in pc["chains"] for x in c["nodes"]}
                    sets: dict[str, list[int]] = {}
                    for i, w in enumerate(pc["Wf"]):
                        acc = {}
                        for b, x in w:
                            if b in b2c_:
                                acc[b2c_[b]] = acc.get(b2c_[b], 0.0) + x
                        if acc:
                            k_ = max(acc, key=acc.get)
                            if k_ in PEN_KEYS and acc[k_] > 0.3:
                                sets.setdefault(k_, []).append(i)
                    rng_ = np.random.default_rng(1)
                    pc["pen_sets"] = {
                        k: (np.array(v) if len(v) <= 300 else np.sort(rng_.choice(np.array(v), 300, replace=False)))
                        for k, v in sets.items()
                    }
                    pc["pen_BIW"] = {k: _skinset(pc, v) for k, v in pc["pen_sets"].items()}
                    print("PEN strand verts", {k: len(v) for k, v in sets.items()}, flush=True)

        def _skin(pc, idx, BI_, BW_, RW2, PW2, normals=None):
            RA = np.array([RW2[b] for b in pc["blist"]])
            PA = np.array([PW2[b] for b in pc["blist"]])
            out = np.zeros((len(idx), 3))
            nout = np.zeros((len(idx), 3))
            for k_ in range(BI_.shape[1]):
                bi = BI_[:, k_]
                loc = pc["Vf"][idx] - pc["RS"][bi]
                out += BW_[:, k_ : k_ + 1] * (np.einsum("nij,nj->ni", RA[bi], loc) + PA[bi])
                if normals is not None:
                    nout += BW_[:, k_ : k_ + 1] * np.einsum("nij,nj->ni", RA[bi], normals)
            return out, nout

        def fk(pc, root, L_map, simW=None):
            RW = {}
            PW = {}
            for k in pc["order"]:
                pr = pc["par"][k]
                if pr is None or pr not in pc["BB"]:
                    RW[k] = L_map.get(k, np.eye(3))
                    PW[k] = pc["rest"][k] + root
                    continue
                if simW is not None and k in simW:
                    RW[k], PW[k] = simW[k]
                    continue
                RW[k] = RW[pr] @ L_map.get(k, np.eye(3))
                PW[k] = PW[pr] + RW[pr] @ pc["off"][k]
            return RW, PW

        if (fast_mode or no_video) and PEN_KEYS:
            for pc in pieces:
                pc["chains"] = [c for c in pc["chains"] if f"{pc['part']} ch{c['i']}" in PEN_KEYS]

        stats: dict[str, dict] = {}
        root0, L0 = pose(0.0)
        for pc in pieces:
            RW, PW = fk(pc, root0, L0)
            for c in pc["chains"]:
                c["pos"] = np.array([PW[x["id"]] for x in c["nodes"]])
                c["prev"] = c["pos"].copy()
                c["len"] = [
                    float(np.linalg.norm(pc["rest"][c["nodes"][j + 1]["id"]] - pc["rest"][c["nodes"][j]["id"]]))
                    for j in range(len(c["nodes"]) - 1)
                ]
                c["restdir"] = [
                    pc["rest"][c["nodes"][j + 1]["id"]] - pc["rest"][c["nodes"][j]["id"]]
                    for j in range(len(c["nodes"]) - 1)
                ]
                key = f"{pc['part']} ch{c['i']}"
                stats[key] = dict(
                    swing=0.0,
                    moved=0.0,
                    inside=0.0,
                    inside_f=-1,
                    face=0,
                    settle=None,
                    n=len(c["nodes"]),
                    g=c["g"],
                    d=c["d"],
                    f=c["f"],
                    p=c["p"],
                    lim=round(math.degrees(max(x["lim"] for x in c["nodes"])), 1),
                    base_in=None,
                )
            pc["prevRW"], pc["prevPW"] = RW, PW

        if os.environ.get("PP_RELEASE"):
            part_r, deg_r = os.environ["PP_RELEASE"].split(":")
            a_r = math.radians(float(deg_r))
            for pc in pieces:
                if pc["part"] != part_r:
                    continue
                RW, PW = fk(pc, root0, L0)
                hipc = PW[1] if 1 in PW else np.zeros(3)
                for c in pc["chains"]:
                    o = c["pos"][0]
                    out_v = o - hipc
                    out_v[1] = 0.0
                    out_v /= np.linalg.norm(out_v) + 1e-9
                    ax_v = np.cross(np.array([0.0, -1.0, 0.0]), out_v)
                    ax_v /= np.linalg.norm(ax_v) + 1e-9
                    x, y, z = ax_v
                    cc, ss = math.cos(a_r), math.sin(a_r)
                    Rm = np.array(
                        [
                            [cc + x * x * (1 - cc), x * y * (1 - cc) - z * ss, x * z * (1 - cc) + y * ss],
                            [y * x * (1 - cc) + z * ss, cc + y * y * (1 - cc), y * z * (1 - cc) - x * ss],
                            [z * x * (1 - cc) - y * ss, z * y * (1 - cc) + x * ss, cc + z * z * (1 - cc)],
                        ]
                    )
                    c["pos"] = o + (c["pos"] - o) @ Rm.T
                    c["prev"] = c["pos"].copy()

        def chain_world(pc, c, RW, PW):
            out = {}
            ids = [x["id"] for x in c["nodes"]]
            pr_id = pc["par"][ids[0]]
            prR = RW[pr_id] if pr_id in RW else np.eye(3)
            for j, bid in enumerate(ids):
                if j < len(ids) - 1:
                    R = align(prR @ c["restdir"][j], c["pos"][j + 1] - c["pos"][j]) @ prR
                else:
                    R = prR
                out[bid] = (R, c["pos"][j])
                prR = R
            return out

        if restchk_only:
            CAPD: dict = {}
            root, L_map = pose(float(os.environ.get("PP_T", "0.0")))
            if os.environ.get("PP_BIND"):
                root, L_map = np.zeros(3), {}
            for pc in pieces:
                RW, PW = fk(pc, root, L_map)
                for c in pc["chains"]:
                    ids = [x["id"] for x in c["nodes"]]
                    tgt = [PW[ids[0]]]
                    Rc = RW[pc["par"][ids[0]]]
                    for j in range(1, len(ids)):
                        tgt.append(tgt[-1] + Rc @ c["restdir"][j - 1])
                    hits = []
                    for ci, cp in enumerate(pc["caps"]):
                        A = PW[cp["a"]] + RW[cp["a"]] @ cp["oa"]
                        Bp = A if cp["sph"] else PW[cp["b"]] + RW[cp["b"]] @ cp["ob"]
                        for j in range(1, len(ids)):
                            dd, _ = segd(tgt[j], A, Bp)
                            pen = (
                                cp["r"]
                                + 0.5 * c["nodes"][j]["rad"]
                                - dd
                                + float(os.environ.get("PP_RESTMARGIN", "0"))
                            )
                            if pen > 0:
                                hits.append((ci, j, round(float(pen), 2), round(float(dd), 2)))
                    if hits:
                        print(f"RESTCHK {pc['part']} ch{c['i']}", hits)
                    if os.environ.get("PP_CAPDUMP"):
                        CAPD.setdefault(pc["part"], {"caps": [], "chains": {}, "bones": {}})["chains"][
                            f"ch{c['i']}"
                        ] = [[float(v) for v in x] + [float(c["nodes"][j_]["rad"])] for j_, x in enumerate(tgt)]
                if os.environ.get("PP_CAPDUMP"):
                    D_ = CAPD.setdefault(pc["part"], {"caps": [], "chains": {}, "bones": {}})
                    for cp in pc["caps"]:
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
                bp = next(p_ for p_ in pieces if p_["part"] == "body")
                RWb, PWb = fk(bp, root, L_map)
                Bv, Bn = _skin(bp, bp["pen_idx"], bp["pen_BI"], bp["pen_BW"], RWb, PWb, bp["pen_N"])
                Bn /= np.maximum(np.linalg.norm(Bn, axis=1, keepdims=True), 1e-9)
                names = ["chest", "shoulder", "upper arm", "back", "neck"]
                for pc in pieces:
                    if "pen_sets" not in pc:
                        continue
                    RW, PW = fk(pc, root, L_map)
                    for c in pc["chains"]:
                        key = f"{pc['part']} ch{c['i']}"
                        if key not in PEN_KEYS:
                            continue
                        ids = [x["id"] for x in c["nodes"]]
                        tgt = [PW[ids[0]]]
                        Rc = RW[pc["par"][ids[0]]]
                        for j in range(1, len(ids)):
                            tgt.append(tgt[-1] + Rc @ c["restdir"][j - 1])
                        out_s = []
                        for q in tgt:
                            d_arr = np.linalg.norm(Bv - q, axis=1)
                            j_min = int(d_arr.argmin())
                            out_s.append(f"{float((q - Bv[j_min]) @ Bn[j_min]):+.1f}({names[bp['pen_reg'][j_min]]})")
                        print(f"SURF {key} joints above body surface cm:", " ".join(out_s))
                        if os.environ.get("PP_SURFN"):
                            Rp = RW[pc["par"][ids[0]]]
                            ns = []
                            for q in tgt:
                                dd_ = np.linalg.norm(Bv - q, axis=1)
                                nn = Bn[np.argsort(dd_)[:12]].mean(0)
                                nn /= np.linalg.norm(nn)
                                ns.append((Rp.T @ nn).round(3).tolist())
                            print(f"SURFN {key} {json.dumps(ns)}")
                    for ci, cp in enumerate(pc["caps"]):
                        A = PW[cp["a"]] + RW[cp["a"]] @ cp["oa"]
                        Bp = A if cp["sph"] else PW[cp["b"]] + RW[cp["b"]] @ cp["ob"]
                        ds = np.array([segd(v, A, Bp)[0] for v in Bv[::3]])
                        j_min = int(ds.argmin())
                        print(
                            f"BUMPER {ci:2d} r {cp['r']:.2f} | nearest body surface {ds[j_min]:.2f} cm "
                            f"from its axis ({names[bp['pen_reg'][::3][j_min]]}) -> sticks out {cp['r'] - ds[j_min]:.2f} cm"
                        )
                    if os.environ.get("PP_NEED"):
                        need = {}
                        b2c_ = {x["id"]: f"{pc['part']} ch{c['i']}" for c in pc["chains"] for x in c["nodes"]}
                        for key in PEN_KEYS:
                            vs = np.array([i for i, w in enumerate(pc["Wf"]) if sum(x for b, x in w if b2c_.get(b) == key) > 0.05])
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
                            need[key] = dict(v=vs, pen=pen, bindN=bp["pen_N"][jn], bindP=pc["Vf"][vs])
                            print(f"NEED {key} {len(vs)} verts, {int((pen > 0.05).sum())} under, max {pen.max():.2f}")
                        np.save(os.environ["PP_NEED"], need, allow_pickle=True)
                    for key in PEN_KEYS:
                        if key not in pc["pen_sets"]:
                            continue
                        Hv, _ = _skin(pc, pc["pen_sets"][key], *pc["pen_BIW"][key], RW, PW)
                        dd = np.linalg.norm(Hv[:, None, :] - Bv[None, :, :], axis=2)
                        j0 = dd.argmin(1)
                        sd = ((Hv - Bv[j0]) * Bn[j0]).sum(1)
                        pen = np.where((sd < 0) & (dd[np.arange(len(Hv)), j0] < 2.5), -sd, 0.0)
                        i_ = int(pen.argmax())
                        nid = {
                            x["id"]: j
                            for c in pc["chains"]
                            if f"{pc['part']} ch{c['i']}" == key
                            for j, x in enumerate(c["nodes"])
                        }
                        hist: dict = {}
                        for vi, pv in zip(pc["pen_sets"][key], pen):
                            if pv > 0.05:
                                b_ = max(pc["Wf"][vi], key=lambda t: t[1])[0]
                                hist[nid.get(b_, f"b{b_}")] = max(hist.get(nid.get(b_, f"b{b_}"), 0), round(float(pv), 2))
                        if hist or os.environ.get("PP_SPREAD"):
                            print("   under-body verts by strand node (deepest cm):", hist)
                        if os.environ.get("PP_SPREAD"):
                            allv = [i for i, w in enumerate(pc["Wf"]) if any(b in nid for b, _x in w)]
                            for jn_i in sorted(set(nid.values())):
                                vv = np.array(
                                    [pc["Vf"][i] for i in allv if nid.get(max(pc["Wf"][i], key=lambda t: t[1])[0]) == jn_i]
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
                            f"({names[bp['pen_reg'][j0[i_]]]}), {int((pen > 0.05).sum())} of {len(Hv)} sample verts under"
                        )
            return 0

        # Simulation loop
        render_stride = 2 if fast_mode else 1
        out_fps = FPS // render_stride
        W_, H_, S_px = (360, 540, 1.95) if fast_mode else (480, 720, 2.6)
        rendered_idx = 0
        tip_hist: dict[str, list[np.ndarray]] = {}

        for f in range(NF + 1):
            t = f / FPS
            for s in range(SUB):
                ts = t + s / (FPS * SUB)
                root, L_map = pose(ts)
                for pc in pieces:
                    RW, PW = fk(pc, root, L_map)
                    for c in pc["chains"]:
                        ids = [x["id"] for x in c["nodes"]]
                        anc = pc["par"][ids[0]]
                        Rn, Pn = RW[anc], PW[anc]
                        Rp, Pp = pc["prevRW"][anc], pc["prevPW"][anc]
                        pos, prev = c["pos"], c["prev"]
                        pos[0] = PW[ids[0]]
                        tgt = [PW[ids[0]]]
                        Rc = Rn
                        for j in range(1, len(ids)):
                            tgt.append(tgt[-1] + Rc @ c["restdir"][j - 1])
                        keep = (1.0 - min(0.95, c["d"] * KD)) ** (1.0 / SUB)
                        g_vec = np.array([0.0, c["g"] * KG, 0.0])
                        for j in range(1, len(ids)):
                            v = (pos[j] - prev[j]) * keep
                            carried = Rn @ Rp.T @ (pos[j] - Pp) + Pn
                            new = (
                                pos[j]
                                + v
                                + g_vec * DT * DT
                                + (1.0 - (1.0 - min(1.0, c["f"] * KF)) ** (1.0 / SUB)) * (carried - pos[j])
                            )
                            new = new + (1.0 - (1.0 - min(1.0, c["p"] * KP)) ** (1.0 / SUB)) * (tgt[j] - new)
                            prev[j] = pos[j].copy()
                            pos[j] = new

                        for _it in range(2):
                            prR = Rn
                            for j in range(len(ids) - 1):
                                nd = c["nodes"][j]
                                rdir = prR @ c["restdir"][j]
                                cur = pos[j + 1] - pos[j]
                                rn = rdir / (np.linalg.norm(rdir) + 1e-9)
                                cn = cur / (np.linalg.norm(cur) + 1e-9)
                                lim = max(0.01, nd["lim"])
                                side = np.cross(rn, prR @ np.array([0.0, 0.0, 1.0]))
                                side = (
                                    side / (np.linalg.norm(side) + 1e-9)
                                    if np.linalg.norm(side) > 1e-6
                                    else prR @ np.array([1.0, 0.0, 0.0])
                                )
                                fb = np.cross(side, rn)
                                x_ = float(cn @ side)
                                y_ = float(cn @ fb)
                                z_ = float(cn @ rn)
                                ax = math.atan2(x_, max(1e-6, z_)) if z_ > 0 else math.copysign(math.pi / 2, x_)
                                ay = math.atan2(y_, max(1e-6, z_)) if z_ > 0 else math.copysign(math.pi / 2, y_)
                                lx, ly = lim, lim
                                if nd["typ"] == 3:
                                    ly = lim * max(0.05, nd["oval"])
                                if nd["typ"] == 2:
                                    lx = 0.02
                                e_val = (ax / lx) ** 2 + (ay / ly) ** 2
                                if e_val > 1.0:
                                    sc = 1.0 / math.sqrt(e_val)
                                    ax *= sc
                                    ay *= sc
                                    cn = rn + math.tan(ax) * side + math.tan(ay) * fb
                                    cn /= np.linalg.norm(cn)
                                pos[j + 1] = pos[j] + cn * c["len"][j]
                                for ci, cp in enumerate(pc["caps"]):
                                    A = PW[cp["a"]] + RW[cp["a"]] @ cp["oa"]
                                    Bp = A if cp["sph"] else PW[cp["b"]] + RW[cp["b"]] @ cp["ob"]
                                    dd, q = segd(pos[j + 1], A, Bp)
                                    rr = cp["r"] + 0.5 * c["nodes"][j + 1]["rad"]
                                    if dd < rr and dd > 1e-6:
                                        pos[j + 1] = q + (pos[j + 1] - q) * (rr / dd)
                                        c.setdefault("touch", set()).add(ci)
                                prR = align(prR @ c["restdir"][j], pos[j + 1] - pos[j]) @ prR
                    pc["prevRW"], pc["prevPW"] = RW, PW

            # Measurements + optional frame render
            root, L_map = pose(t)
            draw_this_frame = (not no_video) and (f % render_stride == 0)
            pics = []
            for pc in pieces:
                RW, PW = fk(pc, root, L_map)
                simW = {}
                for c in pc["chains"]:
                    simW.update(chain_world(pc, c, RW, PW))
                RW2, PW2 = fk(pc, root, L_map, simW)
                Rh, Ph = RW.get(4), PW.get(4)
                for c in pc["chains"]:
                    key = f"{pc['part']} ch{c['i']}"
                    st = stats[key]
                    ids = [x["id"] for x in c["nodes"]]
                    tgt = [PW[ids[0]]]
                    Rc = RW[pc["par"][ids[0]]]
                    for j in range(1, len(ids)):
                        tgt.append(tgt[-1] + Rc @ c["restdir"][j - 1])
                    tip = c["pos"][-1]
                    mv = float(np.linalg.norm(tip - tgt[-1]))
                    st["moved"] = max(st["moved"], mv)
                    if 2 in RW and 6 in PW and 10 in PW:
                        tl = RW[2].T @ (tip - PW[2])
                        sh = min((RW[2].T @ (PW[6] - PW[2]))[2], (RW[2].T @ (PW[10] - PW[2]))[2])
                        if "tz0" not in st:
                            st["tz0"] = float(tl[2])
                        if st["tz0"] > sh and tl[2] < sh:
                            st["behind"] = st.get("behind", 0) + 1
                        if os.environ.get("PP_TRACE"):
                            tr = TRACE.setdefault(key, [])
                            rl = RW[2].T @ (tgt[-1] - PW[2])
                            gap = (
                                float(np.linalg.norm(c["pos"][0] - (PW[4] + RW[4] @ (pc["rest"][ids[0]] - pc["rest"][4]))))
                                if 4 in PW
                                else 0.0
                            )
                            tr.append(
                                [round(float(v), 2) for v in list(tl) + list(rl)]
                                + [round(float(sh), 2)]
                                + [sorted(c.pop("touch", set()))]
                                + [round(gap, 2)]
                            )
                    a_v = tgt[-1] - tgt[0]
                    b_v = tip - c["pos"][0]
                    ang = math.degrees(
                        math.acos(max(-1.0, min(1.0, float(a_v @ b_v) / (np.linalg.norm(a_v) * np.linalg.norm(b_v) + 1e-9))))
                    )
                    st["swing"] = max(st["swing"], ang)
                    inside = 0.0
                    for j in range(1, len(ids)):
                        for a_, b_, r_cap in PROXY:
                            if a_ in PW and b_ in PW:
                                dd, _ = segd(c["pos"][j], PW[a_], PW[b_])
                                inside = max(inside, r_cap - dd)
                    if st["base_in"] is None:
                        st["base_in"] = inside
                    extra = inside - st["base_in"]
                    if extra > st["inside"] and not (ROLL_WIN[0] < t < ROLL_WIN[1]):
                        st["inside"] = extra
                        st["inside_f"] = f
                    if (
                        Rh is not None
                        and os.environ.get("PP_HEADTRACE")
                        and pc["rest"][ids[0]][1] > pc["rest"].get(3, np.zeros(3))[1] - 2
                    ):
                        HT = HEADTR.setdefault(key, [])
                        HT.append(
                            [
                                [round(float(v), 3) for v in (Rh.T @ (c["pos"][j] - Ph))]
                                + [round(float(v), 3) for v in (Rh.T @ (tgt[j] - Ph))]
                                + [float(c["nodes"][j]["rad"])]
                                for j in range(len(ids))
                            ]
                        )
                    if Rh is not None and pc["rest"][ids[0]][1] > pc["rest"].get(3, np.zeros(3))[1] - 2:
                        inf = 0
                        for j in range(2, len(ids)):
                            lp = Rh.T @ (c["pos"][j] - Ph)
                            if abs(lp[0]) < 4.5 and 2 < lp[1] < 12 and 6 < lp[2] < 16:
                                inf = 1
                        if "face0" not in st:
                            st["face0"] = inf
                    tip_hist.setdefault(key, []).append(tip.copy())

                if len(pc["V"]) and draw_this_frame:
                    RA = np.array([RW2[b] for b in pc["blist"]])
                    PA = np.array([PW2[b] for b in pc["blist"]])
                    out_v = np.zeros_like(pc["V"])
                    for k_ in range(pc["BI"].shape[1]):
                        bi = pc["BI"][:, k_]
                        loc = pc["V"] - pc["RS"][bi]
                        out_v += pc["BW"][:, k_ : k_ + 1] * (np.einsum("nij,nj->ni", RA[bi], loc) + PA[bi])
                    pics.append((out_v, pc["col"]))
                    if 4 in RW:
                        loc = (out_v - PW[4]) @ RW[4]
                        box = (
                            (np.abs(loc[:, 0]) < 5.5)
                            & (loc[:, 1] > -2)
                            & (loc[:, 1] < 12)
                            & (loc[:, 2] > 7.5)
                            & (loc[:, 2] < 15)
                        )
                        cnt: dict[str, int] = {}
                        for i_ in np.nonzero(box)[0]:
                            k_ = pc["vchain"][i_]
                            if k_:
                                cnt[k_] = cnt.get(k_, 0) + 1
                        for k_, st_ in stats.items():
                            if not k_.startswith(pc["part"] + " "):
                                continue
                            n_ = cnt.get(k_, 0)
                            if f == 60:
                                st_["fv0"] = n_
                            if f > 60 and st_.get("fv0", 0) <= 3 and n_ > 8:
                                st_["face"] += 1
                                st_["face_max"] = max(st_.get("face_max", 0), n_ - st_.get("fv0", 0))

                if PEN_KEYS or os.environ.get("PP_OBJF"):
                    pc["_RW2"], pc["_PW2"] = RW2, PW2

            if PEN_KEYS and f % pen_every == 0:
                bp = next(p_ for p_ in pieces if p_["part"] == "body")
                hp = next(p_ for p_ in pieces if "pen_sets" in p_)
                Bv, Bn = _skin(bp, bp["pen_idx"], bp["pen_BI"], bp["pen_BW"], bp["_RW2"], bp["_PW2"], bp["pen_N"])
                Bn /= np.maximum(np.linalg.norm(Bn, axis=1, keepdims=True), 1e-9)
                for k_ in PEN_KEYS:
                    if k_ not in hp["pen_sets"]:
                        continue
                    Hv, _ = _skin(hp, hp["pen_sets"][k_], *hp["pen_BIW"][k_], hp["_RW2"], hp["_PW2"])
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
                                int(bp["pen_reg"][j_idx[i_]]),
                                int(hp["pen_sets"][k_][c0 + i_]),
                                int(j_idx[i_]),
                            )
                    vi_ = best[2] if len(best) > 2 else -1
                    nb_ = -1
                    if vi_ >= 0:
                        b_ = max(hp["Wf"][vi_], key=lambda t: t[1])[0]
                        nb_ = next(
                            (
                                j2
                                for c in hp["chains"]
                                if f"{hp['part']} ch{c['i']}" == k_
                                for j2, x in enumerate(c["nodes"])
                                if x["id"] == b_
                            ),
                            100 + b_,
                        )
                    cj = next(c for c in hp["chains"] if f"{hp['part']} ch{c['i']}" == k_)["pos"][1:]
                    dj = np.linalg.norm(cj[:, None, :] - Bv[None, :, :], axis=2)
                    jj = dj.argmin(1)
                    jsd = [round(float((cj[q] - Bv[jj[q]]) @ Bn[jj[q]]), 2) for q in range(len(cj))]
                    PEN.setdefault(k_, []).append(
                        [round(best[0], 3), best[1], nb_, jsd]
                        + ([[round(float(x), 1) for x in bp["Vf"][bp["pen_idx"][best[3]]]]] if len(best) > 3 else [])
                    )

            if os.environ.get("PP_OBJF") and f in [int(x) for x in os.environ["PP_OBJF"].split(",")]:
                okeys = set(os.environ.get("PP_PEN", "x:").split(":")[1].split(","))
                lines = []
                vo = 0
                groups: dict[int, list] = {}
                for pc in pieces:
                    if pc["part"] not in ("body", "arm", "wst") or not len(pc["F"]):
                        continue
                    allidx = np.arange(len(pc["Vf"]))
                    BIa, BWa = pc.setdefault("_allBIW", _skinset(pc, allidx))
                    Va, _ = _skin(pc, allidx, BIa, BWa, pc["_RW2"], pc["_PW2"])
                    b2c_ = {x["id"]: c["i"] for c in pc["chains"] for x in c["nodes"]}
                    cls = np.zeros(len(Va), int)
                    if pc["part"] == "arm":
                        for i_, w in enumerate(pc["Wf"]):
                            acc = {}
                            for b, x in w:
                                if b in b2c_:
                                    acc[b2c_[b]] = acc.get(b2c_[b], 0.0) + x
                            cls[i_] = 2 if acc and str(max(acc, key=acc.get)) in okeys and max(acc.values()) > 0.3 else 1
                    if os.environ.get("PP_OBJCLS"):
                        simb_ = {x["id"] for c in pc["chains"] for x in c["nodes"]}
                        if pc["part"] == "wst":
                            cls[:] = 3
                        elif pc["part"] == "body":
                            cls[np.array([sum(x for b, x in w if b in simb_) > 0.5 for w in pc["Wf"]])] = 4
                    lines += [f"v {v[0]:.3f} {v[1]:.3f} {v[2]:.3f}" for v in Va]
                    fcls = cls[pc["F"]].max(1)
                    if pc["part"] == "arm":
                        fcls = np.where(fcls == 0, 1, fcls)
                    for k2 in (0, 1, 2, 3, 4):
                        groups.setdefault(k2, []).append(pc["F"][fcls == k2] + vo + 1)
                    vo += len(Va)
                for k2, nm in ((0, "body"), (1, "hair"), (2, "strand"), (3, "skirt"), (4, "coat")):
                    lines.append(f"o {nm}")
                    lines += [f"f {t_[0]} {t_[1]} {t_[2]}" for t_ in np.concatenate(groups.get(k2, [np.zeros((0, 3), int)]))]
                with open(os.path.join(out_dir, f"{tag}_f{f:04d}.obj"), "w", encoding="utf-8") as fobj:
                    fobj.write("\n".join(lines))
                if os.environ.get("PP_FOOT"):
                    bpf = next(p_ for p_ in pieces if p_["part"] == "body")
                    ia = np.arange(len(bpf["Vf"]))
                    BIf, BWf = bpf.setdefault("_allBIW", _skinset(bpf, ia))
                    Vf_, _ = _skin(bpf, ia, BIf, BWf, bpf["_RW2"], bpf["_PW2"])
                    dom = np.array([max(w, key=lambda t: t[1])[0] if w else -1 for w in bpf["Wf"]])
                    sel = np.isin(dom, [15, 16, 17, 19, 20, 21])
                    remap = -np.ones(len(sel), int)
                    remap[np.nonzero(sel)[0]] = np.arange(sel.sum())
                    FF_ = remap[bpf["F"]]
                    FF_ = FF_[(FF_ >= 0).all(1)]
                    with open(os.path.join(out_dir, f"{tag}_foot_f{f:04d}.json"), "w", encoding="utf-8") as ffoot:
                        json.dump(
                            {
                                "V": Vf_[sel].round(3).tolist(),
                                "bone": dom[sel].tolist(),
                                "rest": bpf["Vf"][sel].round(3).tolist(),
                                "F": FF_.tolist(),
                                "J": {str(b): bpf["_PW2"][b].tolist() for b in (14, 15, 16, 17, 18, 19, 20, 21) if b in bpf["_PW2"]},
                                "J0": {str(b): bpf["rest"][b].tolist() for b in (14, 15, 16, 17, 18, 19, 20, 21) if b in bpf["rest"]},
                                "BR": {str(k): np.asarray(v).tolist() for k, v in bpf["_RW2"].items()},
                                "BP": {str(k): np.asarray(v).tolist() for k, v in bpf["_PW2"].items()},
                                "B0": {str(k): np.asarray(v).tolist() for k, v in bpf["rest"].items()},
                            },
                            ffoot,
                        )
                bp_ = next(p_ for p_ in pieces if p_["part"] == "body")
                if 3 in bp_["_PW2"]:
                    with open(os.path.join(out_dir, f"{tag}_f{f:04d}.json"), "w", encoding="utf-8") as fmeta:
                        json.dump(
                            {
                                "chest": bp_["_PW2"][3].tolist(),
                                "R": bp_["_RW2"][3].tolist(),
                                "hip": bp_["_PW2"][13].tolist(),
                            },
                            fmeta,
                        )

            if not draw_this_frame:
                if f % 60 == 0:
                    print(f"frame {f}/{NF}", flush=True)
                continue

            hip = np.zeros(3)
            for pc in pieces:
                if 13 in pc["BB"]:
                    _RW, PW_h = fk(pc, root, L_map)
                    hip = PW_h[13]
                    break

            img = Image.new("RGB", (W_ * 2, H_), (32, 32, 38))
            px = np.array(img)
            allp = np.concatenate([p for p, _c in pics]) if pics else np.zeros((0, 3))
            allc = np.concatenate([c for _p, c in pics]) if pics else np.zeros((0, 3), np.uint8)
            rel = allp - hip
            for view in (0, 1):
                if view == 0:
                    X, Y, D = -rel[:, 0], rel[:, 1], rel[:, 2]
                else:
                    X, Y, D = rel[:, 2], rel[:, 1], -rel[:, 0]
                u = (W_ / 2 + X * S_px).astype(int) + view * W_
                v = (H_ * 0.42 - Y * S_px).astype(int)
                o = np.argsort(D)
                ok = (u >= view * W_ + 1) & (u < (view + 1) * W_ - 1) & (v >= 1) & (v < H_ - 1)
                o = o[ok[o]]
                for du in (0, 1):
                    for dv in (0, 1):
                        px[v[o] + dv, u[o] + du] = allc[o]

            img = Image.fromarray(px)
            dr = ImageDraw.Draw(img)
            for pc in pieces:
                _RW, PW_d = fk(pc, root, L_map)
                for c in pc["chains"]:
                    for j in range(1, len(c["pos"])):
                        p_j = c["pos"][j]
                        inside = 0.0
                        for a_, b_, r_cap in PROXY:
                            if a_ in PW_d and b_ in PW_d:
                                dd, _ = segd(p_j, PW_d[a_], PW_d[b_])
                                inside = max(inside, r_cap - dd)
                        if inside > 1.5:
                            rel_j = p_j - hip
                            for view, (X_j, Y_j) in enumerate(((-rel_j[0], rel_j[1]), (rel_j[2], rel_j[1]))):
                                x_px = W_ / 2 + X_j * S_px + view * W_
                                y_px = H_ * 0.42 - Y_j * S_px
                                dr.ellipse([x_px - 3, y_px - 3, x_px + 3, y_px + 3], fill=(240, 40, 40))
            dr.text((8, 8), f"{tag}  t={t:.2f}s  front | side", fill=(230, 230, 230))
            img.save(os.path.join(tmp_dir, f"f{rendered_idx:04d}.png"))
            rendered_idx += 1
            if f % 60 == 0:
                print(f"frame {f}/{NF}", flush=True)

        # Settle time: after the roll, first time tip speed stays < 5 cm/s for 0.3 s
        for key, th in tip_hist.items():
            th_arr = np.array(th)
            sp = np.linalg.norm(np.diff(th_arr, axis=0), axis=1) * FPS
            s0 = int(SETTLE_T * FPS)
            st_val = None
            for i in range(s0, len(sp) - 18):
                if (sp[i : i + 18] < 5.0).all():
                    st_val = (i - s0) / FPS
                    break
            stats[key]["settle"] = st_val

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

        report_path = os.path.join(out_dir, f"{tag}_report.txt")
        with open(report_path, "w", encoding="utf-8") as fo:
            fo.write(
                f"{tag}  (offline preview only -- not an exact game match; "
                f"slot={gender}_equip/pl{slot_id}; "
                f"knobs={json.dumps(dict(damp=KD, grav=KG, pull=KP, follow=KF))})\n"
            )
            fo.write(
                "chain        n  grav  damp follow pull  maxbend | "
                "swing  moved  inside(cm,frame)  face-frames  settle(s)  behind-shoulder-frames\n"
            )
            for key, s in stats.items():
                settle_s = "-" if s["settle"] is None else f"{s['settle']:.2f}"
                fo.write(
                    f"{key:<11s} {s['n']:2d} {s['g']:6.0f}  {s['d']:.2f}  {s['f']:.2f}  {s['p']:.2f}  "
                    f"{s['lim']:5.1f} | {s['swing']:5.1f}  {s['moved']:5.1f}  "
                    f"{s['inside']:4.1f} @{s['inside_f']:<4d}  {s['face']:4d}  {settle_s:>6s}  "
                    f"{s.get('behind', 0)}\n"
                )

        if os.environ.get("PP_TRACE"):
            with open(os.path.join(out_dir, f"{tag}_trace.json"), "w", encoding="utf-8") as ftr:
                json.dump(TRACE, ftr)
        if os.environ.get("PP_HEADTRACE"):
            b_ = next(p_ for p_ in pieces if p_["part"] == "body")
            RWb, PWb = fk(b_, np.zeros(3), {})
            with open(os.environ["PP_HEADTRACE"], "w", encoding="utf-8") as fht:
                json.dump(
                    {"chains": HEADTR, "bind_R4": RWb[4].tolist(), "bind_P4": PWb[4].tolist(), "fps": FPS},
                    fht,
                )
        if PEN_KEYS:
            with open(os.path.join(out_dir, f"{tag}_pen.json"), "w", encoding="utf-8") as fpen:
                json.dump(PEN, fpen)

        print(f"REPORT: {report_path}")
        if not no_video:
            print(f"VIDEO:  {mp4_path}")
        return 0
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
