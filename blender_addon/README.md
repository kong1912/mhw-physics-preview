# MHW Physics Preview: Blender add-on (v2.0.0)

The `pp_sim.py` chain solver as a Blender add-on. It plays a Monster Hunter: World / Iceborne character's
hair, skirt and coat physics right in the Blender viewport, on the real mesh, so you can tune `.ctc`
chain values and `.ccl` colliders before going into the game.

Since v2.0.0 the add-on uses the shared solver core [`mhw_ctc_core.py`](mhw_physics_preview/mhw_ctc_core.py)
(the same maths as `pp_sim.py`), reads CCL the way MHW Model Editor really stores it, and can be driven
headless by AI agents through `pp_headless.py`.

It is a rough preview, not the game's own solver. Use it to compare "before vs after" settings, and
always check the final result in game. The limits listed in the main README apply here too.

## Install

1. Zip the `mhw_physics_preview` folder (the folder itself, with `__init__.py` inside), for example
   `mhw_physics_preview.zip` (or run `python scripts/build_addon_zip.py`, which builds the same
   layout with `blender_manifest.toml` for Blender 4.4+ extensions).
2. In Blender: **Edit > Preferences > Add-ons > Install from Disk**, pick the zip, tick
   **MHW Physics Preview**.
3. Needs **Blender 4.4 or newer** (tested on 4.5.9 LTS and 5.3.1). Import the `.mod3`, `.ctc` and `.ccl`
   files with **MHW Model Editor** first. The add-on reads the property groups that Model Editor
   stores in the `.blend` (`mhw_ctc_chain`, `mhw_ctc_node`, `mhw_ccl_collision`) even when Model Editor
   itself is not enabled in that Blender session.

## Use

1. Import the armour pieces (`.mod3`) and their `.ctc` (and `.ccl` for collision) with MHW Model Editor.
2. In the 3D viewport press **N** and open the **MHW Physics** tab.
3. Pick a body motion:
   - **Real hunter motions** (default): real game clips in the same order as `pp_sim.py`: idle, run,
     idle, running 180 degree turn, idle, evade roll, idle (492 frames at 60 fps, indices 0..491). Point
     the file field at a `motions.json` that you dump from your own unpacked
     `hm/common/mot/co00_00/co00_00.lmt` with `pp_lmt_dump.py` (entries `1,129,140,204`, see the main
     README). No game data ships with the add-on. If no path is set the add-on looks for `motions.json`
     next to the `.blend` and in the repo root; if none exists it falls back to the built-in routine and
     reports warning `MOTIONS_FALLBACK`. A file that exists but cannot be read is an error, not a fallback.
   - **Made-up routine**: the built-in stand-in from `pp_sim.py --simple` (no game files needed): arms
     down, sprint, hard stop, 180 degree turn, roll, settle.
   - **Scene animation**: uses the animation already on the armatures (for example a converted gesture).
4. Press **Verify Scene** for a dry run: it simulates and fills the Report panel (no keyframes, no scene
   changes) so you can check chains, colliders, warnings and metrics first.
5. Press **Bake Preview**. Progress shows on the mouse cursor. Press **Play / Pause** (or Space) to watch.
6. Change chain or node values in the MHW Model Editor panels, or scale the `CCL_*` capsules, then bake
   again and compare.
7. **Clear Preview** removes the baked preview and restores the actions, rotation modes, scene frame_end
   and rest pose.

The **Report** panel lists the summary line and the 16 chains that swing the most
(`body ch0: 12 deg, 59 contact frames`). The full schema-v1 JSON report sits in the scene property
`report_json` (also returned by the API below).

## Settings

