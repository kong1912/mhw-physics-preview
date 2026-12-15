"""MHW Physics Preview - Blender add-on.

Live .ctc / .ccl chain-physics preview for Monster Hunter: World / Iceborne armor mods, inside Blender.
It is the same position-based approximation as kong1912/mhw-physics-preview (pp_sim.py), ported to run
on the scene you already have open with MHW Model Editor:

  * chains, nodes and their values are read from MHW Model Editor's CTC objects (CTC_CHAIN / nodes);
  * colliders are read from CCL capsule/sphere meshes named  CCL_<piece>_<Capsule|Sphere>_<n>_B<boneId>
    (or any mesh you list in the collection picked in the panel);
  * the body is moved either by a built-in hunter routine (idle -> sprint -> hard stop -> 180 turn ->
    evade roll -> settle) or by whatever animation your armatures already play;
  * the result is baked to keyframes, so you just press Play and watch the skirt, coat and hair.

NOTE: this is NOT Capcom's solver. It is a quick visual check; always confirm in game.
"""

bl_info = {
    "name": "MHW Physics Preview",
    "author": "kong1912 (mhw-physics-preview), Blender port",
    "version": (1, 2, 0),
    "blender": (4, 2, 0),
    "location": "3D Viewport > Sidebar (N) > MHW Physics",
    "description": "Preview MHW .ctc/.ccl chain physics live in Blender (bake + play)",
    "category": "Animation",
}

import math
import os
import re

import bpy
from mathutils import Matrix, Vector

from . import solver

ACTION_TAG = "MHWPhysPreview"
BONE_RE = re.compile(r"MhBone_(\d+)$")


# ------------------------------------------------------------------ properties
# Blender 4.5+ marks "//relative" paths red unless the property says it supports them
_PATH_OPTS = {"options": {"PATH_SUPPORTS_BLEND_RELATIVE"}} if bpy.app.version >= (4, 5, 0) else {}
class MHWPP_Settings(bpy.types.PropertyGroup):
    motion: bpy.props.EnumProperty(
        name="Body motion",
        items=[
            ("REAL", "Real hunter motions", "Game clips from motions.json (dumped from your own co00_00.lmt with "
             "pp_lmt_dump.py): idle, run, 180 turn, evade roll, idle - same sequence as pp_sim.py"),
            ("ROUTINE", "Made-up routine", "Built-in stand-in (no game files): sprint, hard stop, 180 turn, roll, settle"),
            ("SCENE", "Scene animation", "Use the animation the armatures already play"),
        ],
        default="REAL",
    )
    motions_path: bpy.props.StringProperty(name="motions.json", subtype="FILE_PATH", default="", **_PATH_OPTS,
                                           description="motions.json made by pp_lmt_dump.py from your own unpacked "
                                                       "hm/common/mot/co00_00/co00_00.lmt (entries 1,129,140,204)")
    follow_fix: bpy.props.BoolProperty(name="Follow fix", default=True,
                                       description="Keep TransForce follow out of the joint speed. Off = old pp_sim.py "
                                                   "behaviour, which pushes chains forward in runs")
    frames: bpy.props.IntProperty(name="Frames", default=492, min=30, max=5000,
                                  description="Frames to simulate at 60 fps (492 = the routine)")
    damp_scale: bpy.props.FloatProperty(name="Damping scale", default=0.25, min=0.0, max=2.0)
    grav_scale: bpy.props.FloatProperty(name="Gravity scale", default=1.0, min=0.0, max=5.0)
    follow_scale: bpy.props.FloatProperty(name="Follow scale", default=1.0, min=0.0, max=2.0)
    pull_scale: bpy.props.FloatProperty(name="Spring scale", default=1.0, min=0.0, max=2.0)
    use_ccl: bpy.props.BoolProperty(name="Colliders (CCL)", default=True)
    report: bpy.props.StringProperty(name="Report", default="")


# ------------------------------------------------------------------ scene readers
def bone_id(name):
    m = BONE_RE.match(name)
    return int(m.group(1)) if m else None


def mhw_armatures(scene):
    return [o for o in scene.objects if o.type == "ARMATURE" and any(bone_id(b.name) is not None for b in o.data.bones)]


