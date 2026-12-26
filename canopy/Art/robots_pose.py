"""Blender preview of the analytic two-link solver in Canopy/RobotMotion.h.

All measurements here are in Blender millimetres. Joint rotations have the same
local frames as the export. There is deliberately no sampling of scene state.
"""

from math import asin, atan, cos, pi, radians, sin, sqrt
from mathutils import Matrix, Vector

from robots_mesh import X, Z, UNIT, rot


def rx(degrees):
    return rot("X", degrees)


def ry(degrees):
    return rot("Y", degrees)


def rz(degrees):
    return rot("Z", degrees)


def solve(chain, a, end, pole, first, second, arm=True):
    """Produce world rotations with one stable hinge shared by both links."""
    offset = end - a
    distance = min(
        first + second - 0.04, max(abs(first - second) + 0.04, offset.length)
    )
    along = offset.normalized()
    t = 0.5 * (distance + (first * first - second * second) / distance)
    h = sqrt(max(0.0, first * first - t * t))
    tangent = (pole - along * pole.dot(along)).normalized()
    u = along * t + tangent * h
    v = along * (distance - t) - tangent * h
    right = (v.cross(u) if arm else u.cross(v)).normalized()
    for name, vec in zip(chain, (u, v)):
        up = -vec.normalized()
        yield name, Matrix((right, up.cross(right), up)).transposed()


