"""Close woodland meshes drawn from the same shoots as the distant planting."""

from random import Random

from redwood_detail import carpet, small_tree, thicket
from redwood_land import UP, v


# Longitudinal stations and the width of each shoulder. Each section carries
# a raised midrib, so highlights can roll from one side to the other.
_BAY = ((0.15, 0.49), (0.32, 0.85), (0.51, 1.0), (0.71, 0.79), (0.87, 0.37))
_BRAMBLE = ((0.23, 0.67), (0.51, 1.0), (0.77, 0.61))
_ROSETTE = ((0.32, 0.81), (0.63, 0.90))


def _blade(root, tip, breadth, bow, profile, rng):
    """Lay out two irregular margins around a single curved midrib."""
    side = UP.cross(tip - root).normalized()
    bend = rng.uniform(-0.15, 0.15) * breadth
    curl = rng.uniform(0.11, 0.25) * breadth
    roll = rng.uniform(-0.22, 0.22)
    twist = rng.uniform(-0.33, 0.33)
    points = [root]
    faces = [(0, 1, 2), (0, 2, 3)]
    for t, width in profile:
        t += rng.uniform(-0.021, 0.021)
        arc = 4 * t * (1 - t)
        mid = root.lerp(tip, t) + (UP * bow + side * bend) * arc
        wing = (side + UP * (roll + twist * (t - 0.5))) * (breadth * width)
        a = len(points)
        points.extend(
            (
                mid - wing * rng.uniform(0.89, 1.0),
                mid + UP * (curl * arc),
                mid + wing * rng.uniform(0.89, 1.0),
            )
        )
        if a > 1:
            for i in (a, a + 1):
                faces.extend(((i - 3, i, i + 1), (i - 3, i + 1, i - 2)))
    i = len(points)
    points.append(tip)
    faces.extend(((i - 3, i, i - 2), (i - 2, i, i - 1)))
    return points, faces


def _sedge(vertices, rng):
    """Taper a rolled ribbon along the measured blade's root-to-tip line."""
    left, right, tip, _ = vertices
    foot = left.lerp(right, 0.5)
    half = (right - left) * 0.5
    side = UP.cross(half)
    reach = side * rng.uniform(-0.61, 0.61)
    points = [left, right]
    for t, width, turn in ((0.38, 0.74, 0.09), (0.74, 0.46, 0.36)):
        middle = foot.lerp(tip, t) + reach * (4 * t * (1 - t))
        wing = (half + side * turn) * width
        points.extend((middle - wing, middle + wing))
    points.append(tip)
    return points, [(0, 1, 3), (0, 3, 2), (2, 3, 5), (2, 5, 4), (4, 5, 6)]


class _Sprigs:
    """Reuse the original layout without changing its random number sequence."""

    def __init__(self, sink, seed):
        self.sink = sink
        self.tube = sink.tube
        self.stem = None
        self.blades = []
        self.rng = Random(19789 + seed * 263)

    def rod(self, start, end, radius, mat, *, n):
        self.sink.rod(start, end, radius, mat, n=n)
        self.stem = (start, end)

    def add(self, vertices, faces, mat):
        self.blades.append((vertices, faces, mat, self.stem))

    def emit(self):
        # A few millimetres of twist can extend beyond a measured outer tip.
        # Bound only the margins, leaving the root system and wood untouched.
        bounds = [
            (min(axis), max(axis))
            for axis in zip(*(p for verts, *_ in self.blades for p in verts))
        ]
        for verts, faces, mat, stem in self.blades:
            # Sedge ribbons and broad leaves have opposite quad diagonals.
            if stem is None and faces[0] == (0, 1, 3):
                points, triangles = _sedge(verts, self.rng)
            else:
                root, left, _, right = verts[:4]
                tip = verts[4] if len(verts) == 5 else verts[2]
                bow = (left.z + right.z - root.z - tip.z) * 0.5
                if stem is not None:
                    # The silhouette meshes approximate each shoot by a plane.
                    # Attach the petiole to the actual leaning support.
                    a, b = stem
                    axis = b - a
                    t = (root - a).dot(axis) / axis.dot(axis)
                    root = a.lerp(b, max(0.0, min(1.0, t)))
                    profile = _BAY if len(verts) == 5 else _BRAMBLE
                else:
                    # Preserve a third rib at the peak of tightly bent leaves.
                    profile = _BRAMBLE if bow > (tip - root).length * 0.61 else _ROSETTE
                width = min((right - left).length * 0.5, (tip - root).length * 0.42)
                points, triangles = _blade(root, tip, width, bow, profile, self.rng)

            for i in range(1, len(points) - 1):
                points[i] = v(
                    *(min(hi, max(lo, x)) for x, (lo, hi) in zip(points[i], bounds))
                )
            # Angle weighting keeps the wide shoulders from dominating the
            # narrower curled tips, independent of the strip diagonal.
            normals = [v(0, 0) for _ in points]
            for i, j, k in triangles:
                normal = (
                    (points[j] - points[i]).cross(points[k] - points[i]).normalized()
                )
                for a, b, c in ((i, j, k), (j, k, i), (k, i, j)):
                    normals[a] += normal * (points[b] - points[a]).angle(
                        points[c] - points[a]
                    )
            self.sink.add(points, triangles, mat, [n.normalized() for n in normals])


def carpet_near(b, seed):
    shoots = _Sprigs(b, seed)
    carpet(shoots, seed)
    shoots.emit()


def thicket_near(b, seed):
    shoots = _Sprigs(b, seed)
    thicket(shoots, seed)
    shoots.emit()


def small_tree_near(b, seed):
    shoots = _Sprigs(b, seed)
    small_tree(shoots, seed)
    shoots.emit()
