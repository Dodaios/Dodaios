"""One continuous surface for paths and roads that meet.

Separate strips laid over each other leave a kerb across every junction. Here
all strokes of a network are joined first. A closing by a disc rounds the inner
corners, and the edge courses are offsets of that joined outline, so they turn
into each mouth instead of running through it.
"""

from math import atan2, ceil, floor, hypot

import bpy
import numpy as np
from mathutils import Vector
from mathutils.geometry import delaunay_2d_cdt

FAR = 99.0


def joint(name, x, y, z, along, width, steps=False, reach=(2.4, 2.4), mouth=False):
    """Mark where a way meets another. The mark ships with the scene.

    Tools/jointcheck.py tests the surface at every mark, and the same list
    says where to look in the running campus. +X runs into the second way.
    Set steps where a flight of stairs begins, which is no height error.
    The way is clear for reach metres behind and ahead of the mark. A mouth
    must also keep both edges of the second way out of the first.
    """
    mark = bpy.data.objects.new("Joint " + name, None)
    bpy.context.scene.collection.objects.link(mark)
    if mark.name != "Joint " + name:
        raise ValueError(f"Two joints are called {name}")
    mark.location = x, y, z
    mark.rotation_euler.z = atan2(along[1], along[0])
    mark.scale = reach[1], reach[0], 1
    mark["cp_width"] = float(width)
    mark["cp_height"] = float(steps) + 2 * mouth


def _box(x, y, cx, cy, ux, uy, length, width, corner=0.0):
    """Exact signed distance to an oriented, optionally rounded rectangle."""
    u = np.abs((x - cx) * ux + (y - cy) * uy) - length * 0.5 + corner
    t = np.abs((y - cy) * ux - (x - cx) * uy) - width * 0.5 + corner
    return (
        np.hypot(np.maximum(u, 0.0), np.maximum(t, 0.0))
        + np.minimum(np.maximum(u, t), 0.0)
        - corner
    )


