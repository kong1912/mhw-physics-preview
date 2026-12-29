"""Shared MHW .ctc/.ccl position-based chain solver core.

Pure Python + numpy. No bpy, no PIL - used by both ``pp_sim.py`` (CLI) and the
Blender add-on (``blender_addon/mhw_physics_preview``) so the two can never drift
apart again.

All maths runs in MHW space: centimetres, Y up, character faces +Z, 60 fps with
2 substeps, like the original pp_sim.py approximation (NOT Capcom's solver).

A *piece* is any object with these attributes:
    part    - piece name ("body", "helm", "arm", "wst", "leg")
    key     - unique key for this piece (armature name in Blender, part in the CLI)
    chains  - list of chain dicts, see ``init_chains``
    caps    - list of collider dicts {a, b, oa, ob, r, sph} (MHW cm; ``oa`` is
              the offset from bone ``a`` rest, ``ob`` the offset from bone ``b``
              rest - CCL StartPos is relative to StartID, EndPos to EndID;
              spheres ignore ``b``/``ob``)
    par     - {bone_id: parent_bone_id or None}
    rest    - {bone_id: rest world position (MHW cm)}
    order   - bone ids, parents first
    fk(root, L, simW=None) -> (RW, PW)   world rotations / positions per bone
    chain_world(c, RW, PW) -> {bone_id: (R, P)}   per-bone transforms of a chain

Each chain dict needs: ``ids`` (bone ids, root first), ``restdir`` (rest
direction per segment), ``len`` (segment lengths), ``nodes`` (list of dicts with
``typ`` 0/1 free/cone, 2 hinge, 3 oval; ``lim`` radians; ``oval`` ratio; ``rad``
node collision radius in cm), ``g, d, f, p`` (gravity cm/s^2, damping, follow,
spring), and optionally ``index`` (int) / ``label`` (e.g. "ch0") / ``name``.
"""
from __future__ import annotations

import json
import math

import numpy as np

TOOL_NAME = "mhw-physics-preview"
SOLVER_NAME = "mhw_ctc_core"
SOLVER_REV = 2
REPORT_SCHEMA_VERSION = 1

FPS = 60
SUB = 2
DT = 1.0 / (FPS * SUB)

DEFAULT_KNOBS = {
    "damp_scale": 0.25,
    "grav_scale": 1.0,
    "follow_scale": 1.0,
    "pull_scale": 1.0,
}

# Real hunter clip sequence: idle, run x2, idle, 180 turn, idle, evade roll, idle.
SEQ = [(1, 60), (204, 52), (204, 52), (1, 50), (129, 55), (1, 40), (140, 53), (1, 130)]

# Built-in procedural routine timing (pp_sim.py --simple / add-on ROUTINE).
ROUTINE_FRAMES = 540          # last frame index (T_END = 9.0 s)
ROUTINE_ROLL_WINDOW = (5.85, 6.75)
ROUTINE_SETTLE_T = 6.7

# Body proxy capsules on hunter bones (cm). NOT physics collision - only used
# for the "inside the body" report metric and red warning dots.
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

I3 = np.eye(3)
_ZF = np.array([0.0, 0.0, 1.0])
_XF = np.array([1.0, 0.0, 0.0])

# Blender armature space (metres, Z up, faces -Y) -> MHW space (cm, Y up, faces +Z)
C = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])
CI = C.T


# --------------------------------------------------------------------------- maths
def cross(a, b):
    """np.cross for 3-vectors without numpy's per-call axis handling."""
    return np.array(
        (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
    )


def norm(v):
    return math.sqrt(float(v @ v))


def to_mhw(v):
    return C @ (np.asarray(v, float) * 100.0)


def to_bl(v):
    return (CI @ v) / 100.0


def Rx(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]], float)


def Ry(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], float)


def Rz(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], float)


