"""Scene readers for the MHW Physics Preview add-on.

Reads the objects MHW Model Editor really creates:

* CTC chains: ``~TYPE == "MHW_CTC_CHAIN"`` curve objects with a child chain of
  ``~TYPE == "MHW_CTC_NODE"`` empties.  Each node has a Copy Location constraint
  to its ``MhBone_###`` bone; values live in the ``mhw_ctc_chain`` /
  ``mhw_ctc_node`` property groups.
* CCL colliders: ``~TYPE == "MHW_CCL_SPHERE"`` objects and
  ``~TYPE == "MHW_CCL_CAPSULE"`` roots with ``MHW_CCL_CAPSULE_START`` /
  ``MHW_CCL_CAPSULE_END`` children.  Each endpoint has a Child Of constraint to
  its bone; values live in the ``mhw_ccl_collision`` property group.

Colliders are returned as the add-on's cap dicts in Blender world REST
coordinates (metres), with the bone of each endpoint:

    {"bone": start_bone_name, "bone_b": end_bone_name,
     "a": Vector(start_rest_world), "b": Vector(end_rest_world),
     "r": radius_metres, "sph": bool, "name": object_name}

``solver.Piece`` converts ``a`` relative to the rest position of ``bone`` and
``b`` relative to the rest position of ``bone_b`` (the real CCL layout: StartPos
is relative to the StartID bone, EndPos to the EndID bone).

Legacy mesh colliders (``CCL_<part>_<Capsule|Sphere>_<n>_B<id>``) are only read
when no ``~TYPE`` CCL object belongs to the armature and the armature name gives
a known piece (``[fm]_<part><NNN>_<NNNN>``).
"""
from __future__ import annotations

import math
import re

from mathutils import Vector

from . import mhw_ctc_core as core

BONE_RE = re.compile(r"MhBone_(\d+)$")
# Real MHW Model Editor armature object names are like "f_mesh Armature_body",
# "f_mesh Armature_arm" (data "f_mesh Armature_arm"), "f_helm Armature".
# Token boundaries keep "Armature" from matching "arm".
PIECE_WORDS = ("helm", "body", "arm", "wst", "leg")
PIECE_TOKEN_RE = re.compile(r"(?:^|[^a-z])(helm|body|arm|wst|leg)(?:$|[^a-z])")
CHAIN_NAME_RE = re.compile(r"CTC_CHAIN_(\d+)")
MESH_CCL_RE = re.compile(r"^CCL_([a-z]+)_(Capsule|Sphere)_\d+_B(\d+)")

_MISSING = object()


def bone_id(name):
    m = BONE_RE.match(name or "")
    return int(m.group(1)) if m else None


def mhw_armatures(scene):
    """Armature objects that have at least one ``MhBone_###`` bone."""
    return [
        o
        for o in scene.objects
        if o.type == "ARMATURE" and any(bone_id(b.name) is not None for b in o.data.bones)
    ]


def count_mh_bones(arm):
    return sum(1 for b in arm.data.bones if bone_id(b.name) is not None)


def known_piece_token(*names):
    """Return the first whole-word piece token (helm/body/arm/wst/leg) found in ``names``, else None."""
    for n in names:
        if not n:
            continue
        m = PIECE_TOKEN_RE.search(str(n).lower())
        if m:
            return m.group(1)
    return None


def piece_from_armature(arm):
    """Report piece label for an armature.

    Looks for a whole-word piece token in the armature OBJECT name and its DATA
    name (real Model Editor names: ``f_mesh Armature_body`` -> ``body``,
    ``f_mesh Armature_arm`` -> ``arm``, ``f_helm Armature`` -> ``helm``,
    ``f_body026_0000`` -> ``body``); falls back to the cleaned armature name.
    """
    data = getattr(arm, "data", None)
    data_name = getattr(data, "name", "") if data is not None else ""
    tok = known_piece_token(arm.name, data_name)
    if tok:
        return tok
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(arm.name or "").lower()).strip("_")
    return cleaned or "piece"


def add_warning(warnings, code, message):
    """Append a ``{"code", "message"}`` warning; identical entries are kept once."""
    if warnings is None:
        return
    w = core.warning(code, message)
    if w not in warnings:
        warnings.append(w)