| Setting | What it does |
| --- | --- |
| Body motion | Real hunter motions (`motions.json`), made-up routine, or the scene animation |
| motions.json | Path for real hunter motions (optional; auto-detects next to the .blend / repo root) |
| Frames | **Total** frames at 60 fps (default 492, indices `0..Frames-1`). Real motions always use 492. Routine and scene animation simulate `0..Frames-1`: 492 frames = 8.2 s, which covers the routine's main moves (the CLI `--simple` uses 541 frames = 9.0 s; set 541 here for the identical full routine). |
| Colliders (CCL) | Push chains out of the imported CCL spheres/capsules |
| Damping scale | How strongly the ctc Damping slows the swing (same calibration as `pp_knobs.json`: 0.25) |
| Gravity / Follow / Spring scale | Multiply the ctc gravity, TransForce (follow) and Spring Coef (pull back to rest) |
| Follow fix | On by default. `pp_sim.py` stores the TransForce follow as joint speed, which pushes chains forward while running. The fix keeps it out of the speed. Turn it off to match old `pp_sim.py` numbers |

Note on Gravity: MHW Model Editor stores `mhw_ctc_chain.Gravity` as the `.ctc` value divided by 100
(m/s^2 style, e.g. `-3.0`). The add-on converts it back to the `.ctc`/core unit cm/s^2 (`-300.0`), so
report `params.gravity` matches `pp_sim.py` and the old CLI reports. (v1.2 used the property value
unscaled, which made gravity 100x too weak.)

## How it reads the scene

- **Armatures**: objects with `MhBone_###` bones. Armature object names are not assumed to follow
  `f_body026_0000`; the report `part` label (`helm`, `body`, `arm`, `wst`, `leg`) is found as a whole
  token in the armature object name or its data name (`f_mesh Armature_body` -> `body`,
  `f_mesh Armature_arm` -> `arm`, `f_helm Armature` -> `helm`), else a cleaned armature name is used.
  Unrelated armatures without `MhBone_` bones are ignored.
- **Chains**: MHW Model Editor CTC objects (`~TYPE` = `MHW_CTC_CHAIN`, child chain of `MHW_CTC_NODE`
  objects); each node's Copy Location / Child Of constraint gives its armature and `MhBone_###` bone.
  Values come from `mhw_ctc_chain` (Gravity, Damping, TransForceCoef, SpringCoef) and `mhw_ctc_node`
  (AngleMode, AngleLimitRadius, WidthRate, BoneColRadius). `WidthRate` is used for oval limits (v1
  hardcoded 1.0). MHW Model Editor numbers `CTC_CHAIN_<n>` objects globally across pieces (body
  0..48, arm 49..77, leg 78..96); the add-on groups them per armature, sorts by that number, and labels
  them by their 0-based ordinal inside the piece (`arm:ch0..ch28`, `leg:ch0..ch18`) so report keys match
  `pp_sim.py`. The original object name stays in `name`.
- **Colliders (primary)**: MHW Model Editor CCL objects that are bound to this armature by a bone
  constraint (`constraint.target == armature`, `subtarget` = `MhBone_###`):
  - `~TYPE` = `MHW_CCL_SPHERE` (curve object with Child Of to its bone), radius from
    `mhw_ccl_collision.ColRadius` (cm), offset from its evaluated world position;
  - `~TYPE` = `MHW_CCL_CAPSULE` root with `MHW_CCL_CAPSULE_START` / `MHW_CCL_CAPSULE_END` children
    (Child Of to the start and end bones), radius from the root's `ColRadius` (cm).
  Positions are converted to world-REST coordinates relative to the bone of each endpoint, so a posed
  or moved armature does not change the next bake. `Piece` keeps the real CCL layout: start offset
  relative to the start bone's rest position, end offset relative to the end bone's rest position (v1
  used the start bone for both, which skewed capsules spanning two bones).
- **Colliders (legacy fallback)**: if no `~TYPE` CCL object belongs to an armature, meshes named
  `CCL_<part>_<Capsule|Sphere>_<n>_B<bone id>` are read, only when their `<part>` equals the armature's
  piece label (`COLLIDER_MESH_FALLBACK`). Another piece's meshes are never attached. An armature whose
  name/data has no known piece token gets `COLLIDER_PIECE_UNKNOWN` for the fallback.