def sm(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def align(a, b):
    """Rotation taking direction a onto direction b."""
    a = a / (norm(a) + 1e-12)
    b = b / (norm(b) + 1e-12)
    v = cross(a, b)
    c = float(a @ b)
    if c < -0.999999:
        ax = cross(a, [1, 0, 0])
        if norm(ax) < 1e-6:
            ax = cross(a, [0, 1, 0])
        ax = ax / norm(ax)
        return 2 * np.outer(ax, ax) - I3
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return I3 + vx + vx @ vx / (1 + c)


def segd(p, a, b):
    ab = b - a
    t = 0.0 if not ab.any() else min(1.0, max(0.0, float((p - a) @ ab / (ab @ ab))))
    q = a + ab * t
    return float(norm(p - q)), q


def qmat(q):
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


def sample_keys(keys, f, quat):
    """Sample ``(delta_frame, value)`` keys at frame ``f`` (linear)."""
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


# --------------------------------------------------------------------------- motion
def routine_pose(t):
    """Built-in routine: arms down -> stand -> run 4.5 m/s -> stop -> 180 turn -> roll -> settle."""
    L = {}
    arms = sm(t / 1.0)
    run = sm((t - 1.5) / 0.25) * (1.0 - sm((t - 3.0) / 0.15))
    vrun = 450.0
    ts = np.linspace(0.0, min(t, 3.4), 200)
    dist = 0.0
    if t > 1.5:
        sp = [sm((x - 1.5) / 0.25) * (1.0 - sm((x - 3.0) / 0.15)) for x in ts]
        dist = vrun * float(np.trapezoid(sp, ts) if hasattr(np, "trapezoid") else np.trapz(sp, ts))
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


class RealMotion:
    """Real hunter motion clips from ``motions.json`` (dumped with pp_lmt_dump.py).

    Root travel is accumulated across clips. ``__call__(t)`` is cached per frame
    (the solver asks for the same time several times per frame).
    """

    def __init__(self, path, seq=SEQ):
        with open(path, encoding="utf-8") as fh:
            mj = json.load(fh)
        self.path = str(path)
        self.seq = [tuple(int(v) for v in s) for s in seq]
        self.tr = {}
        for e, v in mj.items():
            self.tr[int(e)] = {
                (t["usage"], t["bone"]): t["keys"] for t in v["tracks"] if t["bone"] < 247
            }
        missing = sorted({e for e, _ in self.seq if e not in self.tr})
        if missing:
            raise ValueError(
                f"motions.json lacks entries {missing} (dump 1,129,140,204 with pp_lmt_dump.py)"
            )
        if not self.tr[self.seq[0][0]] or (1, 0) not in self.tr[self.seq[0][0]]:
            raise ValueError("motions.json entry 1 has no hip track ((1, 0))")
        self.hipref = sample_keys(self.tr[self.seq[0][0]][(1, 0)], 0, False)[:3]
        self.segs = []
        accP, accR, f0 = np.zeros(3), np.eye(3), 0
        for e, n in self.seq:
            T = self.tr[e]
            rt, rr = T.get((4, -1)), T.get((3, -1))
            p0 = sample_keys(rt, 0, False)[:3] if rt else np.zeros(3)
            q0 = qmat(sample_keys(rr, 0, True)) if rr else np.eye(3)
            self.segs.append((f0, e, n, accP.copy(), accR.copy(), p0, q0))
            pe = sample_keys(rt, n, False)[:3] if rt else np.zeros(3)
            qe = qmat(sample_keys(rr, n, True)) if rr else np.eye(3)
            h0 = sample_keys(T[(1, 0)], 0, False)[:3] if (1, 0) in T else self.hipref
            he = sample_keys(T[(1, 0)], n, False)[:3] if (1, 0) in T else self.hipref
            dh = np.array([he[0] - h0[0], 0.0, he[2] - h0[2]])
            accP = accP + accR @ (pe - p0) + accR @ dh
            accR = accR @ qe @ q0.T
            f0 += n
        self.frames = f0              # total frames (last frame index is frames - 1)
        self._cache = {}

    def __call__(self, t):
        key = int(round(t * FPS * 64))
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        fr = t * FPS
        seg = self.segs[0]
        for sg in self.segs:
            if fr >= sg[0]:
                seg = sg
        f0, e, n, P0, R0, p0, q0 = seg
        f = min(n, fr - f0)
        T = self.tr[e]
        L = {}
        rt, rr = T.get((4, -1)), T.get((3, -1))
        p = sample_keys(rt, f, False)[:3] if rt else np.zeros(3)
        q = qmat(sample_keys(rr, f, True)) if rr else np.eye(3)
        Rroot = R0 @ q @ q0.T
        Proot = P0 + R0 @ (p - p0)
        for (u, b), ks in T.items():
            if u == 0 and b >= 0:
                L[b] = qmat(sample_keys(ks, f, True))
        hip = sample_keys(T[(1, 0)], f, False)[:3] if (1, 0) in T else self.hipref
        h0 = sample_keys(T[(1, 0)], 0, False)[:3] if (1, 0) in T else self.hipref
        L[0] = Rroot @ L.get(0, np.eye(3))
        root = Proot + Rroot @ np.array([hip[0] - h0[0], hip[1] - self.hipref[1], hip[2] - h0[2]])
        res = (root, L)
        self._cache[key] = res
        return res


def motion_timing(nframes, roll_window, total_time):
    """(roll_window, settle_start_s) helper for the settle metric.

    ``settle_start_s`` is the time after which the tip speed must stay < 5 cm/s
    for 0.3 s; ``None`` disables the metric.
    """
    rw = tuple(roll_window) if roll_window is not None else (99.0, 99.0)
    if total_time is None:
        return rw, None
    return rw, min(rw[1] + 0.1, total_time)


def real_sequence_timing(frames, segs):
    """Roll window + settle start for a RealMotion (clip 140 = evade roll)."""
    roll = next(((s[0] / FPS, (s[0] + s[2]) / FPS) for s in segs if s[1] == 140), (99.0, 99.0))
    return roll, min(roll[1] + 0.1, frames / FPS)


# --------------------------------------------------------------------------- solver
def normalize_knobs(knobs=None):
    out = dict(DEFAULT_KNOBS)
    if knobs:
        for k in DEFAULT_KNOBS:
            if k in knobs and knobs[k] is not None:
                out[k] = float(knobs[k])
    return out


def _prep_chain(c):
    c["ids"] = list(c["ids"])
    c["restdir"] = [np.asarray(v, float) for v in c["restdir"]]
    c["len"] = [float(v) for v in c["len"]]
    for nd in c["nodes"]:
        nd.setdefault("typ", 1)
        nd.setdefault("oval", 1.0)
        nd.setdefault("rad", 0.0)


def _proxy_arrays(piece, PW):
    """Vectorised body proxy capsules for one piece at one frame."""
    pairs = [(a, b, r) for a, b, r in PROXY if a in PW and b in PW]
    if not pairs:
        return None
    PA = np.array([PW[a] for a, _b, _r in pairs], float)
    PB = np.array([PW[b] for _a, b, _r in pairs], float)
    PR = np.array([r for _a, _b, r in pairs], float)
    AB = PB - PA
    AB2 = np.maximum((AB * AB).sum(1), 1e-12)
    return PA, PB, AB, AB2, PR


def _proxy_inside(nodes, parr):
    """Max extra depth (cm) of chain nodes inside the body proxy capsules (>= 0)."""
    PA, PB, AB, AB2, PR = parr
    inside = 0.0
    if len(nodes) == 0:
        return inside
    # nodes: (m, 3); capsules: (c, 3)
    d = nodes[:, None, :] - PA[None, :, :]                       # (m, c, 3)
    t = np.clip((d * AB[None, :, :]).sum(2) / AB2[None, :], 0.0, 1.0)
    q = PA[None, :, :] + AB[None, :, :] * t[:, :, None]
    dd = np.linalg.norm(nodes[:, None, :] - q, axis=2)            # (m, c)
    inside = float(np.max(PR[None, :] - dd))
    return max(0.0, inside)


def simulate(
    pieces,
    nframes,
    knobs=None,
    *,
    routine=True,
    pose_fn=None,
    scene_pose=None,
    follow_fix=False,
    progress=None,
    store_frames=False,
    frame_callback=None,
    roll_window=None,
    settle_start=None,
    proxy=True,
):
    """Run the chain simulation for frames ``0..nframes`` (nframes = last frame index).

    ``routine=True``: ``pose_fn(t) -> (root, L)`` (default ``routine_pose`` or a RealMotion).
    ``routine=False``: ``scene_pose(frame) -> {piece.key: (RW, PW)}`` supplies the body pose.
    Returns a dict:
        {"frames": {piece.key: [(RW2, PW2), ...]},   # only when store_frames=True
         "chains": [chain result dicts, in piece/chain order],
         "nframes": nframes, "fps": FPS}
    ``frame_callback(f, t, data)`` is called once per frame after the solver has
    computed the frame pose; ``data[piece.key] = {"RW", "PW", "RW2", "PW2"}``.
    """
    k = normalize_knobs(knobs)
    KD, KG, KF, KP = k["damp_scale"], k["grav_scale"], k["follow_scale"], k["pull_scale"]
    if routine and pose_fn is None:
        pose_fn = routine_pose

    frames_out = {} if store_frames else None

    def keyof(p):
        return getattr(p, "key", None) or p.part

    # ---- initial state (frame 0, rest target pose)
    if routine:
        poses0 = {keyof(p): p.fk(*pose_fn(0.0)) for p in pieces}
        Lf0 = None
    else:
        poses0 = scene_pose(0)
    for p in pieces:
        RW, PW = poses0[keyof(p)]
        for c in p.chains:
            _prep_chain(c)
            c["pos"] = np.array([PW[i] for i in c["ids"]], float)
            c["prev"] = c["pos"].copy()
            c["_touch"] = {}
            c["_st"] = {
                "swing": 0.0,
                "moved": 0.0,
                "inside": 0.0,
                "inside_f": -1,
                "behind": 0,
                "base_in": None,
                "tip_hist": [],
                "contact_frames": 0,
                "push_max": 0.0,
                "colliders": {},
            }
        p.prevRW, p.prevPW = RW, PW

    # ---- main loop
    for f in range(nframes + 1):
        t = f / FPS
        if progress is not None:
            progress(f, nframes)
        if routine:
            poses_f = {keyof(p): p.fk(*pose_fn(t)) for p in pieces}
        else:
            poses_f = scene_pose(f)

        for s in range(SUB):
            if routine:
                root, L = pose_fn(t + s / (FPS * SUB))
            for p in pieces:
                pk = keyof(p)
                if routine:
                    RW, PW = p.fk(root, L)
                else:
                    RW, PW = poses_f[pk]
                CA = CB = CAB = CL2 = CR = None
                if p.caps:
                    # world-space capsule endpoints for this substep (MHW cm)
                    CA = np.array([PW[cp["a"]] + RW[cp["a"]] @ cp["oa"] for cp in p.caps], float)
                    CB = np.array(
                        [
                            CA[i]
                            if cp["sph"]
                            else PW[cp["b"]] + RW[cp["b"]] @ cp["ob"]
                            for i, cp in enumerate(p.caps)
                        ],
                        float,
                    )
                    CAB = CB - CA
                    CL2 = np.maximum((CAB * CAB).sum(1), 1e-12)
                    CR = np.array([cp["r"] for cp in p.caps], float)
                for c in p.chains:
                    _step_chain(c, p, RW, PW, KD, KG, KF, KP, follow_fix, CA, CB, CAB, CL2, CR)
                p.prevRW, p.prevPW = RW, PW

        # ---- frame output + metrics
        data = {}
        for p in pieces:
            pk = keyof(p)
            RW, PW = poses_f[pk]
            simW = {}
            for c in p.chains:
                simW.update(p.chain_world(c, RW, PW))
            if routine:
                RW2, PW2 = p.fk(*pose_fn(t), simW=simW)
            else:
                RW2 = dict(RW)
                PW2 = dict(PW)
                for bid, (R, P) in simW.items():
                    RW2[bid], PW2[bid] = R, P
            if store_frames:
                frames_out.setdefault(pk, []).append((RW2, PW2))
            if frame_callback is not None:
                data[pk] = {"RW": RW, "PW": PW, "RW2": RW2, "PW2": PW2}
            parr = _proxy_arrays(p, PW) if proxy else None
            for c in p.chains:
                _measure_chain(c, p, RW, PW, f, t, parr, roll_window)
        if frame_callback is not None:
            frame_callback(f, t, data)

    # ---- settle metric
    settle = {}  # id(chain) -> float | None
    for p in pieces:
        for c in p.chains:
            val = None
            if settle_start is not None:
                th = np.array(c["_st"]["tip_hist"], float)
                if len(th) > 1:
                    sp = np.linalg.norm(np.diff(th, axis=0), axis=1) * FPS
                    s0 = int(settle_start * FPS)
                    for i in range(s0, len(sp) - 18):
                        if (sp[i : i + 18] < 5.0).all():
                            val = (i - s0) / FPS
                            break
            settle[id(c)] = val

    chains_out = []
    for p in pieces:
        part = p.part
        for ci, c in enumerate(p.chains):
            label = c.get("label") or f"ch{c.get('index', ci)}"
            chains_out.append(_chain_result(part, label, c, settle[id(c)]))

    return {
        "frames": frames_out,
        "chains": chains_out,
        "nframes": nframes,
        "fps": FPS,
    }


def _step_chain(c, p, RW, PW, KD, KG, KF, KP, follow_fix, CA=None, CB=None, CAB=None, CL2=None, CR=None):
    """One substep of one chain (integration + limit/constraint iterations + capsule push-out)."""
    ids = c["ids"]
    anc = p.par[ids[0]]
    Rn, Pn = RW[anc], PW[anc]
    Rp, Pp = p.prevRW[anc], p.prevPW[anc]
    pos, prev = c["pos"], c["prev"]
    pos[0] = PW[ids[0]]

    # rigid target (rest shape carried by the root bone)
    tgt = [PW[ids[0]]]
    for j in range(1, len(ids)):
        tgt.append(tgt[-1] + Rn @ c["restdir"][j - 1])

    keep = (1.0 - min(0.95, c["d"] * KD)) ** (1.0 / SUB)
    g_vec = np.array([0.0, c["g"] * KG, 0.0])
    fol = 1.0 - (1.0 - min(1.0, c["f"] * KF)) ** (1.0 / SUB)
    pul = 1.0 - (1.0 - min(1.0, c["p"] * KP)) ** (1.0 / SUB)

    for j in range(1, len(ids)):
        v = (pos[j] - prev[j]) * keep
        carried = Rn @ Rp.T @ (pos[j] - Pp) + Pn
        sh = fol * (carried - pos[j])
        new = pos[j] + v + g_vec * DT * DT + sh
        new = new + pul * (tgt[j] - new)
        # The follow displacement carries the joint with the body. Old pp_sim also
        # stored that carry as joint speed, which pushes chains forward in runs;
        # follow_fix keeps the carry out of the speed.
        prev[j] = pos[j] + sh if follow_fix else pos[j].copy()
        pos[j] = new

    has_caps = bool(p.caps)
    st = c["_st"]
    for _it in range(2):
        prR = Rn
        for j in range(len(ids) - 1):
            nd = c["nodes"][j]
            rdir = prR @ c["restdir"][j]
            cur = pos[j + 1] - pos[j]
            rn = rdir / (norm(rdir) + 1e-9)
            cn = cur / (norm(cur) + 1e-9)
            lim = max(0.01, nd["lim"])
            side = cross(rn, prR @ _ZF)
            side = side / (norm(side) + 1e-9) if norm(side) > 1e-6 else prR @ _XF
            fb = cross(side, rn)
            x_, y_, z_ = float(cn @ side), float(cn @ fb), float(cn @ rn)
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
                cn /= norm(cn)
            pos[j + 1] = pos[j] + cn * c["len"][j]
            if has_caps:
                # Same resolution order as pp_sim.py: each capsule in index order.
                pt = pos[j + 1]
                rr_n = 0.5 * c["nodes"][j + 1]["rad"]
                for ci in range(len(p.caps)):
                    pt = pos[j + 1]
                    ab = CAB[ci]
                    t_ = min(1.0, max(0.0, float((pt - CA[ci]) @ ab / CL2[ci])))
                    q = CA[ci] + ab * t_
                    diff = pt - q
                    dd = norm(diff)
                    rr = CR[ci] + rr_n
                    if dd < rr and dd > 1e-6:
                        pos[j + 1] = q + diff * (rr / dd)
                        dep = rr - dd
                        touch = c["_touch"]
                        if dep > touch.get(ci, 0.0):
                            touch[ci] = dep
                        if dep > st["push_max"]:
                            st["push_max"] = dep
            prR = align(prR @ c["restdir"][j], pos[j + 1] - pos[j]) @ prR


def _measure_chain(c, p, RW, PW, f, t, parr, roll_window):
    """Per-frame metrics for one chain (same definitions as pp_sim.py)."""
    ids = c["ids"]
    st = c["_st"]
    tip = c["pos"][-1]
    st["tip_hist"].append(tip.copy())

    # rigid target for this frame
    tgt = [PW[ids[0]]]
    Rc = RW[p.par[ids[0]]]
    for j in range(1, len(ids)):
        tgt.append(tgt[-1] + Rc @ c["restdir"][j - 1])

    mv = float(np.linalg.norm(tip - tgt[-1]))
    if mv > st["moved"]:
        st["moved"] = mv

    # behind-shoulder (chest bone 2, shoulders 6 and 10)
    if 2 in RW and 6 in PW and 10 in PW:
        tl = RW[2].T @ (tip - PW[2])
        sh = min((RW[2].T @ (PW[6] - PW[2]))[2], (RW[2].T @ (PW[10] - PW[2]))[2])
        if "tz0" not in st:
            st["tz0"] = float(tl[2])
        if st["tz0"] > sh and tl[2] < sh:
            st["behind"] += 1

    # peak swing: rest direction (carried by root bone) vs current chain vector
    a_v = sum(c["restdir"], np.zeros(3))
    a_v = Rc @ a_v
    b_v = tip - c["pos"][0]
    ang = math.degrees(
        math.acos(max(-1.0, min(1.0, float(a_v @ b_v) / (norm(a_v) * norm(b_v) + 1e-9))))
    )
    if ang > st["swing"]:
        st["swing"] = ang

    # body proxy penetration beyond the frame-0 rest value
    if parr is not None:
        inside = _proxy_inside(c["pos"][1:], parr)
        if st["base_in"] is None:
            st["base_in"] = inside
        extra = inside - st["base_in"]
        in_roll = roll_window is not None and (roll_window[0] < t < roll_window[1])
        if extra > st["inside"] and not in_roll:
            st["inside"] = extra
            st["inside_f"] = f

    # collider contacts observed during this frame's substeps
    touch = c["_touch"]
    if touch:
        st["contact_frames"] += 1
        for ci, dep in touch.items():
            col = st["colliders"].setdefault(ci, {"frames": 0, "max_push": 0.0})
            col["frames"] += 1
            if dep > col["max_push"]:
                col["max_push"] = dep
        c["_touch"] = {}


def _chain_result(part, label, c, settle_s):
    st = c["_st"]
    lims = [float(max(0.01, nd["lim"])) for nd in c["nodes"]]
    cols = [
        {"index": int(ci), "frames": int(v["frames"]), "max_push_cm": round(float(v["max_push"]), 2)}
        for ci, v in sorted(st["colliders"].items())
    ]
    return {
        "key": f"{part}:{label}",
        "piece": part,
        "chain": label,
        "n": len(c["ids"]),
        "bones": [int(b) for b in c["ids"]],
        "params": {
            "gravity": round(float(c["g"]), 3),
            "damping": round(float(c["d"]), 4),
            "follow": round(float(c["f"]), 4),
            "spring": round(float(c["p"]), 4),
            "max_bend_deg": round(math.degrees(max(lims)), 1),
        },
        "metrics": {
            "swing_deg": round(float(st["swing"]), 2),
            "moved_cm": round(float(st["moved"]), 2),
            "inside_cm": round(float(st["inside"]), 2),
            "inside_frame": int(st["inside_f"]),
            "behind_shoulder_frames": int(st["behind"]),
            "settle_s": None if settle_s is None else round(float(settle_s), 2),
            "face_frames": None,
            "collision": {
                "contact_frames": int(st["contact_frames"]),
                "max_push_cm": round(float(st["push_max"]), 2),
                "colliders": cols,
            },
        },
    }


# --------------------------------------------------------------------------- report helpers
def warning(code, message):
    return {"code": str(code), "message": str(message)}


def make_report(
    *,
    mode,
    version,
    inputs,
    pieces_info,
    chains,
    warnings,
    counts=None,
    errors=None,
):
    """Assemble a schema-v1 report dict (deterministic key order)."""
    cnt = {
        "pieces": len(pieces_info),
        "chains": len(chains),
        "colliders": sum(int(p.get("colliders", 0)) for p in pieces_info),
        "frames": int(inputs.get("motion", {}).get("frames", 0)),
        "fps": FPS,
    }
    if counts:
        cnt.update(counts)
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "tool": {
            "name": TOOL_NAME,
            "version": str(version),
            "solver": SOLVER_NAME,
            "solver_rev": SOLVER_REV,
            "mode": mode,
        },
        "inputs": inputs,
        "counts": cnt,
        "warnings": list(warnings),
        "errors": list(errors or []),
        "pieces": list(pieces_info),
        "chains": list(chains),
    }
