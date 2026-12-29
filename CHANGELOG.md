# Changelog

## 2.0.0 — 2026-12-29

### Added

- **Shared solver core** `blender_addon/mhw_physics_preview/mhw_ctc_core.py` (pure Python + numpy): one `.ctc`/`.ccl` chain solver and metric implementation used by both `pp_sim.py` and the Blender add-on (`SOLVER_REV`, `REPORT_SCHEMA_VERSION`).
- **`pp_sim.py`**: `--json` (schema-v1 `<tag>_report.json`), `--follow-fix`, `--trace-json`, `--pen PART:ch0,ch1`, `--seq E:N,E:N`, `--rest-check`, `--contact-sheet` (`<tag>_contact.png`, works with `--no-video`), `--version`; reads zips whose files sit under a wrapper folder before `nativePC/` (warning `ZIP_SLOT_PREFIX`); friendly `ERROR:` messages instead of tracebacks.
- **`pp_orphans.py`**: `--json` (schema-v1 report with per-bone details `{bone_id, verts, max_weight}`), wrapper-folder zip detection, weighted physics bones with no `.ctc` reported as `missing_ctc` (blank placeholder pieces stay silent), `--include-helm`.
- **`pp_diff.py`**: A/B compare two schema-v1 reports (text table or `--json` deltas, regression/improved flags, verdict).
- **`pp_check.py`**: one-shot build check (orphans + `pp_sim.py --no-video --json`), single JSON object.
- **`pp_headless.py`**: headless Blender runner (`--verify` / bake, `--json`, `--quiet`, `--motion`, `--motions`, `--frames`, `--knobs` / scale flags, `--follow-fix`, `--use-ccl`, `--save-blend`), stdout JSON between `MHWPP_JSON_BEGIN` / `MHWPP_JSON_END`, exit codes 0/1/2; works with `--factory-startup` (reads raw Model Editor property groups).
- **Blender add-on 2.0**: Blender 4.4+ with `blender_manifest.toml`; **Verify Scene** operator / `verify_scene()`; schema-v1 JSON report in `scene.mhw_physics_preview.report_json` and on the API; add-on metrics (`inside_cm`, `settle_s`, `behind_shoulder_frames`, per-collider contact frames and max push); real `MHW_CCL_SPHERE` / `MHW_CCL_CAPSULE` collider reader with legacy `CCL_<piece>_..._B<id>` mesh fallback; motion auto-fallback to the routine when `motions.json` is missing (`MOTIONS_FALLBACK`).
- **Tooling/docs**: `scripts/build_addon_zip.py` (deterministic add-on zip `dist/mhw_physics_preview-2.0.0.zip`), pytest suite (`tests/`) with synthetic `.mod3`/`.ctc`/`.ccl`/zip/motions builders and a Blender smoke test (`tests/blender_smoke.py` + `tests/test_blender_smoke.py`), GitHub Actions CI, `docs/REPORT_SCHEMA.md`, `AGENTS.md`, `CHANGELOG.md`.

### Changed

- `pp_sim.py` now runs on the shared core (`mhw_ctc_core.simulate`); JSON `counts` includes `fps`.
- **Face metric definition**: `face_frames` is computed on the full mesh every frame (frame > 60, > 8 vertices in the face box after frame 60 had <= 3); values differ from add-on 1.2. In the add-on `face_frames` is always `null` (`FACE_METRIC_UNAVAILABLE`, needs mesh weights).
- **Add-on 2.0 behaviour**: piece labels come from whole-word `helm`/`body`/`arm`/`wst`/`leg` tokens in the armature object/data name (not `f_bodyNNN_NNNN` regex only); oval bend limits use the node's `WidthRate` (was hardcoded 1.0); **Gravity** from `mhw_ctc_chain` is converted ×100 back to cm/s² (was used unscaled, 100× too weak); capsule `EndPos` is relative to the end bone (was the start bone); real motions simulate 492 frames (was 493); scene-animation mode keys chain fingers into a tagged **copy** of the action and restores scene fps/range/frame; the `Frames` setting is total frames (indices `0..Frames-1`; default 492, set 541 for the full CLI routine); **Follow fix** is on by default.
- Orphan check: missing `.ctc` on a piece with weighted physics bones is reported as `missing_ctc`; blank pieces without physics weights stay silent.

### Fixed

- `mod3w.py` 8-weight codec: the four extra byte weights are decoded on the `/1023` scale (byte 255 → 0.2493), not `/255` (which read 255 as 1.0).
- `pp_sim.py` face-frames no longer depends on video rendering or `--fast` / `--no-video` (it previously used the render-decimated vertex list; `--fast` could change report numbers).
- `mhw_ctc_core.simulate()` no longer raises `UnboundLocalError` (`CA`/`CB`/`CAB`/`CL2`/`CR`) for pieces with no colliders.
- Add-on legacy CCL mesh fallback only attaches same-piece meshes; model-editor CCL objects read world-rest coordinates relative to each bone's rest pose so posing the armature does not change the next bake.
- JSON report `counts.fps` is always present (`make_report`).

## 1.2.0 — 2026-12-16

- Blender add-on 1.2: real hunter motions support, follow fix, shared hunter skeleton across armour pieces.

## Earlier releases

- Blender add-on: bake and play the chain physics in the viewport.
- Initial release: offline MHW `.ctc`/`.ccl` physics previewer, orphan bone checker, `pp_lmt_dump.py`, `mod3bones.py`, `mod3w.py`.
