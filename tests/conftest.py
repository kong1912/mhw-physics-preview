"""Shared synthetic fixtures for the physics_preview_repo test suite.

Everything here is synthetic: hunter-ish bone ids / rest positions and tiny
in-memory pieces. No game assets or real Capcom data are ever read.
"""
from __future__ import annotations

import json
import math
import pathlib
import struct
import sys
import zipfile

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
ADDON_DIR = ROOT / "blender_addon" / "mhw_physics_preview"
for _p in (str(ROOT), str(ADDON_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import mhw_ctc_core as core  # noqa: E402

# Hunter-ish skeleton (cm, Y up, faces +Z). Bone ids match the add-on / pp_sim
# conventions: 0..4 spine, 6..8 / 10..12 arms (+X / -X), 13..16 / 18..20 legs,
# 30..33 the synthetic chain with 30's parent = 3.
REST = {
    0: (0.0, 0.0, 0.0),
    1: (0.0, 18.0, 0.0),
    2: (0.0, 30.0, 0.0),
    3: (0.0, 42.0, 0.0),
    4: (0.0, 52.0, 0.0),
    6: (12.0, 40.0, 0.0),
    7: (26.0, 38.0, 0.0),
    8: (38.0, 36.0, 0.0),
    10: (-12.0, 40.0, 0.0),
    11: (-26.0, 38.0, 0.0),
    12: (-38.0, 36.0, 0.0),
    13: (0.0, -2.0, 0.0),
    14: (10.0, -2.0, 0.0),
    15: (10.0, -40.0, 0.0),
    16: (10.0, -80.0, 0.0),
    18: (-10.0, -2.0, 0.0),
    19: (-10.0, -40.0, 0.0),
    20: (-10.0, -80.0, 0.0),
    30: (0.0, 52.0, 8.0),
    31: (0.0, 44.0, 12.0),
    32: (0.0, 36.0, 14.0),
    33: (0.0, 28.0, 15.0),
}

PAR = {
    0: None,
    1: 0,
    2: 1,
    3: 2,
    4: 3,
    6: 2,
    7: 6,
    8: 7,
    10: 2,
    11: 10,
    12: 11,
    13: 0,
    14: 13,
    15: 14,
    16: 15,
    18: 13,
    19: 18,
    20: 19,
    30: 3,
    31: 30,
    32: 31,
    33: 32,
}

ORDER = [
    0, 1, 2, 3, 4,
    6, 7, 8, 10, 11, 12,
    13, 14, 15, 16, 18, 19, 20,
    30, 31, 32, 33,
]

CHAIN_IDS = (30, 31, 32, 33)


class SynthPiece:
    """Minimal piece implementing the ``mhw_ctc_core`` piece protocol."""

    def __init__(self, part="body", key=None, caps=None, rest=None, par=None):
        self.part = part
        self.key = part if key is None else key
        self.par = dict(PAR if par is None else par)
        self.rest = {k: np.array(v, float) for k, v in (REST if rest is None else rest).items()}
        self.order = list(ORDER)
        self.off = {
            k: (self.rest[k] - self.rest[self.par[k]]) if self.par[k] is not None else self.rest[k]
            for k in self.rest
        }
        self.chains = []
        self.caps = list(caps or [])

    def fk(self, root, L, simW=None):
        root = np.asarray(root, float)
        RW, PW = {}, {}
        for k in self.order:
            pr = self.par[k]
            if pr is None or pr not in self.rest:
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
        prR = RW[self.par[ids[0]]]
        for j, bid in enumerate(ids):
            if j < len(ids) - 1:
                R = core.align(prR @ c["restdir"][j], c["pos"][j + 1] - c["pos"][j]) @ prR
            else:
                R = prR
            out[bid] = (R, c["pos"][j].copy())
            prR = R
        return out


def make_nodes(count, typ=1, lim_deg=25.0, oval=1.0, rad=2.5):
    """``count`` node dicts (one per chain bone, matching the real .ctc shape)."""
    return [
        dict(typ=typ, lim=math.radians(lim_deg), oval=float(oval), rad=float(rad))
        for _ in range(count)
    ]


def make_chain(
    piece,
    ids=CHAIN_IDS,
    nodes=None,
    *,
    typ=1,
    lim_deg=25.0,
    oval=1.0,
    rad=2.5,
    g=-300.0,
    d=0.3,
    f=0.2,
    p=0.06,
    index=0,
    label="ch0",
):
    """Build a chain dict whose ``nodes`` count equals ``len(ids)``.

    ``lim`` is stored in radians (like real .ctc data); ``restdir`` / ``len``
    come from the piece's rest positions.
    """
    ids = list(ids)
    if nodes is None:
        nodes = make_nodes(len(ids), typ=typ, lim_deg=lim_deg, oval=oval, rad=rad)
    else:
        assert len(nodes) == len(ids), "nodes count must equal len(ids)"
        nodes = [dict(nd) for nd in nodes]
    restdir = [piece.rest[ids[j + 1]] - piece.rest[ids[j]] for j in range(len(ids) - 1)]
    return dict(
        ids=ids,
        restdir=restdir,
        len=[float(np.linalg.norm(v)) for v in restdir],
        nodes=nodes,
        g=float(g),
        d=float(d),
        f=float(f),
        p=float(p),
        index=int(index),
        label=str(label),
    )


def make_piece(
    part="body",
    *,
    key=None,
    caps=None,
    ids=CHAIN_IDS,
    nodes=None,
    chain=None,
    chains=None,
    typ=1,
    lim_deg=25.0,
    oval=1.0,
    rad=2.5,
    g=-300.0,
    d=0.3,
    f=0.2,
    p=0.06,
    label="ch0",
):
    """Fresh synthetic piece with one (or the supplied) chain(s)."""
    piece = SynthPiece(part=part, key=key, caps=caps)
    if chains is not None:
        piece.chains = list(chains)
    else:
        c = chain if chain is not None else make_chain(
            piece,
            ids=ids,
            nodes=nodes,
            typ=typ,
            lim_deg=lim_deg,
            oval=oval,
            rad=rad,
            g=g,
            d=d,
            f=f,
            p=p,
            label=label,
        )
        piece.chains = [c]
    return piece


def run_sim(pieces, nframes, **kwargs):
    """Run ``core.simulate`` with default knobs; ``pieces`` may be one piece."""
    from mhw_ctc_core import DEFAULT_KNOBS

    if isinstance(pieces, SynthPiece):
        pieces = [pieces]
    kwargs.setdefault("knobs", DEFAULT_KNOBS)
    return core.simulate(pieces, nframes, **kwargs)


@pytest.fixture
def piece_factory():
    return make_piece


@pytest.fixture
def addon_module():
    """Import the shared pure-Python core module (no bpy)."""
    return core


# --------------------------------------------------------------------------- synthetic mod files
# Extra chain bones used by the CLI / Blender tests: one physics bone (> 300).
CLI_REST = dict(REST)
CLI_REST[300] = (0.0, 36.0, 14.0)
CLI_REST[301] = (0.0, 28.0, 15.0)
CLI_PAR = dict(PAR)
CLI_PAR[300] = 31
CLI_PAR[301] = 300
CLI_FIDS = [
    0, 1, 2, 3, 4, 6, 7, 8, 10, 11, 12,
    13, 14, 15, 16, 18, 19, 20,
    30, 31, 300, 301,
]

_MH_FMT = "<HHHHiHBBIIIIIIBBHHHhhiiI4i"


def pack_vert4(pos, ints, bone_indices, bits=0):
    """32-byte 4-weight vertex (pos12, normal4, tangent4, uv4, weights4, ids4)."""
    w = (
        (ints[0] & 0x3FF)
        | ((ints[1] & 0x3FF) << 10)
        | ((ints[2] & 0x3FF) << 20)
        | (bits << 30)
    )
    return struct.pack(
        "<3f4s4s4sI4B",
        *pos,
        b"\x00\x00\x80\x00",
        b"\x01\x00\x00\x00",
        b"\x00\x00\x00\x00",
        w,
        *bone_indices,
    )


def build_mod3_from_skeleton(fids, rest, par, verts, lod=1):
    """Minimal .mod3: bone table + one 4-weight mesh descriptor + vertex block.

    ``verts`` is a list of ``(pos_mhw_xyz, (w0, w1, w2), (idx0, idx1, idx2, idx3))``
    where weights are 10-bit ints (sum 1023, 4th implicit) and ``idx*`` are
    indices into the bone table order ``fids``.
    """
    index = {fid: i for i, fid in enumerate(fids)}
    bone_blob = b""
    for fid in fids:
        p = par.get(fid)
        off = np.array(rest[fid], float) - (np.array(rest[p], float) if p is not None else 0.0)
        bone_blob += struct.pack(
            "<HBBff3f",
            fid,
            255 if p is None else index[p],
            0,
            0.0,
            0.0,
            float(off[0]),
            float(off[1]),
            float(off[2]),
        )
    vert_blob = b"".join(pack_vert4(pos, ints, idx) for pos, ints, idx in verts)
    bone_off = 0x60
    mesh_off = bone_off + len(bone_blob)
    fields = [0] * 28
    fields[0] = 0x484D  # "MH"
    fields[1] = len(verts)
    fields[4] = lod
    fields[6] = 32
    fields[10] = 0xF637401C  # 1 uv, 4 weights
    mesh_desc = struct.pack(_MH_FMT, *fields)
    assert len(mesh_desc) == 80
    vertex_off = mesh_off + len(mesh_desc)
    faces_off = vertex_off + len(vert_blob)
    header = bytearray(0x60)
    struct.pack_into("<HH", header, 6, len(fids), 1)
    struct.pack_into("<6Q", header, 0x30, bone_off, 0, 0, mesh_off, vertex_off, faces_off)
    return bytes(header) + bone_blob + mesh_desc + vert_blob


def build_synthetic_mod3(weighted_ids=(), face_cluster_id=300):
    """Synthetic body .mod3 with skeleton + chain-weighted vertices.

    ``weighted_ids``: function ids >= 300 that receive 100%-weighted vertices.
    A cluster of 10 vertices weighted to ``face_cluster_id`` sits just in front
    of the face box at rest (relative to bone 4: (0, 0, 16.5)).
    """
    index = {fid: i for i, fid in enumerate(CLI_FIDS)}
    verts = []
    # static torso vertices weighted to bone 2
    for x in (-4.0, 0.0, 4.0):
        verts.append(((x, 40.0, 4.0), (1023, 0, 0), (index[2], index[2], index[2], index[2])))
    # cluster just in front of the face box, weighted to a chain bone
    if face_cluster_id in index:
        pos = tuple(np.array(CLI_REST[face_cluster_id]) + np.array([0.0, 16.0, 2.5]))
        for _ in range(10):
            verts.append(
                (
                    pos,
                    (1023, 0, 0),
                    (index[face_cluster_id],) * 4,
                )
            )
    for fid in weighted_ids:
        if fid not in index:
            continue
        r = CLI_REST[fid]
        # a couple of vertices directly at the chain bone rest position
        for dx in (-1.5, 1.5):
            verts.append(
                (
                    (r[0] + dx, r[1], r[2]),
                    (1023, 0, 0),
                    (index[fid],) * 4,
                )
            )
    return build_mod3_from_skeleton(CLI_FIDS, CLI_REST, CLI_PAR, verts)


def build_ctc(chains):
    """Minimal .ctc readable by pp_sim.

    ``chains``: list of dicts
      {"bones": [(node_bone_id, typ, lim_rad, oval, rad_cm), ...],
       "gravity": -300.0, "damping": 0.3, "follow": 0.2, "spring": 0.06}
    """
    nch = len(chains)
    nodes_all = [nd for c in chains for nd in c["bones"]]
    buf = bytearray(80 + 80 * nch + 112 * len(nodes_all))
    struct.pack_into("<II", buf, 16, nch, len(nodes_all))
    node_base = 80 + 80 * nch
    k = 0
    for i, c in enumerate(chains):
        co = 80 + i * 80
        buf[co] = len(c["bones"])
        struct.pack_into("<f", buf, co + 36, float(c.get("gravity", -300.0)))
        struct.pack_into(
            "<3f",
            buf,
            co + 48,
            float(c.get("damping", 0.3)),
            float(c.get("follow", 0.2)),
            float(c.get("spring", 0.06)),
        )
        for (bone_id, typ, lim_rad, oval, rad) in c["bones"]:
            no = node_base + k * 112
            buf[no + 68] = int(typ)
            struct.pack_into("<H", buf, no + 72, int(bone_id))
            struct.pack_into("<f", buf, no + 80, float(rad))
            struct.pack_into("<f", buf, no + 84, float(lim_rad))
            struct.pack_into("<f", buf, no + 88, float(oval))
            k += 1
    return bytes(buf)


def chain_nodes(bone_ids, typ=1, lim_rad=math.radians(25.0), oval=1.0, rad=2.5):
    return [(int(b), int(typ), float(lim_rad), float(oval), float(rad)) for b in bone_ids]


def build_ccl(caps):
    """Minimal .ccl: 16-byte header + 64-byte records.

    ``caps``: list of dicts {a, b, sph, oa=(x,y,z), ob=(x,y,z), r}.
    """
    buf = bytearray(16 + 64 * len(caps))
    struct.pack_into("<I", buf, 8, len(caps))
    for i, cp in enumerate(caps):
        r0 = 16 + i * 64
        struct.pack_into("<HH", buf, r0 + 4, int(cp["a"]), int(cp.get("b", cp["a"])))
        buf[r0 + 8] = 0 if cp.get("sph", True) else 1
        struct.pack_into("<3f", buf, r0 + 16, *[float(v) for v in cp.get("oa", (0.0, 0.0, 0.0))])
        struct.pack_into("<3f", buf, r0 + 32, *[float(v) for v in cp.get("ob", (0.0, 0.0, 0.0))])
        struct.pack_into("<f", buf, r0 + 44, float(cp.get("r", 5.0)))
    return bytes(buf)


def write_tiny_motions(path, frames_by_entry=None, drop_hip_in_first=False):
    """Tiny synthetic motions.json (same shape as pp_lmt_dump.py output)."""
    frames_by_entry = frames_by_entry or {"1": 60, "129": 55, "140": 53, "204": 52}
    mj = {}
    for entry, n in frames_by_entry.items():
        tracks = []
        for b in range(4):
            tracks.append(
                {
                    "usage": 0,
                    "bone": b,
                    "keys": [[n, [0.0, 0.0, 0.0, 1.0]], [0, [0.0, 0.0, 0.0, 1.0]]],
                }
            )
        if not (drop_hip_in_first and entry == "1"):
            tracks.append(
                {
                    "usage": 1,
                    "bone": 0,
                    "keys": [[n, [0.0, 100.0, 0.0]], [0, [0.0, 100.0, 10.0]]],
                }
            )
        tracks.append(
            {"usage": 4, "bone": -1, "keys": [[n, [0.0, 0.0, 0.0]], [0, [0.0, 0.0, 50.0]]]}
        )
        tracks.append(
            {
                "usage": 3,
                "bone": -1,
                "keys": [[n, [0.0, 0.0, 0.0, 1.0]], [0, [0.0, 0.0, 0.0, 1.0]]],
            }
        )
        mj[entry] = {"frames": n, "tracks": tracks}
    path.write_text(json.dumps(mj), encoding="utf-8")
    return path


def make_synthetic_zip(
    tmp_path,
    name="synth.zip",
    *,
    with_ccl=True,
    wrapper="",
    ctc_bones=(30, 31, 300, 301),
    weighted_ids=(300, 301),
    with_ctc=True,
):
    """Synthetic single-piece (body) mod zip for CLI / pp_check / pp_orphans."""
    zip_path = pathlib.Path(tmp_path) / name
    prefix = f"{wrapper}/" if wrapper else ""
    base = f"{prefix}nativePC/pl/f_equip/pl026_0000/body/mod/f_body026_0000"
    files = {base + ".mod3": build_synthetic_mod3(weighted_ids=weighted_ids)}
    if with_ctc:
        files[base + ".ctc"] = build_ctc([dict(bones=chain_nodes(ctc_bones))])
    if with_ccl:
        # sphere on chest bone 4: near the chain root, some contact during motion
        files[base + ".ccl"] = build_ccl([dict(a=4, b=4, sph=True, oa=(0, 0, 0), ob=(0, 0, 0), r=12.0)])
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc, data in files.items():
            zf.writestr(arc, data)
    return zip_path
