# HORIZON 01 · Singularity Ferry

These two original design references describe the passenger ferry
for the Redwood Grove estuary. They are kept together so a modeler can check
the silhouette, proportions and materials against the same design.

## River view

The split bow frames a clear central channel. A curved glass canopy covers
six passenger seats. Pearl ceramic panels meet narrow metal rails along the
two hulls. The ring at the stern surrounds a suspended dark core, the visual
signature of the fictional drive.

![HORIZON 01 in the redwood inlet](Horizon-01/Horizon-01.png)

## Orthographic views

The drawing shows the same boat from above, from the front, from the side
and from the stern. Its nominal length is 8,400 mm and its beam is 3,600 mm.
The dimensions describe the concept and are not an engineering specification.

![Four views of the twin hulls and stern ring](Horizon-01/Horizon-01-Blueprint.png)

## Integration points

The running scene uses Blender geometry from `Art/redwood_ferry.py`, placed
by `Art/redwood_transit.py`. The hull and stern ring are checked by
`Art/redwood_check.py`.
The `GroveFerry` anchor follows a sampled route, with the six hull samples
and wake controlled by `Source/Canopy/Wake.h` and `Source/Canopy/River.cpp`.
When evaluating replacement geometry, check passenger clearance, boarding
height, camera framing, wake alignment and the turn at the landing.
The artwork is documentation only and is excluded from the runtime package.
