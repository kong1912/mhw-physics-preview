# AGENTS.md — mhw-physics-preview

Short guide for AI coding agents working in this repository.

## What this repo is

Offline **Monster Hunter: World / Iceborne** `.ctc` / `.ccl` chain-physics previewer:
a pure-Python CLI (`pp_sim.py`), orphan physics-bone checker (`pp_orphans.py`),
report diff / one-shot check tools (`pp_diff.py`, `pp_check.py`), a Blender 4.4+
add-on (`blender_addon/mhw_physics_preview/`) and a headless Blender runner
(`pp_headless.py`). CLI and add-on share one numpy solver core
(`blender_addon/mhw_physics_preview/mhw_ctc_core.py`).

## Layout

| Path | What |
|---|---|
| `pp_sim.py` | CLI simulator / video / report writer (`__version__`) |
| `pp_orphans.py` | Orphan physics-bone checker (`--json`, `--strict`) |
| `pp_diff.py` | A/B diff of two schema-v1 report JSONs |
| `pp_check.py` | One-shot orphans + sim JSON check |
| `pp_headless.py` | Run inside `blender -b` to verify/bake and emit JSON |
| `pp_lmt_dump.py` | Dumps hunter clips from your own `.lmt` to `motions.json` (needs MHW-FreeKinetics) |
| `mod3bones.py`, `mod3w.py`, `pp_knobs.json` | `.mod3` parsers / weight codec / default knobs |
| `blender_addon/mhw_physics_preview/` | Add-on: `mhw_ctc_core.py` (shared solver), `solver.py`, `scene_io.py`, `bake.py`, `version.py`, `__init__.py`, `blender_manifest.toml` |
| `blender_addon/README.md` | Add-on user guide |
| `scripts/build_addon_zip.py` | Deterministic add-on zip → `dist/mhw_physics_preview-<ver>.zip` |
| `docs/REPORT_SCHEMA.md` | JSON schema v1, warning/error codes, exit codes |
| `tests/` | Pytest suite (synthetic data only) + `blender_smoke.py` |
| `README.md`, `CHANGELOG.md`, `LICENSE` | User docs / history / MIT |

## Golden rules

1. **No game assets.** Never commit `motions.json` or any Capcom `.lmt` / `.mod3` / `.ctc` / `.ccl` / `.tex` / `.zip` file. Tests build tiny synthetic bytes in code.
2. **Offline preview only.** Numbers are for **relative A/B comparisons**, never an in-game verdict. Do not claim `[confirmed in game]` from a preview or render.
3. **Do not modify input zips or user files.** Read inputs; write outputs only to the requested output dir / temp dirs.
4. **Deterministic outputs.** Same inputs → byte-identical `<tag>_report.json` and contact sheet PNG. `--fast` changes video rendering only, never report numbers.
5. **Version bumps.** A release bumps `blender_addon/mhw_physics_preview/version.py`, `__init__.py` `bl_info["version"]` and `pp_sim.py` `__version__` together (keep `pp_orphans.py`, `pp_diff.py`, `pp_check.py`, `mod3w.py`, `scripts/build_addon_zip.py` and `blender_manifest.toml` in sync). `tests/test_diff_and_tools.py` checks that `version.py` and `bl_info` agree.
6. **Schema changes.** Any change to the JSON report shape bumps `mhw_ctc_core.REPORT_SCHEMA_VERSION` and updates `docs/REPORT_SCHEMA.md` (plus `pp_diff.py` if its input schema changes).
7. **Synthetic tests only.** Add tests with new behaviour; keep the suite fast and offline (Blender tests skip when no Blender is found).

## Quick commands

```bash
pip install -r requirements.txt -r requirements-dev.txt

python -m pytest -q                      # all tests (~40 s with Blender installed)
python -m pytest tests/test_core.py -q   # one file
python scripts/build_addon_zip.py        # dist/mhw_physics_preview-2.0.0.zip
python scripts/build_addon_zip.py --out dist

# CLI tools
python pp_orphans.py mod.zip --json
python pp_sim.py mod.zip out tag --no-video --json --motions motions.json
python pp_diff.py old_report.json new_report.json --json
python pp_check.py mod.zip --motions motions.json
python pp_sim.py mod.zip out tag --simple --no-video --json --contact-sheet

# Blender standalone smoke (prints PASS/FAIL lines, SAVED <blend>, SMOKE_OK)
blender -b --factory-startup -P tests/blender_smoke.py -- <tmpdir>
BLENDER_BIN=/path/to/blender python -m pytest tests/test_blender_smoke.py -q

# Headless add-on (inside Blender, no Model Editor add-on needed)
blender -b scene.blend -P pp_headless.py -- --verify --json out/verify.json
blender -b scene.blend -P pp_headless.py -- --motion routine --frames 60 --json out/report.json --quiet
blender -b scene.blend -P pp_headless.py -- --motion real --motions motions.json --json out/report.json --save-blend out/baked.blend
```

