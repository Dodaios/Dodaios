"""Calibrate dark sci-fi war-industry dusk daylight across the 16x16 km continent."""

import unreal


def apply_daylight(actors):
    by_name = {actor.get_actor_label(): actor for actor in actors}
    sun = by_name["Late winter sun"]
    fill = by_name["Fjord skylight"].light_component
    # Low-angle industrial amber sun carves deep tactical shadows across 16 km
    # canyons, bastions and fortress towers while keeping every sector readable.
    sun.set_actor_rotation(unreal.Rotator(pitch=-21.0, yaw=36.0, roll=0), False)
    lamp = sun.light_component
    lamp.set_intensity(44000.0)
    lamp.set_editor_property("use_temperature", True)
    lamp.set_editor_property("temperature", 4400.0)
    lamp.set_editor_property("light_source_angle", 1.35)

    fog_actor = by_name.get("Maritime haze")
    if fog_actor is not None:
        fog = fog_actor.component
        fog.set_editor_property("fog_density", 0.0055)
        fog.set_editor_property("fog_height_falloff", 0.065)
        fog.set_editor_property("start_distance", 16000.0)
        fog.set_editor_property("fog_max_opacity", 0.72)
        fog.set_editor_property(
            "fog_inscattering_luminance", unreal.LinearColor(0.24, 0.22, 0.21, 1.0)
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
        fill.set_intensity(1.8)
        fill.set_editor_property("real_time_capture", True)
        return
    fill.set_editor_property("real_time_capture", False)
    fill.set_editor_property("source_type", unreal.SkyLightSourceType.SLS_SPECIFIED_CUBEMAP)
    fill.set_cubemap(probe)
    # Cool gunmetal-steel fill contrasts against warm amber forge floodlights.
    fill.set_light_color(unreal.LinearColor(0.46, 0.58, 0.74, 1.0))
    fill.set_intensity(920.0)
    fill.recapture_sky()
