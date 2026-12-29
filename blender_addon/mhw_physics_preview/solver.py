"""Blender side of the shared chain solver (``mhw_ctc_core``).

Everything here is about the armature <-> core bridge:

* ``Piece`` implements the core's piece interface (``part``, ``key``, ``chains``,
  ``caps``, ``par``, ``rest``, ``order``, ``fk``, ``chain_world``) on a Blender
  armature whose bones are named ``MhBone_###``.
* ``share_skeleton`` drives every piece's hunter bones from the piece with the
  most hunter bones.
* ``write_action`` bakes per-frame Blender pose-bone basis matrices into a
  tagged action (routine/real) or into a tagged COPY of the existing action
  (scene animation).

All solver maths itself lives in ``mhw_ctc_core`` (MHW space: centimetres, Y up,
character faces +Z, 60 fps with 2 substeps); Blender world space is metres,
Z up, character faces -Y, converted with ``core.C`` / ``core.CI``.
"""
from __future__ import annotations

import numpy as np
from mathutils import Matrix, Vector

import bpy

from . import mhw_ctc_core as core

ACTION_TAG = "MHWPhysPreview"
HUNTER_MAX = 247          # MhBone_000..246 = the hunter skeleton the game animates


def _bid(name):
    if name and name.startswith("MhBone_"):
        try:
            return int(name[7:])
        except ValueError:
            return None
    return None


