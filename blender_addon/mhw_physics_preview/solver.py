"""Chain solver: the pp_sim.py position-based approximation, working on Blender armatures.

All maths runs in MHW space (centimetres, Y up, character faces +Z) like pp_sim.py, so chain
values read from MHW Model Editor mean exactly what they mean in the .ctc file.
Blender armature space (metres, Z up, character faces -Y) is converted on the way in and out.
"""
import math

import numpy as np
from mathutils import Matrix, Quaternion, Vector

FPS = 60
SUB = 2
DT = 1.0 / (FPS * SUB)

# Blender armature space -> MHW space (rotation part); scale 100 (m -> cm)
C = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])
CI = C.T


I3 = np.eye(3)
_ZF = np.array([0.0, 0.0, 1.0])
_XF = np.array([1.0, 0.0, 0.0])


def cross(a, b):
    """np.cross for 3-vectors without numpy's per-call axis handling (much faster here)."""
    return np.array((a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]))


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
        ax /= norm(ax)
        return 2 * np.outer(ax, ax) - I3
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return I3 + vx + vx @ vx / (1 + c)


def segd(p, a, b):
    ab = b - a
    t = 0.0 if not ab.any() else min(1.0, max(0.0, float((p - a) @ ab / (ab @ ab))))
    q = a + ab * t
    return float(norm(p - q)), q


def routine_pose(t):
    """pp_sim.py pose_simple: arms down -> stand -> run 4.5 m/s -> stop -> 180 turn -> roll -> settle."""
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


# ---- real hunter motions (motions.json dumped from co00_00.lmt by pp_lmt_dump.py), same as pp_sim.py
SEQ = [(1, 60), (204, 52), (204, 52), (1, 50), (129, 55), (1, 40), (140, 53), (1, 130)]  # idle, run x2, idle, 180 turn, idle, roll, idle


def qmat(q):
    x, y, z, w = q
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def _sample(keys, f, quat):
    t = 0
    prev = None
    for i, (d, v) in enumerate(keys):
        if f <= t or i == len(keys) - 1 or d == 0:
            if prev is None or f >= t:
                return np.array(v)
        nt = t + d
        if f < nt or i == len(keys) - 1:
            a = np.array(v)
            b = np.array(keys[min(i + 1, len(keys) - 1)][1])
            u = (f - t) / max(1, d)
            if quat and float(a @ b) < 0:
                b = -b
            return a * (1 - u) + b * u
        prev = v
        t = nt
    return np.array(keys[-1][1])


class RealMotion:
    """pp_sim.py v2 motion: a sequence of real hunter clips, root travel accumulated across clips."""

    def __init__(self, path, seq=SEQ):
        import json
        mj = json.load(open(path, encoding="utf-8"))
        self.tr = {}
        for e, v in mj.items():
            self.tr[int(e)] = {(t["usage"], t["bone"]): t["keys"] for t in v["tracks"] if t["bone"] < 247}
        missing = [e for e, _ in seq if e not in self.tr]
        if missing:
            raise ValueError(f"motions.json lacks entries {missing} (dump 1,129,140,204 with pp_lmt_dump.py)")
        self.hipref = _sample(self.tr[seq[0][0]][(1, 0)], 0, False)[:3]
        self.segs = []
        accP, accR, f0 = np.zeros(3), np.eye(3), 0
        for e, n in seq:
            T = self.tr[e]
            rt, rr = T.get((4, -1)), T.get((3, -1))
            p0 = _sample(rt, 0, False)[:3] if rt else np.zeros(3)
            q0 = qmat(_sample(rr, 0, True)) if rr else np.eye(3)
            self.segs.append((f0, e, n, accP.copy(), accR.copy(), p0, q0))
            pe = _sample(rt, n, False)[:3] if rt else np.zeros(3)
            qe = qmat(_sample(rr, n, True)) if rr else np.eye(3)
            h0 = _sample(T[(1, 0)], 0, False)[:3] if (1, 0) in T else self.hipref
            he = _sample(T[(1, 0)], n, False)[:3] if (1, 0) in T else self.hipref
            dh = np.array([he[0] - h0[0], 0.0, he[2] - h0[2]])
            accP = accP + accR @ (pe - p0) + accR @ dh
            accR = accR @ qe @ q0.T
            f0 += n
        self.frames = f0

    def __call__(self, t):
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
        p = _sample(rt, f, False)[:3] if rt else np.zeros(3)
        q = qmat(_sample(rr, f, True)) if rr else np.eye(3)
        Rroot = R0 @ q @ q0.T
        Proot = P0 + R0 @ (p - p0)
        for (u, b), ks in T.items():
            if u == 0 and b >= 0:
                L[b] = qmat(_sample(ks, f, True))
        hip = _sample(T[(1, 0)], f, False)[:3] if (1, 0) in T else self.hipref
        h0 = _sample(T[(1, 0)], 0, False)[:3] if (1, 0) in T else self.hipref
        L[0] = Rroot @ L.get(0, np.eye(3))
        root = Proot + Rroot @ np.array([hip[0] - h0[0], hip[1] - self.hipref[1], hip[2] - h0[2]])
        return root, L