## Agent contracts

- **Exit codes:** `0` success; `1` user-data error (bad zip/slot, missing entries, sim failed, `--strict` findings, add-on `errors` or verify `ok: false`); `2` bad command line / internal error. CLI tools print `ERROR: <message>` on stderr with no traceback. Full table: `docs/REPORT_SCHEMA.md`.
- **Headless JSON sentinel:** `pp_headless.py` prints one compact JSON object between `MHWPP_JSON_BEGIN` and `MHWPP_JSON_END` on stdout (unless `--quiet` with a JSON file). Parse only between the markers; Blender log lines stay outside.
- **Report JSON:** schema v1 in `docs/REPORT_SCHEMA.md`. `pp_sim.py --json` → `<out_dir>/<tag>_report.json`; `pp_headless.py --json PATH` → `PATH`; add-on API returns the dict (`bake_scene` / `verify_scene`); `verify_scene` adds `ok`, `blender_version`, `armatures`, `colliders`, `chain_counts`, `motions`, `summary`.
- **Warnings vs errors:** missing `motions.json` in real mode is a warning (`MOTIONS_FALLBACK`) and exit 0; an unreadable `motions.json` is an error (`MOTIONS_INVALID`, exit 1). `face_frames` is `null` in add-on reports (`FACE_METRIC_UNAVAILABLE`), an integer in `pp_sim.py`.
- **`--follow-fix`:** off in `pp_sim.py` unless `--follow-fix`; on by default in the add-on. Keep this difference in mind when comparing CLI and add-on numbers.

## Outputs

- `pp_sim.py`: everything goes to `<out_dir>/<tag>*` — `.mp4`, `_report.txt`, `_report.json`, `_contact.png`, `_trace.json`, `_pen.json`, `_restcheck.json`. These names are git-ignored.
- `pp_headless.py --save-blend` and `pp_sim.py` never overwrite input files. `pp_check.py` uses a temp dir unless `--out` / `--keep` is given.
- Tests write only to pytest `tmp_path` / `tmp_path_factory`; never leave outputs in the repo.

## Tests layout & how to add

- `tests/conftest.py` — synthetic hunter piece (`SynthPiece`, `make_piece`, `make_chain`, `run_sim`) and synthetic `.mod3` / `.ctc` / `.ccl` / `.zip` / `motions.json` builders.
- `tests/test_core.py` — solver core unit tests (determinism, golden snapshot, follow_fix, limits, collision, proxy, scene mode, RealMotion, timing, knobs, `make_report`, `align`).
- `tests/test_parsers_and_orphans.py` — `mod3bones`, `mod3w` (4-weight + 8-weight `/1023`), `pp_orphans` details + CLI.
- `tests/test_diff_and_tools.py` — `pp_diff`, `build_addon_zip.py`, tool `--version`/`--help`.
- `tests/test_cli.py` — end-to-end `pp_sim.py` (JSON, determinism, routine, face metric vs `--fast`, contact sheet, friendly errors/fallbacks, wrapped zip) and `pp_check.py`.
- `tests/blender_smoke.py` — standalone Blender smoke script (also saves `smoke.blend` for `pp_headless.py`).
- `tests/test_blender_smoke.py` — pytest wrapper: runs the smoke script and `pp_headless.py` verify/bake/verify for every Blender found (`BLENDER_BIN`, `blender` on PATH, or the two known Windows installs); skips when none.

New tests: build bytes/fixtures in code (no game data), use small frame counts, put helpers in `conftest.py`, keep each test under a few seconds. Write a test for every bug fix.

## Known limitations

See the **Known Simulator Limitations** section of `README.md` (proprietary solver math, ignored node rest frames, half node collision radius, follow/sprint behaviour, no chain-to-chain collision, add-on `face_frames: null`, 492 vs 541 frame settings, gravity/capsule-end changes vs 1.2).
