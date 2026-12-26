"""Static driving pose baked from this campus's articulated service-worker geometry."""

from math import pi

import bpy
from mathutils import Vector

from robots_mesh import Z, Parts, joint
from robots_pose import rx, ry, rz, solve, transforms
from stations_kit import xf


def operator():
    """Only build the assigned driver and blue badge, without loading alternate heads."""
    import robots
    from robots_heads import nova

    finish = robots.finishes()
    hips = joint("pelvis", None, (0, 0, 570))
    p = Parts(hips)
    robots.pelvis(p, finish)
    p.emit()
    chest = joint("chest", hips, (0, 0, 96))
    p = Parts(chest)
    robots.torso(p, finish)
    p.emit()
    neck = joint("neck", chest, (0, 0, 461))
    p = Parts(neck)
    p.spin(
        [
            finish.seal,
            finish.frame,
            finish.steel,
            finish.tire,
            finish.frame,
            finish.alloy,
        ],
        (0, 0, 0),
        ((-1, 42), (14, 53), (20, 53), (24, 46), (42, 46), (49, 51), (57, 45)),
        n=20,
    )
    p.emit()
    head = joint("head", neck, (0, 0, 54))
    p = Parts(head)
    p.spin(
        [finish.frame, finish.steel, finish.tire],
        (0, 0, 0),
        ((-18, 35), (4, 43), (9, 43), (17, 34)),
        n=20,
    )
    nova(p)
    p.emit()
    for side, suffix in ((1, "l"), (-1, "r")):
        robots.arm(chest, finish, side, suffix)
        robots.leg(hips, finish, side, suffix)
    return hips


def drive(hips):
    """Solve the wrists in the steering-wheel plane, curling the fingers over its rim."""
    pelvis, mats = transforms("Review", 0.327, 0.0)
    hips.location = pelvis
    mats["chest"] = rx(7.0)
    mats["neck"] = rx(-4.0) @ rz(-12.0)
    mats["head"] = rz(-17.0) @ rx(-1.5)
    pivot = pelvis * 1000.0 + Z * 96.0
    for s, tag in ((1, "_l"), (-1, "_r")):
        shoulder = pivot + mats["chest"] @ Vector((s * 218, 0, 389))
        target = Vector((s * 181.0, -410.0, 1031.0))
        upper, forearm = solve(
            ("shoulder" + tag, "elbow" + tag),
            shoulder,
            target,
            Vector((s * 0.78, 0.53, -1.0)),
            289.0,
            267.0,
        )
        mats[upper[0]] = mats["chest"].transposed() @ upper[1]
        mats[forearm[0]] = upper[1].transposed() @ forearm[1]
        wrist = rz(-s * 4.0) @ rx(-92.0) @ ry(13.0 * s)
        mats["wrist" + tag] = forearm[1].transposed() @ wrist
        for i, name in enumerate(("index", "middle", "ring", "little")):
            mats[name + tag] = rx(51.0 + i * 1.41)
            mats[name + "_tip" + tag] = rx(69.0 + i * 0.95)
        mats["thumb" + tag] = ry(31.0 * s) @ rx(46.0)
        mats["thumb_tip" + tag] = ry(-23.0 * s) @ rx(28.0)
    for ob in [hips, *hips.children_recursive]:
        if "cp_joint" in ob:
            ob.rotation_mode = "QUATERNION"
            ob.rotation_quaternion = mats[ob["cp_joint"]].to_quaternion()
    bpy.context.view_layer.update()


def chauffeur(shop, x, y, floor):
    """Preserve the worker's split normals while flattening the temporary joint hierarchy."""
    hips = operator()
    drive(hips)
    generated = [hips, *hips.children_recursive]
    points = []
    faces = []
    normals = []
    slot_lut = {}
    indices = []
    sources = []
    for obj in generated:
        if obj.type != "MESH":
            continue
        mesh = obj.data
        sources.append(mesh)
        lut = [slot_lut.setdefault(mat, len(slot_lut)) for mat in mesh.materials]
        offset = len(points)
        m = obj.matrix_world
        rotation = m.to_3x3()
        points.extend(m @ vertex.co for vertex in mesh.vertices)
        for f in mesh.polygons:
            faces.append(tuple(index + offset for index in f.vertices))
            indices.append(lut[f.material_index])
        normals.extend(rotation @ corner.vector for corner in mesh.corner_normals)
    data = bpy.data.meshes.new("Tug | courier")
    data.from_pydata(points, [], faces)
    for material in slot_lut:
        data.materials.append(material)
    data.polygons.foreach_set("material_index", indices)
    data.polygons.foreach_set("use_smooth", [True] * len(faces))
    data.update()
    data.normals_split_custom_set(normals)
    pilot = bpy.data.objects.new("Tug | courier", data)
    shop.collection.objects.link(pilot)
    pilot.matrix_world = xf((x, y, floor), pi * 0.5)
    # The scene may already contain the office and other characters. Only this
    # newly-created hierarchy and its now-unreferenced raw castings are temporary.
    for obj in reversed(generated):
        bpy.data.objects.remove(obj, do_unlink=True)
    for source in sources:
        if not source.users:
            bpy.data.meshes.remove(source)
