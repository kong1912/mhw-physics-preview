"""Synthetic-binary tests for mod3bones, mod3w and pp_orphans."""
from __future__ import annotations

import json
import struct
import subprocess
import sys
import zipfile

import pytest

import mod3bones
import mod3w
import pp_orphans
from conftest import ROOT


# --------------------------------------------------------------------------- .mod3 builders
def _wrap_mod3(bones, vert_bytes, bsz, btype, vcount, lod=1, mat=0):
    """Wrap a bone table + one mesh descriptor + a vertex block into .mod3 bytes."""
    bone_off = 0x60
    bone_blob = b"".join(
        struct.pack("<HBBff3f", fid, par, 0, 0.0, 0.0, x, y, z)
        for fid, par, (x, y, z) in bones
    )
    mesh_off = bone_off + len(bone_blob)
    fields = [0] * 28
    fields[0] = 0x484D  # "MH" little-endian
    fields[1] = vcount
    fields[3] = mat
    fields[4] = lod
    fields[6] = bsz
    fields[8] = 0  # vsub
    fields[9] = 0  # voff
    fields[10] = btype
    fields[13] = 0  # vbase
    mesh_desc = struct.pack(mod3w.MH, *fields)
    assert len(mesh_desc) == 80
    vertex_off = mesh_off + len(mesh_desc)
    faces_off = vertex_off + len(vert_bytes)

    header = bytearray(0x60)
    struct.pack_into("<HH", header, 6, len(bones), 1)
    struct.pack_into("<6Q", header, 0x30, bone_off, 0, 0, mesh_off, vertex_off, faces_off)
    return bytes(header) + bone_blob + mesh_desc + vert_bytes


def _weights_u32(ints, bits=0):
    assert len(ints) == 3 and all(0 <= w <= 1023 for w in ints)
    return (ints[0] & 0x3FF) | ((ints[1] & 0x3FF) << 10) | ((ints[2] & 0x3FF) << 20) | (bits << 30)


def pack_vert4(pos=(0.0, 0.0, 0.0), ints=(511, 307, 205), ids=(0, 1, 2, 3), bits=0):
    """32-byte 4-weight vertex: pos12, normal4, tangent4, uv4, weights4, ids4."""
    return struct.pack(
        "<3f4s4s4sI4B",
        *pos,
        b"\x00\x00\x80\x00",  # normal (3 bytes + pad)
        b"\x01\x00\x00\x00",  # tangent
        b"\x00\x00\x00\x00",  # uv (4 bytes for 1 uv set)
        _weights_u32(ints, bits),
        *ids,
    )


def pack_vert8(pos=(0.0, 0.0, 0.0), ints=(0, 0, 0), byte_weights=(255, 0, 0, 0), ids=(0, 1, 2, 3, 4, 5, 6, 7), bits=0):
    """40-byte 8-weight vertex: pos12, normal4, tangent4, uv4, weights4, bytes4, ids8."""
    return struct.pack(
        "<3f4s4s4sI4B8B",
        *pos,
        b"\x00\x00\x80\x00",
        b"\x01\x00\x00\x00",
        b"\x00\x00\x00\x00",
        _weights_u32(ints, bits),
        *byte_weights,
        *ids,
    )


def build_mod3_4wt(bones, verts=None, lod=1):
    verts = verts if verts is not None else [pack_vert4()]
    blob = b"".join(verts)
    return _wrap_mod3(bones, blob, 32, 0xF637401C, len(verts), lod=lod)


def build_mod3_8wt(bones, verts=None, lod=1):
    verts = verts if verts is not None else [pack_vert8()]
    blob = b"".join(verts)
    return _wrap_mod3(bones, blob, 40, 0x81F58067, len(verts), lod=lod)


BONES = [
    (100, 255, (0.0, 0.0, 0.0)),
    (101, 0, (0.0, 10.0, 0.0)),
    (300, 1, (0.0, 5.0, 5.0)),
]
# Bone ids in vertex slots index into the bone table order; BONES[2] is func 300.
PHYS_BONE_INDEX = 2


