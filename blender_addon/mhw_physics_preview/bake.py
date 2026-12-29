"""Bake / verify orchestration for the MHW Physics Preview add-on.

Public API (re-exported by the package):

* ``bake_scene(scene, overrides=None) -> report dict``   simulate + write preview keys
* ``verify_scene(scene, overrides=None) -> dict``        simulate only, report + ``ok``
* ``clear_preview(scene)``                               remove preview keys, restore state

Both use the shared solver core ``mhw_ctc_core`` (same maths as ``pp_sim.py``).
The report dict follows ``docs/REPORT_SCHEMA.md`` (schema v1).
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os

import bpy
import numpy as np
from mathutils import Matrix

from . import mhw_ctc_core as core
from . import scene_io, solver
from .solver import ACTION_TAG
from .version import __version__

# repo root = two levels above the package folder (blender_addon/mhw_physics_preview -> repo)
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULT_SETTINGS = {
    "motion": "REAL",
    "motions_path": "",
    "frames": 492,
    "follow_fix": True,
    "use_ccl": True,
    "damp_scale": 0.25,
    "grav_scale": 1.0,
    "follow_scale": 1.0,
    "pull_scale": 1.0,
}
_SCALE_KEYS = ("damp_scale", "grav_scale", "follow_scale", "pull_scale")
_SAVED_KEY = "mhw_pp_saved_json"
_PREV_ACTION_KEY = "mhw_pp_prev_action"
_PREV_SLOT_KEY = "mhw_pp_prev_slot"


# --------------------------------------------------------------------------- settings
def _as_bool(v, default=True):
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    s = str(v).strip().lower()
    if s in ("1", "true", "on", "yes", "y"):
        return True
    if s in ("0", "false", "off", "no", "n"):
        return False
    return default


def _read_settings(scene, overrides):
    st = getattr(scene, "mhw_physics_preview", None)
    cfg = {}
    for k, dv in DEFAULT_SETTINGS.items():
        v = dv
        if st is not None:
            try:
                v = getattr(st, k)
            except Exception:
                v = dv
        cfg[k] = v
    ov = dict(overrides or {})
    for k in ("motion", "motions_path", "frames", "follow_fix", "use_ccl"):
        if k in ov and ov[k] is not None:
            cfg[k] = ov[k]
    errors = []

    knobs = {}
    kpath = ov.get("knobs_path")
    if kpath:
        try:
            with open(str(kpath), encoding="utf-8") as fh:
                loaded = json.load(fh)
            if not isinstance(loaded, dict):
                raise ValueError("knobs file must contain a JSON object")
            knobs.update(loaded)
        except Exception as e:  # noqa: BLE001
            errors.append(core.warning("KNOBS_INVALID", f"Knobs file could not be read: {e}"))
    if isinstance(ov.get("knobs"), dict):
        knobs.update(ov["knobs"])
    explicit = {k: ov[k] for k in _SCALE_KEYS if k in ov and ov[k] is not None}
    for k in _SCALE_KEYS:
        if k in knobs and knobs[k] is not None:
            cfg[k] = knobs[k]
        if k in explicit:
            cfg[k] = explicit[k]
    try:
        cfg["knobs"] = core.normalize_knobs({k: float(cfg[k]) for k in _SCALE_KEYS})
    except (TypeError, ValueError) as e:
        errors.append(core.warning("KNOBS_INVALID", f"Solver scales must be numbers: {e}"))
        cfg["knobs"] = core.normalize_knobs(None)

    cfg["motion"] = str(cfg.get("motion") or "REAL").strip().upper()
    if cfg["motion"] not in ("REAL", "ROUTINE", "SCENE"):
        errors.append(
            core.warning("MOTION_INVALID", f"Unknown motion '{cfg['motion']}'; use REAL, ROUTINE or SCENE.")
        )
        cfg["motion"] = "ROUTINE"
    cfg["motions_path"] = str(cfg.get("motions_path") or "")
    cfg["follow_fix"] = _as_bool(cfg.get("follow_fix"), True)
    cfg["use_ccl"] = _as_bool(cfg.get("use_ccl"), True)
    try:
        cfg["frames"] = int(cfg.get("frames"))
    except (TypeError, ValueError):
        cfg["frames"] = int(DEFAULT_SETTINGS["frames"])
    if cfg["frames"] < 1:
        errors.append(core.warning("FRAMES_INVALID", "frames must be at least 1."))
        cfg["frames"] = 1
    return st, cfg, errors


# --------------------------------------------------------------------------- helpers
def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _blender_version():
    """'4.5.9'-style version string (no 'LTS' suffix)."""
    try:
        return "%d.%d.%d" % (bpy.app.version[0], bpy.app.version[1], bpy.app.version[2])
    except Exception:
        return str(bpy.app.version_string)


def _motion_candidates(scene):
    out = []
    if bpy.data.filepath:
        out.append(os.path.join(os.path.dirname(bpy.data.filepath), "motions.json"))
    out.append(os.path.join(_REPO_ROOT, "motions.json"))
    return out


def _resolve_motion(scene, cfg, warnings, errors):
    """Resolve the body motion (REAL / ROUTINE / SCENE) into a plain dict."""
    req = cfg["motion"]
    if req == "REAL":
        raw = cfg["motions_path"]
        path = bpy.path.abspath(raw) if raw else ""
        if path and not os.path.isfile(path):
            path = ""                      # missing file -> try auto-detect, then routine
        if not path:
            for cand in _motion_candidates(scene):
                if cand and os.path.isfile(cand):
                    path = cand
                    break
        if path:
            try:
                pose_fn = core.RealMotion(path)
            except Exception as e:  # noqa: BLE001
                errors.append(core.warning("MOTIONS_INVALID", f"motions.json could not be read: {e}"))
                return dict(
                    source="real", file=os.path.basename(path), file_sha256=None, frames=0, fps=60,
                    sequence=None, pose_fn=None, path=path, entries=[], routine=True,
                    roll_window=None, settle_start=None,
                )
            total = int(pose_fn.frames)
            roll, settle = core.real_sequence_timing(pose_fn.frames, pose_fn.segs)
            return dict(
                source="real",
                file=os.path.basename(path),
                file_sha256=_sha256(path),
                frames=total,               # FIX B12: 492 frames = indices 0..491; nframes = total - 1
                fps=60,
                sequence=[[int(s[1]), int(s[2])] for s in pose_fn.segs],
                pose_fn=pose_fn,
                path=path,
                entries=[int(s[1]) for s in pose_fn.segs],
                routine=True,
                roll_window=roll,
                settle_start=settle,
            )
        # Real motions requested but no motions.json: fall back to the built-in routine.
        scene_io.add_warning(
            warnings,
            "MOTIONS_FALLBACK",
            "Real hunter motions were requested but motions.json was not set or not found "
            "(auto-detected next to the .blend and at the repo root); used the built-in routine instead.",
        )
        req = "ROUTINE"

    if req == "ROUTINE":
        total = int(cfg["frames"])         # total frames -> indices 0..total-1
        return dict(
            source="routine",
            file=None,
            file_sha256=None,
            frames=total,
            fps=60,
            sequence=None,
            pose_fn=core.routine_pose,
            path=None,
            entries=[],
            routine=True,
            roll_window=tuple(core.ROUTINE_ROLL_WINDOW),
            settle_start=core.ROUTINE_SETTLE_T,
        )

    # SCENE: the armature's own animation sampled at 60 fps output rate.
    total = int(cfg["frames"])
    return dict(
        source="scene",
        file=None,
        file_sha256=None,
        frames=total,
        fps=60,
        sequence=None,
        pose_fn=None,
        path=None,
        entries=[],
        routine=False,
        roll_window=None,
        settle_start=None,
    )


def _motion_inputs(m):
    return {
        "source": m["source"],
        "file": m["file"],
        "file_sha256": m["file_sha256"],
        "frames": int(m["frames"]),
        "fps": 60,
        "sequence": copy.deepcopy(m["sequence"]),
    }


def _summary_text(report, top=16):
    lines = []
    mo = report["inputs"]["motion"]
    lines.append(
        f"{report['counts']['chains']} chains, {report['counts']['colliders']} colliders, "
        f"{mo['source']} motion, {mo['frames']} frames"
    )
    rows = sorted(report["chains"], key=lambda c: (-float(c["metrics"]["swing_deg"]), c["key"]))
    for c in rows[:top]:
        m = c["metrics"]
        lines.append(f"{c['piece']} {c['chain']}: {m['swing_deg']:.0f} deg, {m['collision']['contact_frames']} contact frames")
    if report["warnings"]:
        codes = []
        for w in report["warnings"]:
            if w["code"] not in codes:
                codes.append(w["code"])
        lines.append("warnings: " + ", ".join(codes))
    for e in report["errors"]:
        lines.append("error: " + str(e.get("message", "")))
    return "\n".join(lines)


def _preview_active(scene):
    for arm in scene_io.mhw_armatures(scene):
        if _SAVED_KEY in arm or _PREV_ACTION_KEY in arm:
            return True
        ad = arm.animation_data
        if ad is not None and ad.action is not None and ad.action.get(ACTION_TAG):
            return True
    return False


# --------------------------------------------------------------------------- clear
def clear_preview(scene):
    """Remove the baked preview and restore actions, rotation modes and scene frame_end."""
    restored_frame_end = None
    for arm in scene_io.mhw_armatures(scene):
        ad = arm.animation_data
        if ad is not None and ad.action is not None and ad.action.get(ACTION_TAG):
            act = ad.action
            try:
                ad.action = None
            except Exception:
                pass
            try:
                bpy.data.actions.remove(act)
            except Exception:
                pass
        solver.remove_tagged_actions(arm, ACTION_TAG)

        prev = arm.get(_PREV_ACTION_KEY)
        if prev is not None:
            if prev and prev in bpy.data.actions:
                ad = arm.animation_data or arm.animation_data_create()
                orig = bpy.data.actions[prev]
                ident = str(arm.get(_PREV_SLOT_KEY, "") or "")
                slot = None
                if ident:
                    for s in orig.slots:
                        if s.identifier == ident:
                            slot = s
                            break
                if slot is None:
                    slots = list(orig.slots)
                    slot = slots[0] if slots else None
                try:
                    ad.action = orig
                except Exception:
                    pass
                if slot is not None:
                    try:
                        ad.action_slot = slot
                    except Exception:
                        pass
            try:
                del arm[_PREV_ACTION_KEY]
            except Exception:
                pass
            if _PREV_SLOT_KEY in arm:
                try:
                    del arm[_PREV_SLOT_KEY]
                except Exception:
                    pass

        saved = None
        if _SAVED_KEY in arm:
            try:
                saved = json.loads(arm[_SAVED_KEY])
            except Exception:
                saved = {}
            try:
                del arm[_SAVED_KEY]
            except Exception:
                pass
        rms = (saved or {}).get("rotation_modes") or {}
        for pb in arm.pose.bones:
            mode = rms.get(pb.name)
            if mode:
                try:
                    pb.rotation_mode = mode
                except Exception:
                    pass
            pb.matrix_basis = Matrix.Identity(4)
        if restored_frame_end is None and saved is not None and saved.get("frame_end") is not None:
            try:
                restored_frame_end = int(saved["frame_end"])
            except (TypeError, ValueError):
                pass
    if restored_frame_end is not None:
        try:
            scene.frame_end = restored_frame_end
        except Exception:
            pass


# --------------------------------------------------------------------------- bake / verify
def _run(scene, overrides, verify):
    warnings = []
    errors = []
    st, cfg, cfg_errors = _read_settings(scene, overrides)
    errors.extend(cfg_errors)
    motion_req = cfg["motion"]
    knobs = cfg["knobs"]
    follow_fix = cfg["follow_fix"]
    use_ccl = cfg["use_ccl"]

    def _partial(m=None, pieces=None, chains=None, pieces_info=None, ok_extra=None):
        m_in = m or dict(
            source=motion_req.lower(), file=None, file_sha256=None, frames=0, fps=60, sequence=None,
            pose_fn=None, path=None, entries=[], routine=(motion_req != "SCENE"),
            roll_window=None, settle_start=None,
        )
        inputs = {
            "source": os.path.basename(bpy.data.filepath) or "<unsaved>",
            "source_sha256": None,
            "slot": None,
            "motion": _motion_inputs(m_in),
            "knobs": knobs,
            "follow_fix": follow_fix,
            "use_ccl": use_ccl,
            "blender_version": _blender_version(),
            "blender_api": "%d.%d" % (bpy.app.version[0], bpy.app.version[1]),
        }
        rep = core.make_report(
            mode="blender_addon", version=__version__, inputs=inputs,
            pieces_info=pieces_info or [], chains=chains or [], warnings=warnings, errors=errors,
        )
        if verify:
            rep["ok"] = not errors
            rep["blender_version"] = _blender_version()
            rep["armatures"] = ok_extra.get("armatures", []) if ok_extra else []
            rep["colliders"] = ok_extra.get("colliders", {}) if ok_extra else {}
            rep["motions"] = {
                "source": m_in["source"],
                "requested": motion_req.lower(),
                "path": m_in.get("path"),
                "exists": bool(m_in.get("path") and os.path.isfile(m_in["path"])),
                "frames": int(m_in["frames"]),
                "entries": list(m_in.get("entries") or []),
            }
            rep["summary"] = _summary_text(rep)
        return rep

    # ---- 1. armatures and chains
    arms = scene_io.mhw_armatures(scene)
    chains_by_arm = {}
    if not arms:
        errors.append(core.warning("NO_ARMATURES", "No MHW armatures (bones named MhBone_###) in the scene."))
    else:
        try:
            chains_by_arm = scene_io.read_chains(scene, warnings)
        except ValueError as e:
            errors.append(core.warning("CTC_PROPERTIES_MISSING", str(e)))
            chains_by_arm = {}
        if not errors and not any(chains_by_arm.values()):
            errors.append(
                core.warning("NO_CHAINS", "No CTC chains found. Import the .ctc with MHW Model Editor first.")
            )

    # ---- 2. motion
    m = _resolve_motion(scene, cfg, warnings, errors)
    if errors:
        arm_info = [
            {
                "name": a.name,
                "part": scene_io.piece_from_armature(a),
                "bones": scene_io.count_mh_bones(a),
                "chains": len(chains_by_arm.get(a.name, [])),
                "colliders": 0,
            }
            for a in arms
        ]
        return _partial(m, ok_extra={"armatures": arm_info})

    # ---- 3. pieces and colliders
    if not verify and _preview_active(scene):
        clear_preview(scene)

    pieces = []
    collider_counts = {}
    for arm in arms:
        chains = chains_by_arm.get(arm.name, [])
        if not chains:
            continue
        part = scene_io.piece_from_armature(arm)
        caps = []
        if use_ccl:
            caps = scene_io.read_colliders(scene, arm, part, warnings)
            if not caps:
                scene_io.add_warning(
                    warnings,
                    "NO_COLLIDERS_FOUND",
                    f"No colliders found for piece '{part or arm.name}' ({arm.name}).",
                )
        p = solver.Piece(arm, chains, caps, part)
        collider_counts[p.part] = collider_counts.get(p.part, 0) + len(p.caps)
        if p.chains:
            pieces.append(p)
    if not pieces:
        if not errors:
            errors.append(
                core.warning("NO_CHAINS", "No usable CTC chains: their bones or the chain root's parent bone are missing.")
            )
        arm_info = [
            {"name": a.name, "part": scene_io.piece_from_armature(a),
             "bones": scene_io.count_mh_bones(a), "chains": len(chains_by_arm.get(a.name, [])), "colliders": 0}
            for a in arms
        ]
        return _partial(m, ok_extra={"armatures": arm_info, "colliders": {}})

    pieces_info = [
        {"part": p.part, "chains": len(p.chains), "colliders": len(p.caps), "verts": None, "skinned": False}
        for p in pieces
    ]

    # ---- 4. simulate
    solver.share_skeleton(pieces)
    total = int(m["frames"])
    nframes = max(0, total - 1)
    scene_pose = None
    start = int(scene.frame_start)
    saved_scene_state = None
    if not m["routine"]:
        fps = float(scene.render.fps) / float(scene.render.fps_base or 1.0)
        saved_scene_state = (
            int(scene.frame_current), int(scene.frame_start), int(scene.frame_end),
            int(scene.render.fps), float(scene.render.fps_base),
        )
        frame_start = int(scene.frame_start)

        def scene_pose(frame, _frame_start=frame_start, _fps=fps):
            # source frame in the scene's own fps and range for output frame at 60 fps
            src = _frame_start + frame * (_fps / 60.0)
            whole = int(math.floor(src + 1e-9))
            sub = src - whole
            if sub < 1e-6:
                scene.frame_set(whole)
            else:
                scene.frame_set(whole, subframe=sub)
            return {p.key: p.read_scene_pose() for p in pieces}

    wm = None
    progress_cb = None
    if not bpy.app.background:
        try:
            wm = bpy.context.window_manager
        except Exception:
            wm = None
        if wm is not None:
            try:
                wm.progress_begin(0, 100)
            except Exception:
                wm = None
        if wm is not None:
            def progress_cb(f, n):
                try:
                    wm.progress_update(int(100 * f / max(1, n)))
                except Exception:
                    pass

    try:
        result = core.simulate(
            pieces,
            nframes,
            knobs=knobs,
            routine=m["routine"],
            pose_fn=m["pose_fn"],
            scene_pose=scene_pose,
            follow_fix=follow_fix,
            store_frames=(not verify),
            progress=progress_cb,
            roll_window=m["roll_window"],
            settle_start=m["settle_start"],
        )
    finally:
        if wm is not None:
            try:
                wm.progress_end()
            except Exception:
                pass
        if saved_scene_state is not None:
            # FIX B7: restore frame, range and fps after scene sampling, even on errors
            cur0, fs0, fe0, fps0, fpsb0 = saved_scene_state
            try:
                scene.frame_start = fs0
                scene.frame_end = fe0
                scene.render.fps = fps0
                scene.render.fps_base = fpsb0
                scene.frame_set(int(cur0))
            except Exception:
                pass

    # ---- 5. write action (bake only)
    if not verify:
        keyed = solver.keyed_bones(pieces, m["pose_fn"], m["routine"], nframes)
        for p in pieces:
            arm = p.arm
            if _SAVED_KEY not in arm:
                saved = {
                    "rotation_modes": {pb.name: pb.rotation_mode for pb in arm.pose.bones},
                    "frame_end": int(scene.frame_end),
                }
                arm[_SAVED_KEY] = json.dumps(saved)
            if m["routine"]:
                solver.remove_tagged_actions(arm, ACTION_TAG)
            else:
                ad = arm.animation_data
                orig_name = ""
                orig_slot = ""
                if ad is not None and ad.action is not None and not ad.action.get(ACTION_TAG):
                    orig_name = ad.action.name
                    try:
                        orig_slot = ad.action_slot.identifier if ad.action_slot is not None else ""
                    except Exception:
                        orig_slot = ""
                arm[_PREV_ACTION_KEY] = orig_name
                arm[_PREV_SLOT_KEY] = orig_slot
            frames = []
            for (RW2, PW2) in result["frames"][p.key]:
                cache = {}
                frames.append({k: p.basis(k, RW2, PW2, cache) for k in keyed[p.key]})
            p.write_action(frames, start, ACTION_TAG, keep_motion=m["routine"])
        scene.frame_end = int(start) + int(nframes)
        if m["source"] == "real" and st is not None:
            try:
                st.frames = int(total)
            except Exception:
                pass
        try:
            scene.frame_set(int(start))
        except Exception:
            pass

    # ---- 6. report
    chains_out = []
    for c in result["chains"]:
        c2 = copy.deepcopy(c)
        c2["metrics"]["face_frames"] = None
        chains_out.append(c2)
    if chains_out:
        scene_io.add_warning(
            warnings,
            "FACE_METRIC_UNAVAILABLE",
            "face_frames is null in the add-on report (it needs mesh weights; only pp_sim.py computes it).",
        )
    if m["source"] == "scene":
        scene_io.add_warning(
            warnings,
            "SCENE_ANIMATION_MODE",
            (
                "Bake used the armature's own animation; chain keys were written into a copy of the action."
                if not verify
                else "Verification used the armature's own animation; a bake writes chain keys into a copy of the action."
            ),
        )

    inputs = {
        "source": os.path.basename(bpy.data.filepath) or "<unsaved>",
        "source_sha256": None,
        "slot": None,
        "motion": _motion_inputs(m),
        "knobs": knobs,
        "follow_fix": follow_fix,
        "use_ccl": use_ccl,
        "blender_version": _blender_version(),
        "blender_api": "%d.%d" % (bpy.app.version[0], bpy.app.version[1]),
    }
    report = core.make_report(
        mode="blender_addon",
        version=__version__,
        inputs=inputs,
        pieces_info=pieces_info,
        chains=chains_out,
        warnings=warnings,
        errors=errors,
    )
    summary = _summary_text(report)

    if verify:
        arm_info = [
            {
                "name": a.name,
                "part": scene_io.piece_from_armature(a),
                "bones": scene_io.count_mh_bones(a),
                "chains": len(chains_by_arm.get(a.name, [])),
                "colliders": collider_counts.get(scene_io.piece_from_armature(a) or a.name, 0),
            }
            for a in arms
        ]
        report["ok"] = not errors
        report["blender_version"] = _blender_version()
        report["armatures"] = arm_info
        report["colliders"] = dict(collider_counts)
        report["chain_counts"] = {p.part: len(p.chains) for p in pieces}
        report["motions"] = {
            "source": m["source"],
            "requested": motion_req.lower(),
            "path": m["path"],
            "exists": bool(m["path"] and os.path.isfile(m["path"])),
            "frames": int(m["frames"]),
            "entries": list(m["entries"]),
        }
        report["summary"] = summary
        return report

    if st is not None:
        try:
            st.report = summary
            st.report_json = json.dumps(report, ensure_ascii=False, separators=(",", ":"))
        except Exception:
            pass
    return report


def bake_scene(scene, overrides=None):
    """Simulate the chains and bake a preview action. Returns a schema-v1 report dict."""
    return _run(scene, overrides, verify=False)


def verify_scene(scene, overrides=None):
    """Simulate without touching actions, returning the report plus verify fields (``ok``, ...)."""
    return _run(scene, overrides, verify=True)
