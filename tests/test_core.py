"""Pure-Python tests for ``mhw_ctc_core`` (solver, metrics, motion, reports)."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

import mhw_ctc_core as core
from conftest import make_piece, run_sim


# --------------------------------------------------------------------------- simulate basics
def test_simulate_returns_schema_shaped_chain():
    piece = make_piece()
    res = run_sim(piece, 90, routine=True)

    assert res["nframes"] == 90
    assert res["fps"] == 60
    assert len(res["chains"]) == 1

    ch = res["chains"][0]
    assert set(ch.keys()) == {"key", "piece", "chain", "n", "bones", "params", "metrics"}
    assert ch["key"] == "body:ch0"
    assert ch["piece"] == "body"
    assert ch["chain"] == "ch0"
    assert ch["n"] == 4
    assert ch["bones"] == [30, 31, 32, 33]

    params = ch["params"]
    assert set(params.keys()) == {
        "gravity",
        "damping",
        "follow",
        "spring",
        "max_bend_deg",
    }
    assert params["gravity"] == -300.0
    assert params["damping"] == 0.3
    assert params["follow"] == 0.2
    assert params["spring"] == 0.06
    assert params["max_bend_deg"] == 25.0
    assert all(isinstance(v, float) for v in params.values())

    m = ch["metrics"]
    assert set(m.keys()) == {
        "swing_deg",
        "moved_cm",
        "inside_cm",
        "inside_frame",
        "behind_shoulder_frames",
        "settle_s",
        "face_frames",
        "collision",
    }
    assert isinstance(m["swing_deg"], float)
    assert isinstance(m["moved_cm"], float)
    assert isinstance(m["inside_cm"], float)
    assert isinstance(m["inside_frame"], int)
    assert isinstance(m["behind_shoulder_frames"], int)
    assert m["settle_s"] is None or isinstance(m["settle_s"], float)
    assert m["face_frames"] is None

    coll = m["collision"]
    assert set(coll.keys()) == {"contact_frames", "max_push_cm", "colliders"}
    assert isinstance(coll["contact_frames"], int)
    assert isinstance(coll["max_push_cm"], float)
    assert isinstance(coll["colliders"], list)

    # no colliders in this piece: clean collision metrics
    assert coll["contact_frames"] == 0
    assert coll["max_push_cm"] == 0.0
    assert coll["colliders"] == []


def test_simulate_settle_s_number_when_enabled():
    piece = make_piece()
    res = run_sim(piece, 90, routine=True, roll_window=None, settle_start=0.0)
    settle = res["chains"][0]["metrics"]["settle_s"]
    assert isinstance(settle, float)
    assert settle >= 0.0


def test_determinism_two_fresh_runs_identical():
    caps = [dict(a=2, b=2, oa=np.array([0.0, 12.0, 10.0]), ob=np.zeros(3), r=12.0, sph=True)]
    res_a = run_sim(make_piece(caps=caps), 90, routine=True)
    res_b = run_sim(make_piece(caps=caps), 90, routine=True)
    assert res_a["chains"] == res_b["chains"]


# --------------------------------------------------------------------------- golden
def test_golden_snapshot_routine_120_frames():
    """Regression golden: 4-node synthetic chain, routine, default knobs, 120 frames.

    The constants below were recorded from this exact synthetic setup; any
    solver/limit change that moves them is a behavioural change to review.
    """
    res = run_sim(make_piece(), 120, routine=True)
    m = res["chains"][0]["metrics"]
    assert m["swing_deg"] == pytest.approx(30.12, abs=1e-6)
    assert m["moved_cm"] == pytest.approx(16.14, abs=1e-6)
    assert m["inside_cm"] == pytest.approx(1.11, abs=1e-6)
    assert m["inside_frame"] == 97
    assert m["behind_shoulder_frames"] == 0
    assert m["settle_s"] is None
    assert m["face_frames"] is None
    assert m["collision"] == {"contact_frames": 0, "max_push_cm": 0.0, "colliders": []}


# --------------------------------------------------------------------------- follow_fix
def test_follow_fix_changes_carried_motion():
    def pose_linear_z(t):
        return np.array([0.0, 0.0, 100.0 * t]), {}

    def run(follow_fix):
        piece = make_piece(f=0.8, g=0.0, d=0.0, p=0.06)
        res = run_sim(piece, 60, routine=True, pose_fn=pose_linear_z, follow_fix=follow_fix)
        return res["chains"][0]["metrics"]

    off = run(False)
    on = run(True)

    for m in (off, on):
        for key in ("swing_deg", "moved_cm", "inside_cm"):
            assert math.isfinite(m[key])

    # Keeping the follow carry out of joint speed changes the lag a lot.
    assert abs(off["swing_deg"] - on["swing_deg"]) > 0.1
    assert abs(off["moved_cm"] - on["moved_cm"]) > 0.1
    # Recorded behaviour: follow_fix lets the chain follow the root instead of
    # building up a large lag.
    assert off["swing_deg"] == pytest.approx(47.8, abs=1e-6)
    assert on["swing_deg"] == pytest.approx(4.23, abs=1e-6)
    assert off["moved_cm"] == pytest.approx(20.78, abs=1e-6)
    assert on["moved_cm"] == pytest.approx(2.24, abs=1e-6)


# --------------------------------------------------------------------------- limits
def test_oval_limit_changes_behaviour():
    # Root rotated 90 deg about Y and translated along X: the sideways motion
    # now loads the forward/back axis, which is the axis the oval ratio scales.
    def pose(t):
        return np.array([80.0 * t, 0.0, 0.0]), {0: core.Ry(math.pi / 2)}

    def run(oval):
        piece = make_piece(typ=3, oval=oval, g=0.0)
        res = run_sim(piece, 40, routine=True, pose_fn=pose)
        return res["chains"][0]["metrics"]

    narrow = run(0.3)
    round_ = run(1.0)
    assert math.isfinite(narrow["swing_deg"]) and math.isfinite(round_["swing_deg"])
    assert abs(narrow["swing_deg"] - round_["swing_deg"]) > 1.0
    assert abs(narrow["moved_cm"] - round_["moved_cm"]) > 0.5


def test_hinge_and_cone_limits_differ_sideways():
    def pose(t):
        return np.array([60.0 * t, 0.0, 0.0]), {0: core.Ry(0.6 * t)}

    def run(typ):
        piece = make_piece(typ=typ, lim_deg=30.0, g=0.0)
        res = run_sim(piece, 40, routine=True, pose_fn=pose)
        return res["chains"][0]["metrics"]

    cone = run(1)
    hinge = run(2)
    assert math.isfinite(cone["swing_deg"]) and math.isfinite(hinge["swing_deg"])
    # A hinge has (almost) no sideways freedom, so it swings less.
    assert abs(cone["swing_deg"] - hinge["swing_deg"]) > 0.5
    assert hinge["swing_deg"] < cone["swing_deg"]


# --------------------------------------------------------------------------- collision
def test_sphere_capsule_on_chain_path_reports_contacts():
    caps = [dict(a=2, b=2, oa=np.array([0.0, 12.0, 10.0]), ob=np.zeros(3), r=12.0, sph=True)]
    res = run_sim(make_piece(caps=caps), 60, routine=True)
    coll = res["chains"][0]["metrics"]["collision"]
    assert coll["contact_frames"] > 0
    assert coll["max_push_cm"] > 0.0
    assert len(coll["colliders"]) >= 1
    first = coll["colliders"][0]
    assert set(first.keys()) == {"index", "frames", "max_push_cm"}
    assert first["index"] == 0
    assert first["frames"] > 0
    assert first["max_push_cm"] > 0.0
    assert coll["contact_frames"] <= res["nframes"] + 1
    assert first["frames"] <= coll["contact_frames"]


def test_no_capsules_gives_zero_collision_metrics():
    res = run_sim(make_piece(caps=[]), 60, routine=True)
    coll = res["chains"][0]["metrics"]["collision"]
    assert coll["contact_frames"] == 0
    assert coll["max_push_cm"] == 0.0
    assert coll["colliders"] == []


def test_two_bone_capsule_runs_and_can_contact():
    caps = [
        dict(
            a=3,
            b=4,
            oa=np.array([0.0, 0.0, 4.0]),
            ob=np.array([0.0, 0.0, 4.0]),
            r=10.0,
            sph=False,
        )
    ]
    assert caps[0]["a"] != caps[0]["b"]
    res = run_sim(make_piece(caps=caps), 60, routine=True)
    coll = res["chains"][0]["metrics"]["collision"]
    assert set(coll.keys()) == {"contact_frames", "max_push_cm", "colliders"}
    assert coll["contact_frames"] > 0
    assert coll["max_push_cm"] > 0.0
    assert coll["colliders"][0]["index"] == 0


# --------------------------------------------------------------------------- proxy
def test_proxy_inside_unit():
    assert isinstance(core.PROXY, list) and len(core.PROXY) == 13
    assert all(len(t) == 3 and t[2] > 0 for t in core.PROXY)

    piece = make_piece()
    _RW, PW = piece.fk(np.zeros(3), {})
    parr = core._proxy_arrays(piece, PW)
    assert parr is not None

    # Capsule (1, 2, 11.0): rest (0,18,0) -> (0,30,0); its midpoint is (0,24,0).
    center = PW[1] + 0.5 * (PW[2] - PW[1])
    assert core._proxy_inside(np.array([center]), parr) == pytest.approx(11.0, abs=1e-6)
    assert core._proxy_inside(np.array([[100.0, 100.0, 100.0]]), parr) == 0.0
    assert core._proxy_inside(np.zeros((0, 3)), parr) == 0.0


# --------------------------------------------------------------------------- scene mode
def test_scene_mode_static_pose_frames_and_callback():
    piece = make_piece(caps=[])
    seen = []

    def scene_pose(frame):
        return {piece.key: piece.fk(np.zeros(3), {})}

    def cb(f, t, data):
        seen.append((f, t, data))

    res = run_sim(
        piece,
        30,
        routine=False,
        scene_pose=scene_pose,
        store_frames=True,
        frame_callback=cb,
        roll_window=None,
        settle_start=None,
    )
    m = res["chains"][0]["metrics"]
    assert m["settle_s"] is None
    assert m["face_frames"] is None
    assert m["swing_deg"] < 1.0
    assert m["moved_cm"] < 1.0

    frames = res["frames"]["body"]
    assert isinstance(frames, list)
    assert len(frames) == 30 + 1
    assert all(isinstance(entry, tuple) and len(entry) == 2 for entry in frames)

    assert len(seen) == 31
    assert [s[0] for s in seen] == list(range(31))
    assert seen[0][1] == 0.0
    assert seen[-1][1] == pytest.approx(30 / 60.0)
    data = seen[0][2]
    assert isinstance(data, dict) and "body" in data
    assert set(data["body"].keys()) == {"RW", "PW", "RW2", "PW2"}


def test_scene_mode_roll_window_and_inside_metric():
    def make_scene(piece):
        def scene_pose(frame):
            return {piece.key: piece.fk(np.array([0.0, -1.0 * frame, 0.0]), {})}

        return scene_pose

    p_open = make_piece(caps=[])
    res_open = run_sim(
        p_open,
        40,
        routine=False,
        scene_pose=make_scene(p_open),
        roll_window=None,
        settle_start=None,
    )
    m_open = res_open["chains"][0]["metrics"]
    assert m_open["inside_cm"] > 0.05
    assert m_open["inside_frame"] >= 0

    p_roll = make_piece(caps=[])
    res_roll = run_sim(
        p_roll,
        40,
        routine=False,
        scene_pose=make_scene(p_roll),
        roll_window=(0.0, 10.0),
        settle_start=None,
    )
    m_roll = res_roll["chains"][0]["metrics"]
    # Every frame is inside the roll window -> penetration ignored.
    assert m_roll["inside_cm"] == 0.0
    assert m_roll["inside_frame"] == -1


# --------------------------------------------------------------------------- RealMotion
def _write_motions_json(path, frames_by_entry=None, drop_hip_in_first=False):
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


def test_real_motion_frames_calls_and_cache(tmp_path):
    path = _write_motions_json(tmp_path / "motions.json")

    rm = core.RealMotion(path)
    assert rm.frames == sum(n for _e, n in core.SEQ)
    assert rm.frames == 492

    rm_custom = core.RealMotion(path, seq=[(1, 30), (204, 10)])
    assert rm_custom.frames == 40

    root, L = rm_custom(0.0)
    assert isinstance(root, np.ndarray) and root.shape == (3,)
    assert isinstance(L, dict)
    assert all(k in L for k in (0, 1, 2, 3))

    root2, L2 = rm_custom(0.0)
    assert np.array_equal(root, root2)
    assert L.keys() == L2.keys()
    assert all(np.array_equal(L[k], L2[k]) for k in L)

    # Later frames walk the root along +Z (accumulated clip travel).
    r_mid, _ = rm_custom(30 / 60.0)
    r_end, _ = rm_custom(40 / 60.0)
    assert np.all(np.isfinite(r_mid)) and np.all(np.isfinite(r_end))
    assert r_end[2] > r_mid[2] > 0.0


def test_real_motion_missing_entry_and_hip_raise(tmp_path):
    path = _write_motions_json(tmp_path / "motions.json")
    with pytest.raises(ValueError, match="lacks entries"):
        core.RealMotion(path, seq=[(999, 10)])

    path_no_hip = _write_motions_json(tmp_path / "no_hip.json", drop_hip_in_first=True)
    with pytest.raises(ValueError, match="hip track"):
        core.RealMotion(path_no_hip)


# --------------------------------------------------------------------------- timing / knobs
def test_motion_timing_helpers():
    rw, settle = core.motion_timing(540, (5.85, 6.75), 9.0)
    assert rw == (5.85, 6.75)
    assert settle == pytest.approx(6.85)

    rw, settle = core.motion_timing(100, None, None)
    assert rw == (99.0, 99.0)
    assert settle is None

    rw, settle = core.motion_timing(100, (1.0, 2.0), 1.5)
    assert rw == (1.0, 2.0)
    assert settle == pytest.approx(1.5)

    frames = 492
    segs = [(0, 1, 60), (60, 140, 53), (113, 204, 52)]
    rw, settle = core.real_sequence_timing(frames, segs)
    assert rw == pytest.approx((60 / 60.0, 113 / 60.0))
    assert settle == pytest.approx(min(113 / 60.0 + 0.1, frames / 60.0))

    rw, settle = core.real_sequence_timing(300, [(0, 1, 60)])
    assert rw == (99.0, 99.0)
    assert settle == pytest.approx(min(99.1, 300 / 60.0))


def test_normalize_knobs_defaults_and_overrides():
    assert core.normalize_knobs() == core.DEFAULT_KNOBS
    assert core.normalize_knobs(None) == core.DEFAULT_KNOBS
    assert core.normalize_knobs({}) == core.DEFAULT_KNOBS

    out = core.normalize_knobs({"damp_scale": 0.5, "blender_only": 1.0, "follow_scale": None})
    assert out == {
        "damp_scale": 0.5,
        "grav_scale": 1.0,
        "follow_scale": 1.0,
        "pull_scale": 1.0,
    }
    assert out is not core.DEFAULT_KNOBS
    # input dict is not mutated
    assert core.DEFAULT_KNOBS["damp_scale"] == 0.25


# --------------------------------------------------------------------------- report
def test_make_report_structure():
    assert core.REPORT_SCHEMA_VERSION == 1
    assert isinstance(core.SOLVER_REV, int) and core.SOLVER_REV >= 1
    assert core.TOOL_NAME == "mhw-physics-preview"
    assert core.SOLVER_NAME == "mhw_ctc_core"

    inputs = {
        "source": "synthetic.zip",
        "source_sha256": None,
        "slot": "f_equip/pl026_0000",
        "motion": {"source": "routine", "file": None, "file_sha256": None, "frames": 120, "fps": 60, "sequence": None},
        "knobs": dict(core.DEFAULT_KNOBS),
        "follow_fix": False,
        "use_ccl": True,
        "blender_version": None,
        "blender_api": None,
    }
    pieces_info = [{"part": "body", "chains": 1, "colliders": 2, "verts": 10, "skinned": True}]
    chains = [{"key": "body:ch0"}]
    report = core.make_report(
        mode="cli",
        version="2.0.0",
        inputs=inputs,
        pieces_info=pieces_info,
        chains=chains,
        warnings=[core.warning("NO_COLLIDERS_FOUND", "none")],
    )

    assert list(report.keys()) == [
        "schema_version",
        "tool",
        "inputs",
        "counts",
        "warnings",
        "errors",
        "pieces",
        "chains",
    ]
    assert report["schema_version"] == 1
    assert report["tool"] == {
        "name": "mhw-physics-preview",
        "version": "2.0.0",
        "solver": "mhw_ctc_core",
        "solver_rev": core.SOLVER_REV,
        "mode": "cli",
    }
    assert report["inputs"] is inputs
    assert report["counts"] == {"pieces": 1, "chains": 1, "colliders": 2, "frames": 120, "fps": 60}
    assert report["warnings"] == [{"code": "NO_COLLIDERS_FOUND", "message": "none"}]
    assert report["errors"] == []
    assert report["pieces"] == pieces_info
    assert report["chains"] == chains

    # JSON round-trip keeps the schema shape (deterministic order).
    text = json.dumps(report)
    assert json.loads(text)["schema_version"] == 1

    errors = [{"code": "X", "message": "bad"}]
    report2 = core.make_report(
        mode="blender_addon",
        version="2.0.0",
        inputs=inputs,
        pieces_info=[],
        chains=[],
        warnings=[],
        errors=errors,
    )
    assert report2["errors"] == errors
    assert report2["counts"]["pieces"] == 0
    assert report2["counts"]["chains"] == 0


# --------------------------------------------------------------------------- maths
def test_align_antiparallel_and_general():
    a = np.array([1.0, 0.0, 0.0])
    b = -a
    R = core.align(a, b)
    assert np.allclose(R @ a, -a, atol=1e-9)
    assert np.allclose(R @ R.T, np.eye(3), atol=1e-9)
    assert np.linalg.det(R) == pytest.approx(1.0, abs=1e-9)

    a2 = np.array([1.0, 2.0, 3.0])
    b2 = np.array([-2.0, 1.0, -4.0])
    a2n = a2 / np.linalg.norm(a2)
    b2n = b2 / np.linalg.norm(b2)
    R2 = core.align(a2, b2)
    assert np.allclose(R2 @ a2n, b2n, atol=1e-9)
    assert np.allclose(R2 @ R2.T, np.eye(3), atol=1e-9)
    assert np.linalg.det(R2) == pytest.approx(1.0, abs=1e-9)

    # antiparallel along an arbitrary axis
    a3 = np.array([0.0, 1.0, 0.0])
    R3 = core.align(a3, -a3)
    assert np.allclose(R3 @ a3, -a3, atol=1e-9)
    assert np.linalg.det(R3) == pytest.approx(1.0, abs=1e-9)