class Piece:
    def __init__(self, arm, chains, caps):
        self.arm = arm
        self.mw = arm.matrix_world.copy()
        self.mwi = self.mw.inverted()
        mw3 = np.array(self.mw.to_3x3())
        bones = arm.data.bones
        self.name_of = {}
        self.par = {}
        self.rest = {}
        self.rrest = {}          # Blender rest 3x3 (armature space)
        self.mrest = {}          # Blender rest 4x4
        for b in bones:
            bid = _bid(b.name)
            if bid is None:
                continue
            self.name_of[bid] = b.name
            self.par[bid] = _bid(b.parent.name) if b.parent else None
            self.rest[bid] = to_mhw(self.mw @ b.head_local)          # world, MHW space
            self.mrest[bid] = b.matrix_local.copy()                    # armature space (for basis)
            self.rrest[bid] = mw3 @ np.array(b.matrix_local.to_3x3())  # world rest rotation
        ids = set(self.name_of)
        depth = {}

        def dep(k):
            if k in depth:
                return depth[k]
            p = self.par[k]
            depth[k] = 0 if p is None or p not in ids else dep(p) + 1
            return depth[k]

        self.order = sorted(ids, key=dep)
        self.off = {k: (self.rest[k] - self.rest[self.par[k]]) if self.par[k] in ids else self.rest[k] for k in ids}
        self.chains = []
        for c in chains:
            nid = [_bid(n["bone"]) for n in c["nodes"]]
            if None in nid or self.par.get(nid[0]) not in ids:
                continue
            c = dict(c)
            c["ids"] = nid
            c["restdir"] = [self.rest[nid[j + 1]] - self.rest[nid[j]] for j in range(len(nid) - 1)]
            c["len"] = [float(norm(v)) for v in c["restdir"]]
            c["swing"] = 0.0
            c["hits"] = 0
            self.chains.append(c)
        self.caps = []
        for cp in caps:
            a_id = _bid(cp["bone"])
            if a_id not in ids:
                continue
            A = to_mhw(cp["a"])
            B = to_mhw(cp["b"])
            self.caps.append(dict(a=a_id, oa=A - self.rest[a_id], ob=B - self.rest[a_id],
                                  r=cp["r"] * 100.0, sph=cp["sph"]))
        self.keyed = set()

    # ---- forward kinematics (pp_sim fk)
    def _fk_own(self, root, L, simW=None, hunter=None):
        RW, PW = {}, {}
        for k in self.order:
            if simW is not None and k in simW:
                RW[k], PW[k] = simW[k]
                continue
            if hunter is not None and k in hunter[0]:
                # hunter bone: same motion as the shared hunter skeleton, kept at this piece's own rest spot
                Rc, Pc, rc = hunter[0][k], hunter[1][k], hunter[2][k]
                RW[k] = Rc
                PW[k] = Pc + Rc @ (self.rest[k] - rc)
                continue
            pr = self.par[k]
            if pr is None or pr not in self.rest:
                RW[k] = L.get(k, I3)
                PW[k] = self.rest[k] + root
                continue
            RW[k] = RW[pr] @ L.get(k, I3)
            PW[k] = PW[pr] + RW[pr] @ self.off[k]
        return RW, PW

    def fk(self, root, L, simW=None):
        H = getattr(self, "H", None)
        if H is None or H is self:
            return self._fk_own(root, L, simW)
        RWc, PWc = H._fk_own(root, L)
        hunter = ({k: RWc[k] for k in H.hunter_ids if k in self.rest},
                  {k: PWc[k] for k in H.hunter_ids if k in self.rest},
                  H.rest)
        return self._fk_own(root, L, simW, hunter)

    def read_scene_pose(self):
        """Evaluated pose of every MhBone (chain bones' own keys ignored: rest relative to parent)."""
        RW, PW = {}, {}
        pb = self.arm.pose.bones
        chain_ids = {i for c in self.chains for i in c["ids"][1:]}
        for k in self.order:
            p = pb[self.name_of[k]]
            if k in chain_ids and self.par[k] in RW:
                RW[k] = RW[self.par[k]]
                PW[k] = PW[self.par[k]] + RW[self.par[k]] @ self.off[k]
                continue
            M = self.mw @ p.matrix
            R = np.array(M.to_3x3()) @ np.linalg.inv(self.rrest[k])
            RW[k] = C @ R @ CI
            PW[k] = to_mhw(M.translation)
        return RW, PW

    def chain_world(self, c, RW, PW):
        out = {}
        ids = c["ids"]
        prR = RW[self.par[ids[0]]]
        for j, bid in enumerate(ids):
            if j < len(ids) - 1:
                R = align(prR @ c["restdir"][j], c["pos"][j + 1] - c["pos"][j]) @ prR
            else:
                R = prR
            out[bid] = (R, c["pos"][j].copy())
            prR = R
        return out

    # ---- MHW-space world pose -> Blender basis matrices
    def bl_matrix(self, k, RW, PW):
        R = CI @ RW[k] @ C @ self.rrest[k]
        M = Matrix(R.tolist()).to_4x4()
        M.translation = Vector(to_bl(PW[k]).tolist())
        return self.mwi @ M                                            # back to armature space

    def basis(self, k, RW, PW, cache):
        M = cache.get(k)
        if M is None:
            M = cache[k] = self.bl_matrix(k, RW, PW)
        pr = self.par[k]
        if pr is None or pr not in self.rest:
            return self.mrest[k].inverted() @ M
        Mp = cache.get(pr)
        if Mp is None:
            Mp = cache[pr] = self.bl_matrix(pr, RW, PW)
        rest_rel = self.mrest[pr].inverted() @ self.mrest[k]
        return rest_rel.inverted() @ Mp.inverted() @ M

    def write_action(self, frames, start, tag, keep_motion=True):
        """frames: list of {bone_id: basis Matrix}. Routine -> new tagged action, scene -> add to existing."""
        from bpy_extras import anim_utils
        import bpy

        arm = self.arm
        ad = arm.animation_data or arm.animation_data_create()
        if keep_motion or ad.action is None:
            act = bpy.data.actions.new(f"{tag}_{arm.name}")
            act[tag] = 1
            slot = act.slots.new(id_type="OBJECT", name=arm.name)
            ad.action = act
            ad.action_slot = slot
        else:
            act, slot = ad.action, ad.action_slot
        cb = anim_utils.action_ensure_channelbag_for_slot(act, slot)
        keyed = sorted({k for fr in frames for k in fr})
        n = len(frames)
        for k in keyed:
            name = self.name_of[k]
            pbone = arm.pose.bones[name]
            pbone.rotation_mode = "QUATERNION"
            q_prev = None
            rot = np.zeros((n, 4))
            loc = np.zeros((n, 3))
            for i, fr in enumerate(frames):
                M = fr.get(k, Matrix.Identity(4))
                q = M.to_quaternion()
                if q_prev is not None and q.dot(q_prev) < 0:
                    q.negate()
                q_prev = q
                rot[i] = (q.w, q.x, q.y, q.z)
                loc[i] = M.translation
            for path, data, cnt in (("rotation_quaternion", rot, 4), ("location", loc, 3)):
                dp = f'pose.bones["{name}"].{path}'
                for idx in range(cnt):
                    old = cb.fcurves.find(dp, index=idx)
                    if old:
                        cb.fcurves.remove(old)
                    fc = cb.fcurves.new(dp, index=idx)
                    fc.group = cb.groups.get(name) or cb.groups.new(name)
                    fc.keyframe_points.add(n)
                    co = np.empty(n * 2)
                    co[0::2] = np.arange(n) + start
                    co[1::2] = data[:, idx]
                    fc.keyframe_points.foreach_set("co", co)
                    for kp in fc.keyframe_points:
                        kp.interpolation = "LINEAR"
                    fc.update()