def read_chains(scene):
    """{armature_name: [chain dict]} from MHW Model Editor CTC objects."""
    out = {}
    for ch in scene.objects:
        if ch.get("~TYPE") != "MHW_CTC_CHAIN":
            continue
        p = ch.mhw_ctc_chain
        nodes = []
        cur = [c for c in ch.children if c.get("~TYPE") == "MHW_CTC_NODE"]
        arm = None
        while cur:
            n = cur[0]
            con = next((c for c in n.constraints if c.type == "COPY_LOCATION" and getattr(c, "target", None)), None)
            if con is None:
                break
            arm = con.target
            np_ = n.mhw_ctc_node
            nodes.append(dict(bone=con.subtarget, rad=float(np_.BoneColRadius),
                              lim=float(np_.AngleLimitRadius), typ=int(np_.AngleMode), oval=1.0))
            cur = [c for c in n.children if c.get("~TYPE") == "MHW_CTC_NODE"]
        if arm is None or len(nodes) < 2:
            continue
        if any(b["bone"] not in arm.data.bones for b in nodes):
            continue
        out.setdefault(arm.name, []).append(dict(
            name=ch.name, g=float(p.Gravity[1]), d=float(p.Damping), f=float(p.TransForceCoef),
            p=float(p.SpringCoef), nodes=nodes))
    return out


def read_colliders(scene, arm):
    """Capsules/spheres for one armature piece from CCL_<piece>_..._B<id> meshes (rest pose geometry)."""
    piece = None
    m = re.match(r"f_([a-z]+)\d{3}_\d{4}", arm.name)
    if m:
        piece = m.group(1)
    caps = []
    inv = Matrix.Identity(4)                      # colliders are kept in world space
    for o in scene.objects:
        mm = re.match(r"CCL_([a-z]+)_(Capsule|Sphere)_\d+_B(\d+)", o.name)
        if not mm or o.type != "MESH" or (piece and mm.group(1) != piece):
            continue
        bname = f"MhBone_{int(mm.group(3)):03d}"
        if bname not in arm.data.bones:
            continue
        import numpy as np
        mw = o.matrix_world
        V = np.array([tuple(mw @ v.co) for v in o.data.vertices], float)
        if len(V) < 4:
            continue
        ctr = V.mean(0)
        if mm.group(2) == "Sphere":
            r = float(np.linalg.norm(V - ctr, axis=1).max())
            a = b = Vector(ctr.tolist())
        else:
            w, ev = np.linalg.eigh(np.cov((V - ctr).T))
            axis = ev[:, int(np.argmax(w))]
            t = (V - ctr) @ axis
            perp = np.linalg.norm((V - ctr) - np.outer(t, axis), axis=1)
            r = float(np.percentile(perp, 95))
            half = max(0.0, 0.5 * (t.max() - t.min()) - r)
            a = Vector((ctr - axis * half).tolist())
            b = Vector((ctr + axis * half).tolist())
        caps.append(dict(bone=bname, a=Vector(a), b=Vector(b), r=r, sph=mm.group(2) == "Sphere"))
    return caps


# ------------------------------------------------------------------ bake
def clear_preview(scene):
    for arm in mhw_armatures(scene):
        ad = arm.animation_data
        if ad and ad.action and ad.action.get(ACTION_TAG):
            act = ad.action
            ad.action = None
            bpy.data.actions.remove(act)
        for pb in arm.pose.bones:
            pb.matrix_basis = Matrix.Identity(4)


