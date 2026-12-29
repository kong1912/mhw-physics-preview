"""Standalone Blender smoke test for the MHW Physics Preview add-on (v2).

Run inside Blender:

    blender -b --factory-startup -P tests/blender_smoke.py -- <tmpdir>

Builds a tiny synthetic hunter armature (bones MhBone_000..020 + chain
30..33), stubs MHW Model Editor CTC/CCL objects with raw ID property groups
(no Model Editor add-on needed), then exercises register, verify_scene,
bake_scene, clear_preview and scene-animation safety.  Saves the scene to
``<tmpdir>/smoke.blend`` for pp_headless.py tests and prints PASS/FAIL lines,
``SAVED <path>`` and ``SMOKE_OK`` (or ``SMOKE_FAILED`` with exit code 1).
"""
from __future__ import annotations

import json
import sys
import tempfile
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ADDON_ROOT = REPO / "blender_addon"
if str(ADDON_ROOT) not in sys.path:
    sys.path.insert(0, str(ADDON_ROOT))

import bpy  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402

# --------------------------------------------------------------------------- synthetic skeleton (MHW cm)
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
CHAIN_BONES = [30, 31, 32, 33]

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"PASS {name}", flush=True)
    else:
        print(f"FAIL {name}: {detail}", flush=True)
        FAILURES.append(name)


def _tmpdir_arg():
    argv = sys.argv
    if "--" in argv:
        rest = argv[argv.index("--") + 1 :]
        if rest:
            return Path(rest[0])
    return Path(tempfile.mkdtemp(prefix="mhw_blender_smoke_"))


def _action_fcurves(act, slot):
    from bpy_extras import anim_utils

    if hasattr(anim_utils, "action_ensure_channelbag_for_slot"):
        cb = anim_utils.action_ensure_channelbag_for_slot(act, slot)
    else:
        cb = anim_utils.action_get_channelbag_for_slot(act, slot)
        if cb is None:
            anim_utils._ensure_channelbag_exists(act, slot)
            cb = anim_utils.action_get_channelbag_for_slot(act, slot)
    return list(cb.fcurves)


def _snapshot_action(act, slot):
    snap = []
    for fc in _action_fcurves(act, slot):
        snap.append(
            (
                fc.data_path,
                int(fc.array_index),
                [tuple(round(float(c), 6) for c in kp.co) for kp in fc.keyframe_points],
            )
        )
    return snap


def _build_scene():
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob, do_unlink=True)
    for act in list(bpy.data.actions):
        bpy.data.actions.remove(act)

    import mhw_physics_preview as mp
    from mhw_physics_preview import mhw_ctc_core as core

    scene = bpy.context.scene
    arm_data = bpy.data.armatures.new("f_body026_0000")
    arm = bpy.data.objects.new("f_body026_0000", arm_data)
    scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    for fid in ORDER:
        eb = arm_data.edit_bones.new(f"MhBone_{fid:03d}")
        head = core.to_bl([float(v) for v in REST[fid]])
        eb.head = Vector((float(head[0]), float(head[1]), float(head[2])))
        eb.tail = eb.head + Vector((0.0, 0.0, 0.05))
        pr = PAR.get(fid)
        if pr is not None and f"MhBone_{pr:03d}" in arm_data.edit_bones:
            eb.parent = arm_data.edit_bones[f"MhBone_{pr:03d}"]
            eb.use_connect = False
    bpy.ops.object.mode_set(mode="OBJECT")

    def new_empty(name, parent=None):
        ob = bpy.data.objects.new(name, None)
        ob.empty_display_size = 0.02
        scene.collection.objects.link(ob)
        if parent is not None:
            ob.parent = parent
        return ob

    # ---- CTC chain stub (MHW Model Editor object layout)
    chain = new_empty("CTC_CHAIN_00 - MhBone_030 > MhBone_033")
    chain["~TYPE"] = "MHW_CTC_CHAIN"
    chain["mhw_ctc_chain"] = {
        "Gravity": [0.0, -3.0, 0.0],
        "Damping": 0.3,
        "TransForceCoef": 0.2,
        "SpringCoef": 0.06,
    }
    prev = chain
    for j, bid in enumerate(CHAIN_BONES):
        node = new_empty(f"CTC_NODE_{j:02d}", parent=prev)
        node["~TYPE"] = "MHW_CTC_NODE"
        node["mhw_ctc_node"] = {
            "BoneColRadius": 2.5,
            "AngleLimitRadius": 0.436,
            "WidthRate": 1.0,
            "AngleMode": 1,
        }
        con = node.constraints.new("COPY_LOCATION")
        con.target = arm
        con.subtarget = f"MhBone_{bid:03d}"
        prev = node

    # ---- CCL sphere stub bound to chest bone 3
    ccl = new_empty("CCL_00_SPHERE MhBone_003")
    ccl["~TYPE"] = "MHW_CCL_SPHERE"
    ccl["mhw_ccl_collision"] = {
        "StartColOffset": [0.0, 0.0, 0.0],
        "EndColOffset": [0.0, 0.0, 0.0],
        "ColRadius": 8.0,
    }
    bone3_bl = core.to_bl([float(v) for v in REST[3]])
    ccl.location = Vector((float(bone3_bl[0]) + 0.02, float(bone3_bl[1]) - 0.02, float(bone3_bl[2]) + 0.03))
    con = ccl.constraints.new("CHILD_OF")
    con.target = arm
    con.subtarget = "MhBone_003"
    # "Set Inverse": keep the object where it was placed at the rest pose.
    con.inverse_matrix = (arm.matrix_world @ arm.data.bones["MhBone_003"].matrix_local).inverted()

    bpy.context.view_layer.update()
    return scene, arm, ccl, mp


