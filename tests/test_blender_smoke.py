"""Pytest wrapper for the Blender add-on smoke test + pp_headless.py runs.

Skips automatically when no Blender is found. Set ``BLENDER_BIN`` to test a
specific Blender; otherwise every available candidate (PATH, then the two
known Windows installs) is tested.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SMOKE_SCRIPT = ROOT / "tests" / "blender_smoke.py"
HEADLESS = ROOT / "pp_headless.py"
KNOWN_BLENDERS = [
    r"C:\Users\ACER\Desktop\mhw-mod\tools\blender-4.5.9-windows-x64\blender.exe",
    r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe",
]


def _find_blenders():
    env = os.environ.get("BLENDER_BIN")
    if env:
        p = Path(env)
        return [str(p)] if p.is_file() else []
    found = []
    w = shutil.which("blender")
    if w:
        found.append(w)
    seen = {f.lower() for f in found}
    for cand in KNOWN_BLENDERS:
        if Path(cand).is_file() and cand.lower() not in seen:
            seen.add(cand.lower())
            found.append(cand)
    return found


BLENDERS = _find_blenders()


def _blender_id(path):
    p = Path(path)
    return p.parent.name or p.name


def _run_blender(blender, args, timeout=240):
    cmd = [str(blender), "-b", "--factory-startup", *[str(a) for a in args]]
    return subprocess.run(
        cmd,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _json_between_markers(stdout):
    lines = stdout.splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.strip() == "MHWPP_JSON_BEGIN":
            start = i + 1
            break
    assert start is not None, "MHWPP_JSON_BEGIN not found in stdout"
    for j in range(start, len(lines)):
        if lines[j].strip() == "MHWPP_JSON_END":
            return json.loads("\n".join(lines[start:j]))
    raise AssertionError("MHWPP_JSON_END not found in stdout")


@pytest.fixture(scope="module")
def smoke_runs(tmp_path_factory):
    if not BLENDERS:
        pytest.skip("Blender not found (set BLENDER_BIN or install Blender 4.4+)")
    runs = {}
    for blender in BLENDERS:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", _blender_id(blender))
        tmpdir = tmp_path_factory.mktemp(f"blender_smoke_{safe}")
        r = _run_blender(blender, ["-P", SMOKE_SCRIPT, "--", tmpdir], timeout=240)
        runs[blender] = (tmpdir, r)
    return runs


@pytest.mark.skipif(not BLENDERS, reason="Blender not found (set BLENDER_BIN or install Blender 4.4+)")
@pytest.mark.parametrize("blender", BLENDERS or ["<none>"], ids=[_blender_id(b) for b in BLENDERS] or ["none"])
def test_blender_smoke_script(blender, smoke_runs):
    tmpdir, r = smoke_runs[blender]
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    assert r.returncode == 0, f"Blender smoke failed (rc={r.returncode}):\n{out[-4000:]}"
    assert "SMOKE_OK" in r.stdout, out[-4000:]
    assert "SMOKE_FAILED" not in r.stdout
    assert "FAIL " not in r.stdout
    assert "SAVED" in r.stdout
    smoke_blend = tmpdir / "smoke.blend"
    assert smoke_blend.is_file() and smoke_blend.stat().st_size > 0


@pytest.mark.skipif(not BLENDERS, reason="Blender not found (set BLENDER_BIN or install Blender 4.4+)")
@pytest.mark.parametrize("blender", BLENDERS or ["<none>"], ids=[_blender_id(b) for b in BLENDERS] or ["none"])
def test_pp_headless_verify_bake_verify(blender, smoke_runs):
    tmpdir, smoke_res = smoke_runs[blender]
    blend = tmpdir / "smoke.blend"
    assert blend.is_file(), "smoke.blend missing (smoke script failed?)"

    # 1. --verify --json out1.json (prints the JSON block + writes the file)
    out1 = tmpdir / "verify1.json"
    r1 = _run_blender(
        blender,
        [blend, "-P", HEADLESS, "--", "--verify", "--json", out1],
        timeout=240,
    )
    stdout1 = r1.stdout or ""
    assert r1.returncode == 0, f"pp_headless --verify failed:\n{r1.stdout[-3000:]}\n{r1.stderr[-3000:]}"
    payload1 = _json_between_markers(stdout1)
    assert payload1["schema_version"] == 1
    assert payload1["tool"]["name"] == "mhw-physics-preview"
    assert payload1["tool"]["mode"] == "blender_addon"
    assert payload1["tool"]["version"] == "2.0.0"
    assert payload1["ok"] is True
    assert payload1["errors"] == []
    assert payload1["counts"]["chains"] >= 1
    assert payload1["counts"]["fps"] == 60
    assert payload1["colliders"].get("body") == 1
    assert payload1["inputs"]["blender_version"]
    codes1 = [w["code"] for w in payload1["warnings"]]
    assert "FACE_METRIC_UNAVAILABLE" in codes1
    for key in ("blender_version", "armatures", "colliders", "motions", "summary"):
        assert key in payload1, key
    if payload1["inputs"]["motion"]["source"] == "routine":
        assert "MOTIONS_FALLBACK" in codes1
    assert out1.is_file()
    assert json.loads(out1.read_text(encoding="utf-8")) == payload1

    # 2. --motion routine --frames 20 --json out2.json --quiet (bake, no block)
    out2 = tmpdir / "bake20.json"
    r2 = _run_blender(
        blender,
        [blend, "-P", HEADLESS, "--", "--motion", "routine", "--frames", "20", "--json", out2, "--quiet"],
        timeout=240,
    )
    assert r2.returncode == 0, f"pp_headless bake failed:\n{r2.stdout[-3000:]}\n{r2.stderr[-3000:]}"
    assert "MHWPP_JSON_BEGIN" not in (r2.stdout or "")
    assert out2.is_file()
    payload2 = json.loads(out2.read_text(encoding="utf-8"))
    assert payload2["schema_version"] == 1
    assert payload2["tool"]["mode"] == "blender_addon"
    assert payload2["errors"] == []
    assert payload2["inputs"]["motion"]["source"] == "routine"
    assert payload2["counts"]["frames"] == 20
    assert payload2["counts"]["fps"] == 60
    assert payload2["counts"]["chains"] >= 1
    codes2 = [w["code"] for w in payload2["warnings"]]
    assert "FACE_METRIC_UNAVAILABLE" in codes2
    assert all(c["metrics"]["face_frames"] is None for c in payload2["chains"])

    # 3. --verify --json out3.json still works after the bake
    out3 = tmpdir / "verify3.json"
    r3 = _run_blender(
        blender,
        [blend, "-P", HEADLESS, "--", "--verify", "--json", out3],
        timeout=240,
    )
    assert r3.returncode == 0, f"pp_headless second verify failed:\n{r3.stdout[-3000:]}\n{r3.stderr[-3000:]}"
    payload3 = _json_between_markers(r3.stdout or "")
    assert payload3["ok"] is True
    assert payload3["schema_version"] == 1
    assert out3.is_file()
    assert json.loads(out3.read_text(encoding="utf-8")) == payload3
