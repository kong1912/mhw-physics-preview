# MHW Physics Preview

An offline **Monster Hunter: World / Iceborne** `.ctc` / `.ccl` cloth & hair chain physics previewer and orphan physics-bone checker.

Simulate any character or armor mod `.zip` outside the game to render a front/side preview video (`<tag>.mp4`) and a per-chain quantitative report (`<tag>_report.txt`) before launching MHW.

**New: Blender add-on.** The same solver now also runs inside Blender on the real mesh: import your pieces with MHW Model Editor, open the **MHW Physics** tab, press **Bake Preview** and play it in the viewport. It uses the same real hunter motions (`motions.json`) as `pp_sim.py`. See [`blender_addon/README.md`](blender_addon/README.md).

> **Companion AI Skills Repository:** Looking for full MHW character/armor modding workflows, verified `.ctc`/`.ccl` tuning recipes, Blender add-on operator guides, and binary format references? See **[MHW-model-modding-skills](https://github.com/kong1912/MHW-model-modding-skills)**.

> **Copyright Notice:** This repository contains **only Python code and documentation**. It does **not** bundle `motions.json` or any Capcom `.lmt` / `.mod3` / `.ctc` / `.ccl` game assets. It works out of the box with a built-in procedural motion routine, or you can dump real hunter motions from your own unpacked MHW files with `pp_lmt_dump.py`.

---

## What's Included

| File | Role |
|---|---|
| `pp_sim.py` | Offline position-based `.ctc`/`.ccl` chain simulator & split-view video renderer (`<tag>.mp4` + `<tag>_report.txt`); auto-detects any `plNNN_NNNN` armor slot inside a `.zip` |
| `pp_orphans.py` | Scans `.zip` mod archives for weighted custom/PartPhysics bones (`id >= 300`) missing from their piece's `.ctc` chains |
| `pp_lmt_dump.py` | Blender helper script (with [MHW-FreeKinetics](https://github.com/Dimcirui/MHW-FreeKinetics)) to dump hunter keyframes from your own unpacked `co00_00.lmt` into `motions.json` |
| `mod3bones.py` | Zero-dependency `.mod3` bone table parser |
| `mod3w.py` | Zero-dependency `.mod3` mesh & skin-weight reader/patcher |
| `pp_knobs.json` | Default solver calibration knobs (`{"damp_scale": 0.25}`) |
| `blender_addon/mhw_physics_preview/` | Blender 4.2+ add-on: bake and play the same chain physics in the viewport on MHW Model Editor imports ([guide](blender_addon/README.md)) |

---

## Quick Start

### 1. Install Dependencies

Requires **Python 3.10+** and **ffmpeg** (available on `PATH`, or pass `--ffmpeg <path>` / `FFMPEG` env var):

```bash
git clone https://github.com/kong1912/mhw-physics-preview.git
cd mhw-physics-preview
pip install -r requirements.txt
```

### 2. Run Immediately (Built-In Procedural Motion)

Works with zero game files required — auto-detects any `plNNN_NNNN` slot inside your mod `.zip`:

```bash
# Fast preview (full 60fps simulation, lighter 30fps video)
python pp_sim.py MyCharacterMod.zip ./out preview_v1 --simple --fast

# Full-resolution 60fps preview
python pp_sim.py MyCharacterMod.zip ./out preview_v1 --simple

# Check for orphaned physics bones (weighted in .mod3 but missing from .ctc)
python pp_orphans.py MyCharacterMod.zip
```

### 3. Optional: Use Real MHW Hunter Motions (`motions.json`)

For closer-to-game idle, sprint, 180-degree turn, and evade-roll clips, dump keyframes from your own unpacked game archives (`<UNPACKED_CHUNKS>/hm/common/mot/co00_00/co00_00.lmt`) using **Blender 4.3–4.4** with **[MHW-FreeKinetics](https://github.com/Dimcirui/MHW-FreeKinetics)** enabled:

```bash
# Dump the default clips used by pp_sim.py:
#   1 = idle, 129 = running 180-deg turn, 140 = evade roll, 204 = run loop
blender -b -P pp_lmt_dump.py -- <UNPACKED_CHUNKS>/hm/common/mot/co00_00/co00_00.lmt dump motions.json 1,129,140,204
```

Once `motions.json` is next to `pp_sim.py` (or passed via `--motions <path>` / `PP_MOTIONS`), running `pp_sim.py` without `--simple` automatically drives the hunter skeleton with those real motion clips:

```bash
python pp_sim.py MyCharacterMod.zip ./out preview_real
```

### 4. Optional: Preview Inside Blender

Zip the `blender_addon/mhw_physics_preview` folder, install it in Blender (Edit > Preferences > Add-ons > Install from Disk), import your `.mod3` / `.ctc` / `.ccl` with MHW Model Editor, then use **N-panel > MHW Physics > Bake Preview**. Full steps in [`blender_addon/README.md`](blender_addon/README.md).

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
| `--motions <path>` | Path to `motions.json` (or set `PP_MOTIONS`; defaults to sibling `motions.json`) |
| `--ffmpeg <path>` | Path to `ffmpeg` executable (or set `FFMPEG`; defaults to `PATH` lookup) |
| `--knobs <path>` | Path to calibration JSON (defaults to sibling `pp_knobs.json`) |
| `--simple` | Force built-in procedural motion even when `motions.json` is present (`PP_SIMPLE=1`) |
| `--fast` | Fast preview: full 60fps simulation with 30fps / 6k-vert-per-piece video render (`PP_FAST=1`) |
| `--no-video` | Skip rendering PNGs and ffmpeg encoding; output `<tag>_report.txt` only (`PP_NO_VIDEO=1`) |

### `pp_orphans.py`

```bash
python pp_orphans.py <mod1.zip> [mod2.zip ...] [--slot plNNN_NNNN] [--min-bone-id 300] [--min-weight 0.05] [--strict]
```

Flags any custom/PartPhysics bone (`id >= 300`) that carries vertex weight `> 0.05` in a piece's `.mod3` while absent from that piece's `.ctc` chains.

### `pp_lmt_dump.py`

```bash
# Inspect all motion entries in an .lmt (frame count, travel, speed, yaw)
blender -b -P pp_lmt_dump.py -- <lmt_path> list lmt_index.json

# Dump selected motion IDs into motions.json
blender -b -P pp_lmt_dump.py -- <lmt_path> dump motions.json 1,129,140,204
```

---

## Understanding the Outputs

### Video (`<tag>.mp4`)

Side-by-side **front | side** orthographic point-cloud render tracking the character's hips:

- **Orange** — Hair physics chains (chains rooted near/above chest/neck height)
- **Blue** — Cloth / skirt / coat physics chains
- **Grey** — Static / hunter-bone-weighted mesh parts
- **Red dots** — Simulated chain joints penetrating more than `1.5 cm` inside the approximate body proxy capsules

### Report (`<tag>_report.txt`)

One line per `.ctc` chain across all loaded armor pieces:

| Column | Meaning |
|---|---|
| `chain` | Armor piece and chain index (e.g. `body ch0`, `leg ch2`) |
| `n` | Number of nodes in the chain |
| `grav` / `damp` / `follow` / `pull` | Per-chain `.ctc` parameters (gravity cm/s², damping, TransForce follow, spring) |
| `maxbend` | Maximum per-node bend limit in degrees |
| `swing` | Peak tip angular deflection from rest direction (degrees) |
| `moved` | Peak tip world-space displacement from its rigid rest target (cm) |
| `inside(cm,frame)` | Peak extra penetration depth inside body proxy capsules beyond frame-0 rest pose, and the frame it occurred |
| `face-frames` | Frames where chain-weighted vertices entered the front-of-face check box |
| `settle(s)` | Seconds after the evade roll until tip speed stays below `5 cm/s` for `0.3 s` (`-` if unsettled) |
| `behind-shoulder-frames` | Frames where a front-starting tip swung behind the shoulder plane |

---

## Known Simulator Limitations

This tool is a **rough offline position-based approximation** for fast **relative A/B comparisons** (old build vs. new build) — **never a substitute for testing in game**:

- **Different solver math:** Capcom's in-game `.ctc` solver is proprietary; absolute sway amplitudes and damping feel do not match 1:1. Calibrate and interpret numbers as relative deltas between two builds.
- **Ignored `.ctc` node rest-frame matrices:** `pp_sim.py` builds rest directions from `.mod3` bone positions, so broken `.ctc` node rest-frame matrices can look normal offline while tearing cloth in game.
- **Half node collision radius:** Collision push-out uses `capsule_radius + 0.5 * node_radius`, which can under-report tight rest clearances compared to full node radius in game.
- **TransForce / sprint behavior:** Follow displacement interacts differently with velocity integration during fast sprints than in game.
- **No chain-to-chain / self-collision & simplified branching:** Branching chains, hinge axis sign conventions, `colFlag` bitmasks, subtle idle jitter, standing sag, and individual strands crossing the face must always be verified directly in game.
- **Judge settled frames:** Opening frames show gravity settling from bind/idle pose rather than steady-state posture.

---

## License

MIT License — see [LICENSE](LICENSE).