class Piece:
    """One armature piece (body, helm, arm, ...) seen by ``mhw_ctc_core.simulate``."""

    def __init__(self, arm, chains, cap_dicts=None, part=None):
        self.arm = arm
        self.key = arm.name
        self.part = part or arm.name
        self.mw = arm.matrix_world.copy()
        self.mwi = self.mw.inverted()
        mw3 = np.array(self.mw.to_3x3(), float)
        bones = arm.data.bones
        self.name_of = {}
        self.par = {}
        self.rest = {}           # bone head, world, MHW cm
        self.rrest = {}          # world rest rotation 3x3 (Blender axes)
        self.mrest = {}          # armature space rest 4x4
        for b in bones:
            bid = _bid(b.name)
            if bid is None:
                continue
            self.name_of[bid] = b.name
            self.par[bid] = _bid(b.parent.name) if b.parent else None
            self.rest[bid] = core.to_mhw(self.mw @ b.head_local)
            self.mrest[bid] = b.matrix_local.copy()
            self.rrest[bid] = mw3 @ np.array(b.matrix_local.to_3x3(), float)
        ids = set(self.name_of)
        depth = {}

        def dep(k):
            if k in depth:
                return depth[k]
            p = self.par[k]
            depth[k] = 0 if p is None or p not in ids else dep(p) + 1
            return depth[k]

        self.order = sorted(ids, key=dep)
        self.off = {
            k: (self.rest[k] - self.rest[self.par[k]]) if self.par[k] in ids else self.rest[k]
            for k in ids
        }

        self.chains = []
        for ci, c0 in enumerate(chains or []):
            c = dict(c0)
            if "nodes" not in c or not c["nodes"]:
                continue
            nid = [_bid(n.get("bone", "")) for n in c["nodes"]]
            if None in nid or nid[0] not in ids or self.par.get(nid[0]) not in ids:
                continue
            c["ids"] = nid
            c["restdir"] = [self.rest[nid[j + 1]] - self.rest[nid[j]] for j in range(len(nid) - 1)]
            c["len"] = [float(core.norm(v)) for v in c["restdir"]]
            c["nodes"] = [dict(n) for n in c["nodes"]]
            for nd in c["nodes"]:
                nd.setdefault("typ", 1)
                nd.setdefault("oval", 1.0)
                nd.setdefault("rad", 0.0)
            if "index" not in c:
                c["index"] = ci
            c.setdefault("label", f"ch{c['index']}")
            c.setdefault("name", c["label"])
            self.chains.append(c)

        # Caps: core wants oa relative to the rest position of bone a and ob
        # relative to the rest position of bone b (FIX B23; v1 used bone a for both).
        self.caps = []
        for cp in cap_dicts or []:
            a_id = _bid(cp.get("bone", ""))
            if a_id not in ids:
                continue
            b_id = _bid(cp.get("bone_b") or cp.get("bone", ""))
            if b_id not in ids:
                if cp.get("sph"):
                    b_id = a_id
                else:
                    continue
            A = core.to_mhw(cp["a"])
            B = core.to_mhw(cp["b"])
            sph = bool(cp.get("sph"))
            self.caps.append(
                dict(
                    a=a_id,
                    b=b_id,
                    oa=A - self.rest[a_id],
                    ob=(A - self.rest[a_id]) if sph else (B - self.rest[b_id]),
                    r=float(cp["r"]) * 100.0,
                    sph=sph,
                )
            )
        self.keyed = set()

    # ---- forward kinematics (same maths as pp_sim.py fk)
    def _fk_own(self, root, L, simW=None, hunter=None):
        RW, PW = {}, {}
        for k in self.order:
            if simW is not None and k in simW:
                RW[k], PW[k] = simW[k]
                continue
            if hunter is not None and k in hunter[0]:
                # hunter bone: same motion as the shared hunter skeleton, at this piece's own rest spot
                Rc, Pc, rc = hunter[0][k], hunter[1][k], hunter[2][k]
                RW[k] = Rc
                PW[k] = Pc + Rc @ (self.rest[k] - rc)
                continue
            pr = self.par[k]
            if pr is None or pr not in self.rest:
                RW[k] = L.get(k, core.I3)
                PW[k] = self.rest[k] + root
                continue
            RW[k] = RW[pr] @ L.get(k, core.I3)
            PW[k] = PW[pr] + RW[pr] @ self.off[k]
        return RW, PW

    def fk(self, root, L, simW=None):
        H = getattr(self, "H", None)
        if H is None or H is self:
            return self._fk_own(root, L, simW)
        RWc, PWc = H._fk_own(root, L)
        hunter = (
            {k: RWc[k] for k in H.hunter_ids if k in self.rest},
            {k: PWc[k] for k in H.hunter_ids if k in self.rest},
            H.rest,
        )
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
            R = np.array(M.to_3x3(), float) @ np.linalg.inv(self.rrest[k])
            RW[k] = core.C @ R @ core.CI
            PW[k] = core.to_mhw(M.translation)
        return RW, PW

    def chain_world(self, c, RW, PW):
        out = {}
        ids = c["ids"]
        prR = RW[self.par[ids[0]]]
        for j, bid in enumerate(ids):
            if j < len(ids) - 1:
                R = core.align(prR @ c["restdir"][j], c["pos"][j + 1] - c["pos"][j]) @ prR
            else:
                R = prR
            out[bid] = (R, c["pos"][j].copy())
            prR = R
        return out

    # ---- MHW-space world pose -> Blender basis matrices
    def bl_matrix(self, k, RW, PW):
        R = core.CI @ RW[k] @ core.C @ self.rrest[k]
        M = Matrix(np.asarray(R, float).tolist()).to_4x4()
        M.translation = Vector(core.to_bl(PW[k]).tolist())
        return self.mwi @ M                                    # back to armature space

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
        """Write per-frame ``{bone_id: basis Matrix}`` to a tagged action; returns the action.

        ``keep_motion=True`` (add-on routine / real motions): always a new tagged action
        named ``<tag>_<armature>``.

        ``keep_motion=False`` (scene animation): if the armature already plays an action, key
        into a tagged COPY of it so the user's action is never modified; never write into a
        non-tagged action.  Falls back to a new tagged action when there is no action.
        """
        from bpy_extras import anim_utils

        arm = self.arm
        ad = arm.animation_data or arm.animation_data_create()
        if keep_motion:
            act = bpy.data.actions.new(f"{tag}_{arm.name}")
            act[tag] = 1
            slot = act.slots.new(id_type="OBJECT", name=arm.name)
            ad.action = act
            ad.action_slot = slot
        else:
            orig = ad.action
            if orig is not None and not orig.get(tag):
                act = orig.copy()
                act.name = f"{tag}_{arm.name}"
                act[tag] = 1
                ad.action = act
                if ad.action_slot is None:
                    slots = list(act.slots)
                    slot = slots[0] if slots else act.slots.new(id_type="OBJECT", name=arm.name)
                    ad.action_slot = slot
                else:
                    slot = ad.action_slot
            elif orig is not None:
                act = orig
                slot = ad.action_slot
                if slot is None:
                    slots = list(act.slots)
                    slot = slots[0] if slots else act.slots.new(id_type="OBJECT", name=arm.name)
                    ad.action_slot = slot
            else:
                act = bpy.data.actions.new(f"{tag}_{arm.name}")
                act[tag] = 1
                slot = act.slots.new(id_type="OBJECT", name=arm.name)
                ad.action = act
                ad.action_slot = slot
        # Blender 4.4/4.5: action_get_channelbag_for_slot + _ensure_channelbag_exists;
        # Blender 5.x: action_ensure_channelbag_for_slot.
        if hasattr(anim_utils, "action_ensure_channelbag_for_slot"):
            cb = anim_utils.action_ensure_channelbag_for_slot(act, slot)
        else:
            cb = anim_utils.action_get_channelbag_for_slot(act, slot)
            if cb is None:
                anim_utils._ensure_channelbag_exists(act, slot)
                cb = anim_utils.action_get_channelbag_for_slot(act, slot)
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
        return act