HUNTER_MAX = 247          # MhBone_000..246 = the hunter skeleton that the game animates


def share_skeleton(pieces):
    """Every armour piece carries its own copy of the hunter bones, sometimes at slightly different rest
    spots, and a helm or arm piece misses the spine and pelvis above it. Drive all hunter bones from one
    shared skeleton (the piece holding the most of them) so the head and arms follow the body exactly."""
    if not pieces:
        return
    H = max(pieces, key=lambda q: sum(1 for k in q.rest if k < HUNTER_MAX))
    H.hunter_ids = {k for k in H.rest if k < HUNTER_MAX}
    for p in pieces:
        p.H = H


def _bid(name):
    if name and name.startswith("MhBone_"):
        try:
            return int(name[7:])
        except ValueError:
            return None
    return None


def simulate(pieces, nframes, knobs, scene_pose=None, routine=True, progress=None, pose_fn=None, follow_fix=True):
    pose_fn = pose_fn or routine_pose
    KD, KG, KF, KP = knobs["KD"], knobs["KG"], knobs["KF"], knobs["KP"]
    out = {p.arm.name: [] for p in pieces}

    def pose_at(f, t):
        if routine:
            root, L = pose_fn(t)
            return {p.arm.name: p.fk(root, L) for p in pieces}, L
        sp = scene_pose(f)
        return sp, None

    poses, L0 = pose_at(0, 0.0)
    for p in pieces:
        RW, PW = poses[p.arm.name]
        for c in p.chains:
            c["pos"] = np.array([PW[i] for i in c["ids"]])
            c["prev"] = c["pos"].copy()
        p.prevRW, p.prevPW = RW, PW

    for f in range(nframes + 1):
        t = f / FPS
        if progress is not None:
            progress(f, nframes)
        poses_f, Lf = pose_at(f, t)
        for s in range(SUB):
            if routine:
                root, L = pose_fn(t + s / (FPS * SUB))
            for p in pieces:
                RW, PW = p.fk(root, L) if routine else poses_f[p.arm.name]
                if p.caps:
                    CA = np.array([PW[cp["a"]] + RW[cp["a"]] @ cp["oa"] for cp in p.caps])
                    CB = np.array([PW[cp["a"]] + RW[cp["a"]] @ (cp["oa"] if cp["sph"] else cp["ob"]) for cp in p.caps])
                    CAB = CB - CA
                    CL2 = np.maximum((CAB * CAB).sum(1), 1e-12)
                    CR = np.array([cp["r"] for cp in p.caps])
                for c in p.chains:
                    ids = c["ids"]
                    anc = p.par[ids[0]]
                    Rn, Pn = RW[anc], PW[anc]
                    Rp, Pp = p.prevRW[anc], p.prevPW[anc]
                    pos, prev = c["pos"], c["prev"]
                    pos[0] = PW[ids[0]]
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
                        # follow carries the joint with the body; pp_sim.py also stored that carry as speed,
                        # which pushes chains forward in runs. follow_fix keeps the carry out of the speed.
                        prev[j] = pos[j] + sh if follow_fix else pos[j].copy()
                        pos[j] = new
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
                            if p.caps:
                                rr_n = 0.5 * c["nodes"][j + 1]["rad"]
                                for _pass in range(2):
                                    pt = pos[j + 1]
                                    tt = np.clip(((pt - CA) * CAB).sum(1) / CL2, 0.0, 1.0)
                                    Q = CA + CAB * tt[:, None]
                                    D = np.linalg.norm(pt - Q, axis=1)
                                    pen = (CR + rr_n) - D
                                    i = int(np.argmax(pen))
                                    if pen[i] <= 0 or D[i] < 1e-6:
                                        break
                                    pos[j + 1] = Q[i] + (pt - Q[i]) * ((CR[i] + rr_n) / D[i])
                                    c["hits"] += 1
                            prR = align(prR @ c["restdir"][j], pos[j + 1] - pos[j]) @ prR
                p.prevRW, p.prevPW = RW, PW

        # frame output
        for p in pieces:
            RW, PW = p.fk(*pose_fn(t)) if routine else poses_f[p.arm.name]
            simW = {}
            for c in p.chains:
                simW.update(p.chain_world(c, RW, PW))
                ids = c["ids"]
                a_v = sum(c["restdir"], np.zeros(3))
                a_v = RW[p.par[ids[0]]] @ a_v
                b_v = c["pos"][-1] - c["pos"][0]
                ang = math.degrees(math.acos(max(-1.0, min(1.0, float(a_v @ b_v) / (norm(a_v) * norm(b_v) + 1e-9)))))
                c["swing"] = max(c["swing"], ang)
            RW2, PW2 = p.fk(*pose_fn(t), simW=simW) if routine else (dict(RW, **{k: v[0] for k, v in simW.items()}),
                                                                           dict(PW, **{k: v[1] for k, v in simW.items()}))
            keyed = set(simW)
            if routine:
                keyed |= set(k for k in Lf if k in p.rest) | {k for k in p.order if p.par[k] not in p.rest}
            cache = {}
            out[p.arm.name].append({k: p.basis(k, RW2, PW2, cache) for k in keyed})
    return out


def report_text(pieces, top=16):
    """Short lines (the sidebar is narrow): piece, chain number, peak swing, collider pushes."""
    rows = []
    for p in pieces:
        piece = p.arm.name.split(" ")[0]
        piece = piece[2:] if piece[:2] in ("f_", "m_") else piece
        piece = "".join(ch for ch in piece.split("_")[0] if ch.isalpha()) or piece
        for c in p.chains:
            num = c["name"].split(" - ")[0].replace("CTC_CHAIN_", "ch")
            rows.append((piece[:5], num, c["swing"], c["hits"]))
    rows.sort(key=lambda r: -r[2])
    out = [f"{len(rows)} chains, most swing first"]
    for piece, ch, sw, hits in rows[:top]:
        out.append(f"{piece} {ch}: {sw:.0f} deg, {hits} pushes")
    return "\n".join(out)
