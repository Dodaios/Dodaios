# Horizon 01

The 8.40 m by 3.60 m launch has twin hulls, a central roof spine, a port helm,
six seats in three rows and an open horseshoe lounge. The aft arch opens onto
the boarding deck. The steering wheel and throttle are child pivots of
`GroveFerry`. Their positions follow the same simulated inputs that steer
the vessel. See the [guide](../GUIDE.md) for mouse, touch and keyboard controls.

## Instruments

The chart plots the sampled inlet route, the landing and the current vessel pose.
Its depth colors use the same bathymetry as the wake. Tap the chart for a closer,
boat-centered view. The right display shows signed speed in knots and heading
clockwise from north. The simulated battery drains with propulsion load and
charges at rest. The chart and speed display stay available on auxiliary power.

The player projects control locations into normalized video coordinates.
The station passes only validated instrument readings and control points to
the browser. While the throttle is engaged, the browser renews the command.
If commands stop for 350 ms, the helm releases and the vessel coasts down.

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
