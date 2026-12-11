"""Calibrate dramatic war-industry daylight with clear 16 km horizon readability."""

import unreal


def apply_daylight(actors):
    by_name = {actor.get_actor_label(): actor for actor in actors}
    sun = by_name["Late winter sun"]
    fill = by_name["Fjord skylight"].light_component
    # Crisp 26-degree raking industrial sun carves relief across all 16 km ridges
    # without plunging valleys and steelwork into unreadable black shadows.
    sun.set_actor_rotation(unreal.Rotator(pitch=-26.0, yaw=44.0, roll=0), False)
    lamp = sun.light_component
    lamp.set_intensity(72000.0)
    lamp.set_editor_property("use_temperature", True)
    lamp.set_editor_property("temperature", 5100.0)
    lamp.set_editor_property("light_source_angle", 1.25)

    fog_actor = by_name.get("Maritime haze")
    if fog_actor is not None:
        fog = fog_actor.component
        fog.set_editor_property("fog_density", 0.0020)
        fog.set_editor_property("fog_height_falloff", 0.055)
        fog.set_editor_property("start_distance", 28000.0)
        fog.set_editor_property("fog_max_opacity", 0.58)
        fog.set_editor_property(
            "fog_inscattering_luminance", unreal.LinearColor(0.32, 0.36, 0.42, 1.0)
        )
        fog.set_editor_property("enable_volumetric_fog", False)

    probe = unreal.load_object(
        None, "/Engine/MapTemplates/Sky/DaylightAmbientCubemap.DaylightAmbientCubemap"
    )
    if not isinstance(probe, unreal.TextureCube):
        unreal.log_warning(
            "Daylight cubemap unavailable; deriving industrial skylight from the atmosphere"
        )
        fill.set_editor_property("source_type", unreal.SkyLightSourceType.SLS_CAPTURED_SCENE)
        fill.set_intensity(3.0)
        fill.set_editor_property("real_time_capture", True)
        return
    fill.set_editor_property("real_time_capture", False)
    fill.set_editor_property("source_type", unreal.SkyLightSourceType.SLS_SPECIFIED_CUBEMAP)
    fill.set_cubemap(probe)
    # Cool steel-blue sky fill keeps dark armor, basalt and canyons crisp in shadow.
    fill.set_light_color(unreal.LinearColor(0.60, 0.72, 0.88, 1.0))
    fill.set_intensity(3200.0)
    fill.recapture_sky()