def _section(obj, name):
    """Property group ``name`` on ``obj`` (or an ID-property dict of that name).

    Raises a clear ValueError when the property group is missing (for example
    when the MHW Model Editor add-on is not enabled).
    """
    sec = getattr(obj, name, None)
    if sec is None:
        try:
            sec = obj[name]
        except (KeyError, TypeError):
            sec = None
    if sec is None:
        raise ValueError(
            f"Object '{obj.name}' has no property group '{name}'. "
            "Enable the MHW Model Editor add-on (it defines the MHW CTC/CCL properties) first."
        )
    return sec


def _field(sec, key, default=_MISSING):
    try:
        return getattr(sec, key)
    except (AttributeError, KeyError):
        pass
    try:
        return sec[key]
    except (KeyError, TypeError, IndexError, AttributeError):
        pass
    if default is _MISSING:
        raise ValueError(f"Property '{key}' is missing on '{getattr(sec, 'name', sec)}'")
    return default


# --------------------------------------------------------------------------- CTC chains
def read_chains(scene, warnings=None):
    """Return ``{armature_name: [chain dict, ...]}`` from MHW Model Editor CTC objects.

    Chain dicts carry the fields the shared core needs: ``ids`` is filled later
    by ``solver.Piece`` from ``nodes[*]["bone"]``; here we supply ``nodes``
    (``typ``, ``lim``, ``oval``, ``rad``), ``g`` (cm/s^2), ``d``, ``f``, ``p``,
    ``index``, ``label`` and ``name``.

    MHW Model Editor numbers ``CTC_CHAIN_<n>`` objects GLOBALLY across pieces
    (body 0..48, arm 49..77, leg 78..96), while the CLI labels chains by their
    position inside the piece's own ``.ctc``.  So chains are grouped per
    armature, sorted by that numeric suffix when present (else scene order) and
    numbered by their 0-based ORDINAL within the armature: ``index`` is the
    ordinal, ``label`` is ``ch<ordinal>`` (matching ``pp_sim.py`` keys), and the
    object name stays in ``name``.  The returned list is in that same order.
    """
    pending = {}
    seq = 0
    for ch in scene.objects:
        if ch.get("~TYPE") != "MHW_CTC_CHAIN":
            continue
        p = _section(ch, "mhw_ctc_chain")
        nodes = []
        cur = [c for c in ch.children if c.get("~TYPE") == "MHW_CTC_NODE"]
        arm = None
        while cur:
            n = cur[0]
            con = None
            for c in n.constraints:
                if c.type in ("COPY_LOCATION", "CHILD_OF") and getattr(c, "target", None) is not None:
                    con = c
                    break
            if con is None:
                break
            tgt = con.target
            sub = getattr(con, "subtarget", "")
            if getattr(tgt, "type", None) != "ARMATURE" or not sub:
                break
            if arm is None:
                arm = tgt
            elif arm != tgt:
                break
            np_ = _section(n, "mhw_ctc_node")
            rad = float(_field(np_, "BoneColRadius", 0.0))
            lim = float(_field(np_, "AngleLimitRadius", math.pi / 4.0))
            typ = int(str(_field(np_, "AngleMode", "1")))
            # FIX B5: oval ratio (WidthRate) was hardcoded to 1.0 in v1.
            try:
                oval = float(_field(np_, "WidthRate"))
            except (ValueError, TypeError):
                oval = 1.0
                add_warning(
                    warnings,
                    "OVAL_RATIO_MISSING",
                    f"Node '{n.name}' has no WidthRate; oval ratio treated as 1.0.",
                )
            nodes.append(dict(bone=sub, rad=rad, lim=lim, typ=typ, oval=oval))
            cur = [c for c in n.children if c.get("~TYPE") == "MHW_CTC_NODE"]
        if arm is None or len(nodes) < 2:
            continue
        if any(nd["bone"] not in arm.data.bones for nd in nodes):
            continue
        # MHW Model Editor stores Gravity = .ctc gravity (cm/s^2) / 100; the core wants cm/s^2.
        try:
            g = float(_field(p, "Gravity")[1]) * 100.0
        except (TypeError, IndexError, ValueError):
            g = -980.0
        d = float(_field(p, "Damping", 0.0))
        f = float(_field(p, "TransForceCoef", 1.0))
        pp = float(_field(p, "SpringCoef", 0.01))

        # Core-ready geometry (solver.Piece recomputes the same from the armature rest pose).
        ids = [int(bone_id(nd["bone"])) for nd in nodes]
        rest = {
            nd["bone"]: core.to_mhw(arm.matrix_world @ arm.data.bones[nd["bone"]].head_local)
            for nd in nodes
        }
        restdir = [rest[nodes[j + 1]["bone"]] - rest[nodes[j]["bone"]] for j in range(len(nodes) - 1)]
        lens = [float(core.norm(v)) for v in restdir]
        m = CHAIN_NAME_RE.search(ch.name or "")
        num = int(m.group(1)) if m else None
        entry = dict(
            name=ch.name,
            g=g,
            d=d,
            f=f,
            p=pp,
            nodes=nodes,
            ids=ids,
            restdir=restdir,
            len=lens,
            armature=arm.name,
        )
        pending.setdefault(arm.name, []).append((num, seq, entry))
        seq += 1

    out = {}
    for arm_name, items in pending.items():
        # Named chains first by their numeric suffix (stable: duplicates keep scene order),
        # unnamed chains afterwards in scene order.
        items.sort(key=lambda it: (it[0] is None, it[0] if it[0] is not None else 0, it[1]))
        chains = []
        for ordinal, (_num, _seq, entry) in enumerate(items):
            entry["index"] = ordinal
            entry["label"] = f"ch{ordinal}"
            chains.append(entry)
        out[arm_name] = chains
    return out


