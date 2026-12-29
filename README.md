# MHW Physics Preview

An offline **Monster Hunter: World / Iceborne** `.ctc` / `.ccl` cloth & hair chain physics previewer, orphan physics-bone checker and Blender add-on.

Simulate any character or armor mod `.zip` outside the game to render a front/side preview video (`<tag>.mp4`) and a per-chain quantitative report (`<tag>_report.txt` / `<tag>_report.json`) before launching MHW — or run the same solver inside Blender on your real mesh.

**Version 2.0.0** — one shared solver core (`mhw_ctc_core.py`) for the CLI and the Blender add-on, machine-readable JSON reports, a headless Blender runner for AI agents, real CCL collider reading, and a set of correctness fixes (see [CHANGELOG.md](CHANGELOG.md)).

> **Companion AI Skills Repository:** Looking for full MHW character/armor modding workflows, verified `.ctc`/`.ccl` tuning recipes, Blender add-on operator guides, and binary format references? See **[MHW-model-modding-skills](https://github.com/kong1912/MHW-model-modding-skills)**.

> **Copyright Notice:** This repository contains **only Python code and documentation**. It does **not** bundle `motions.json` or any Capcom `.lmt` / `.mod3` / `.ctc` / `.ccl` game assets. It works out of the box with a built-in procedural motion routine, or you can dump real hunter motions from your own unpacked MHW files with `pp_lmt_dump.py`. Never commit `motions.json`.

---

## What's New in 2.0

- **Shared solver core.** `blender_addon/mhw_physics_preview/mhw_ctc_core.py` is the only place the chain maths live; `pp_sim.py` and the Blender add-on both call it, so their numbers cannot drift apart.
- **Machine-readable reports (schema v1).** `pp_sim.py --json`, `pp_headless.py --json` and the add-on API write the same JSON shape (`docs/REPORT_SCHEMA.md`); `pp_diff.py` compares two reports (A/B) and `pp_check.py` runs orphans + sim in one shot.
- **Headless Blender runner.** `pp_headless.py --verify` / bake from the command line without the Model Editor add-on enabled; the add-on has a **Verify Scene** operator and `bake_scene` / `verify_scene` / `clear_preview` functions.
- **Real CCL reader in the add-on.** `MHW_CCL_SPHERE` / `MHW_CCL_CAPSULE` objects bound to bones are read as colliders, with the old `CCL_<piece>_..._B<id>` mesh names only as a same-piece fallback.
- **New `pp_sim.py` tools.** `--json`, `--follow-fix`, `--trace-json`, `--pen`, `--seq`, `--rest-check`, `--contact-sheet`, `--version`, wrapper-folder zips, friendly `ERROR:` messages.
- **Fixes.** 8-weight `.mod3` byte weights are decoded on the `/1023` scale; face-frames is computed on the full mesh every frame (no longer changed by `--fast`); the add-on reads the gravity value ×100, capsule end offsets from the end bone, and uses the oval ratio from `WidthRate`; scene animation is baked into a copy of the action; real motions simulate 492 frames.

---

## What's Included

| File | Role |
|---|---|
| `pp_sim.py` | Offline position-based `.ctc`/`.ccl` chain simulator & split-view video renderer (`<tag>.mp4`, `<tag>_report.txt`, optional `_report.json`, `_contact.png`, `_trace.json`, `_pen.json`, `_restcheck.json`); auto-detects any `plNNN_NNNN` armor slot in a `.zip` (also under a wrapper folder) |
| `pp_orphans.py` | Scans `.zip` mod archives for weighted custom/PartPhysics bones (`id >= 300`) missing from their piece's `.ctc` chains; flags weighted physics bones with no `.ctc` at all; text or `--json` |
| `pp_diff.py` | Compares two schema-v1 report JSONs (old vs new) and reports per-chain deltas, regression/improved flags and a verdict |
| `pp_check.py` | One-shot build check for a mod zip: orphan scan + `pp_sim.py --no-video --json`, one JSON object out |
| `pp_headless.py` | Run inside `blender -b`: verify or bake the add-on on a `.blend` and emit/write the JSON report |
| `pp_lmt_dump.py` | Blender helper script (with [MHW-FreeKinetics](https://github.com/Dimcirui/MHW-FreeKinetics)) to dump hunter keyframes from your own unpacked `co00_00.lmt` into `motions.json` |
| `mod3bones.py` | Zero-dependency `.mod3` bone table parser |
| `mod3w.py` | Zero-dependency `.mod3` mesh & skin-weight reader/patcher (4- and 8-weight blocks) |
| `pp_knobs.json` | Default solver calibration knobs (`{"damp_scale": 0.25}`) |
| `blender_addon/mhw_physics_preview/` | Blender 4.4+ add-on: bake, verify and clear the same chain physics in the viewport ([guide](blender_addon/README.md)) |
| `scripts/build_addon_zip.py` | Deterministic add-on zip builder → `dist/mhw_physics_preview-2.0.0.zip` |
| `docs/REPORT_SCHEMA.md` | JSON report schema v1, warning/error codes, exit codes |
| `tests/` | Pytest suite (synthetic data only) + Blender smoke test (`tests/blender_smoke.py`) |
| `AGENTS.md` | Short rulebook and copy-paste commands for AI coding agents |
| `CHANGELOG.md` | Release history |
| `requirements.txt` / `requirements-dev.txt` | Runtime (`numpy`, `Pillow`) / test (`pytest`) dependencies |

---

## Install

### CLI tools

Requires **Python 3.10+** and `numpy` + `Pillow` (ffmpeg is optional — only needed to encode `<tag>.mp4`; `--no-video` works without it):

```bash
git clone https://github.com/kong1912/mhw-physics-preview.git
cd mhw-physics-preview
pip install -r requirements.txt
```

Run the tests with `pip install -r requirements-dev.txt` and `python -m pytest -q`.

### Blender add-on

Needs **Blender 4.4 or newer** (tested on 4.5.9 LTS and 5.3.1). Build the installable zip (or use a release asset):

```bash
python scripts/build_addon_zip.py        # -> dist/mhw_physics_preview-2.0.0.zip
```

In Blender: **Edit > Preferences > Add-ons > Install from Disk**, pick the zip, enable **MHW Physics Preview**. Full guide: [`blender_addon/README.md`](blender_addon/README.md).

---

## Quick Start

### 1. Procedural preview (no game files)

Auto-detects any `plNNN_NNNN` slot inside your mod `.zip`:

```bash
# Fast preview (full 60fps simulation, lighter 30fps video)
python pp_sim.py MyCharacterMod.zip ./out preview_v1 --simple --fast

# Full-resolution 60fps preview
python pp_sim.py MyCharacterMod.zip ./out preview_v1 --simple

# Report only (no ffmpeg needed) + JSON report + key-frame contact sheet
python pp_sim.py MyCharacterMod.zip ./out preview_v1 --simple --no-video --json --contact-sheet

# Rest-pose collider clearance check only
python pp_sim.py MyCharacterMod.zip ./out preview_v1 --simple --rest-check --json
```

### 2. Orphan bone check

```bash
python pp_orphans.py MyCharacterMod.zip                 # plain text
python pp_orphans.py MyCharacterMod.zip --json          # schema-v1 JSON
python pp_orphans.py MyCharacterMod.zip --strict        # exit 1 if anything is found
```

### 3. Optional: real MHW hunter motions (`motions.json`)

For closer-to-game idle, sprint, 180-degree turn, and evade-roll clips, dump keyframes from your own unpacked game archives (`<UNPACKED_CHUNKS>/hm/common/mot/co00_00/co00_00.lmt`) using **Blender 4.3–4.4** with **[MHW-FreeKinetics](https://github.com/Dimcirui/MHW-FreeKinetics)** enabled:

```bash
# Dump the default clips used by pp_sim.py:
#   1 = idle, 129 = running 180-deg turn, 140 = evade roll, 204 = run loop
blender -b -P pp_lmt_dump.py -- <UNPACKED_CHUNKS>/hm/common/mot/co00_00/co00_00.lmt dump motions.json 1,129,140,204
```

Once `motions.json` is next to `pp_sim.py` (or passed via `--motions <path>` / `PP_MOTIONS`), running `pp_sim.py` without `--simple` automatically drives the hunter skeleton with those real motion clips:

```bash
python pp_sim.py MyCharacterMod.zip ./out preview_real --no-video --json
```

If a motions file was requested but is missing, `pp_sim.py` prints a warning, adds warning `MOTIONS_FALLBACK` to the JSON report and uses the built-in routine (exit 0). An existing file that is invalid JSON or lacks requested entries is an error (exit 1). Override the clip list with `--seq 1:60,204:52`.

### 4. A/B compare or one-shot check

```bash
python pp_diff.py preview_old_report.json preview_new_report.json
python pp_diff.py preview_old_report.json preview_new_report.json --json > diff.json
python pp_check.py MyCharacterMod.zip --motions motions.json
```

### 5. Preview inside Blender

```bash
python scripts/build_addon_zip.py
# Blender: Edit > Preferences > Add-ons > Install from Disk -> dist/mhw_physics_preview-2.0.0.zip
```

Import your `.mod3` / `.ctc` / `.ccl` with MHW Model Editor, open **N-panel > MHW Physics**, press **Verify Scene** or **Bake Preview**. Details in [`blender_addon/README.md`](blender_addon/README.md).

---

## CLI Reference

### `pp_sim.py`

```bash
python pp_sim.py <character.zip> <out_dir> <tag> [options]
```

| Option | Description |
|---|---|
| `--slot plNNN_NNNN` | Override armor slot if a `.zip` contains multiple slots (auto-detected otherwise) |
| `--gender {f,m}` | Override equipment gender prefix (`f_equip` / `m_equip`; auto-detected otherwise) |
| `--motions <path>` | Path to `motions.json` (or `PP_MOTIONS`; defaults to sibling `motions.json`) |
| `--ffmpeg <path>` | Path to `ffmpeg` executable (or `FFMPEG`; defaults to `PATH` lookup). Not needed with `--no-video` |
| `--knobs <path>` | Path to solver calibration JSON (defaults to sibling `pp_knobs.json`) |
| `--simple` | Force built-in procedural motion even when `motions.json` is present (`PP_SIMPLE=1`) |
| `--fast` | Fast preview: full 60fps simulation with 30fps / 6k-vert-per-piece video rendering; report numbers unchanged (`PP_FAST=1`) |
| `--no-video` | Skip PNG frames and ffmpeg encoding; write reports and diagnostic JSONs only (`PP_NO_VIDEO=1`) |
| `--json` | Also write `<out_dir>/<tag>_report.json` (schema v1) |
| `--follow-fix` | Keep TransForce follow carry out of joint speed (new solver behaviour; same as `PP_FOLLOW_FIX=1`). Off = old `pp_sim.py` behaviour |
| `--trace-json` | Write `<out_dir>/<tag>_trace.json` (per-frame chain trace; same as `PP_TRACE=1`) |
| `--pen PART:ch0,ch1` | Penetration diagnostics for selected chains (e.g. `body:ch0,ch1`); requires a `body` piece; writes `<tag>_pen.json` (`PP_PEN`) |
| `--seq E:N,E:N` | Real-motion clip sequence override, e.g. `1:60,204:52` (`PP_SEQ`) |
| `--rest-check` | Only run the rest-pose capsule clearance check, print `RESTCHK` lines and exit; with `--json` writes `<tag>_restcheck.json` (`PP_RESTCHK=1`) |
| `--contact-sheet` | Also write `<out_dir>/<tag>_contact.png`: 4×2 key-frame front\|side grid (works with `--no-video`, needs no ffmpeg) |
| `--version` | Print version and exit |

**Documented environment variables:** `PP_MOTIONS`, `FFMPEG`, `PP_SIMPLE`, `PP_FAST`, `PP_NO_VIDEO`, `PP_FOLLOW_FIX`, `PP_TRACE`, `PP_SEQ`, `PP_RESTCHK`, `PP_PEN` — equivalents of the flags above (`=1` enables boolean flags).

**Research/debug hooks (undocumented, may change without notice):** `PP_PEN_Y`, `PP_PENEVERY`, `PP_PEN_ALL`, `PP_OBJF`, `PP_OBJCLS`, `PP_FOOT`, `PP_HEADTRACE`, `PP_DUMPSURF`, `PP_NEED`, `PP_SPREAD`, `PP_SURFN`, `PP_BIND`, `PP_T`, `PP_RESTMARGIN`, `PP_CAPDUMP`, `PP_RELEASE`, `PP_RELEASE_T`. These were used while calibrating the preview; they are not part of the stable interface.

Exit codes: `0` success (warnings allowed), `1` user-data error (`ERROR:` on stderr, no traceback — missing zip, ffmpeg missing, bad `--knobs` / `--motions` / `--seq`, missing motions entries, bad zip/slot, no pieces), `2` bad command line.

### `pp_orphans.py`

```bash
python pp_orphans.py <mod1.zip> [mod2.zip ...] [--slot plNNN_NNNN] [--min-bone-id 300] [--min-weight 0.05] [--include-helm] [--json] [--strict] [--version]
```

| Option | Description |
|---|---|
| `--slot plNNN_NNNN` | Only check this armor slot (auto-detects all slots in every zip otherwise; wrapper folders before `nativePC/` are handled) |
| `--min-bone-id 300` | Minimum bone id treated as custom/PartPhysics |
| `--min-weight 0.05` | Minimum vertex weight to count a bone as weighted |
| `--include-helm` | Also scan the `helm` piece (skipped by default: HelmFace facial bones use ids 300+) |
| `--json` | Print one schema-v1 JSON report (`schema_version`, `tool`, `ok`, `results`) instead of text lines |
| `--strict` | Exit 1 if any issue is found |
| `--version` | Print version and exit |

Checked pieces: `body`, `arm`, `wst`, `leg` (plus `helm` with `--include-helm`). A weighted physics bone (`id >= 300`, weight > threshold) that is not a node in its piece's `.ctc` is reported as `orphan_bones`. A piece whose `.mod3` carries weighted physics bones but has **no `.ctc` at all** is reported as `missing_ctc`. Blank placeholder pieces (no physics-bone weights) stay silent. A zip with no matching slot gives `no_slot` (`ok: false`). Exit codes: `0` check ran (findings allowed without `--strict`), `1` missing file/bad zip/bad `--slot`, or findings with `--strict`.

### `pp_lmt_dump.py`

```bash
# Inspect all motion entries in an .lmt (frame count, travel, speed, yaw)
blender -b -P pp_lmt_dump.py -- <lmt_path> list lmt_index.json

# Dump selected motion IDs into motions.json
blender -b -P pp_lmt_dump.py -- <lmt_path> dump motions.json 1,129,140,204
```

Must run inside Blender 4.3–4.4 with the MHW-FreeKinetics add-on enabled; reads your own unpacked `co00_00.lmt`. Prints `LMT_DONE <n> entries -> <path>`. `motions.json` contains keyframe data extracted from game archives — keep it local, never commit or redistribute it.

### `pp_diff.py`

```bash
python pp_diff.py <old_report.json> <new_report.json> [--json] [--version]
```

Compares two schema-v1 reports. Text mode prints a per-chain delta table sorted by `|dswing|`, `|dcontact_frames|`, `|dinside|`, then the regression list and a verdict line. `--json` prints the diff JSON (`schema_version`, `old`, `new`, `summary`, `verdict`, `chains`, `regressions`).

- Regression flags: `new_collision`, `more_pushes` (+2 contact frames), `deeper_push` (+0.5 cm), `more_swing` (+5° and +20%), `more_inside` (+1 cm), `slower_settle` (+0.3 s).
- Improved flags: `no_collision`, `fewer_pushes`, `less_swing`, `less_inside`, `faster_settle`.
- Verdict: `regression` if any regression flag exists, else `improved` if any improved flag exists, else `neutral`.
- Exit `1` with `ERROR:` on stderr for an unreadable file, bad JSON, unsupported `schema_version` or missing `chains`.

### `pp_check.py`

```bash
python pp_check.py <mod.zip> [--out DIR] [--fast] [--simple] [--motions PATH] [--slot SLOT] [--gender {f,m}] [--text] [--strict] [--keep] [--version]
```

Runs the orphan check in-process and `pp_sim.py --no-video --json` next to the script as a subprocess (forwarding `--fast` / `--simple` / `--motions` / `--slot` / `--gender`). Default stdout is one JSON object:

```json
{"schema_version": 1, "tool": {"name": "pp_check", "version": "2.0.0"}, "ok": true,
 "orphans": {"zip": "mod.zip", "ok": true, "issues": []},
 "sim": {"exit_code": 0, "report": {"schema_version": 1, "...": "..."}},
 "summary": {"orphan_issues": 0, "chains": 49, "warnings": []}}
```

`--text` prints a short human summary instead. `--out DIR` keeps the sim outputs there; `--keep` keeps the temporary dir. Exit codes: `0` check ran (including orphan findings without `--strict`), `1` sim failed or any orphan issue with `--strict` (or missing zip / bad slot), `2` bad command line.

---

## Blender Add-on (brief)

The full guide is in [`blender_addon/README.md`](blender_addon/README.md). In short:

- **Import** your pieces with MHW Model Editor (`.mod3`, `.ctc`, `.ccl`). The add-on reads the property groups Model Editor stores (`mhw_ctc_chain`, `mhw_ctc_node`, `mhw_ccl_collision`) even when Model Editor itself is not enabled in that Blender session. It works with `--factory-startup`.
- **MHW Physics tab** (3D viewport, `N`): **Verify Scene** (simulate + report, no keys written), **Bake Preview** (write preview keys), **Play / Pause**, **Clear Preview** (remove preview, restore actions / rotation modes / pose / frame_end).
- **Settings:** Body motion (`REAL` / `ROUTINE` / `SCENE`), `motions.json` path (real motions; auto-detects next to the `.blend` then repo root; missing file falls back to the routine with warning `MOTIONS_FALLBACK`), **Frames** (total frames at 60 fps, default 492, indices `0..Frames-1`; real motions always use 492; routine/scene use `0..Frames-1` — set 541 for the full `pp_sim.py --simple` routine), **Colliders (CCL)**, **Follow fix** (on by default; off matches old `pp_sim.py`), and the four solver scales (Damping 0.25 default, Gravity, Follow, Spring).
- **Colliders:** primary source is the real Model Editor layout: `MHW_CCL_SPHERE` objects and `MHW_CCL_CAPSULE` roots with `MHW_CCL_CAPSULE_START` / `_END` children, each bound to an armature bone by a Child Of / Copy Location constraint. Positions are converted to world-rest coordinates per endpoint bone. Legacy `CCL_<piece>_<Capsule|Sphere>_<n>_B<id>` mesh names are used only as a same-piece fallback when no `~TYPE` CCL object belongs to the armature (`COLLIDER_MESH_FALLBACK` / `COLLIDER_PIECE_UNKNOWN`).
- **Gravity:** Model Editor stores `Gravity` as the `.ctc` cm/s² value divided by 100 (e.g. `-3.0`); the add-on converts it back ×100 (`-300.0`), so report `params.gravity` matches `pp_sim.py`.
- **Report:** `bake_scene()` / `verify_scene()` return the schema-v1 JSON report (`tool.mode = "blender_addon"`, `counts.fps = 60`, `settle_s`, `inside_cm`, `behind_shoulder_frames`, `collision` contact frames + max push). `face_frames` is always `null` in the add-on (`FACE_METRIC_UNAVAILABLE`). The scene stores the short summary in `scene.mhw_physics_preview.report` and the compact JSON in `report_json`.

---

## Outputs

### Video (`<tag>.mp4`)

Side-by-side **front | side** orthographic point-cloud render tracking the character's hips:

- **Orange** — Hair physics chains (chains rooted near/above chest/neck height)
- **Blue** — Cloth / skirt / coat physics chains
- **Grey** — Static / hunter-bone-weighted mesh parts
- **Red dots** — Simulated chain joints penetrating more than `1.5 cm` inside the approximate body proxy capsules

`--fast` renders every second frame (30 fps video, 360×540 tiles) from the full 60 fps simulation; `--no-video` skips rendering entirely.

### Contact sheet (`<tag>_contact.png`)

`--contact-sheet` writes a grid of key frames (up to 2 columns × 4 rows of 960×720 front|side tiles) at fixed routine times, plus the last frame. Deterministic for the same inputs; needs no ffmpeg.

### Text report (`<tag>_report.txt`)

One line per `.ctc` chain across all loaded armor pieces:

| Column | Meaning |
|---|---|
| `chain` | Armor piece and chain label (e.g. `body ch0`, `leg ch2`) |
| `n` | Number of nodes in the chain |
| `grav` / `damp` / `follow` / `pull` | Per-chain `.ctc` parameters (gravity cm/s², damping, TransForce follow, spring) |
| `maxbend` | Maximum per-node bend limit in degrees |
| `swing` | Peak tip angular deflection from rest direction (degrees) |
| `moved` | Peak tip world-space displacement from its rigid rest target (cm) |
| `inside(cm,frame)` | Peak extra penetration depth inside body proxy capsules beyond frame-0 rest pose, and the frame it occurred |
| `face-frames` | `pp_sim.py` frames where chain-weighted vertices entered the front-of-face check box |
| `settle(s)` | Seconds after the evade roll until tip speed stays below `5 cm/s` for `0.3 s` (`-` if unsettled / disabled) |
| `behind-shoulder-frames` | Frames where a front-starting tip swung behind the shoulder plane |

### JSON report (`<tag>_report.json`, schema v1)

Written by `pp_sim.py --json` (and the same shape by `pp_headless.py` / the add-on API). Full contract: [`docs/REPORT_SCHEMA.md`](docs/REPORT_SCHEMA.md). Short example:

```json
{
  "schema_version": 1,
  "tool": {"name": "mhw-physics-preview", "version": "2.0.0", "solver": "mhw_ctc_core", "solver_rev": 2, "mode": "cli"},
  "inputs": {
    "source": "MyCharacterMod.zip", "source_sha256": "…", "slot": "f_equip/pl026_0000",
    "motion": {"source": "real", "file": "motions.json", "file_sha256": "…", "frames": 492, "fps": 60, "sequence": [[1, 60], [204, 52]]},
    "knobs": {"damp_scale": 0.25, "grav_scale": 1.0, "follow_scale": 1.0, "pull_scale": 1.0},
    "follow_fix": false, "use_ccl": true, "blender_version": null, "blender_api": null
  },
  "counts": {"pieces": 1, "chains": 1, "colliders": 1, "frames": 492, "fps": 60},
  "warnings": [], "errors": [],
  "pieces": [{"part": "body", "chains": 1, "colliders": 1, "verts": 1234, "skinned": true}],
  "chains": [{
    "key": "body:ch0", "piece": "body", "chain": "ch0", "n": 4, "bones": [30, 31, 32, 33],
    "params": {"gravity": -300.0, "damping": 0.3, "follow": 0.2, "spring": 0.06, "max_bend_deg": 25.0},
    "metrics": {"swing_deg": 12.3, "moved_cm": 4.5, "inside_cm": 0.4, "inside_frame": 97,
                "behind_shoulder_frames": 0, "settle_s": 0.42, "face_frames": 0,
                "collision": {"contact_frames": 10, "max_push_cm": 0.5,
                              "colliders": [{"index": 0, "frames": 10, "max_push_cm": 0.5}]}}
  }]
}
```

Other JSON files written by `pp_sim.py`: `<tag>_trace.json` (`--trace-json`), `<tag>_pen.json` (`--pen`), `<tag>_restcheck.json` (`--rest-check --json`). `pp_orphans.py --json` and `pp_check.py` have their own small schema-v1 envelopes; see `docs/REPORT_SCHEMA.md`.

---

## For AI Agents

Rules: run offline previews only; they are **relative A/B checks, never an in-game verdict**. Never bundle or commit game assets or `motions.json`. Use absolute paths in commands.

```bash
# Install (once)
pip install -r requirements.txt

# One-shot check: orphans + JSON simulation, single JSON object on stdout
python pp_check.py MyCharacterMod.zip --motions motions.json

# Full JSON simulation report (no video needed)
python pp_sim.py MyCharacterMod.zip ./out run1 --motions motions.json --no-video --json

# Compare two reports (machine-readable diff + verdict)
python pp_diff.py ./out_old/run1_report.json ./out_new/run1_report.json --json

# Add-on headless (no Model Editor add-on needed)
blender -b scene.blend -P pp_headless.py -- --verify --json out/verify.json
blender -b scene.blend -P pp_headless.py -- --motion routine --frames 60 --json out/report.json --quiet
blender -b scene.blend -P pp_headless.py -- --motion real --motions motions.json --json out/report.json --save-blend out/baked.blend
```

- **Headless sentinel:** without `--quiet` (or when no `--json` file is written), `pp_headless.py` prints the result as one compact JSON line between `MHWPP_JSON_BEGIN` and `MHWPP_JSON_END` on stdout; Blender's own log stays outside. Parse between the markers.
- **Exit codes:** `0` success; `1` user-data error (bad zip/slot, missing entries, sim failed, `--strict` findings, add-on `errors` or verify `ok: false`); `2` bad command line / internal error. CLI tools print `ERROR: <message>` on stderr (no traceback).
- **Determinism:** same inputs → byte-identical `<tag>_report.json` (and deterministic redraw of the contact sheet PNG). `--fast` only changes video rendering, never report numbers.
- **Schema:** [`docs/REPORT_SCHEMA.md`](docs/REPORT_SCHEMA.md) is the single contract for keys, warning/error codes and exit codes.
- **More rules + repo layout:** [`AGENTS.md`](AGENTS.md).
- **Tests:** `python -m pytest -q` (synthetic data only; Blender smoke tests auto-skip when no Blender is found — set `BLENDER_BIN` to pick one).

---

## Known Simulator Limitations

This tool is a **rough offline position-based approximation** for fast **relative A/B comparisons** (old build vs. new build) — **never a substitute for testing in game**:

- **Different solver math:** Capcom's in-game `.ctc` solver is proprietary; absolute sway amplitudes and damping feel do not match 1:1. Calibrate and interpret numbers as relative deltas between two builds.
- **Ignored `.ctc` node rest-frame matrices:** rest directions come from `.mod3` bone positions, so broken `.ctc` node rest-frame matrices can look normal offline while tearing cloth in game.
- **Half node collision radius:** Collision push-out uses `capsule_radius + 0.5 * node_radius`, which can under-report tight rest clearances compared to full node radius in game.
- **TransForce / sprint behavior:** Follow displacement interacts differently with velocity integration during fast sprints than in game. `pp_sim.py --follow-fix` and the add-on's default **Follow fix** keep the carry out of joint speed (closer to sane sprint behavior, but different numbers from old `pp_sim.py`); turn it off to compare with old reports.
- **No chain-to-chain / self-collision & simplified branching:** Branching chains, hinge axis sign conventions, `colFlag` bitmasks, subtle idle jitter, standing sag, and individual strands crossing the face must always be verified directly in game.
- **Judge settled frames:** Opening frames show gravity settling from bind/idle pose rather than steady-state posture.
- **Shared core in 2.0:** the Blender add-on now uses the same solver core as `pp_sim.py`, so the maths cannot drift; the add-on still reports `face_frames: null` (it has no mesh weights) and simulates its own **Frames** setting (default 492, not the CLI's 541 routine frames).
- **Face metric changed in 2.0:** `face_frames` is now computed on the full mesh every frame (not on a down-sampled subset only on rendered frames), so values differ from `pp_sim.py` 1.2 (add-on 1.2 did not compute it).
- **Add-on gravity / capsule end fixes in 2.0:** Gravity is converted ×100 from Model Editor's stored value (1.2 used it unscaled, 100× too weak); capsule end offsets are relative to the end bone (1.2 used the start bone), so CCL results differ from 1.2.

---

## License

MIT License — see [LICENSE](LICENSE).
