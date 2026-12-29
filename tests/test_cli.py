"""End-to-end CLI tests for pp_sim.py and pp_check.py on synthetic mod zips."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys

from PIL import Image

from conftest import ROOT, make_synthetic_zip, write_tiny_motions

TOP_KEYS = [
    "schema_version",
    "tool",
    "inputs",
    "counts",
    "warnings",
    "errors",
    "pieces",
    "chains",
]
CHAIN_KEYS = ["key", "piece", "chain", "n", "bones", "params", "metrics"]
METRIC_KEYS = {
    "swing_deg",
    "moved_cm",
    "inside_cm",
    "inside_frame",
    "behind_shoulder_frames",
    "settle_s",
    "face_frames",
    "collision",
}


def _run(args, timeout=120):
    return subprocess.run(
        [sys.executable, *[str(a) for a in args]],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _run_sim(tmp_path, zip_path, tag, *extra, motions=None, out_name=None):
    out_dir = tmp_path / (out_name or f"out_{tag}")
    cmd = ["pp_sim.py", zip_path, out_dir, tag, "--no-video", "--json"]
    if motions is not None:
        cmd += ["--motions", motions]
    cmd += list(extra)
    r = _run(cmd)
    return r, out_dir


# --------------------------------------------------------------------------- real motions JSON
def test_pp_sim_real_motion_json_and_determinism(tmp_path):
    zp = make_synthetic_zip(tmp_path)
    mj = write_tiny_motions(tmp_path / "tiny_motions.json")

    r, out = _run_sim(tmp_path, zp, "real", "--seq", "1:20", motions=mj, out_name="out_a")
    assert r.returncode == 0, r.stderr
    assert "Traceback" not in r.stderr
    report_path = out / "real_report.json"
    assert report_path.is_file()
    assert "JSON:" in r.stdout

    report_bytes = report_path.read_bytes()
    report = json.loads(report_bytes.decode("utf-8"))
    assert list(report.keys()) == TOP_KEYS
    assert report["schema_version"] == 1
    assert report["tool"]["name"] == "mhw-physics-preview"
    assert report["tool"]["version"] == "2.0.0"
    assert report["tool"]["mode"] == "cli"
    assert report["tool"]["solver"] == "mhw_ctc_core"
    assert isinstance(report["tool"]["solver_rev"], int)

    inputs = report["inputs"]
    assert inputs["source"] == zp.name
    assert inputs["slot"] == "f_equip/pl026_0000"
    assert inputs["motion"]["source"] == "real"
    assert inputs["motion"]["file"] == mj.name
    assert inputs["motion"]["frames"] == 20
    assert inputs["motion"]["fps"] == 60
    assert inputs["motion"]["sequence"] == [[1, 20]]
    assert inputs["blender_version"] is None
    assert inputs["blender_api"] is None
    assert inputs["follow_fix"] is False
    assert inputs["knobs"] == {
        "damp_scale": 0.25,
        "grav_scale": 1.0,
        "follow_scale": 1.0,
        "pull_scale": 1.0,
    }

    assert report["counts"] == {
        "pieces": 1,
        "chains": 1,
        "colliders": 1,
        "frames": 20,
        "fps": 60,
    }
    assert report["warnings"] == []
    assert report["errors"] == []
    assert report["pieces"] == [
        {"part": "body", "chains": 1, "colliders": 1, "verts": 17, "skinned": True}
    ]

    assert len(report["chains"]) == 1
    ch = report["chains"][0]
    assert list(ch.keys()) == CHAIN_KEYS
    assert ch["key"] == "body:ch0"
    assert ch["piece"] == "body"
    assert ch["chain"] == "ch0"
    assert ch["n"] == 4
    assert ch["bones"] == [30, 31, 300, 301]
    assert ch["params"] == {
        "gravity": -300.0,
        "damping": 0.3,
        "follow": 0.2,
        "spring": 0.06,
        "max_bend_deg": 25.0,
    }
    m = ch["metrics"]
    assert set(m.keys()) == METRIC_KEYS
    # --no-video always writes an integer face_frames (never null in the CLI)
    assert isinstance(m["face_frames"], int) and not isinstance(m["face_frames"], bool)
    assert isinstance(m["inside_frame"], int)
    assert isinstance(m["behind_shoulder_frames"], int)
    assert isinstance(m["swing_deg"], (int, float))
    assert isinstance(m["collision"], dict)
    assert set(m["collision"].keys()) == {"contact_frames", "max_push_cm", "colliders"}
    assert isinstance(m["collision"]["contact_frames"], int)
    assert isinstance(m["collision"]["colliders"], list)

    # text report: old header + one chain row
    text_path = out / "real_report.txt"
    assert text_path.is_file()
    text = text_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert "offline preview only" in lines[0]
    assert "slot=f_equip/pl026_0000" in lines[0]
    assert "chain" in lines[1] and "swing" in lines[1] and "face-frames" in lines[1]
    assert "behind-shoulder-frames" in lines[1]
    assert any(line.startswith("body ch0") for line in lines)

    # Deterministic: a second run writes byte-identical report JSON.
    r2, out2 = _run_sim(tmp_path, zp, "real", "--seq", "1:20", motions=mj, out_name="out_b")
    assert r2.returncode == 0, r2.stderr
    report2_bytes = (out2 / "real_report.json").read_bytes()
    assert report2_bytes == report_bytes
    assert (out2 / "real_report.txt").read_bytes() == text_path.read_bytes()


# --------------------------------------------------------------------------- routine + face metric
def test_pp_sim_routine_and_face_metric_independent_of_fast(tmp_path):
    zp = make_synthetic_zip(tmp_path)

    r_fast, out_fast = _run_sim(
        tmp_path, zp, "routine", "--simple", "--fast", out_name="out_fast"
    )
    assert r_fast.returncode == 0, r_fast.stderr
    assert "Traceback" not in r_fast.stderr

    r_full, out_full = _run_sim(tmp_path, zp, "routine", "--simple", out_name="out_full")
    assert r_full.returncode == 0, r_full.stderr
    assert "Traceback" not in r_full.stderr

    rep_fast_bytes = (out_fast / "routine_report.json").read_bytes()
    rep_full_bytes = (out_full / "routine_report.json").read_bytes()
    # Bug B4 regression: --fast must not change any report number (face metric
    # is computed on the full vertex list, not the render-decimated one).
    assert rep_fast_bytes == rep_full_bytes

    rep = json.loads(rep_fast_bytes.decode("utf-8"))
    assert rep["inputs"]["motion"]["source"] == "routine"
    assert rep["inputs"]["motion"]["frames"] == 541
    assert rep["inputs"]["motion"]["sequence"] is None
    assert rep["counts"]["frames"] == 541
    assert rep["counts"]["fps"] == 60
    assert rep["counts"]["chains"] == 1
    assert rep["warnings"] == []
    m = rep["chains"][0]["metrics"]
    assert isinstance(m["face_frames"], int) and not isinstance(m["face_frames"], bool)
    assert m["face_frames"] > 0  # the synthetic face cluster enters the face box
    assert m["collision"]["contact_frames"] > 0


# --------------------------------------------------------------------------- contact sheet
def test_pp_sim_contact_sheet_png_and_determinism(tmp_path):
    zp = make_synthetic_zip(tmp_path)
    mj = write_tiny_motions(tmp_path / "tiny_motions.json")

    r_a, out_a = _run_sim(
        tmp_path,
        zp,
        "sheet",
        "--contact-sheet",
        "--seq",
        "1:80",
        motions=mj,
        out_name="out_a",
    )
    assert r_a.returncode == 0, r_a.stderr
    assert "CONTACT:" in r_a.stdout
    png_a = out_a / "sheet_contact.png"
    assert png_a.is_file()
    raw = png_a.read_bytes()
    assert raw.startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(png_a) as im:
        assert im.format == "PNG"
        w, h = im.size
        assert w > 0 and h > 0

    r_b, out_b = _run_sim(
        tmp_path,
        zp,
        "sheet",
        "--contact-sheet",
        "--seq",
        "1:80",
        motions=mj,
        out_name="out_b",
    )
    assert r_b.returncode == 0, r_b.stderr
    png_b = out_b / "sheet_contact.png"
    assert png_b.is_file()
    assert hashlib.sha256(png_a.read_bytes()).digest() == hashlib.sha256(png_b.read_bytes()).digest()
    assert png_a.read_bytes() == png_b.read_bytes()


# --------------------------------------------------------------------------- errors / warnings
def test_pp_sim_friendly_errors_and_fallbacks(tmp_path):
    zp = make_synthetic_zip(tmp_path)
    mj = write_tiny_motions(tmp_path / "tiny_motions.json")

    # 1. nonexistent zip
    r = _run(["pp_sim.py", tmp_path / "missing.zip", tmp_path / "out_err", "err", "--no-video"])
    assert r.returncode == 1
    assert r.stderr.startswith("ERROR:")
    assert "Traceback" not in r.stderr

    # 2. bad knobs JSON
    bad_knobs = tmp_path / "bad_knobs.json"
    bad_knobs.write_text("{not valid json", encoding="utf-8")
    r = _run(["pp_sim.py", zp, tmp_path / "out_err", "knobs", "--no-video", "--knobs", bad_knobs])
    assert r.returncode == 1
    assert r.stderr.startswith("ERROR:")
    assert "Traceback" not in r.stderr

    # 3. explicit missing motions file -> friendly fallback warning, exit 0
    r, out = _run_sim(tmp_path, zp, "fallback", motions=tmp_path / "nope_motions.json")
    assert r.returncode == 0, r.stderr
    assert "Traceback" not in r.stderr
    rep = json.loads((out / "fallback_report.json").read_text(encoding="utf-8"))
    assert rep["inputs"]["motion"]["source"] == "routine"
    assert rep["counts"]["frames"] == 541
    codes = [w["code"] for w in rep["warnings"]]
    assert "MOTIONS_FALLBACK" in codes
    assert "MOTIONS_FALLBACK" in r.stdout or "falling back" in r.stdout
    assert "WARNING" in r.stdout or "not found" in r.stdout

    # 4. invalid motions JSON
    bad_mj = tmp_path / "bad_motions.json"
    bad_mj.write_text("{not json", encoding="utf-8")
    r = _run(["pp_sim.py", zp, tmp_path / "out_err", "badmj", "--no-video", "--motions", bad_mj])
    assert r.returncode == 1
    assert r.stderr.startswith("ERROR:")
    assert "Traceback" not in r.stderr

    # 5. motions file missing a requested entry
    short_mj = write_tiny_motions(tmp_path / "short_motions.json", frames_by_entry={"1": 60})
    r = _run([
        "pp_sim.py", zp, tmp_path / "out_err", "short", "--no-video", "--json",
        "--motions", short_mj, "--seq", "1:20,129:10",
    ])
    assert r.returncode == 1
    assert r.stderr.startswith("ERROR:")
    assert "Traceback" not in r.stderr

    # 6. wrapped zip (files under Wrap/nativePC/...) works and warns
    zp_wrap = make_synthetic_zip(tmp_path, "wrapped.zip", wrapper="Wrap")
    r, out = _run_sim(tmp_path, zp_wrap, "wrapped", "--seq", "1:20", motions=mj)
    assert r.returncode == 0, r.stderr
    rep = json.loads((out / "wrapped_report.json").read_text(encoding="utf-8"))
    codes = [w["code"] for w in rep["warnings"]]
    assert "ZIP_SLOT_PREFIX" in codes
    assert rep["inputs"]["slot"] == "f_equip/pl026_0000"
    assert rep["inputs"]["source"] == zp_wrap.name
    assert len(rep["chains"]) == 1

    # 7. --version
    r = _run(["pp_sim.py", "--version"])
    assert r.returncode == 0
    assert "2.0.0" in r.stdout


# --------------------------------------------------------------------------- pp_check
def test_pp_check_clean_and_orphan_strict(tmp_path):
    clean = make_synthetic_zip(tmp_path, "clean.zip")
    orphan = make_synthetic_zip(
        tmp_path, "orphan.zip", ctc_bones=(30, 31, 301), weighted_ids=(300, 301)
    )
    mj = write_tiny_motions(tmp_path / "tiny_motions.json")

    r = _run(["pp_check.py", clean, "--motions", mj])
    assert r.returncode == 0, r.stderr
    payload = json.loads(r.stdout)
    assert list(payload.keys()) == [
        "schema_version",
        "tool",
        "ok",
        "orphans",
        "sim",
        "summary",
    ]
    assert payload["schema_version"] == 1
    assert payload["tool"]["name"] == "pp_check"
    assert payload["tool"]["version"] == "2.0.0"
    assert payload["ok"] is True
    assert payload["orphans"]["ok"] is True
    assert payload["orphans"]["issues"] == []
    assert payload["summary"]["orphan_issues"] == 0
    assert payload["summary"]["chains"] >= 1
    assert payload["sim"]["exit_code"] == 0
    report = payload["sim"]["report"]
    assert report["schema_version"] == 1
    assert report["tool"]["mode"] == "cli"
    assert report["inputs"]["motion"]["source"] == "real"
    assert report["inputs"]["motion"]["frames"] == 492
    assert report["counts"]["fps"] == 60
    assert len(report["chains"]) == payload["summary"]["chains"]

    r = _run(["pp_check.py", orphan, "--motions", mj, "--strict"])
    assert r.returncode == 1
    payload = json.loads(r.stdout)
    assert payload["ok"] is False
    assert payload["orphans"]["ok"] is False
    assert len(payload["orphans"]["issues"]) >= 1
    issue = payload["orphans"]["issues"][0]
    assert issue["kind"] == "orphan_bones"
    assert issue["piece"] == "body"
    assert issue["bones"][0]["bone_id"] == 300
    assert payload["summary"]["orphan_issues"] == len(payload["orphans"]["issues"])
    assert payload["sim"]["exit_code"] == 0
    assert payload["sim"]["report"]["schema_version"] == 1