# --------------------------------------------------------------------------- CCL colliders
def _constraint_bone(obj, arm):
    """Subtarget of the bone constraint on ``obj`` that targets ``arm`` (else None)."""
    # Prefer the constraint MHW Model Editor names "BoneName".
    for c in obj.constraints:
        if getattr(c, "name", "") == "BoneName" and getattr(c, "target", None) == arm:
            sub = getattr(c, "subtarget", "")
            if sub and sub in arm.data.bones:
                return sub
    for c in obj.constraints:
        if c.type in ("CHILD_OF", "COPY_LOCATION") and getattr(c, "target", None) == arm:
            sub = getattr(c, "subtarget", "")
            if sub and sub in arm.data.bones:
                return sub
    return None


def _depsgraph(scene):
    try:
        vl = bpy.context.view_layer
        if vl is not None and vl.scene == scene:
            vl.update()
            return bpy.context.evaluated_depsgraph_get()
    except Exception:
        pass
    try:
        for vl in scene.view_layers:
            vl.update()
    except Exception:
        pass
    try:
        return bpy.context.evaluated_depsgraph_get()
    except Exception:
        return None


def _rest_world(obj, bname, arm, dg):
    """Rest world position (Blender metres) of a constraint-placed object relative to its bone.

    ``cap_rest_world = rest_bone_world @ (pose_bone_world^-1 @ cap_world_now)``
    so it is the same no matter how the armature is currently posed or moved.
    At the rest pose it equals the evaluated object world position.
    """
    eo = obj.evaluated_get(dg) if dg is not None else None
    world = (eo.matrix_world if eo is not None else obj.matrix_world).translation.copy()
    arm_e = arm.evaluated_get(dg) if dg is not None else arm
    arm_mw = arm_e.matrix_world.copy()
    pb = arm_e.pose.bones.get(bname)
    db = arm_e.data.bones.get(bname)
    if pb is None or db is None:
        return None, world
    pose_bw = arm_mw @ pb.matrix
    rest_bw = arm_mw @ db.matrix_local
    local = pose_bw.inverted() @ world
    return rest_bw @ local, world


def _ccl_section(obj):
    sec = getattr(obj, "mhw_ccl_collision", None)
    if sec is None:
        try:
            sec = obj["mhw_ccl_collision"]
        except (KeyError, TypeError):
            sec = None
    return sec


def _radius_m(objs, dg):
    """Radius in metres from ``mhw_ccl_collision.ColRadius`` (cm), else object world scale."""
    for o in objs:
        if o is None:
            continue
        sec = _ccl_section(o)
        if sec is None:
            continue
        try:
            r_cm = float(_field(sec, "ColRadius", 0.0))
        except (TypeError, ValueError):
            r_cm = 0.0
        if r_cm > 0.0:
            return r_cm * 0.01
    for o in objs:
        if o is None:
            continue
        eo = o.evaluated_get(dg) if dg is not None else None
        mw = eo.matrix_world if eo is not None else o.matrix_world
        s = abs(float(mw.to_scale().x))
        if s > 0.0:
            return s
    return 0.0


