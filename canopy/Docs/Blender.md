# Canopy Link for Blender 5

Open the local Canopy station once to create its inbox. Keep the studio viewer open to watch the handoff. The default Windows inbox is `%LOCALAPPDATA%\Dodaios\Canopy\Incoming`. The station waits for the file to remain unchanged across two polls. A successful export means the file is queued. The station still validates it before display.

## Two actions in Blender

1. In Blender, open **Edit → Preferences → Get Extensions**. Choose **Install from Disk** in the top-right menu and select `Canopy-Link-0.5.0.zip`. Enable Canopy Link if needed. This is optional for Python workflows.
2. In the 3D Viewport, press **N** and open the **Canopy** tab. In Object Mode select the mesh objects for one exhibit. Choose **Send Selection** to queue the current evaluated model.
3. For a paper print, complete a still render and choose **Send Render Result**. The action uses the current scene's Render Result. Check the image before sending it. The model and image are separate deliveries.

The same commands are available through **F3** as **Send Selection to Canopy** and **Send Render Result to Canopy**. Saving a project, changing the selection and finishing a render do not trigger deliveries. No application server, network connection or API credentials are required by the extension.

## Agent workflows

Use the helper in the same Blender process that creates the object. Add the checkout's `Tools/BlenderLink` directory to the import path or copy `blender_delivery.py` next to the Blender job. The module needs only Blender and its standard Python library.

```python
from pathlib import Path
import sys
import bpy

# In a Blender script stored at the root of the Canopy checkout.
sys.path.insert(0, str(Path(__file__).resolve().parent / "Tools" / "BlenderLink"))
from blender_delivery import send_selection, send_render

# A minimal example publishes only the mesh this job created.
bpy.ops.mesh.primitive_torus_add(major_radius=0.6, minor_radius=0.12)
assembly = bpy.context.active_object
send_selection([assembly])

# At the end of a separate, explicitly requested still render.
# bpy.ops.render.render()
# send_render()
```

Use `send_selection()` for the current selection. Each call returns the newly published file path. For a job that needs the bytes only, import `model_glb` from the same module. Calling `model_glb([assembly])` returns a self-contained GLB without publishing. For a test station, pass `base=Path(...)` to either send function. The absolute directory must already contain a local `Incoming` folder. Remote Windows drives, UNC paths, symlinks, junctions and parent traversals are refused.

A background job may instead invoke the helper after a trusted project has been loaded. Use an existing selection saved in the project.

```powershell
$blender = 'C:\Program Files\Blender Foundation\Blender 5.0\blender.exe'
$flags = '--background','--threads','2','--factory-startup','--python-exit-code','1'
& $blender @flags 'D:\Studio\MyDesign.blend' --python Tools/BlenderLink/blender_delivery.py -- --selection
```

`--render-result` requires an already completed Render Result in that process. Neither action runs a renderer. An isolated station can be selected with `--base D:\Studio\TestStation`.

Each successful delivery prints exactly one receipt line of the form `CANOPY_EXPORT <32 lowercase hex characters>.<glb|png> <lowercase SHA-256>`. Keep that line intact in the successful tool result. It identifies the actual file by random name and raw content hash without exposing a project path. Each delivery uses a private staging directory and an atomic no-replace publication. There are no background watchers in Blender.

## What travels

- **Geometry** is a static snapshot at the current frame. The helper applies evaluated mesh modifiers, world transforms, mirrored winding and split normals. Convert curves to meshes and realize procedural instances first. Select up to 150,000 evaluated triangles and 2,048 distinct finishes. The station accepts at most 64 MiB per model.
- **Color** uses the direct Principled BSDF base color, roughness and metallic inputs. Linked inputs and more complex shaders use the corresponding viewport material values. Set these deliberately for textured materials. The GLB omits textures, alpha, lights, cameras, object names, animation, scripts and external links.
- **Artwork** is a single-view 8-bit PNG, up to 24 MiB and 24 megapixels, with sides between 2 and 16,384 pixels. The helper temporarily sets PNG output options and restores the original scene settings even on failure. Canopy composites transparency onto paper and fits the longest edge to 2,560 pixels. Any marks already visible in Render Result remain visible.
- **Scale** is fitted uniformly to the virtual print volume. A model on the bench is a visualization. Physical fabrication would require a separate check of printer tolerances, material, overhangs and solid unions.

## Redwood Editions

`Art/commission.py` constructs three original mesh assemblies. **Solstice** is a lamp with nineteen rolled amber vanes and a graduated dimmer. **Fernhouse** is a timber pavilion with an open, double-curved copper roof and a living crown. **Skimmer** is a twin-float seaplane on a lacquered waterline base. Each model has its own GLB. The optional editable scene contains a group composition and one view per object, all sharing the same meshes.

Run these commands from the checkout using the PowerShell variables above. Pick a fresh output directory for each run. These commands create files in the chosen directory without sending anything to a live studio.

```powershell
# Geometry and editable Blender scene. No render or GPU is required.
& $blender @flags --python Art/commission.py -- --out Out/Studies --save

# Four 1280 x 720 OptiX proofs.
& $blender @flags --python Art/commission.py -- --out Out/Proofs --preview --shot all

# Four 3840 x 2160 RGB PNGs, the three GLBs and Redwood.blend.
& $blender @flags --python Art/commission.py -- --out Out/Edition --render --save --shot all
```

Use `--shot Solstice`, `--shot Fernhouse`, `--shot Skimmer` or `--shot Redwood` for one view. Redwood is the default. Both image modes require Cycles with OptiX. Device selection is confined to the factory-startup process. The script refuses to run inside an open project.

## Build and verification

The four editable scenes live under `Art/Masters`. Redwood uses linked meshes for the crowns and the street planting. The full-detail street meshes have the suffix ` | Trail`. Editing the common mesh changes its instances. The matching Unreal library has one specimen per mesh and uses the district's placement transforms. Rebuild the relevant geometry with Blender before running the comparisons.

```powershell
& $blender --background --factory-startup --python-exit-code 1 --python Art/weave.py -- redwood cedars cedars_mid trail
python -B Art/cedars_check.py Saved/Scene
python -B Art/trail_check.py Saved/Scene
& $blender --background --factory-startup --python-exit-code 1 --python Art/master_check.py
```

The editable scenes are modelling references. Static screens in Blender are fixtures. The isolated desktop, animated production equipment and run-specific workpieces are provided by the running application.

Build the optional extension without installing it. The archive has fixed entry order, timestamps and line endings. Choose an unused ZIP path.

```powershell
python -B Tools/BlenderLink/blender_delivery.py --package Out/BlenderLink-050/Canopy-Link-0.5.0.zip
& $blender @flags --command extension validate Out/BlenderLink-050/Canopy-Link-0.5.0.zip
$env:CANOPY_BLENDER = $blender
$env:CANOPY_REQUIRE_OPTIX = "1"  # Require an OptiX device for the render test on this workstation.
python -B -m unittest -v Tests.test_blender_delivery
```

The optional Blender integration tests extract the package into a temporary directory and register it for one factory-startup process. They check a mirrored array with two materials, a tiny synthetic render and a fresh build of all three editions with the real station decoder. They never write to the live inbox or install an extension.
