# MHW Physics Preview: Blender add-on

The `pp_sim.py` chain solver as a Blender add-on. It plays a Monster Hunter: World / Iceborne character's
hair, skirt and coat physics right in the Blender viewport, on the real mesh, so you can tune `.ctc`
chain values and `.ccl` colliders before going into the game.

It is a rough preview, not the game's own solver. Use it to compare "before vs after" settings, and
always check the final result in game. The limits listed in the main README apply here too.

## Install

1. Zip the `mhw_physics_preview` folder (the folder itself, with `__init__.py` inside), for example
   `mhw_physics_preview.zip`.
2. In Blender: **Edit > Preferences > Add-ons > Install from Disk**, pick the zip, tick **MHW Physics Preview**.
3. Needs **Blender 4.2 or newer** (tested on 5.3) and the **MHW Model Editor** add-on, which imports the
   `.mod3`, `.ctc` and `.ccl` files.

## Use

1. Import the armour pieces (`.mod3`) and their `.ctc` (and `.ccl` for collision) with MHW Model Editor.
2. In the 3D viewport press **N** and open the **MHW Physics** tab.
3. Pick a body motion:
   - **Real hunter motions** (default): real game clips in the same order as `pp_sim.py`: idle, run, idle,
     running 180 degree turn, idle, evade roll, idle (492 frames at 60 fps). Point the file field at a
     `motions.json` that you dump from your own unpacked `hm/common/mot/co00_00/co00_00.lmt` with
     `pp_lmt_dump.py` (entries `1,129,140,204`, see the main README). No game data ships with the add-on.
   - **Made-up routine**: the built-in stand-in from `pp_sim.py --simple` (no game files needed): arms
     down, sprint, hard stop, 180 degree turn, roll, settle. Only roughly like the real moves.
   - **Scene animation**: uses the animation already on the armatures (for example a converted gesture).
4. Press **Bake Preview**. Progress shows on the mouse cursor. A full routine takes about 30 seconds to
   1.5 minutes, depending on the number of chains and colliders.
5. Press **Play / Pause** (or Space) to watch it.
6. Change chain or node values in the MHW Model Editor panels, or scale the `CCL_*` capsules, then bake
   again and compare.
7. **Clear Preview** removes the baked routine and puts every bone back to its rest pose.

The **Report** panel lists the chains that swing the most and how often they were pushed out of a collider.

## Settings

| Setting | What it does |
| --- | --- |
| Frames | Length of the bake (the Hunter routine is 492 frames) |
| Colliders (CCL) | Push chains out of the imported `CCL_*` capsule and sphere meshes |
| Damping scale | How strongly the ctc Damping slows the swing (same calibration as `pp_knobs.json`: 0.25) |
| Gravity / Follow / Spring scale | Multiply the ctc gravity, TransForce (follow) and Spring Coef (pull back to rest) |
| Follow fix | On by default. `pp_sim.py` stores the TransForce follow as joint speed, which pushes chains forward while running. The fix keeps it out of the speed. Turn it off to match old `pp_sim.py` numbers |

## How it reads the scene

- **Chains**: MHW Model Editor chain and node objects (`~TYPE` = `MHW_CTC_CHAIN` / `MHW_CTC_NODE`),
  with each node's Copy Location target giving its `MhBone_###` bone.
- **Colliders**: meshes named `CCL_<piece>_<Capsule|Sphere>_<n>_B<bone id>`, measured from their
  world-space vertices, so moving or scaling a capsule in the viewport changes the next bake.
- **Skeleton**: every armour piece carries its own copy of the hunter bones (MhBone_000 to 246), and a
  helm or arm piece misses the spine above it. All hunter bones are driven from the piece that holds the
  most of them, so the head, face and arms stay on the body in turns and rolls.
- **Result**: quaternion + location keyframes (linear). With **Hunter routine** each armature gets a
  new tagged action, which **Clear Preview** removes. With **Scene animation** the chain bones are keyed
  into the action the armature already plays, so keep a copy of that action if you need it clean.

## Differences from `pp_sim.py`

- Works on the scene you have open instead of a `.zip`; no point-cloud video or text report file.
- Same solver maths (position based, 60 fps with 2 substeps, cone / oval / hinge limits, capsule push-out).
- Same real-motion sequence and `motions.json` format as `pp_sim.py`; no game data is bundled.
- **Follow fix** is on by default here (see Settings), so run results differ from `pp_sim.py` unless you turn it off.
