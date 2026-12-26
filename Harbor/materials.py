"""Generate project materials inside the Unreal editor."""

import unreal as u

edit = u.MaterialEditingLibrary
assets = u.EditorAssetLibrary
tools = u.AssetToolsHelpers.get_asset_tools()
for name in ("Porcelain", "Beacon"):
    if assets.does_asset_exist("/Game/" + name):
        existing = assets.load_asset("/Game/" + name)
        existing.set_editor_property("used_with_instanced_static_meshes", True)
        assets.save_loaded_asset(existing)
        continue
    mat = tools.create_asset(name, "/Game", u.Material, u.MaterialFactoryNew())
    mat.set_editor_property("used_with_instanced_static_meshes", True)
    tint = edit.create_material_expression(mat, u.MaterialExpressionVectorParameter)
    tint.set_editor_property("parameter_name", "Tint")
    tint.set_editor_property("default_value", u.LinearColor(1, 1, 1, 1))
    if name == "Porcelain":
        edit.connect_material_property(tint, "", u.MaterialProperty.MP_BASE_COLOR)
    else:
        edit.connect_material_property(tint, "", u.MaterialProperty.MP_EMISSIVE_COLOR)
        mat.set_editor_property("shading_model", u.MaterialShadingModel.MSM_UNLIT)
    assets.save_loaded_asset(mat)
