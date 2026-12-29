"""Tests for pp_diff.py, scripts/build_addon_zip.py and CLI tool metadata."""
from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
import sys
import zipfile

import pytest

import pp_diff
from conftest import ADDON_DIR, ROOT

DIFF_KEYS = ["schema_version", "old", "new", "summary", "verdict", "chains", "regressions"]
SUMMARY_KEYS = ["chains_old", "chains_new", "added", "removed", "changed", "regressions"]
DELTA_KEYS = [
    "swing_deg",
    "moved_cm",
    "inside_cm",
    "settle_s",
    "contact_frames",
    "max_push_cm",
]
CHAIN_ENTRY_KEYS = ["key", "status", "deltas", "flags"]


def _run(args, cwd=ROOT):
    return subprocess.run(
        [sys.executable, *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


# --------------------------------------------------------------------------- report helpers
def make_chain(
    key,
    *,
    swing=10.0,
    moved=5.0,
    inside=0.0,
    settle=0.5,
    contact=0,
    push=0.0,
):
    return {
        "key": key,
        "metrics": {
            "swing_deg": swing,
            "moved_cm": moved,
            "inside_cm": inside,
            "settle_s": settle,
            "face_frames": None,
            "collision": {
                "contact_frames": contact,
                "max_push_cm": push,
                "colliders": [],
            },
        },
    }


def make_report(*chains):
    return {"schema_version": 1, "tool": {"name": "mhw-physics-preview"}, "chains": list(chains)}


def write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def diff_via_cli(tmp_path, old_payload, new_payload):
    old_p = tmp_path / "old_report.json"
    new_p = tmp_path / "new_report.json"
    write_json(old_p, old_payload)
    write_json(new_p, new_payload)
    r = _run(["pp_diff.py", str(old_p), str(new_p), "--json"])
    return r, old_p, new_p


def entry_by_key(payload):
    return {c["key"]: c for c in payload["chains"]}


# --------------------------------------------------------------------------- regression flags
REGRESSION_CASES = [
    # (flag, old kwargs, new kwargs)
    ("new_collision", dict(contact=0, push=0.0), dict(contact=1, push=0.1)),
    ("more_pushes", dict(contact=2, push=0.2), dict(contact=5, push=0.2)),
    ("deeper_push", dict(contact=1, push=0.2), dict(contact=1, push=0.9)),
    ("more_swing", dict(swing=10.0), dict(swing=16.0)),
    ("more_inside", dict(inside=0.0), dict(inside=1.2)),
    ("slower_settle", dict(settle=0.5), dict(settle=0.9)),
]

IMPROVED_CASES = [
    ("no_collision", dict(contact=1, push=0.2), dict(contact=0, push=0.0)),
    ("fewer_pushes", dict(contact=5, push=0.2), dict(contact=2, push=0.2)),
    ("less_swing", dict(swing=20.0), dict(swing=10.0)),
    ("less_inside", dict(inside=2.0), dict(inside=0.5)),
    ("faster_settle", dict(settle=0.8), dict(settle=0.2)),
]


def test_flag_constants_match_docs():
    assert pp_diff.REGRESSION_FLAGS == (
        "new_collision",
        "more_pushes",
        "deeper_push",
        "more_swing",
        "more_inside",
        "slower_settle",
    )
    assert pp_diff.IMPROVED_FLAGS == (
        "no_collision",
        "fewer_pushes",
        "less_swing",
        "less_inside",
        "faster_settle",
    )
    assert pp_diff.DELTA_KEYS == tuple(DELTA_KEYS)


@pytest.mark.parametrize("flag,old_kw,new_kw", REGRESSION_CASES)
def test_regression_flag_isolated_via_build_diff(flag, old_kw, new_kw):
    old = {"body:ch0": make_chain("body:ch0", **old_kw)}
    new = {"body:ch0": make_chain("body:ch0", **new_kw)}
    diff = pp_diff.build_diff(old, new, "old.json", "new.json")
    assert diff["verdict"] == "regression"
    entry = diff["chains"][0]
    assert entry["status"] == "changed"
    assert entry["flags"] == [flag]
    assert len(diff["regressions"]) == 1
    assert diff["regressions"][0].startswith(f"body:ch0: {flag}")


@pytest.mark.parametrize("flag,old_kw,new_kw", IMPROVED_CASES)
def test_improved_flag_isolated_via_build_diff(flag, old_kw, new_kw):
    old = {"body:ch0": make_chain("body:ch0", **old_kw)}
    new = {"body:ch0": make_chain("body:ch0", **new_kw)}
    diff = pp_diff.build_diff(old, new, "old.json", "new.json")
    assert diff["verdict"] == "improved"
    entry = diff["chains"][0]
    assert entry["status"] == "changed"
    assert entry["flags"] == [flag]
    assert diff["regressions"] == []


# --------------------------------------------------------------------------- CLI regression
def test_cli_regression_all_flags_json_shape(tmp_path):
    base = dict(swing=10.0, moved=5.0, inside=0.0, settle=0.5, contact=0, push=0.0)
    old_chains = []
    new_chains = []
    for flag, old_kw, new_kw in REGRESSION_CASES:
        key = f"body:{flag}"
        old_chain = dict(base)
        old_chain.update(old_kw)
        new_chain = dict(base)
        new_chain.update(new_kw)
        old_chains.append(make_chain(key, **old_chain))
        new_chains.append(make_chain(key, **new_chain))

    r, old_p, new_p = diff_via_cli(tmp_path, make_report(*old_chains), make_report(*new_chains))
    assert r.returncode == 0, r.stderr
    assert r.stderr == ""
    payload = json.loads(r.stdout)

    assert list(payload.keys()) == DIFF_KEYS
    assert payload["schema_version"] == 1
    assert payload["old"] == old_p.name
    assert payload["new"] == new_p.name
    assert payload["verdict"] == "regression"

    assert list(payload["summary"].keys()) == SUMMARY_KEYS
    assert payload["summary"] == {
        "chains_old": 6,
        "chains_new": 6,
        "added": 0,
        "removed": 0,
        "changed": 6,
        "regressions": 6,
    }

    assert len(payload["chains"]) == 6
    for entry in payload["chains"]:
        assert list(entry.keys()) == CHAIN_ENTRY_KEYS
        assert list(entry["deltas"].keys()) == DELTA_KEYS
        assert entry["status"] == "changed"

    by_key = entry_by_key(payload)
    for flag, _old_kw, _new_kw in REGRESSION_CASES:
        entry = by_key[f"body:{flag}"]
        assert entry["flags"] == [flag], flag

    assert len(payload["regressions"]) == 6
    for flag, _old_kw, _new_kw in REGRESSION_CASES:
        prefix = f"body:{flag}: {flag} ("
        assert any(line.startswith(prefix) for line in payload["regressions"]), flag

    # Text mode also runs and prints the verdict.
    r_text = _run(["pp_diff.py", str(old_p), str(new_p)])
    assert r_text.returncode == 0, r_text.stderr
    assert "Verdict: regression" in r_text.stdout
    assert "Regressions:" in r_text.stdout


def test_cli_improved_and_neutral(tmp_path):
    # improved: 5 chains, one per improved flag
    base = dict(swing=10.0, moved=5.0, inside=0.0, settle=0.5, contact=0, push=0.0)
    old_chains = []
    new_chains = []
    for flag, old_kw, new_kw in IMPROVED_CASES:
        key = f"body:{flag}"
        oc = dict(base)
        oc.update(old_kw)
        nc = dict(base)
        nc.update(new_kw)
        old_chains.append(make_chain(key, **oc))
        new_chains.append(make_chain(key, **nc))

    r, _old_p, _new_p = diff_via_cli(tmp_path, make_report(*old_chains), make_report(*new_chains))
    assert r.returncode == 0, r.stderr
    payload = json.loads(r.stdout)
    assert list(payload.keys()) == DIFF_KEYS
    assert payload["verdict"] == "improved"
    assert payload["regressions"] == []
    assert payload["summary"]["regressions"] == 0
    assert payload["summary"]["changed"] == 5
    by_key = entry_by_key(payload)
    for flag, _old_kw, _new_kw in IMPROVED_CASES:
        assert by_key[f"body:{flag}"]["flags"] == [flag]

    # neutral: same + slightly changed + added + removed
    old_neutral = make_report(
        make_chain("body:same"),
        make_chain("body:tiny_change", swing=10.0),
        make_chain("body:removed"),
    )
    new_neutral = make_report(
        make_chain("body:same"),
        make_chain("body:tiny_change", swing=11.0),
        make_chain("body:added"),
    )
    r, _old_p, _new_p = diff_via_cli(tmp_path, old_neutral, new_neutral)
    assert r.returncode == 0, r.stderr
    payload = json.loads(r.stdout)
    assert payload["verdict"] == "neutral"
    assert payload["regressions"] == []
    assert payload["summary"] == {
        "chains_old": 3,
        "chains_new": 3,
        "added": 1,
        "removed": 1,
        "changed": 1,
        "regressions": 0,
    }
    by_key = entry_by_key(payload)
    assert by_key["body:same"]["status"] == "same"
    assert by_key["body:same"]["flags"] == []
    assert all(v == 0.0 or v is None for v in by_key["body:same"]["deltas"].values())

    tiny = by_key["body:tiny_change"]
    assert tiny["status"] == "changed"
    assert tiny["flags"] == []
    assert tiny["deltas"]["swing_deg"] == pytest.approx(1.0)
    assert tiny["deltas"]["moved_cm"] == pytest.approx(0.0)

    added = by_key["body:added"]
    assert added["status"] == "added"
    assert added["flags"] == []
    assert all(v is None for v in added["deltas"].values())

    removed = by_key["body:removed"]
    assert removed["status"] == "removed"
    assert removed["flags"] == []
    assert all(v is None for v in removed["deltas"].values())


def test_cli_bad_reports_exit_1_with_error_stderr(tmp_path):
    good = write_json(tmp_path / "good.json", make_report(make_chain("body:ch0")))
    missing = tmp_path / "missing.json"

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")

    bad_schema = write_json(tmp_path / "schema2.json", {"schema_version": 2, "chains": []})
    no_chains = write_json(tmp_path / "nochains.json", {"schema_version": 1})
    bad_chain = write_json(tmp_path / "badchain.json", {"schema_version": 1, "chains": [{}]})

    cases = [
        (missing, good),
        (good, bad_json),
        (bad_schema, good),
        (good, no_chains),
        (good, bad_chain),
    ]
    for old_p, new_p in cases:
        r = _run(["pp_diff.py", str(old_p), str(new_p), "--json"])
        assert r.returncode == 1, (old_p.name, new_p.name, r.stdout, r.stderr)
        assert r.stderr.startswith("ERROR:"), (old_p.name, new_p.name, r.stderr)
        assert r.stdout == ""


# --------------------------------------------------------------------------- add-on zip build
def expected_addon_version():
    """Version per build_addon_zip.py: bl_info['version'] from __init__.py, else version.py."""
    bl = None
    init_src = (ADDON_DIR / "__init__.py").read_text(encoding="utf-8")
    tree = ast.parse(init_src)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target.id]
            value = node.value
        else:
            continue
        if "bl_info" in targets and isinstance(value, ast.Dict):
            for k, v in zip(value.keys, value.values):
                if isinstance(k, ast.Constant) and k.value == "version":
                    parsed = ast.literal_eval(v)
                    if isinstance(parsed, (tuple, list)) and parsed:
                        nums = [int(x) for x in parsed]
                        while len(nums) < 3:
                            nums.append(0)
                        bl = ".".join(str(x) for x in nums[:3])

    dv = None
    ver_path = ADDON_DIR / "version.py"
    if ver_path.is_file():
        vtree = ast.parse(ver_path.read_text(encoding="utf-8"))
        for node in vtree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets
            ):
                dv = ast.literal_eval(node.value)
    if bl is not None and dv is not None:
        assert bl == dv, f"bl_info version {bl} != version.py {dv}"
    return bl or dv


