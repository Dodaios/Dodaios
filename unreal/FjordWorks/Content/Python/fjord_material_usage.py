"""Persist the shader permutations used by the authored meshes and verify them on demand."""

from fjord_quay_crane import CRANE_FINISHES, MATERIAL_DIR

import unreal


def finalize_material_usage(verify_only=False):
    assets = unreal.EditorAssetLibrary
    edit = unreal.MaterialEditingLibrary
    nanite = unreal.MaterialUsage.MATUSAGE_NANITE
    instances = unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES
    required = {}

    def require(material, usages):
        while material and material.get_path_name().startswith("/Game/Fjord/"):
            required.setdefault(material.get_path_name(), set()).update(usages)
            if not isinstance(material, unreal.MaterialInstanceConstant):
                break
            material = material.get_editor_property("parent")

    for folder, usages in (("Nature", (nanite, instances)), ("Industry", (nanite,))):
        for path in assets.list_assets("/Game/Fjord/" + folder, recursive=False):
            mesh = assets.load_asset(path)
            if isinstance(mesh, unreal.StaticMesh):
                for slot in mesh.get_editor_property("static_materials"):
                    require(slot.get_editor_property("material_interface"), usages)
    for finish in ("Cable", "Zinc", "Quay", "SignalOchre", "Rubber"):
        material = assets.load_asset("/Game/Fjord/Materials/M_Fjord" + finish)
        if not material:
            raise RuntimeError(f"Missing infrastructure finish {finish}")
        require(material, (instances,))
    for finish in CRANE_FINISHES:
        material = assets.load_asset(MATERIAL_DIR + finish)
        if not material:
            raise RuntimeError(f"Missing quay crane material {finish}")
        require(material, (instances,))
    if not any(path.startswith("/Game/Fjord/Nature/") for path in required):
        raise RuntimeError("Missing scanned nature materials")
    if not any(path.startswith("/Game/Fjord/Industry/") for path in required):
        raise RuntimeError("Missing station materials")

    for path, usages in required.items():
        material = assets.load_asset(path)
        for usage in usages:
            if not verify_only:
                if isinstance(material, unreal.Material):
                    if not edit.has_material_usage(material, usage):
                        edit.set_base_material_usage(material, usage, True)
                elif isinstance(material, unreal.MaterialInstanceConstant):
                    # Interchange instances can inherit from plugin materials.
                    # Keep the overrides on the project asset so engine content stays untouched.
                    if not (
                        edit.has_material_usage_override(material, usage)
                        and edit.has_material_usage(material, usage)
                    ):
                        edit.set_material_usage_override(material, usage, True, True)
            if not edit.has_material_usage(material, usage):
                raise RuntimeError(f"{path} lacks material usage {usage}")
        if not verify_only and not assets.save_loaded_asset(material, only_if_is_dirty=False):
            raise RuntimeError(f"Could not persist {path}")
    unreal.log(f"FJORD_MATERIAL_USAGES_OK materials={len(required)} verify_only={verify_only}")


if __name__ == "__main__":
    finalize_material_usage("-FjordVerifyMaterials" in unreal.SystemLibrary.get_command_line())
