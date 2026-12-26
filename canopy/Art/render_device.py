"""Select a Cycles backend for the current batch without saving user preferences."""

from __future__ import annotations

import sys

BACKENDS = ("OPTIX", "METAL", "CUDA", "HIP", "ONEAPI")


def choose(prefs, context, requested="AUTO"):
    if requested == "CPU":
        return "CPU", ["CPU"]
    supported = {kind[0] for kind in prefs.get_device_types(context)}
    choices = BACKENDS if requested == "AUTO" else (requested,)
    for backend in choices:
        if backend not in supported:
            continue
        try:
            candidates = prefs.get_devices_for_type(backend)
            names = [entry.name for entry in candidates if entry.type == backend]
            if not names:
                continue
            prefs.compute_device_type = backend
        except (RuntimeError, ValueError, TypeError) as error:
            print(f"Cycles rejected {backend}: {error}", file=sys.stderr)
            continue
        for device in prefs.devices:
            device.use = device.type == backend
        return backend, names
    raise RuntimeError(
        f"No Cycles device matched {requested}. Install a compatible driver "
        "or pass --device CPU for an explicit software render."
    )


def configure_device(scenes, requested="AUTO"):
    import bpy

    prefs = bpy.context.preferences.addons["cycles"].preferences
    backend, names = choose(prefs, bpy.context, requested)
    for scene in scenes:
        cycles = scene.cycles
        cycles.device = "CPU" if backend == "CPU" else "GPU"
        cycles.denoiser = "OPTIX" if backend == "OPTIX" else "OPENIMAGEDENOISE"
    print("Cycles device", backend, names, flush=True)
    return backend
