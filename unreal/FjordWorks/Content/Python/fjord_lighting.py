"""Calibrate crisp Nordic golden-arctic daylight for the Lofoten mountain basin."""

import unreal


def apply_daylight(actors):
    by_name = {actor.get_actor_label(): actor for actor in actors}
    sun = by_name["Late winter sun"]
    fill = by_name["Fjord skylight"].light_component
    # Crisp 26-degree raking Nordic sunlight sculpts every cliff rib, snow ridge and pine crown.
    sun.set_actor_rotation(unreal.Rotator(pitch=-26.0, yaw=36.0, roll=0), False)
    lamp = sun.light_component
    lamp.set_intensity(62000.0)
    lamp.set_editor_property("use_temperature", True)
    lamp.set_editor_property("temperature", 5700.0)
    lamp.set_editor_property("light_source_angle", 1.2)

    fog_actor = by_name.get("Maritime haze")
    if fog_actor is not None:
        fog = fog_actor.component
        fog.set_editor_property("fog_density", 0.0085)
        fog.set_editor_property("fog_height_falloff", 0.15)
        fog.set_editor_property("start_distance", 5500.0)
        fog.set_editor_property("fog_max_opacity", 0.65)
        fog.set_editor_property(
            "fog_inscattering_luminance", unreal.LinearColor(0.46, 0.60, 0.78, 1.0)
        )
        fog.set_editor_property("enable_volumetric_fog", False)

    probe = unreal.load_object(
        None, "/Engine/MapTemplates/Sky/DaylightAmbientCubemap.DaylightAmbientCubemap"
    )
    if not isinstance(probe, unreal.TextureCube):
        unreal.log_warning(
            "Daylight cubemap unavailable; deriving fjord skylight from the atmosphere"
        )
        fill.set_editor_property("source_type", unreal.SkyLightSourceType.SLS_CAPTURED_SCENE)
        fill.set_intensity(2.8)
        fill.set_editor_property("real_time_capture", True)
        return
    fill.set_editor_property("real_time_capture", False)
    fill.set_editor_property("source_type", unreal.SkyLightSourceType.SLS_SPECIFIED_CUBEMAP)
    fill.set_cubemap(probe)
    # Lifted glacial-blue sky bounce keeps mountain shadows crisp and legible, never pitch black.
    fill.set_light_color(unreal.LinearColor(0.72, 0.84, 1.0, 1.0))
    fill.set_intensity(2450.0)
    fill.recapture_sky()