def _source_zip_names():
    expected = []
    for path in ADDON_DIR.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(ADDON_DIR)
        if any(part == "__pycache__" for part in rel.parts[:-1]):
            continue
        if rel.name == ".DS_Store" or rel.name.endswith((".pyc", ".pyo")):
            continue
        expected.append(f"mhw_physics_preview/{rel.as_posix()}")
    return sorted(expected)


def test_build_addon_zip_deterministic_and_complete(tmp_path):
    expected_version = expected_addon_version()
    assert isinstance(expected_version, str) and re.fullmatch(r"\d+\.\d+\.\d+", expected_version)

    out_a = tmp_path / "a"
    out_b = tmp_path / "b"
    r_a = _run(["scripts/build_addon_zip.py", "--out", str(out_a)])
    assert r_a.returncode == 0, r_a.stderr
    lines = r_a.stdout.strip().splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("OUTPUT: ")
    assert lines[1].startswith("SHA256: ")
    out_path = out_a / f"mhw_physics_preview-{expected_version}.zip"
    assert lines[0].split("OUTPUT: ", 1)[1].strip() == str(out_path)
    assert out_path.is_file()
    sha_a = lines[1].split("SHA256: ", 1)[1].strip()
    assert sha_a == hashlib.sha256(out_path.read_bytes()).hexdigest()

    with zipfile.ZipFile(out_path) as zf:
        names = zf.namelist()
        assert zf.testzip() is None
    assert all(n.startswith("mhw_physics_preview/") for n in names)
    for required in (
        "mhw_physics_preview/__init__.py",
        "mhw_physics_preview/mhw_ctc_core.py",
        "mhw_physics_preview/solver.py",
    ):
        assert required in names, required
    if (ADDON_DIR / "blender_manifest.toml").is_file():
        assert "mhw_physics_preview/blender_manifest.toml" in names
    assert not any("__pycache__" in n or n.endswith((".pyc", ".pyo")) for n in names)
    assert names == _source_zip_names()

    r_b = _run(["scripts/build_addon_zip.py", "--out", str(out_b)])
    assert r_b.returncode == 0, r_b.stderr
    out_path_b = out_b / f"mhw_physics_preview-{expected_version}.zip"
    assert out_path_b.is_file()
    sha_b = r_b.stdout.strip().splitlines()[1].split("SHA256: ", 1)[1].strip()
    assert sha_a == sha_b
    assert out_path.read_bytes() == out_path_b.read_bytes()

    # Rebuilding into the same folder overwrites in place with the same bytes.
    r_c = _run(["scripts/build_addon_zip.py", "--out", str(out_a)])
    assert r_c.returncode == 0, r_c.stderr
    assert r_c.stdout.strip().splitlines()[1].split("SHA256: ", 1)[1].strip() == sha_a


# --------------------------------------------------------------------------- tool metadata / help
def test_tool_version_and_help_commands():
    r = _run(["pp_orphans.py", "--version"])
    assert r.returncode == 0 and "pp_orphans.py" in r.stdout

    r = _run(["pp_orphans.py", "--help"])
    assert r.returncode == 0 and "usage:" in r.stdout.lower() and "--strict" in r.stdout

    r = _run(["pp_diff.py", "--version"])
    assert r.returncode == 0 and "pp_diff.py" in r.stdout

    r = _run(["pp_diff.py", "--help"])
    assert r.returncode == 0 and "usage:" in r.stdout.lower() and "--json" in r.stdout

    if (ROOT / "pp_check.py").is_file():
        r = _run(["pp_check.py", "--help"])
        assert r.returncode == 0, r.stderr
        assert "usage:" in r.stdout.lower()