def bake(context):
    scene = context.scene
    st = scene.mhw_physics_preview
    chains_by_arm = read_chains(scene)
    arms = [a for a in mhw_armatures(scene)]
    if not arms:
        return "No MHW armatures (MhBone_###) in the scene."
    if not any(chains_by_arm.values()):
        return "No CTC chains found. Import the .ctc with MHW Model Editor first."
    pose_fn = None
    if st.motion == "REAL":
        path = bpy.path.abspath(st.motions_path)
        if not path or not os.path.isfile(path):
            return "Set motions.json (dump it from your own co00_00.lmt with pp_lmt_dump.py)."
        try:
            pose_fn = solver.RealMotion(path)
        except Exception as e:  # noqa: BLE001
            return f"motions.json could not be read: {e}"
        st.frames = pose_fn.frames
    clear_preview(scene) if st.motion != "SCENE" else None

    pieces = []
    for arm in arms:
        pieces.append(solver.Piece(arm, chains_by_arm.get(arm.name, []),
                                   read_colliders(scene, arm) if st.use_ccl else []))
    solver.share_skeleton(pieces)
    knobs = dict(KD=st.damp_scale, KG=st.grav_scale, KF=st.follow_scale, KP=st.pull_scale)

    scene_pose = None
    if st.motion == "SCENE":
        def scene_pose(frame):
            scene.frame_set(frame)
            return {p.arm.name: p.read_scene_pose() for p in pieces}

    wm = context.window_manager
    wm.progress_begin(0, 100)
    try:
        result = solver.simulate(pieces, st.frames, knobs, scene_pose=scene_pose,
                                 routine=(st.motion != "SCENE"), pose_fn=pose_fn, follow_fix=st.follow_fix,
                                 progress=lambda f, n: wm.progress_update(int(100 * f / max(1, n))))
    finally:
        wm.progress_end()
    for p in pieces:
        p.write_action(result[p.arm.name], scene.frame_start, ACTION_TAG, keep_motion=(st.motion != "SCENE"))
    scene.frame_end = scene.frame_start + st.frames
    scene.render.fps = 60
    scene.frame_set(scene.frame_start)
    st.report = solver.report_text(pieces)
    return None


class MHWPP_OT_bake(bpy.types.Operator):
    bl_idname = "mhw_physics_preview.bake"
    bl_label = "Bake Preview"
    bl_description = "Simulate the CTC chains and CCL colliders and bake the result to keyframes"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        err = bake(context)
        if err:
            self.report({"ERROR"}, err)
            return {"CANCELLED"}
        self.report({"INFO"}, "Physics preview baked - press Play (Space)")
        return {"FINISHED"}


class MHWPP_OT_clear(bpy.types.Operator):
    bl_idname = "mhw_physics_preview.clear"
    bl_label = "Clear Preview"
    bl_description = "Remove the baked preview and put every bone back to its rest pose"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        clear_preview(context.scene)
        context.scene.mhw_physics_preview.report = ""
        return {"FINISHED"}


class MHWPP_OT_play(bpy.types.Operator):
    bl_idname = "mhw_physics_preview.play"
    bl_label = "Play / Pause"
    bl_description = "Play the baked preview from the start"

    def execute(self, context):
        scr = context.screen
        if not scr.is_animation_playing:
            context.scene.frame_set(context.scene.frame_start)
        bpy.ops.screen.animation_play()
        return {"FINISHED"}


# ------------------------------------------------------------------ UI
class MHWPP_PT_main(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "MHW Physics"
    bl_label = "MHW Physics Preview"

    def draw(self, context):
        st = context.scene.mhw_physics_preview
        lay = self.layout
        n_ch = sum(len(v) for v in read_chains(context.scene).values())
        lay.label(text=f"CTC chains found: {n_ch}", icon="LINKED")
        col = lay.column(align=True)
        col.prop(st, "motion")
        if st.motion == "REAL":
            col.prop(st, "motions_path", text="")
        col.prop(st, "frames")
        col.prop(st, "use_ccl")
        box = lay.box()
        box.label(text="Solver knobs")
        box.prop(st, "damp_scale")
        box.prop(st, "grav_scale")
        box.prop(st, "follow_scale")
        box.prop(st, "pull_scale")
        box.prop(st, "follow_fix")
        row = lay.row(align=True)
        row.scale_y = 1.4
        row.operator("mhw_physics_preview.bake", icon="PHYSICS")
        row = lay.row(align=True)
        row.operator("mhw_physics_preview.play", icon="PLAY")
        row.operator("mhw_physics_preview.clear", icon="X")


class MHWPP_PT_report(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "MHW Physics"
    bl_label = "Report"
    bl_parent_id = "MHWPP_PT_main"

    def draw(self, context):
        txt = context.scene.mhw_physics_preview.report
        if not txt:
            self.layout.label(text="Bake to see per-chain results")
            return
        col = self.layout.column(align=True)
        for line in txt.splitlines()[:40]:
            col.label(text=line)


classes = (MHWPP_Settings, MHWPP_OT_bake, MHWPP_OT_clear, MHWPP_OT_play, MHWPP_PT_main, MHWPP_PT_report)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.mhw_physics_preview = bpy.props.PointerProperty(type=MHWPP_Settings)


def unregister():
    del bpy.types.Scene.mhw_physics_preview
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