def weighted_mod3(bone_weight=511):
    """One vertex with ``bone_weight``/1023 on physics bone 300 (index 2)."""
    rest = 1023 - bone_weight
    w0 = bone_weight
    w1 = rest // 2
    w2 = rest - w1
    return build_mod3_4wt(
        BONES,
        [pack_vert4(ints=(w0, w1, w2), ids=(PHYS_BONE_INDEX, 0, 1, 0))],
    )


def blank_mod3():
    """One vertex weighted only to non-physics bones (100/101)."""
    return build_mod3_4wt(BONES, [pack_vert4(ints=(511, 307, 205), ids=(0, 1, 0, 1))])


def build_ctc(bone_ids, n_chains=1):
    """Minimal .ctc: 80B header + 80B chain(s) + 112B nodes carrying bone ids at +72."""
    node_base = 80 + 80 * n_chains
    buf = bytearray(node_base + 112 * len(bone_ids))
    struct.pack_into("<II", buf, 16, n_chains, len(bone_ids))
    for j, bid in enumerate(bone_ids):
        struct.pack_into("<H", buf, node_base + j * 112 + 72, bid)
    return bytes(buf)


# --------------------------------------------------------------------------- mod3bones
def test_mod3bones_parses_function_ids_parents_and_world_positions():
    data = build_mod3_4wt(BONES)
    table = mod3bones.bones_from_bytes(data)

    assert set(table.keys()) == {100, 101, 300}
    # (bone_index, parent_function_id, local_offset, world_pos)
    assert table[100] == (0, None, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    assert table[101] == (1, 100, (0.0, 10.0, 0.0), (0.0, 10.0, 0.0))
    assert table[300] == (2, 101, (0.0, 5.0, 5.0), (0.0, 15.0, 5.0))


# --------------------------------------------------------------------------- mod3w 4-weight
def test_mod3_4weight_decode_and_weights_sum_to_one():
    data = weighted_mod3(511)
    m = mod3w.Mod3(data)
    assert m.boneCount == 3
    assert m.meshCount == 1
    assert m.func == [100, 101, 300]

    me = m.meshes[0]
    assert me["vcount"] == 1
    assert me["lod"] == 1
    assert me["bsz"] == 32
    assert me["btype"] == 0xF637401C

    rows = list(m.verts(me))
    assert len(rows) == 1
    _addr, wo, nw, slots, bits = rows[0]
    assert wo == 24 and nw == 4 and bits == 0
    assert len(slots) == 4
    # 4th slot is implicit: no stored weight.
    assert slots[3][1] is None
    assert slots[3][2] == 1023

    dec = mod3w.Mod3.weights(slots)
    assert [b for b, _w in dec] == [PHYS_BONE_INDEX, 0, 1, 0]
    assert sum(w for _b, w in dec) == pytest.approx(1.0, abs=1e-9)
    # bone 300 (table index 2) got 511/1023
    assert dec[0][1] == pytest.approx(511 / 1023, abs=1e-9)
    assert dec[3][1] == pytest.approx(0.0, abs=1e-9)

    # helper path used by pp_orphans: bone index -> function id -> weight
    idx2id = {v[0]: k for k, v in mod3bones.bones_from_bytes(data).items()}
    assert idx2id[PHYS_BONE_INDEX] == 300


# --------------------------------------------------------------------------- mod3w 8-weight
def test_mod3_8weight_byte_weights_use_1023_scale():
    """8-weight byte weights are on the same /1023 scale as the 10-bit weights.

    A byte of 255 must decode to 255/1023 (~0.2493), NOT 1.0 (the old /255 bug).
    """
    ids = (0, 1, 2, PHYS_BONE_INDEX, 0, 1, 2, 0)
    data = build_mod3_8wt(
        BONES,
        [pack_vert8(ints=(0, 0, 0), byte_weights=(255, 0, 0, 0), ids=ids)],
    )
    m = mod3w.Mod3(data)
    me = m.meshes[0]
    assert me["btype"] == 0x81F58067
    assert me["bsz"] == 40

    rows = list(m.verts(me))
    assert len(rows) == 1
    _addr, wo, nw, slots, _bits = rows[0]
    assert wo == 24 and nw == 8
    assert len(slots) == 8
    # byte slot stored in slot index 3: raw 255, scale 1023
    assert slots[3] == (PHYS_BONE_INDEX, 255, 1023)
    assert slots[7][1] is None  # 8th weight implicit

    dec = mod3w.Mod3.weights(slots)
    assert len(dec) == 8
    assert sum(w for _b, w in dec) == pytest.approx(1.0, abs=1e-9)
    # slot 3 is the first byte-weight slot: (bone index, weight, scale)
    assert dec[3][0] == PHYS_BONE_INDEX
    assert dec[3][1] == pytest.approx(255 / 1023, abs=1e-9)
    assert dec[3][1] == pytest.approx(0.2493, abs=1e-4)
    assert dec[3][1] < 0.3  # but NOT 1.0 (the old /255 bug gave 255/255)
    assert dec[7][1] == pytest.approx(1.0 - 255 / 1023, abs=1e-9)


# --------------------------------------------------------------------------- pp_orphans helpers
SLOT_PREFIX = "nativePC/pl/f_equip/pl026_0000"


def piece_paths(part, prefix=SLOT_PREFIX):
    base = f"{prefix}/{part}/mod/f_{part}026_0000"
    return f"{base}.mod3", f"{base}.ctc"


def make_zip(tmp_path, files, name="mod.zip"):
    zp = tmp_path / name
    with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc, data in files.items():
            zf.writestr(arc, data)
    return zp


# --------------------------------------------------------------------------- pp_orphans details
def test_orphan_bone_reported_when_ctc_lacks_it(tmp_path):
    mod3_arc, ctc_arc = piece_paths("body")
    zp = make_zip(
        tmp_path,
        {
            mod3_arc: weighted_mod3(511),
            ctc_arc: build_ctc([30, 31, 32, 33]),
        },
    )
    res = pp_orphans.check_zip_details(zp)
    assert res["zip"] == zp.name
    assert res["ok"] is False
    assert len(res["issues"]) == 1
    issue = res["issues"][0]
    assert issue["piece"] == "body"
    assert issue["kind"] == "orphan_bones"
    assert isinstance(issue["message"], str) and "300" in issue["message"]
    assert len(issue["bones"]) == 1
    b = issue["bones"][0]
    assert b["bone_id"] == 300
    assert b["verts"] == 1
    assert b["max_weight"] == pytest.approx(511 / 1023, abs=1e-3)
    assert b["max_weight"] > 0.05


def test_no_orphan_when_ctc_contains_weighted_bone(tmp_path):
    mod3_arc, ctc_arc = piece_paths("body")
    zp = make_zip(
        tmp_path,
        {
            mod3_arc: weighted_mod3(511),
            ctc_arc: build_ctc([30, 31, 32, 33, 300]),
        },
    )
    res = pp_orphans.check_zip_details(zp)
    assert res == {"zip": zp.name, "ok": True, "issues": []}
    ok, findings = pp_orphans.check_zip(zp)
    assert ok is True and findings == []


def test_missing_ctc_when_weighted_physics_bone_has_no_ctc(tmp_path):
    mod3_arc, _ctc_arc = piece_paths("body")
    zp = make_zip(tmp_path, {mod3_arc: weighted_mod3(511)})
    res = pp_orphans.check_zip_details(zp)
    assert res["ok"] is False
    assert len(res["issues"]) == 1
    issue = res["issues"][0]
    assert issue["piece"] == "body"
    assert issue["kind"] == "missing_ctc"
    assert "no .ctc" in issue["message"]
    assert issue["bones"][0]["bone_id"] == 300
    assert issue["bones"][0]["verts"] == 1


def test_blank_piece_without_ctc_is_silent(tmp_path):
    mod3_arc, _ctc_arc = piece_paths("body")
    zp = make_zip(tmp_path, {mod3_arc: blank_mod3()})
    res = pp_orphans.check_zip_details(zp)
    assert res == {"zip": zp.name, "ok": True, "issues": []}


def test_wrapper_folder_is_handled(tmp_path):
    mod3_arc, ctc_arc = piece_paths("body", prefix=f"MyMod/{SLOT_PREFIX}")
    zp = make_zip(
        tmp_path,
        {
            mod3_arc: weighted_mod3(511),
            ctc_arc: build_ctc([30, 31, 32, 33, 300]),
        },
        name="WrappedMod.zip",
    )
    with zipfile.ZipFile(zp) as zf:
        entries = pp_orphans.detect_slot_entries(zf)
        assert entries == [("f", "026_0000", "mymod/")]
        assert pp_orphans.detect_slots(zf) == [("f", "026_0000")]
    res = pp_orphans.check_zip_details(zp)
    assert res["ok"] is True and res["issues"] == []

    # And an orphan inside a wrapper folder is still found.
    files = {
        piece_paths("body", prefix=f"MyMod/{SLOT_PREFIX}")[0]: weighted_mod3(511),
        piece_paths("body", prefix=f"MyMod/{SLOT_PREFIX}")[1]: build_ctc([30, 31, 32, 33]),
    }
    zp2 = make_zip(tmp_path, files, name="WrappedOrphan.zip")
    res2 = pp_orphans.check_zip_details(zp2)
    assert res2["ok"] is False
    assert res2["issues"][0]["kind"] == "orphan_bones"
    assert res2["issues"][0]["piece"] == "body"


def test_no_slot_zip_reports_no_slot(tmp_path):
    zp = make_zip(tmp_path, {"readme.txt": b"hi", "nativePC/pl/other/file.bin": b"\x00"})
    res = pp_orphans.check_zip_details(zp)
    assert res["ok"] is False
    assert len(res["issues"]) == 1
    assert res["issues"][0]["piece"] is None
    assert res["issues"][0]["kind"] == "no_slot"
    assert "slot" in res["issues"][0]["message"].lower()


# --------------------------------------------------------------------------- pp_orphans CLI
def _run(args, cwd=ROOT):
    return subprocess.run(
        [sys.executable, *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_orphans_cli_json_exit_codes_and_version(tmp_path):
    mod3_arc, ctc_arc = piece_paths("body")
    bad_zip = tmp_path / "orphan.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr(mod3_arc, weighted_mod3(511))
        zf.writestr(ctc_arc, build_ctc([30, 31, 32, 33]))

    clean_zip = tmp_path / "clean.zip"
    with zipfile.ZipFile(clean_zip, "w") as zf:
        zf.writestr(mod3_arc, weighted_mod3(511))
        zf.writestr(ctc_arc, build_ctc([30, 31, 32, 33, 300]))

    r = _run(["pp_orphans.py", "--json", str(bad_zip)])
    assert r.returncode == 0, r.stderr
    payload = json.loads(r.stdout)
    assert payload["schema_version"] == 1
    assert payload["tool"]["name"] == "pp_orphans"
    assert isinstance(payload["tool"]["version"], str) and payload["tool"]["version"]
    assert payload["ok"] is False
    assert len(payload["results"]) == 1
    assert payload["results"][0]["zip"] == bad_zip.name
    assert payload["results"][0]["ok"] is False
    assert payload["results"][0]["issues"][0]["kind"] == "orphan_bones"
    assert payload["results"][0]["issues"][0]["bones"][0]["bone_id"] == 300

    r = _run(["pp_orphans.py", "--json", "--strict", str(bad_zip)])
    assert r.returncode == 1
    assert json.loads(r.stdout)["ok"] is False

    r = _run(["pp_orphans.py", "--json", "--strict", str(clean_zip)])
    assert r.returncode == 0, r.stderr
    payload = json.loads(r.stdout)
    assert payload["ok"] is True
    assert payload["results"][0] == {"zip": clean_zip.name, "ok": True, "issues": []}

    r = _run(["pp_orphans.py", str(bad_zip)])
    assert r.returncode == 0
    assert "body" in r.stdout and "300" in r.stdout

    r = _run(["pp_orphans.py", "--version"])
    assert r.returncode == 0
    assert "pp_orphans.py" in r.stdout and pp_orphans.__version__ in r.stdout

    r = _run(["pp_orphans.py", "--help"])
    assert r.returncode == 0
    assert "usage:" in r.stdout.lower() and "--strict" in r.stdout

    r = _run(["pp_orphans.py", "--json", str(tmp_path / "missing.zip")])
    assert r.returncode == 1
    assert r.stderr.startswith("ERROR:")