def _segment(x, y, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    f = ((x - a[0]) * dx + (y - a[1]) * dy) / max(dx * dx + dy * dy, 1e-12)
    f = np.clip(f, 0.0, 1.0)
    return np.hypot(x - a[0] - dx * f, y - a[1] - dy * f)


def _simplify(points, tolerance, closed=True):
    """Drop the points that a straight edge already covers."""
    p = np.asarray(points)
    far = 0
    if closed:
        far = int(np.argmax(np.hypot(*(p - p[0]).T)))
        p = np.vstack((p, p[:1]))
    keep = {0, far, len(p) - 1}
    todo = [(0, far), (far, len(p) - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        d = _segment(p[a + 1 : b, 0], p[a + 1 : b, 1], p[a], p[b])
        k = int(np.argmax(d))
        if d[k] > tolerance:
            k += a + 1
            keep.add(k)
            todo += [(a, k), (k, b)]
    return p[sorted(keep)[: -1 if closed else None]]


class Network:
    """Strokes are listed from the main route to the branches that join it."""

    def __init__(self, fillet=0.9, cell=0.125):
        self.fillet, self.cell = fillet, cell
        self.strokes, self.names, self.lines = [], [], []
        self.voids, self.openings = [], []

    def path(self, points, half, key, name, loop=False):
        pts = [(p[0], p[1]) for p in points]
        parts, line = [], []
        pairs = list(zip(pts, pts[1:] + pts[:1] if loop else pts[1:]))
        for a, b in pairs:
            n = hypot(b[0] - a[0], b[1] - a[1])
            if n < 1e-6:
                continue
            u = ((b[0] - a[0]) / n, (b[1] - a[1]) / n)
            line.append((a, b))
            parts.append(
                ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, *u, n, 2 * half, 0.0),
            )
        # Round the bends only. The two ends of an open path stay square.
        parts += [
            (x, y, 1, 0, 2 * half, 2 * half, half)
            for x, y in (pts if loop else pts[1:-1])
        ]
        self.strokes.append((parts, key))
        self.names.append(name)
        self.lines.append(line)

    def slab(self, x, y, length, width, key, name, corner=0.0, along=(1.0, 0.0)):
        self.strokes.append((((x, y, *along, length, width, corner),), key))
        self.names.append(name)
        self.lines.append(None)

    def void(self, x, y, length, width, name, along=(1.0, 0.0), clear=None):
        """Leave this rectangle to a bridge deck or a threshold, with no kerb."""
        self.voids.append((x, y, *along, length, width))
        self.openings.append((name, clear or width))

    def _open(self, x, y):
        return np.logical_and.reduce(
            [np.ones(len(x), bool)] + [_box(x, y, *void) > 0 for void in self.voids]
        )

    def _window(self, x0, y0, x1, y1):
        h = self.cell
        i0, i1 = floor((x0 - self.x0) / h), ceil((x1 - self.x0) / h) + 1
        j0, j1 = floor((y0 - self.y0) / h), ceil((y1 - self.y0) / h) + 1
        i0, j0 = max(i0, 0), max(j0, 0)
        i1, j1 = min(i1, self.shape[0]), min(j1, self.shape[1])
        x = self.x0 + np.arange(i0, i1)[:, None] * h
        y = self.y0 + np.arange(j0, j1)[None, :] * h
        return (slice(i0, i1), slice(j0, j1)), x, y

    def _survey(self, depth):
        reach = self.fillet + 4 * self.cell
        spans = []
        for parts, _ in self.strokes:
            for x, y, ux, uy, n, w, _ in parts:
                a = abs(ux) * n / 2 + abs(uy) * w / 2 + reach
                b = abs(uy) * n / 2 + abs(ux) * w / 2 + reach
                spans.append((x - a, y - b, x + a, y + b))
        low, high = np.min(spans, axis=0)[:2], np.max(spans, axis=0)[2:]
        self.x0, self.y0 = low - 2 * self.cell
        self.shape = tuple(int(n) for n in np.ceil((high - low) / self.cell) + 5)
        self.fields = []
        union = np.full(self.shape, FAR, np.float32)
        spans = iter(spans)
        for parts, _ in self.strokes:
            field = np.full(self.shape, FAR, np.float32)
            for part in parts:
                ix, x, y = self._window(*next(spans))
                field[ix] = np.minimum(field[ix], _box(x, y, *part))
            self.fields.append(field)
            union = np.minimum(union, field)
        # Close by a disc: offset outwards by its radius, then back again.
        inset = np.where(union < self.fillet, FAR, -FAR).astype(np.float32)
        margin = self.fillet + depth + 3 * self.cell
        for loop in self._contours(-union, -self.fillet, 0.002):
            for a, b in zip(loop, np.roll(loop, -1, axis=0)):
                ix, x, y = self._window(
                    *(np.minimum(a, b) - margin), *(np.maximum(a, b) + margin)
                )
                d = _segment(x, y, a, b)
                inset[ix] = np.where(
                    inset[ix] > 0, np.minimum(inset[ix], d), np.maximum(inset[ix], -d)
                )
        self.inset = inset - self.fillet

    def _contours(self, field, level, tolerance):
        """Closed loops with the higher side on the left."""
        f = field.astype(np.float64) - level
        f[np.abs(f) < 1e-7] = 1e-7
        s = f > 0
        mixed = s[:-1, :-1].astype(int) + s[1:, :-1] + s[1:, 1:] + s[:-1, 1:]
        step = {}
        points = {}

        def cut(i, j, vertical):
            key = (i, j, vertical)
            if key not in points:
                a, b = f[i, j], f[i + (not vertical), j + vertical]
                t = a / (a - b)
                points[key] = (
                    self.x0 + (i + (0 if vertical else t)) * self.cell,
                    self.y0 + (j + (t if vertical else 0)) * self.cell,
                )
            return key

        for i, j in zip(*np.nonzero((mixed > 0) & (mixed < 4))):
            i, j = int(i), int(j)
            ring = (s[i, j], s[i + 1, j], s[i + 1, j + 1], s[i, j + 1])
            sides = (
                (i, j, False),
                (i + 1, j, True),
                (i, j + 1, False),
                (i, j, True),
            )
            leave = [k for k in range(4) if ring[k] and not ring[(k + 1) % 4]]
            enter = [k for k in range(4) if not ring[k] and ring[(k + 1) % 4]]
            for k in leave:
                # Walk back over the corners inside this piece of the region.
                back = next(n for n in range(1, 4) if (k - n) % 4 in enter)
                step[cut(*sides[k])] = cut(*sides[(k - back) % 4])
        loops = []
        while step:
            first, at = step.popitem()
            loop = [points[first]]
            while at != first:
                loop.append(points[at])
                at = step.pop(at)
            if len(loop) > 8:
                loops.append(_simplify(loop[::-1], tolerance))
        return loops

    def sample(self, field, x, y):
        u, v = (x - self.x0) / self.cell, (y - self.y0) / self.cell
        i, j = np.floor(u).astype(int), np.floor(v).astype(int)
        i = np.clip(i, 0, self.shape[0] - 2)
        j = np.clip(j, 0, self.shape[1] - 2)
        a, b = u - i, v - j
        return (
            field[i, j] * (1 - a) * (1 - b)
            + field[i + 1, j] * a * (1 - b)
            + field[i, j + 1] * (1 - a) * b
            + field[i + 1, j + 1] * a * b
        )

    def _mouths(self):
        """Every place where a stroke crosses the edge of an earlier one."""
        for i, edge in enumerate(self.fields):
            hidden = np.zeros(self.shape, bool)
            for field in self.fields[:i]:
                hidden |= field < 0
            line = (np.abs(edge) < 0.75 * self.cell) & ~hidden
            for j in range(i + 1, len(self.fields)):
                if not self.names[j]:
                    continue  # only fills the flares of an earlier stroke
                cells = set(
                    map(tuple, np.argwhere(line & (self.fields[j] < -0.05)).tolist())
                )
                count = 0
                while cells:
                    patch, todo = [], [cells.pop()]
                    while todo:
                        a, b = todo.pop()
                        patch.append((a, b))
                        for near in (
                            (a + u, b + v)
                            for u in (-2, -1, 0, 1, 2)
                            for v in (-2, -1, 0, 1, 2)
                        ):
                            if near in cells:
                                cells.remove(near)
                                todo.append(near)
                    if len(patch) < 5:
                        continue
                    count += 1
                    at = np.array(patch) * self.cell + (self.x0, self.y0)
                    x, y = at.mean(axis=0)
                    d = 2 * self.cell
                    out = np.array(
                        (
                            self.sample(edge, x + d, y) - self.sample(edge, x - d, y),
                            self.sample(edge, x, y + d) - self.sample(edge, x, y - d),
                        )
                    )
                    way = self._heading(j, x, y, out / max(hypot(*out), 1e-6))
                    side = float(np.ptp(at @ (-way[1], way[0])))
                    if self.lines[j] is None:
                        side = min(side, 4.0)  # a square is open at its whole side
                    name = f"{self.names[j]} at {self.names[i]}"
                    yield (
                        name if count == 1 else f"{name} {count}",
                        float(x),
                        float(y),
                        way,
                        side,
                        (
                            self._run(-self.inset, x, y, (-way[0], -way[1]), side),
                            self._run(self.fields[j], x, y, way),
                        ),
                        True,
                    )
        for (name, width), (x, y, u, v, length, _) in zip(self.openings, self.voids):
            ends = [(x + u * s, y + v * s) for s in (-length / 2, length / 2)]
            inside = [float(self.sample(self.inset, *np.array(end))) for end in ends]
            k = int(np.argmax(inside))
            # Point away from the paving, onto the deck or the threshold.
            way = (u, v) if k == 0 else (-u, -v)
            back = self._run(-self.inset, *ends[k], (-way[0], -way[1]), width)
            ahead = 1.6 if "deck" in name or "bridge" in name else 0.5
            yield name, *ends[k], way, width, (back, ahead), False

    def _heading(self, k, x, y, out):
        """Leave a mouth along the way itself, which may meet at an angle."""
        line = self.lines[k]
        if line is None:
            return tuple(map(float, out))
        a, b = min(line, key=lambda s: float(_segment(x, y, *s)))
        d = np.subtract(b, a) / hypot(b[0] - a[0], b[1] - a[1])
        return tuple(map(float, d if d @ out > 0 else -d))

    def _run(self, field, x, y, way, width=1.0):
        """How far a corridor of this width stays inside a field."""
        need = max(0.4, 0.36 * width) + 0.14
        t = np.arange(0.1, 2.45, 0.1)
        px, py = x + way[0] * t, y + way[1] * t
        stop = np.flatnonzero(
            (self.sample(field, px, py) > -need) | ~self._open(px, py)
        )
        # A way that meets the obstacle at an angle reaches it earlier at one side.
        return max(float(t[stop[0]] - 0.15) if len(stop) else 2.4, 0.2)

    def _seams(self, depth, border):
        """Edges of a main route, where a different finish joins it."""
        points, edges = [], []
        anchors = np.vstack(border)
        for k, field in enumerate(self.fields[:-1]):
            branch = np.minimum.reduce(self.fields[k + 1 :])
            for loop in self._contours(-field, depth, 0.004):
                dense = []
                for a, b in zip(loop, np.roll(loop, -1, axis=0)):
                    n = max(1, ceil(hypot(*(b - a)) / 0.1))
                    dense += [a + (b - a) * i / n for i in range(n)]
                dense = np.asarray(dense)
                inner = self.sample(self.inset, *dense.T) > depth + 0.012
                inner &= self.sample(branch, *dense.T) < self.fillet
                for q in range(k):
                    inner &= self.sample(self.fields[q], *dense.T) > -depth
                if inner.all():
                    runs = [np.arange(len(dense) + 1) % len(dense)]
                else:
                    first = int(np.argmin(inner))
                    order = (np.arange(len(dense)) + first) % len(dense)
                    flags = np.append(inner[order], False).astype(int)
                    turns = np.flatnonzero(np.diff(np.append(0, flags)))
                    runs = [
                        order[a:b] for a, b in zip(turns[::2], turns[1::2]) if b - a > 1
                    ]
                for run in runs:
                    chain = _simplify(dense[run], 0.004, closed=False)
                    # Tie both ends to the edge course so no sliver stays open.
                    for end in (0, -1):
                        gap = np.hypot(*(anchors - chain[end]).T)
                        near = int(np.argmin(gap))
                        if gap[near] < 0.4:
                            at = 0 if end == 0 else len(chain)
                            chain = np.insert(chain, at, anchors[near], axis=0)
                    base = len(points)
                    points += list(chain)
                    edges += [(base + i, base + i + 1) for i in range(len(chain) - 1)]
        return points, edges

    def build(self, b, level, bands=(), skirt=None):
        """Lay the surface. Bands run inwards from the edge as (width, finish)."""
        depth = sum(w for w, _ in bands)
        self._survey(depth)
        for name, x, y, way, width, reach, mouth in self._mouths():
            z = level(x, y) if callable(level) else level
            steps = name.endswith("stair") or name.startswith(("Door", "Pavilion"))
            joint(name, x, y, z, way, width, steps, reach, mouth)
        marks = [0.0]
        for w, _ in bands:
            marks.append(marks[-1] + w)
        points, edges, outline = [], [], None
        for mark in marks:
            loops = self._contours(self.inset, mark, 0.006)
            outline = outline or loops
            for loop in loops:
                base, n = len(points), len(loop)
                points += list(loop)
                edges += [(base + i, base + (i + 1) % n) for i in range(n)]
        base = len(points)
        extra, ties = self._seams(depth, loops)
        points += extra
        edges += [(base + i, base + j) for i, j in ties]
        for x, y, u, v, length, width in self.voids:
            base = len(points)
            points += [
                np.array((x + u * s - v * t, y + v * s + u * t))
                for s, t in (
                    (-length / 2, -width / 2),
                    (length / 2, -width / 2),
                    (length / 2, width / 2),
                    (-length / 2, width / 2),
                )
            ]
            edges += [(base + i, base + (i + 1) % 4) for i in range(4)]
        origin = np.mean(points, axis=0)
        verts, _, faces, *_ = delaunay_2d_cdt(
            [Vector(p - origin) for p in points], edges, [], 0, 1e-5
        )
        verts = np.asarray([tuple(p) for p in verts]) + origin
        faces = np.asarray(faces)
        corners = verts[faces]
        area = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        faces[area < 0] = faces[area < 0][:, ::-1]
        x, y = corners.mean(axis=1).T
        inset = self.sample(self.inset, x, y)
        keep = (inset > 0) & (np.abs(area) > 1e-7) & self._open(x, y)
        # A main route keeps its own width. Flares belong to the branch.
        near = np.stack([self.sample(f, x, y) for f in self.fields])
        owner = np.full(len(faces), -1)
        for k in range(len(near)):
            owner[(owner < 0) & (near[k] < -depth + 0.001)] = k
        loose = owner < 0
        for k in range(len(near)):
            owner[(inset > depth - 0.001) & (loose & (near[k] < self.fillet))] = k
        finish = [self.strokes[k][1] for k in owner]
        for (_, key), mark in zip(bands[::-1], marks[-1:0:-1]):
            for i in np.flatnonzero(inset < mark):
                finish[i] = key
        finish = np.asarray([key or "" for key in finish])
        height = level if callable(level) else lambda *_: level
        for key in sorted(set(finish[keep])):
            if not key:
                continue
            rows = faces[keep & (finish == key)]
            used, index = np.unique(rows, return_inverse=True)
            b.add(
                [Vector((*verts[i], height(*verts[i]))) for i in used],
                [tuple(int(i) for i in f) for f in index.reshape(-1, 3)],
                key,
            )
        if skirt:
            out, drop, key = skirt
            for loop in outline:
                d = np.roll(loop, -1, axis=0) - loop
                d /= np.hypot(*d.T)[:, None]
                n = np.stack((d[:, 1], -d[:, 0]), axis=1)
                m = n + np.roll(n, 1, axis=0)
                m /= np.maximum((m * m).sum(axis=1, keepdims=True) / 2, 0.4)
                low = loop + m * out
                count = len(loop)
                open_side = self._open(*((loop + np.roll(loop, -1, axis=0)) / 2).T)
                b.add(
                    [Vector((*p, height(*p))) for p in loop]
                    + [Vector((*q, height(*p) - drop)) for p, q in zip(loop, low)],
                    [
                        (i, i + count, (i + 1) % count + count, (i + 1) % count)
                        for i in np.flatnonzero(open_side).tolist()
                    ],
                    key,
                )
        return outline
