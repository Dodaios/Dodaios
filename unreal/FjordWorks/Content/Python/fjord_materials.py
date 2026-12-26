"""Construct and save editable Unreal materials for the Norwegian basin."""

from pathlib import Path

import unreal

EDIT = unreal.MaterialEditingLibrary
ASSETS = unreal.EditorAssetLibrary
MATERIALS = "/Game/Fjord/Materials"
TEX = "/Game/Fjord/Textures"
SHADERS = Path(__file__).parent
OUTPUT = unreal.CustomMaterialOutputType
PROPERTY = unreal.MaterialProperty


def import_content(path, directory, name):
    task = unreal.AssetImportTask()
    for key, value in {
        "filename": str(path),
        "destination_path": directory,
        "destination_name": name,
        "automated": True,
        "replace_existing": True,
        "save": True,
    }.items():
        task.set_editor_property(key, value)
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    assets = [ASSETS.load_asset(str(path)) for path in task.imported_object_paths]
    if not assets:
        raise RuntimeError(f"Unreal could not import {path}")
    return assets


def create_material(name):
    path = f"{MATERIALS}/{name}"
    if ASSETS.does_asset_exist(path):
        material = ASSETS.load_asset(path)
        EDIT.delete_all_material_expressions(material)
    else:
        material = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
            name, MATERIALS, unreal.Material, unreal.MaterialFactoryNew()
        )
    material.set_editor_property("tangent_space_normal", False)
    return material


def texture(material, file, channel, reuse_textures):
    asset = f"{TEX}/{file.stem}"
    if reuse_textures and ASSETS.does_asset_exist(asset):
        tex = ASSETS.load_asset(asset)
    else:
        imports = import_content(file, TEX, file.stem)
        tex = next(obj for obj in imports if isinstance(obj, unreal.Texture2D))
    sampler = unreal.MaterialSamplerType.SAMPLERTYPE_COLOR
    if channel != "Base":
        tex.set_editor_property("srgb", False)
    if channel == "Normal":
        tex.set_editor_property(
            "compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP
        )
        sampler = unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL
    if channel == "Roughness":
        tex.set_editor_property(
            "compression_settings", unreal.TextureCompressionSettings.TC_GRAYSCALE
        )
        sampler = unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_GRAYSCALE
    ASSETS.save_loaded_asset(tex)
    expr = EDIT.create_material_expression(material, unreal.MaterialExpressionTextureObject)
    expr.set_editor_property("texture", tex)
    expr.set_editor_property("sampler_type", sampler)
    return expr


def build_surface(name, shader, inputs, masked=False):
    material = create_material(name)
    if masked:
        material.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
    values = {key: maker(material) for key, maker in inputs.items()}
    node = EDIT.create_material_expression(material, unreal.MaterialExpressionCustom)
    node.set_editor_property("description", name)
    node.set_editor_property("output_type", OUTPUT.CMOT_FLOAT3)
    node.set_editor_property("code", (SHADERS / shader).read_text(encoding="utf-8"))
    native_inputs = []
    for key in values:
        item = unreal.CustomInput()
        item.set_editor_property("input_name", key)
        native_inputs.append(item)
    node.set_editor_property("inputs", native_inputs)
    properties = [
        ("SurfaceNormal", OUTPUT.CMOT_FLOAT3, PROPERTY.MP_NORMAL),
        ("MicroRoughness", OUTPUT.CMOT_FLOAT1, PROPERTY.MP_ROUGHNESS),
    ]
    if masked:
        properties.append(("Coverage", OUTPUT.CMOT_FLOAT1, PROPERTY.MP_OPACITY_MASK))
    native_outputs = []
    for key, output_type, _ in properties:
        output = unreal.CustomOutput()
        output.set_editor_property("output_name", key)
        output.set_editor_property("output_type", output_type)
        native_outputs.append(output)
    node.set_editor_property("additional_outputs", native_outputs)
    for key, expr in values.items():
        if not EDIT.connect_material_expressions(expr, "", node, key):
            raise RuntimeError(f"{name}: failed to connect {key}")
    for key, prop in [("", PROPERTY.MP_BASE_COLOR)] + [(n, p) for n, _, p in properties]:
        if not EDIT.connect_material_property(node, key, prop):
            raise RuntimeError(f"{name}: failed to connect output {key}")
    EDIT.layout_material_expressions(material)
    EDIT.recompile_material(material)
    if not ASSETS.save_loaded_asset(material, only_if_is_dirty=False):
        raise RuntimeError(f"Could not save {name}")
    return material


def surfaces(terrain, *, reuse_textures=False):
    def world(material):
        return EDIT.create_material_expression(material, unreal.MaterialExpressionWorldPosition)

    inputs = {"PositionCm": world}
    for prefix, scan in (
        ("Snow", "snow_03"),
        ("Rock", "rock_boulder_cracked"),
        ("Shore", "coast_sand_rocks_02"),
    ):
        for channel in ("Base", "Normal", "Roughness"):
            path = terrain / "Pbr" / f"T_{scan}_{channel}.jpg"
            inputs[prefix + channel] = lambda m, p=path, c=channel: texture(m, p, c, reuse_textures)
    terrain_material = build_surface("M_FjordStrata", "fjord_strata.hlsl", inputs)
    water_inputs = {
        "PositionCm": world,
        "Seconds": lambda m: EDIT.create_material_expression(m, unreal.MaterialExpressionTime),
        "DepthMap": lambda m: texture(m, terrain / "T_Bathymetry.png", "Roughness", reuse_textures),
    }
    return terrain_material, build_surface(
        "M_FjordWater", "fjord_water.hlsl", water_inputs, masked=True
    )