def main():
    tmpdir = _tmpdir_arg()
    tmpdir.mkdir(parents=True, exist_ok=True)

    # ---- a. register / version
    scene, arm, ccl, mp = _build_scene()
    from mhw_physics_preview import scene_io

    mp.register()
    check("register", hasattr(bpy.types.Scene, "mhw_physics_preview"))
    check("version", mp.__version__ == "2.0.0", mp.__version__)

    # ---- CCL reader positions (cap_rest_world == evaluated world at rest)
    bpy.context.view_layer.update()
    caps = scene_io.read_colliders(scene, arm, "body", [])
    dg = bpy.context.evaluated_depsgraph_get()
    eo = ccl.evaluated_get(dg)
    world = eo.matrix_world.translation.copy()
    check(
        "ccl_reader",
        len(caps) == 1 and caps[0]["sph"] is True and abs(float(caps[0]["r"]) - 0.08) < 1e-6,
        caps,
    )
    if len(caps) == 1:
        dist = (Vector(caps[0]["a"]) - world).length
        check("cap_rest_world", dist < 1e-4, f"dist={dist:.6f}")
    else:
        check("cap_rest_world", False, "no cap read")

    # ---- b. verify_scene
    orig_state = (
        scene.render.fps,
        scene.render.fps_base,
        scene.frame_start,
        scene.frame_end,
        scene.frame_current,
    )
    v = mp.verify_scene(scene)
    after_state = (
        scene.render.fps,
        scene.render.fps_base,
        scene.frame_start,
        scene.frame_end,
        scene.frame_current,
    )
    check("verify_ok", v.get("ok") is True, v.get("errors"))
    check("verify_errors_empty", v.get("errors") == [], v.get("errors"))
    check("verify_chains", v["counts"]["chains"] >= 1, v["counts"])
    check("verify_colliders", v.get("colliders", {}).get("body") == 1, v.get("colliders"))
    vcodes = [w["code"] for w in v.get("warnings", [])]
    check("verify_face_warn", "FACE_METRIC_UNAVAILABLE" in vcodes, vcodes)
    check("verify_scene_state", orig_state == after_state, f"{orig_state} != {after_state}")
    check(
        "verify_report_shape",
        v.get("schema_version") == 1 and v["tool"]["mode"] == "blender_addon",
        v.get("schema_version"),
    )
    check(
        "verify_face_null",
        all(c["metrics"]["face_frames"] is None for c in v.get("chains", [])),
        [c["metrics"]["face_frames"] for c in v.get("chains", [])],
    )
    check("verify_chains_len", len(v.get("chains", [])) == v["counts"]["chains"])

    # ---- c. bake_scene routine (30 frames)
    r = mp.bake_scene(scene, {"motion": "routine", "frames": 30})
    check("bake_errors", r.get("errors") == [], r.get("errors"))
    check("bake_frames", r["counts"]["frames"] == 30, r["counts"])
    check("bake_chains", r["counts"]["chains"] >= 1, r["counts"])
    rcodes = [w["code"] for w in r.get("warnings", [])]
    check("bake_face_warn", "FACE_METRIC_UNAVAILABLE" in rcodes, rcodes)
    check(
        "bake_face_null",
        all(c["metrics"]["face_frames"] is None for c in r.get("chains", [])),
        [c["metrics"]["face_frames"] for c in r.get("chains", [])],
    )
    st = scene.mhw_physics_preview
    check("bake_report_text", isinstance(st.report, str) and len(st.report) > 0, repr(st.report)[:80])
    try:
        rj = json.loads(st.report_json)
    except Exception as exc:  # noqa: BLE001
        rj = None
        check("bake_report_json_parse", False, str(exc))
    if rj is not None:
        check("bake_report_json_parse", True)
        check(
            "bake_report_json_shape",
            rj.get("schema_version") == 1
            and rj["tool"]["mode"] == "blender_addon"
            and bool(rj["inputs"]["blender_version"])
            and rj["counts"]["fps"] == 60,
            (rj.get("schema_version"), rj["tool"]["mode"], rj["inputs"].get("blender_version"), rj["counts"]),
        )
    active = arm.animation_data.action if arm.animation_data is not None else None
    check(
        "bake_action_tagged",
        active is not None
        and active.name.startswith("MHWPhysPreview_")
        and bool(active.get("MHWPhysPreview")),
        active.name if active is not None else None,
    )
    check(
        "bake_frame_end",
        scene.frame_end == scene.frame_start + 29,
        (scene.frame_start, scene.frame_end),
    )
    check("bake_fps_unchanged", scene.render.fps == orig_state[0], scene.render.fps)

    # ---- d. clear_preview
    mp.clear_preview(scene)
    leftover = [a.name for a in bpy.data.actions if a.name.startswith("MHWPhysPreview_")]
    check("clear_actions", leftover == [], leftover)
    ident = True
    for pb in arm.pose.bones:
        m = pb.matrix_basis
        for i in range(4):
            for j in range(4):
                if abs(m[i][j] - (1.0 if i == j else 0.0)) > 1e-5:
                    ident = False
    check("clear_pose_identity", ident)
    check("clear_frame_end", scene.frame_end == orig_state[3], scene.frame_end)
    check("clear_fps", scene.render.fps == orig_state[0], scene.render.fps)

    # ---- e. scene animation safety
    ad = arm.animation_data or arm.animation_data_create()
    user_act = bpy.data.actions.new("UserAnim")
    ad.action = user_act
    pb = arm.pose.bones["MhBone_004"]
    pb.rotation_mode = "QUATERNION"
    pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    pb.keyframe_insert(data_path="rotation_quaternion", frame=1)
    pb.rotation_quaternion = (0.9659258, 0.2588190, 0.0, 0.0)
    pb.keyframe_insert(data_path="rotation_quaternion", frame=10)
    bpy.context.view_layer.update()
    user_slot = ad.action_slot
    if user_slot is None and len(user_act.slots):
        user_slot = user_act.slots[0]
    check("user_action_created", user_slot is not None, list(user_act.slots))
    snap_before = _snapshot_action(user_act, user_slot)
    check("user_action_has_fcurves", len(snap_before) > 0, len(snap_before))

    r_scene = mp.bake_scene(scene, {"motion": "scene", "frames": 20})
    check("scene_bake_errors", r_scene.get("errors") == [], r_scene.get("errors"))
    scodes = [w["code"] for w in r_scene.get("warnings", [])]
    check("scene_anim_warning", "SCENE_ANIMATION_MODE" in scodes, scodes)
    check("scene_motion_source", r_scene["inputs"]["motion"]["source"] == "scene", r_scene["inputs"]["motion"])
    check("scene_bake_frames", r_scene["counts"]["frames"] == 20, r_scene["counts"])
    snap_after = _snapshot_action(user_act, user_slot)
    check("scene_user_action_unchanged", snap_after == snap_before, f"{len(snap_before)} -> {len(snap_after)}")
    ad_after = arm.animation_data
    active_after = ad_after.action if ad_after is not None else None
    check(
        "scene_active_copy",
        active_after is not None
        and active_after is not user_act
        and active_after.name.startswith("MHWPhysPreview_")
        and bool(active_after.get("MHWPhysPreview")),
        active_after.name if active_after is not None else None,
    )
    check("scene_fps_unchanged", scene.render.fps == orig_state[0], scene.render.fps)

    mp.clear_preview(scene)
    ad_restored = arm.animation_data
    restored = ad_restored.action if ad_restored is not None else None
    check(
        "scene_clear_restores_action",
        restored is not None and restored.name == "UserAnim",
        restored.name if restored is not None else None,
    )
    leftover2 = [a.name for a in bpy.data.actions if a.name.startswith("MHWPhysPreview_")]
    check("scene_clear_removes_copy", leftover2 == [], leftover2)
    snap_restored = _snapshot_action(user_act, user_slot)
    check("scene_restored_action_unchanged", snap_restored == snap_before)
    check("scene_clear_frame_end", scene.frame_end == orig_state[3], scene.frame_end)
    check("scene_clear_fps", scene.render.fps == orig_state[0], scene.render.fps)

    # ---- save scene for pp_headless.py tests
    smoke_blend = tmpdir / "smoke.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(smoke_blend), check_existing=False)
    print(f"SAVED {smoke_blend}", flush=True)

    if FAILURES:
        print(f"SMOKE_FAILED {len(FAILURES)}: {', '.join(FAILURES)}", flush=True)
        return 1
    print("SMOKE_OK", flush=True)
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        print("SMOKE_FAILED exception", flush=True)
        code = 1
    sys.exit(code)
