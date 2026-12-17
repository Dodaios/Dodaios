# SPDX-License-Identifier: GPL-3.0-or-later
"""Two explicit local deliveries. No startup handlers, timers or render hooks."""

from .blender_delivery import send_render, send_selection

_classes = []


def register():
    import bpy

    def deliver(operator, action, label):
        try:
            path = action()
        except (OSError, ValueError, RuntimeError) as exc:
            operator.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        operator.report({"INFO"}, f"Canopy queued {label} as {path.name}")
        return {"FINISHED"}

    class CANOPY_OT_selection(bpy.types.Operator):
        bl_idname = "canopy.send_selection"
        bl_label = "Send Selection to Canopy"
        bl_description = "Queue the evaluated geometry of selected meshes as one model"

        @classmethod
        def poll(cls, context):
            if context.mode == "OBJECT" and any(
                obj.type == "MESH" for obj in context.selected_objects
            ):
                return True
            cls.poll_message_set("Select at least one mesh in Object Mode")
            return False

        def execute(self, context):
            return deliver(self, send_selection, "model")

    class CANOPY_OT_render(bpy.types.Operator):
        bl_idname = "canopy.send_render"
        bl_label = "Send Render Result to Canopy"
        bl_description = "Queue the current Render Result as a separate print"

        def execute(self, context):
            return deliver(self, send_render, "print")

    class CANOPY_PT_delivery(bpy.types.Panel):
        bl_label = "Canopy Link"
        bl_idname = "CANOPY_PT_delivery"
        bl_space_type = "VIEW_3D"
        bl_region_type = "UI"
        bl_category = "Canopy"

        def draw(self, context):
            col = self.layout.column(align=True)
            col.operator(
                "canopy.send_selection", text="Send Selection", icon="MESH_DATA"
            )
            col.operator(
                "canopy.send_render", text="Send Render Result", icon="IMAGE_DATA"
            )
            self.layout.label(text="Local studio inbox", icon="FILE_FOLDER")

    for cls in (CANOPY_OT_selection, CANOPY_OT_render, CANOPY_PT_delivery):
        bpy.utils.register_class(cls)
        _classes.append(cls)


def unregister():
    import bpy

    while _classes:
        bpy.utils.unregister_class(_classes.pop())