- **Skeleton**: every armour piece carries its own copy of the hunter bones (MhBone_000 to 246), and a
  helm or arm piece misses the spine above it. All hunter bones are driven from the piece that holds the
  most of them, so the head, face and arms stay on the body in turns and rolls.
- **Result**: quaternion + location keyframes (linear) on chain bones, root bones and animated hunter
  bones. With routine / real motions each armature gets a new tagged action (`MHWPhysPreview_<arm>`),
  which **Clear Preview** removes. With **Scene animation** the chain keys are written into a tagged
  COPY of the armature's action; the original action is never modified and **Clear Preview** puts it
  back (also restoring rotation modes, pose and the old scene frame_end). Scene animation is sampled at
  the scene's own fps (resampled to the 60 fps solver timeline); the scene fps/frame range are restored
  after the run and only `frame_end` is extended for playback.

## Report schema and verify

`bake_scene()` returns the schema-v1 report from `docs/REPORT_SCHEMA.md` (`schema_version: 1`,
`tool.mode = "blender_addon"`): `inputs` (motion source/file/sha256/frames/sequence, knobs, follow_fix,
use_ccl, Blender version/api), `counts`, `warnings`, `errors`, `pieces` (`verts`/`skinned` null/false)
and `chains` with every metric. `face_frames` is always `null` in the add-on (`FACE_METRIC_UNAVAILABLE`)
because it needs mesh weights. `settle_s` is `null` in scene mode (no roll window / settle start).

`verify_scene()` runs the same simulation without writing any keyframes, restoring the scene if it is
in scene mode. Its dict additionally carries:

```json
{
  "ok": true,
  "blender_version": "5.3.1",
  "armatures": [{"name": "f_mesh Armature_body", "part": "body", "bones": 230, "chains": 49, "colliders": 18}],
  "colliders": {"body": 18, "arm": 19, "leg": 14},
  "chain_counts": {"body": 49, "arm": 29, "leg": 19},
  "motions": {"source": "routine", "requested": "real", "path": null, "exists": false, "frames": 492, "entries": []},
  "summary": "49 chains, 18 colliders, routine motion, 492 frames\nbody ch0: 12 deg, 10 contact frames\n..."
}
```

plus the full schema fields (`tool`, `inputs`, `counts`, `warnings`, `errors`, `pieces`, `chains`).
`ok` is `false` only when `errors` is non-empty (no armatures, no usable chains, missing MHW property
groups, unreadable `motions.json`). A missing `motions.json` in REAL mode is a warning
(`MOTIONS_FALLBACK`) and `ok` stays `true`.

## Warning codes (add-on)

`MOTIONS_FALLBACK`, `NO_COLLIDERS_FOUND`, `COLLIDER_MESH_FALLBACK`, `OVAL_RATIO_MISSING`,
`FACE_METRIC_UNAVAILABLE`, `SCENE_ANIMATION_MODE`, `COLLIDER_PIECE_UNKNOWN` (see
`docs/REPORT_SCHEMA.md`). Error codes used by the add-on: `NO_ARMATURES`, `NO_CHAINS`,
`CTC_PROPERTIES_MISSING`, `MOTIONS_INVALID`, `KNOBS_INVALID`, `MOTION_INVALID`, `FRAMES_INVALID`.

## Python API (inside Blender)

```python
import mhw_physics_preview as mp   # add blender_addon/ to sys.path when not installed as an add-on
if not hasattr(bpy.types.Scene, "mhw_physics_preview"):
    mp.register()

report = mp.bake_scene(bpy.context.scene, {"motion": "ROUTINE", "frames": 60})
# overrides: motion, motions_path, frames, follow_fix, use_ccl, damp_scale, grav_scale,
#            follow_scale, pull_scale, knobs={"damp_scale": 0.25, ...}, knobs_path
check = mp.verify_scene(bpy.context.scene)     # no keyframes written, returns ok + report fields
mp.clear_preview(bpy.context.scene)            # removes preview, restores action/pose/frame_end
mp.__version__                                 # "2.0.0"
```

