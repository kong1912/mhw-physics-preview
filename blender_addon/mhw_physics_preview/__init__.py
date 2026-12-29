"""MHW Physics Preview - Blender add-on (v2.0.0).

Live .ctc / .ccl chain-physics preview for Monster Hunter: World / Iceborne armor mods, inside Blender.
Uses the shared solver core ``mhw_ctc_core`` (the same maths as ``pp_sim.py``):

  * chains are read from MHW Model Editor CTC objects (``CTC_CHAIN`` objects with a child chain of
    ``MHW_CTC_NODE`` objects; values from the ``mhw_ctc_chain`` / ``mhw_ctc_node`` property groups);
  * colliders are read from MHW Model Editor CCL objects (``MHW_CCL_SPHERE`` objects and
    ``MHW_CCL_CAPSULE`` roots with HEAD / TAIL children bound to armature bones by constraints), with
    the legacy ``CCL_<piece>_..._B<id>`` mesh naming as a fallback for the same piece;
  * the body is moved either by real hunter motions (``motions.json``), a built-in routine, or the
    animation the armatures already play;
  * the result is baked to keyframes (or only verified / reported for AI agents and headless runs).

Public API::

    from mhw_physics_preview import bake_scene, verify_scene, clear_preview, __version__

NOTE: this is NOT Capcom's solver. It is a quick visual check; always confirm in game.
"""

bl_info = {
    "name": "MHW Physics Preview",
    "author": "kong1912 (mhw-physics-preview), Blender port",
    "version": (2, 0, 0),
    "blender": (4, 4, 0),
    "location": "3D Viewport > Sidebar (N) > MHW Physics",
    "description": "Preview MHW .ctc/.ccl chain physics live in Blender (bake, verify, report)",
    "category": "Animation",
}

import bpy

from . import mhw_ctc_core, scene_io, solver
from .bake import bake_scene, clear_preview, verify_scene
from .version import __version__

ACTION_TAG = solver.ACTION_TAG

# Blender 4.5+ marks "//relative" paths red unless the property says it supports them
_PATH_OPTS = {"options": {"PATH_SUPPORTS_BLEND_RELATIVE"}} if bpy.app.version >= (4, 5, 0) else {}


# ------------------------------------------------------------------ properties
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
                                  description="Total frames at 60 fps. Real motions always use 492 (indices 0..491). "
                                              "Routine and scene animation simulate 0..Frames-1; set 541 for the full "
                                              "routine as in pp_sim.py --simple (492 = 8.2 s)")
    damp_scale: bpy.props.FloatProperty(name="Damping scale", default=0.25, min=0.0, max=2.0)
    grav_scale: bpy.props.FloatProperty(name="Gravity scale", default=1.0, min=0.0, max=5.0)
    follow_scale: bpy.props.FloatProperty(name="Follow scale", default=1.0, min=0.0, max=2.0)
    pull_scale: bpy.props.FloatProperty(name="Spring scale", default=1.0, min=0.0, max=2.0)
    use_ccl: bpy.props.BoolProperty(name="Colliders (CCL)", default=True)
    report: bpy.props.StringProperty(name="Report", default="")
    report_json: bpy.props.StringProperty(name="Report JSON", default="")


# ------------------------------------------------------------------ operators
class MHWPP_OT_bake(bpy.types.Operator):
    bl_idname = "mhw_physics_preview.bake"
    bl_label = "Bake Preview"
    bl_description = "Simulate the CTC chains and CCL colliders and bake the result to keyframes"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            report = bake_scene(context.scene)
        except Exception as e:  # noqa: BLE001
            self.report({"ERROR"}, f"Physics preview failed: {e}")
            return {"CANCELLED"}
        if report.get("errors"):
            self.report({"ERROR"}, "; ".join(str(e.get("message", e)) for e in report["errors"]))
            return {"CANCELLED"}
        self.report({"INFO"}, "Physics preview baked - press Play (Space)")
        return {"FINISHED"}


class MHWPP_OT_verify(bpy.types.Operator):
    bl_idname = "mhw_physics_preview.verify"
    bl_label = "Verify Scene"
    bl_description = ("Check armatures, CTC chains, CCL colliders and motion, and simulate without writing keyframes")
    bl_options = {"REGISTER"}

    def execute(self, context):
        st = context.scene.mhw_physics_preview
        try:
            report = verify_scene(context.scene)
        except Exception as e:  # noqa: BLE001
            self.report({"ERROR"}, f"Verify failed: {e}")
            return {"CANCELLED"}
        if report.get("summary"):
            st.report = report["summary"]
        try:
            import json
            st.report_json = json.dumps(report, ensure_ascii=False, separators=(",", ":"))
        except Exception:
            pass
        if report.get("errors") or report.get("ok") is False:
            self.report({"ERROR"}, "; ".join(str(e.get("message", e)) for e in report.get("errors", [])))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            f"Verify OK: {report['counts']['chains']} chains, {report['counts']['colliders']} colliders, "
            f"{len(report['warnings'])} warnings",
        )
        return {"FINISHED"}


class MHWPP_OT_clear(bpy.types.Operator):
    bl_idname = "mhw_physics_preview.clear"
    bl_label = "Clear Preview"
    bl_description = "Remove the baked preview and put actions, rotation modes and every bone back to rest"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        clear_preview(context.scene)
        st = context.scene.mhw_physics_preview
        st.report = ""
        st.report_json = ""
        return {"FINISHED"}


class MHWPP_OT_play(bpy.types.Operator):
    bl_idname = "mhw_physics_preview.play"
    bl_label = "Play / Pause"
    bl_description = "Play the baked preview from the start"

    def execute(self, context):
        scr = context.screen
        if scr is not None and not scr.is_animation_playing:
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
        # Cheap count only (never read property groups in draw): detailed counts come from Verify.
        n_ch = sum(1 for o in context.scene.objects if o.get("~TYPE") == "MHW_CTC_CHAIN")
        lay.label(text=f"CTC chain objects: {n_ch}", icon="LINKED")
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
        row.operator("mhw_physics_preview.verify", icon="CHECKMARK")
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
            self.layout.label(text="Bake or Verify to see per-chain results")
            return
        col = self.layout.column(align=True)
        for line in txt.splitlines()[:40]:
            col.label(text=line)


classes = (
    MHWPP_Settings,
    MHWPP_OT_bake,
    MHWPP_OT_verify,
    MHWPP_OT_clear,
    MHWPP_OT_play,
    MHWPP_PT_main,
    MHWPP_PT_report,
)


def register():
    if hasattr(bpy.types.Scene, "mhw_physics_preview"):
        return
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.mhw_physics_preview = bpy.props.PointerProperty(type=MHWPP_Settings)


def unregister():
    if hasattr(bpy.types.Scene, "mhw_physics_preview"):
        try:
            del bpy.types.Scene.mhw_physics_preview
        except Exception:
            pass
    for c in reversed(classes):
        try:
            bpy.utils.unregister_class(c)
        except Exception:
            pass


__all__ = [
    "bake_scene",
    "verify_scene",
    "clear_preview",
    "register",
    "unregister",
    "__version__",
    "bl_info",
    "ACTION_TAG",
]
