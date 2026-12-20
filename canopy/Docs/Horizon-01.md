# Horizon 01

The 8.40 m by 3.60 m launch has twin hulls, a central roof spine, a port helm,
six seats in three rows and an open horseshoe lounge. The aft arch opens onto
the boarding deck. The steering wheel and instrument panel are static geometry.
The player drives through the keyboard controls in the [guide](../GUIDE.md).

## Earlier concept art

The following images document the original ring-drive design. The current
boat replaces the ring with the open seating area and twin waterjets.

![HORIZON 01 in the redwood inlet](Horizon-01/Horizon-01.png)

## Orthographic views

The drawing shows the same boat from above, from the front, from the side
and from the stern. Its nominal length is 8,400 mm and its beam is 3,600 mm.
The dimensions describe the concept and are not an engineering specification.

![Four views of the twin hulls and stern ring](Horizon-01/Horizon-01-Blueprint.png)

## Integration points

The running scene uses Blender geometry from `Art/redwood_ferry.py`, placed
by `Art/redwood_transit.py`. The hull, aisle, helm sightline and aft seating are checked by
`Art/redwood_check.py`.
The `GroveFerry` anchor follows a sampled route, with the six hull samples
and wake controlled by `Source/Canopy/Wake.h` and `Source/Canopy/River.cpp`.
When evaluating replacement geometry, check passenger clearance, boarding
height, camera framing, wake alignment and the turn at the landing.
The artwork is documentation only and is excluded from the runtime package.