def share_skeleton(pieces):
    """Drive all hunter bones from the piece holding the most of them.

    Every armour piece carries its own copy of the hunter bones, sometimes at
    slightly different rest spots, and a helm or arm piece misses the spine and
    pelvis above it.  The piece with the most hunter bones becomes the shared
    skeleton so the head and arms follow the body exactly.
    """
    if not pieces:
        return
    H = max(pieces, key=lambda q: sum(1 for k in q.rest if k < HUNTER_MAX))
    H.hunter_ids = {k for k in H.rest if k < HUNTER_MAX}
    for p in pieces:
        p.H = H


def keyed_bones(pieces, pose_fn, routine, nframes):
    """Bone ids to keyframe per piece (routine/real: chains + roots + animated hunter bones;
    scene animation: chain bones only, the copied action keeps the rest)."""
    chain_ids = {p.key: {i for c in p.chains for i in c["ids"]} for p in pieces}
    if not routine:
        return {p.key: set(chain_ids[p.key]) for p in pieces}
    L_ids = set()
    if hasattr(pose_fn, "tr") and hasattr(pose_fn, "segs"):
        # RealMotion: every usage-0 bone track in the clips of the sequence.
        for seg in getattr(pose_fn, "segs", []):
            e = seg[1]
            for (u, b) in getattr(pose_fn, "tr", {}).get(e, {}):
                if u == 0 and b >= 0:
                    L_ids.add(int(b))
        try:
            L_ids |= {int(k) for k in pose_fn(0.0)[1].keys()}
        except Exception:
            pass
    else:
        # Procedural routine: sample L on a 0.25 s grid over the whole run.
        t = 0.0
        t_end = max(0, int(nframes)) / float(core.FPS)
        try:
            while t <= t_end + 1e-9:
                L_ids |= {int(k) for k in pose_fn(t)[1].keys()}
                t += 0.25
            L_ids |= {int(k) for k in pose_fn(0.0)[1].keys()}
        except Exception:
            pass
    out = {}
    for p in pieces:
        roots = {k for k in p.order if p.par[k] not in p.rest}
        keyed = set(chain_ids[p.key]) | roots
        keyed |= {k for k in L_ids if k in p.rest}
        out[p.key] = keyed
    return out


def remove_tagged_actions(arm, tag=ACTION_TAG):
    """Remove preview-tagged actions belonging to ``arm`` (active first, then orphaned copies)."""
    import re

    ad = arm.animation_data
    if ad is not None and ad.action is not None and ad.action.get(tag):
        act = ad.action
        try:
            ad.action = None
        except Exception:
            pass
        try:
            bpy.data.actions.remove(act)
        except Exception:
            pass
    pat = re.compile(r"^" + re.escape(tag) + r"_" + re.escape(arm.name) + r"(\.\d+)?$")
    for act in list(bpy.data.actions):
        if act.get(tag) and pat.match(act.name) and act.users == 0:
            try:
                bpy.data.actions.remove(act)
            except Exception:
                pass