def transforms(mode, seconds, seed):
    sit = mode in ("Type", "Review", "Glance", "Wait")
    pair = mode in ("Match", "Compare")
    work = pair or mode in ("Inspect", "Print", "Tool")
    partner = 1 if mode == "Match" else -1

    def ease(a, b, x):
        u = max(0.0, min(1.0, (x - a) / (b - a)))
        return u * u * (3.0 - 2.0 * u)

    if pair:
        cycle = 0.531 * seconds
        beat = partner * sin(cycle)
        gesture = ease(0.16, 0.81, beat)
        settle = ease(0.815, 0.94, beat)
        swatch = ease(-0.151, 0.151, -partner * cos(cycle))
        consult = ease(0.52, 0.98, cos(cycle - partner * 0.216)) * (1.0 - gesture)
    walk = mode == "Walk"
    t = seconds + 0.271 * seed
    phase = t * 1.05
    angle = 2 * pi * phase
    breathe = sin(1.71 * t)
    scan = sin(1.6 * t + 0.25 * sin(2.34 * t))
    glance = sin(0.87 * t)
    lean = dict(
        Type=5.8,
        Review=2.2,
        Glance=3.5,
        Wait=1.5,
        Print=27.0,
        Inspect=20.0,
        Tool=22.0,
        Walk=3.0,
    ).get(mode, 0.0)
    lean += 0.54 * breathe
    yaw = (
        dict(
            Glance=7.5, Inspect=-6.5, Tool=-2.0, Review=-2.0, Walk=-3.0 * sin(angle)
        ).get(mode, 0.0)
        + 0.9 * glance
    )
    yaw2 = dict(Glance=26.0, Inspect=-6.0, Review=-1.8).get(mode, 0.0)
    yaw2 += (3.4 if sit else 5.2) * scan + 2.2 * sin(0.52 * t)
    pitch = dict(
        Review=0.0,
        Glance=1.0,
        Wait=4.0,
        Stand=2.0,
        Walk=4.0,
        Print=43.0,
        Tool=39.0,
        Inspect=37.0,
    ).get(mode, 5.0)
    pitch += 1.5 * sin(2.7 * t) + (2.1 if sit else 1.0) * scan
    if pair:
        lean = 36.0 + 2.25 * gesture - 10.0 * consult + 0.54 * breathe
        yaw = partner * (2.5 + 7.0 * consult) + 0.9 * glance
        yaw2 += partner * (7.0 + 37.0 * consult + 17.0 * gesture)
        pitch = 45.0 + 2.5 * gesture - 33.0 * consult + 1.5 * sin(2.7 * t) + scan
    hip = Vector((0, 0, 570.0 if sit else 934.0))
    if pair:
        # Shift weight over the planted feet so neither elbow reaches its stop.
        hip.y = -66.0 - 13.0 * gesture + 31.0 * consult
        hip.z = 910.0 - 5.0 * gesture + 14.0 * consult
    if walk:
        hip = Vector((16.0 * sin(angle), 0.0, 906.0 - 10.0 * cos(2 * angle)))
    result = {"pelvis": UNIT}
    chest_pos = hip + Z * 96
    chest = rz(yaw) @ rx(lean) @ ry((1.1 * sin(angle)) if walk else 0.39 * scan)
    result["chest"] = chest
    result["neck"] = rz(0.35 * yaw2) @ rx(0.45 * (pitch - lean))
    result["head"] = rz(0.65 * yaw2) @ rx(0.55 * (pitch - lean)) @ ry(1.45 * glance)
    for side, suffix in ((1, "_l"), (-1, "_r")):
        s = side
        ankle = Vector((s * 102.0, 0, 95))
        toe = 0.0
        if sit:
            ankle.y = -486.0 + 33 * s
            ankle.x = s * 128.0
        if walk:
            u = (phase + (0.5 if s < 0 else 0)) % 1.0
            if u < 0.5:
                ankle.y = 930.0 * (u - 0.25)
            else:
                f = 2 * u - 1
                ankle.y = 232.5 - 465.0 * f * f * (3.0 - 2.0 * f)
                ankle.z += 70.0 * sin(pi * f) ** 2
                toe = 9.0 * sin(2 * pi * f) * sin(pi * f)
        limb = solve(
            ("hip" + suffix, "knee" + suffix),
            hip + X * (94 * s),
            ankle,
            Vector((s * 0.115, -1, 0)),
            435,
            410,
            False,
        )
        (a, upper), (b, lower) = limb
        result[a] = upper
        result[b] = upper.transposed() @ lower
        result["ankle" + suffix] = lower.transposed() @ rz(s * 5.0) @ rx(toe)

        shoulder = chest_pos + chest @ Vector((s * 218, 0, 389))
        offset = 0.0 if s == 1 else pi
        stroke = 8.82 * t + 0.25 * offset
        typing = mode == "Type"
        mouse = mode == "Review" and s < 0
        if sit:
            rest = mode == "Wait"
            tx = 116.0 if rest else 302.0 if mouse else 123.0
            ty = -87.0 if rest else -356.0 if mouse else -309.0
            tz = 699.0 if rest else 821.0 if mouse else 819.0
            if typing:
                tx += 8.5 * sin(3.1 * t + offset) + 4.5 * sin(2.04 * t)
                ty += 10.2 * cos(3.2 * t + offset) + 4.1 * sin(1.87 * t)
                tz += 1.4 * cos(stroke)
            elif mouse:
                tx += 6.0 * scan
                ty += 5.0 * sin(3.13 * t)
            wrist_pos = Vector((s * tx, ty, tz))
            wrist = rz(s * (-3.0 if mouse else -11.0)) @ rx(-84.0)
            pole = Vector((s * (0.83 if rest else 0.39), 1.0, -0.81))
        elif pair:
            # The two charts are rotated by opposite four-degree turns. Columns
            # 4/5 and 0/1 carry identical cyan and teal inks in the nearest row.
            point = gesture if s == partner else 0.0
            touch = settle if s == partner else 0.0
            column = (-23.616 if partner > 0 else -212.544) + 47.232 * swatch
            tip_x = (
                (335.0 if partner > 0 else -59.0) + 0.997564 * column + partner * 10.626
            )
            tip_y = -845.043 - partner * 0.0697565 * column
            # Offset the measured index pad, leaving 1.24 mm over the printed ink.
            target = Vector((tip_x + 12.426 * s, tip_y + 119.960, 1057.478))
            home = Vector(
                (
                    185.0 * s + 3.0 * scan,
                    -535.0 + 52.0 * consult - 3.0 * breathe,
                    959.3 + 41.0 * consult,
                )
            )
            wrist_pos = home.lerp(target, point)
            wrist_pos.z += 38.0 * (point - touch) + 128.0 * point * (1.0 - point)
            wrist_pos.z += 80.0 * touch * swatch * (1.0 - swatch)
            wrist = rz(s * (-4.0 + 12.0 * point)) @ rx(-77.0 + 16.0 * point)
            pole = Vector((s * 0.86, 0.94, -0.88))
        elif work:
            page = mode == "Print"
            inspect = mode == "Inspect"
            tx = s * (147.0 if page else 148.0) + (-75.0 if inspect else 0.0)
            ty = -630.0 if page else -538.0
            tz = 1008.0 if page else 1128.0
            tx += 15 * sin(1.45 * t) + s * 7 * cos(0.81 * t)
            ty += 18 * sin(1.82 * t + offset)
            tz += 11 * cos(1.51 * t + offset)
            wrist_pos = Vector((tx, ty, tz))
            wrist = (
                rz(-s * (16.0 if page else 19.0))
                @ rx(-82.0 if page else -78.0)
                @ ry(0.0 if page else 44.0 * s)
            )
            pole = Vector((s * 0.74, 0.83, -0.81))
        else:
            swing = s * cos(angle) if walk else 0.0
            wrist_pos = Vector(
                (
                    s * (255.0 + 5.0 * scan),
                    -46.0 + 173.0 * swing,
                    hip.z + 19.0 + 37.0 * swing * swing + 4.0 * breathe,
                )
            )
            wrist = rx(-9.0 + 22.0 * swing) @ rz(s * 78.0)
            pole = Vector((s * 0.28, 1.0, -0.09))
        limb = solve(
            ("shoulder" + suffix, "elbow" + suffix),
            shoulder,
            wrist_pos,
            pole,
            289.0,
            267.0,
        )
        (a, upper), (b, lower) = limb
        result[a] = chest.transposed() @ upper
        result[b] = upper.transposed() @ lower
        result["wrist" + suffix] = lower.transposed() @ wrist

        for i, (name, base, link, tip) in enumerate(
            (
                ("index", 80, 35, 35),
                ("middle", 83, 38, 38),
                ("ring", 81, 35, 34),
                ("little", 76, 30, 29),
            )
        ):
            tap = max(0.0, cos(stroke - 1.58 * i)) ** 6 if typing else 0.0
            if sit and mode != "Wait":
                # Solve the last knuckle against the key plane, including the
                # thickness of the soft pad and the anatomical finger lengths.
                z = (773.0 if mouse else 776.0) - 8.0 * tap
                curl = 13.0 + i * 1.35 + 6.0 * tap
                remain = (
                    wrist_pos.z
                    - z
                    - base * sin(radians(6.0))
                    - link * sin(radians(6.0 + curl))
                )
                pad = 6.4 if i == 3 else 6.84
                theta = asin(
                    max(-0.98, min(0.98, remain / sqrt(tip * tip + pad * pad)))
                ) - atan(pad / tip)
                bend = theta * 180 / pi - 6.0 - curl
            elif pair:
                rest_curl = (9.0, 10.0, 12.0, 15.0)[i]
                rest_bend = (11.0, 11.0, 15.0, 17.0)[i]
                curl = rest_curl + point * ((6.5, 63.0, 65.0, 66.0)[i] - rest_curl)
                bend = rest_bend + point * ((12.0, 88.0, 87.0, 85.0)[i] - rest_bend)
            else:
                curl = (
                    (9.0 if mode in ("Print", "Wait") else 23.0 if work else 11.0)
                    + i * 2.7
                    + 1.4 * scan
                )
                bend = (
                    10.0 if mode in ("Print", "Wait") else 33.0 if work else 19.0
                ) + i * 2.1
            result[name + suffix] = rx(curl)
            result[name + "_tip" + suffix] = rx(bend)
        result["thumb" + suffix] = ry(s * (32.0 if work else 39.0)) @ rx(
            16.0 if pair or mode == "Print" else 24.0 if work else 17.0
        )
        result["thumb_tip" + suffix] = ry(-s * 21.0) @ rx(
            12.0 if pair else 19.0 if work else 8.0
        )
    return hip * 0.001, result


def snapshot(pelvis, mode, seconds, seed, head):
    location, local = transforms(mode, seconds, seed)
    pelvis.location = location
    objects = [pelvis, *pelvis.children_recursive]
    choices = {ob.get("cp_head") for ob in objects if "cp_head" in ob}
    selected = head if head in choices else "generic"
    for ob in objects:
        if "cp_joint" in ob:
            ob.rotation_mode = "QUATERNION"
            ob.rotation_quaternion = local[ob["cp_joint"]].to_quaternion()
        if "cp_head" in ob:
            for child in ob.children_recursive:
                child.hide_render = child.hide_viewport = ob["cp_head"] != selected