def _legacy_mesh_caps(scene, arm, part, warnings):
    """Old mesh-named colliders (``CCL_<part>_<Capsule|Sphere>_<n>_B<id>``), same part only."""
    import numpy as np

    caps = []
    for o in scene.objects:
        if o.type != "MESH":
            continue
        mm = MESH_CCL_RE.match(o.name)
        if not mm or mm.group(1) != part:
            continue
        bname = f"MhBone_{int(mm.group(3)):03d}"
        if bname not in arm.data.bones:
            continue
        mw = o.matrix_world
        V = np.array([tuple(mw @ v.co) for v in o.data.vertices], float)
        if len(V) < 4:
            continue
        ctr = V.mean(0)
        if mm.group(2) == "Sphere":
            r = float(np.linalg.norm(V - ctr, axis=1).max())
            a = b = Vector(ctr.tolist())
        else:
            w, ev = np.linalg.eigh(np.cov((V - ctr).T))
            axis = ev[:, int(np.argmax(w))]
            t = (V - ctr) @ axis
            perp = np.linalg.norm((V - ctr) - np.outer(t, axis), axis=1)
            r = float(np.percentile(perp, 95))
            half = max(0.0, 0.5 * (t.max() - t.min()) - r)
            a = Vector((ctr - axis * half).tolist())
            b = Vector((ctr + axis * half).tolist())
        caps.append(
            dict(
                bone=bname,
                bone_b=bname,
                a=Vector(a),
                b=Vector(b),
                r=r,
                sph=(mm.group(2) == "Sphere"),
                name=o.name,
            )
        )
    if caps:
        add_warning(
            warnings,
            "COLLIDER_MESH_FALLBACK",
            "Some colliders came from legacy CCL_<part>_<Capsule|Sphere>_<n>_B<id> mesh names, "
            "not from MHW Model Editor CCL objects.",
        )
    return caps


def read_colliders(scene, arm, part, warnings):
    """Collider cap dicts (world rest metres + bone names) for one armature piece.

    Primary source: ``~TYPE`` CCL objects whose bone constraint targets ``arm``.
    Fallback: legacy ``CCL_<part>_...`` meshes only when the armature name gives
    the same known piece and no primary CCL object belongs to the armature.
    """
    objects = list(scene.objects)
    caps = []
    primary_found = False
    dg = None
    for o in objects:
        t = o.get("~TYPE")
        if t == "MHW_CCL_SPHERE":
            bname = _constraint_bone(o, arm)
            if bname is None:
                continue
            primary_found = True
            if dg is None:
                dg = _depsgraph(scene)
            pos, _world = _rest_world(o, bname, arm, dg)
            if pos is None:
                continue
            r = _radius_m((o,), dg)
            caps.append(
                dict(
                    bone=bname,
                    bone_b=bname,
                    a=Vector(pos),
                    b=Vector(pos),
                    r=r,
                    sph=True,
                    name=o.name,
                )
            )
        elif t == "MHW_CCL_CAPSULE":
            start = end = None
            for ch in o.children:
                ct = ch.get("~TYPE")
                if ct == "MHW_CCL_CAPSULE_START" and start is None:
                    start = ch
                elif ct == "MHW_CCL_CAPSULE_END" and end is None:
                    end = ch
            if start is None or end is None:
                continue
            bs = _constraint_bone(start, arm)
            be = _constraint_bone(end, arm)
            if bs is None and be is None:
                continue
            primary_found = True
            if bs is None or be is None:
                continue
            if dg is None:
                dg = _depsgraph(scene)
            ps, _w1 = _rest_world(start, bs, arm, dg)
            pe, _w2 = _rest_world(end, be, arm, dg)
            if ps is None or pe is None:
                continue
            r = _radius_m((o, start, end), dg)
            caps.append(
                dict(
                    bone=bs,
                    bone_b=be,
                    a=Vector(ps),
                    b=Vector(pe),
                    r=r,
                    sph=False,
                    name=o.name,
                )
            )
    if primary_found:
        return caps

    if part not in PIECE_WORDS:
        add_warning(
            warnings,
            "COLLIDER_PIECE_UNKNOWN",
            f"Armature '{arm.name}' does not name a known piece (helm/body/arm/wst/leg); "
            "legacy CCL_<part>_... mesh colliders skipped for it.",
        )
        return []
    return _legacy_mesh_caps(scene, arm, part, warnings)
