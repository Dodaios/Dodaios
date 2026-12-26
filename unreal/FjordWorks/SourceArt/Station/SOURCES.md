# Fjord ore transfer station

`SM_FjordTransfer.gltf` is an original metre-scale static mesh. Keep its mesh buffer and `Textures/` folder beside it during import. The asset uses the repository license for its newly authored geometry, lettering and material setup. The Blender authoring source is `author_station.py`. The neutral studio floor, lights and review camera exist only for the preview.

## Scanned surfaces

Poly Haven publishes the following PBR scans under [CC0 1.0](https://polyhaven.com/license). They may be redistributed with the mesh. The glTF references the colour, OpenGL normal and packed metallic/roughness textures. The other surfaces use authored PBR factors.

| Material | Source | Image resolution |
|---|---|---|
| Exterior cladding | [Corrugated Iron 02](https://polyhaven.com/a/corrugated_iron_02) | 2K |
| Hopper, skip and cabinet skins | [Rusty Painted Metal](https://polyhaven.com/a/rusty_painted_metal) | 2K |
| Structural concrete | [Concrete Wall 006](https://polyhaven.com/a/concrete_wall_006) | 1K |
| Roof accumulation | [Snow 02](https://polyhaven.com/a/snow_02) | 1K |

## Rebuild

Download the JPGs for `Diffuse`, `nor_gl` and `arm` from the linked assets at the listed sizes. Put them into a local cache as `<asset-id>-Diffuse.jpg`, `<asset-id>-nor_gl.jpg` and `<asset-id>-arm.jpg`. The cache is unnecessary when importing the shipped glTF.

```sh
blender -b --factory-startup --python-exit-code 1 -P author_station.py -- --textures /path/to/scan-cache --preview /tmp/fjord-transfer.png
```

The object origin is on the footings' ground plane. In source coordinates, positive X follows the outgoing cable and the valley-side service gallery faces negative Y. The export uses glTF's standard metre units and Y-up convention. Import with scene units enabled.

The same build exports `SM_FjordFoundations` and `SM_FjordFrame` from the exact footings and structural members of the complete station. Replacing stages at one transform preserves their position. `SM_FjordCarrier` is a yard trolley with four drive wheels, an open ore skip and a glazed operator cab. The trolley origin is at tyre contact height; its cab faces positive Y in Blender source coordinates. All four exports share the files in `Textures/`.