`bake_scene` / `verify_scene` never raise for user-data problems: they return the report with `errors`.
`bake_scene` stores the summary text in `scene.mhw_physics_preview.report` and the compact JSON in
`report_json`.

## Headless runner (`pp_headless.py`)

Run inside Blender in the background, from the repo root:

```bash
blender -b scene.blend -P pp_headless.py -- --verify --motion routine --frames 60 --json out/physics_report.json
blender -b scene.blend -P pp_headless.py -- --motion real --motions path/to/motions.json --quiet --json out/report.json --save-blend out/baked.blend
blender -b -P pp_headless.py -- --verify --json out/report.json          # any scene, even an empty one
```

| Argument | Meaning |
| --- | --- |
| `--verify`, `--no-bake` | Simulate and report only; never writes keyframes (returns the verify dict with `ok`) |
| `--json PATH` | Write the JSON report to `PATH` (UTF-8, `indent=2`, trailing newline; parent folders created) |
| `--out DIR` | When `--json` is not given: write `<DIR>/physics_report.json` |
| `--quiet` | Do not print the JSON block on stdout when a file was written |
| `--motion {real,routine,scene}` | Override the scene's Body motion setting |
| `--motions PATH` | `motions.json` path (real motions) |
| `--frames N` | Total frames at 60 fps (routine/scene; real uses 492) |
| `--knobs PATH` | JSON object with `damp_scale`, `grav_scale`, `follow_scale`, `pull_scale` |
| `--damp-scale X` `--grav-scale X` `--follow-scale X` `--pull-scale X` | Override single solver scales |
| `--follow-fix {on,off}` | Default `on` |
| `--use-ccl {on,off}` | Default `on` |
| `--save-blend PATH` | Save the scene to `PATH` after a successful bake |

Output: stdout carries one compact JSON object between `MHWPP_JSON_BEGIN` and `MHWPP_JSON_END` (unless
`--quiet` with a file); Blender's own log noise stays outside those lines. When `--json PATH` is given the
same JSON is written to the file. Exit codes follow `docs/REPORT_SCHEMA.md`: `0` success, `1` scene/user
data error (`errors` non-empty or `ok` false), `2` bad command line or internal error (with a minimal
error JSON emitted when possible). `pp_headless.py` works with `--factory-startup` and does not need the
MHW Model Editor add-on registered: the readers fall back to the raw `mhw_ctc_chain`, `mhw_ctc_node`
and `mhw_ccl_collision` ID property groups saved in the `.blend`, and auto-detects `motions.json` next
to the `.blend` or in the repo root.

## Differences from `pp_sim.py`

- Works on the scene you already have open instead of a `.zip`; no point-cloud video or text report file.
- Same shared solver core (`mhw_ctc_core`), so routine / real-motion maths cannot drift from the CLI.
- Same real-motion sequence and `motions.json` format; no game data is bundled.
- **Follow fix** is on by default here, so run results differ from `pp_sim.py` unless you turn it off.
- Default `Frames` is 492 total frames (the old add-on value); the CLI's full routine uses 541 frames.
- `face_frames` is `null` in the add-on (needs mesh weights; only `pp_sim.py` computes it).
- v2.0.0 fixes: oval ratio read from `WidthRate` (was 1.0), real motions simulate 492 frames (was
  493), scene sampling restores scene frame/fps (was left on the last sampled frame), real CCL
  spheres/capsules are read relative to their own bone rest positions (legacy meshes only as same-piece
  fallback), capsule end offsets use the end bone, gravity is converted to cm/s^2, and the scene
  animation is keyed into a copy of the action.

## Known limits

- Not Capcom's solver; offline preview only.
- No `face-frames` metric in the add-on (`face_frames` is `null` in its JSON; `FACE_METRIC_UNAVAILABLE`):
  it needs mesh skin weights, which only `pp_sim.py` reads.
- A piece with no colliders is simulated without capsule push-out (collider count stays 0), same as
  `pp_sim.py`.
