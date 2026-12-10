"""Calibrate winter daylight for the summit, valley and harbor survey views."""

import unreal


def apply_daylight(actors):
    by_name = {actor.get_actor_label(): actor for actor in actors}
    sun = by_name["Late winter sun"]
    fill = by_name["Fjord skylight"].light_component
    # From the southwest the measured valley and harbor horizons are below 12
    # degrees. A 32-degree winter sun clears both without flattening the relief.
    sun.set_actor_rotation(unreal.Rotator(pitch=-32.0, yaw=30.0, roll=0), False)
    lamp = sun.light_component
    lamp.set_intensity(56000.0)
    lamp.set_editor_property("use_temperature", True)
    lamp.set_editor_property("temperature", 6600.0)
    lamp.set_editor_property("light_source_angle", 1.15)

    # A fixed midday irradiance probe lights sheltered steel and shaded snow.
    # It also avoids recapturing a mostly static 3 km sky during camera travel.
    # Headless authoring may start before the editor asset registry has indexed
    # optional engine content. Resolve the known object path through the loader.
    probe = unreal.load_object(
        None, "/Engine/MapTemplates/Sky/DaylightAmbientCubemap.DaylightAmbientCubemap"
    )
    if not isinstance(probe, unreal.TextureCube):
        # A stripped engine install can still derive the irradiance from the
        # authored SkyAtmosphere. Preserve it as the probe source in that case.
        unreal.log_warning(
            "Daylight cubemap unavailable; deriving fjord skylight from the atmosphere"
        )
        fill.set_editor_property("source_type", unreal.SkyLightSourceType.SLS_CAPTURED_SCENE)
        fill.set_intensity(2.4)
        fill.set_editor_property("real_time_capture", True)
        return
    fill.set_editor_property("real_time_capture", False)
    fill.set_editor_property("source_type", unreal.SkyLightSourceType.SLS_SPECIFIED_CUBEMAP)
    fill.set_cubemap(probe)
    fill.set_light_color(unreal.LinearColor(0.78, 0.88, 1.0, 1.0))
    fill.set_intensity(1450.0)
    fill.recapture_sky()
