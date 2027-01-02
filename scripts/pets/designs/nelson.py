"""Nelson: the midnight-indigo hooded coder companion.

A chibi hooded figure with an unmistakable silhouette and palette:
midnight-indigo/obsidian cloak and pointed hood with crisp ice-white rim,
a bright cyan scarf collar fastened with a warm gold star clasp, expressive
round bright-white eyes with subtle cyan glint, and a glowing cyan-emblem
laptop during ``working``. Ships with all ten ``PET_STATES`` and six
one-shot acts (five idle flourishes plus a turbo-typing act and cozy
steaming mug break).
"""


def design(bp):  # noqa: C901, PLR0915 - one closure per pet keeps the module self-contained
    hexc = bp.hexc
    ellipse, rect, line, polygon = bp.ellipse, bp.rect, bp.line, bp.polygon
    rounded_rect, thick, from_rows = (
        bp.rounded_rect,
        bp.thick,
        bp.from_rows,
    )
    shade = bp.shade
    fx_sparkles = bp.fx_sparkles
    Pose, IdleAct, Anchors = bp.Pose, bp.IdleAct, bp.Anchors
    FX_WHITE, FX_DIM, ARC_FADE, RED, SWEAT, SWEAT_SHINE = (
        bp.FX_WHITE,
        bp.FX_DIM,
        bp.ARC_FADE,
        bp.RED,
        bp.SWEAT,
        bp.SWEAT_SHINE,
    )

    # -- Palette (clearly distinct from pure-ink dodaios) ----------------------

    cloak = hexc("#131826")
    cloak_light = hexc("#24304a")
    cloak_dark = hexc("#0c101b")
    rim = hexc("#eef4ff")
    face_void = hexc("#0b0f1a")
    eye_white = hexc("#f4f9ff")
    eye_glint = hexc("#8ef3ff")

    cyan = hexc("#38d9f5")
    cyan_light = hexc("#8ef3ff")
    cyan_dark = hexc("#148ca8")
    mint = hexc("#4ce0b3")
    mint_glow = hexc("#a8ffdf")
    gold = hexc("#ffd23f")
    gold_core = hexc("#fff8d6")
    gold_dark = hexc("#c48f12")

    laptop_lid = hexc("#2e3852")
    laptop_lid_light = hexc("#4b5a7e")
    laptop_base = hexc("#6f7d9c")
    laptop_base_dark = hexc("#444f68")
    glass = hexc("#8ce4ff")
    glass_light = hexc("#dff8ff")
    handle = hexc("#5a4636")
    mug = hexc("#f2ece4")
    mug_shade = hexc("#cdc3b8")
    coffee = hexc("#6f4427")

    ground = 44

    # -- Geometry helpers ------------------------------------------------------

    def hood(tip: int) -> set[tuple[int, int]]:
        """Pointed chibi hood leaning gently right, with lively tip motion."""
        return polygon(
            [
                (19, 8.5),
                (27, 8.5),
                (32, 11.5),
                (38, 12.5 + tip),
                (34.5, 16.5 + tip / 2),
                (36.5, 22),
                (34.5, 29),
                (28, 33),
                (14, 33),
                (10.5, 28),
                (6.5, 24),
                (6.0, 19.5),
                (8.5, 16),
                (13.5, 11.5),
            ]
        )

    def hood_lining() -> set[tuple[int, int]]:
        """Crisp ice-white inner arc framing the face opening."""
        return (
            ellipse(19.5, 21.5, 10.2, 9.2)
            - ellipse(20.0, 22.0, 8.8, 7.8)
            - rect(26, 12, 40, 34)
        )

    def face_mask() -> set[tuple[int, int]]:
        return ellipse(18.5, 22.0, 8.6, 7.6)

    def torso() -> set[tuple[int, int]]:
        return polygon([(13, 30), (31, 30), (33.5, 41), (10.5, 41)])

    def cape(lift: int, reach: int) -> set[tuple[int, int]]:
        return polygon(
            [
                (29, 29),
                (36, 30 + lift / 2),
                (44 + reach, 33 + lift),
                (39 + reach / 2, 37 + lift / 2),
                (37, 42),
                (29, 41),
            ]
        )

    def foot(cx: float, drop: int) -> set[tuple[int, int]]:
        raw = ellipse(cx, 40.5 + drop, 3.8, 4.4)
        return {p for p in raw if p[1] <= ground + drop}

    def scarf_mask(sway: int) -> set[tuple[int, int]]:
        """Signature bright cyan scarf wrapping the collar with trailing tail."""
        band = rounded_rect(12, 29, 32, 32, 1)
        tail = polygon(
            [
                (28, 31),
                (33, 32),
                (36 + sway, 37),
                (33 + sway, 38),
                (29, 34),
            ]
        )
        return band | tail

    def mitten(f, cx: int, cy: int) -> None:
        hand = rounded_rect(cx - 2, cy - 1, cx + 1, cy + 1, 1)
        f.part(hand, shade(hand, cloak, light=cloak_light, rim=rim))

    # -- Eyes & mouths ---------------------------------------------------------

    eye_at = ((13, 19), (21, 19))
    eye_shifts = {
        "look_left": (-1, 0),
        "look_right": (1, 0),
        "up_left": (-1, -1),
        "up_right": (1, -1),
        "down": (0, 1),
    }
    eye_glyphs = {
        "closed": ("....", ".##.", "#..#", "...."),
        "sleep": ("....", "....", "####", "...."),
        "happy": (".##.", "#..#", "....", "...."),
        "squint": ("#..#", ".##.", "#..#", "...."),
    }
    mouth_glyphs = {
        "closed": ("####",),
        "half": (".##.", ".##."),
        "open": (".##.", "#..#", ".##."),
        "wide": ("####", "#..#", "####"),
        "smile": ("#..#", ".##."),
        "frown": (".##.", "#..#"),
    }

    def draw_eye(f, style: str, x: int, y: int, *, large: bool) -> None:
        if style == "hidden":
            return
        if style in eye_glyphs:
            f.paint(from_rows(x, y + 1, eye_glyphs[style]), eye_white)
            return
        w, h = (4, 6) if style == "wide" else ((4, 5) if large else (3, 4))
        oy = y - 1 if style == "wide" else y
        mask = rounded_rect(x, oy, x + w - 1, oy + h - 1, 1)
        f.paint(mask, eye_white)
        # Subtle cyan glint in the top-left corner for Nelson's signature look.
        f.paint({(x, oy)}, eye_glint)

    def draw_eyes(f, style: str) -> None:
        if style == "hidden":
            return
        dx, dy = eye_shifts.get(style, (0, 0))
        shape = "open" if style in eye_shifts or style == "peek" else style
        near_x, near_y = eye_at[1]
        draw_eye(f, shape, near_x + dx, near_y + dy, large=True)
        if style == "peek":
            return
        far_x, far_y = eye_at[0]
        draw_eye(f, shape, far_x + dx, far_y + dy, large=False)

    def draw_mouth(f, style: str) -> None:
        if style == "rest":
            return
        rows = mouth_glyphs[style]
        f.paint(from_rows(17, 29 - len(rows), rows), eye_white)

    # -- Pose & look tables ----------------------------------------------------

    idle_tip = (0, 0, -1, -1, -1, 0, 0, 0)
    idle_cape = (0, 0, -1, -1, 0, 0, 0, 0)
    idle_scarf = (0, 0, 1, 1, 0, 0, -1, 0)
    listen_tip = (-2, -3, -3, -2, -1, -1)
    think_tip = (0, 1, 1, 0, -1, -1, 0, 0)
    talk_cape = (0, -1, -1, 0)
    hop_dy = (0, -2, -5, -7, -6, -3, 1, 0)
    hop_cape = (0, -1, -3, -4, -3, -1, 1, 0)
    work_tip = (0, 1, 0, 1, 0, 1, 0, 1)
    work_cape = (0, -1, 0, -1, 0, -1, 0, 0)
    search_tip = (0, -1, -2, -1, 0, 1, 0, -1)
    held_sway = (-2, -1, 0, 1, 2, 1)

    act_tip = {
        "cape_gust": (0, -1, -2, -3, -3, -2, -1, 0),
        "peekaboo": (0, 1, 2, 2, 2, 1, -2, 0),
        "look_around": (1, 1, 0, -1, -1, -2, -2, 0),
        "nod_off": (0, 1, 2, 3, 4, -3, -1, 0),
        "work_turbo": (-1, -2, -3, -2, -3, -2, -3, -1),
        "work_sip": (0, 0, -1, -1, -1, 0, -2, 0),
    }
    act_cape = {
        "cape_gust": (0, -2, -5, -7, -7, -5, -2, 0),
        "work_turbo": (-2, -4, -5, -3, -5, -4, -5, -2),
        "work_sip": (0, 0, 0, 1, 1, 0, -1, 0),
    }
    act_scarf = {
        "cape_gust": (1, 2, 3, 3, 2, 1, 0, 0),
        "work_turbo": (1, 2, 1, 2, 1, 2, 1, 0),
        "work_sip": (0, 0, 0, 1, 1, 0, 0, 0),
    }

    def look_for(pose: Pose) -> tuple[int, int, int, int, int]:
        """(hood_tip, cape_lift, cape_reach, scarf_sway, feet_drop)."""
        i = pose.i
        if pose.act:
            return (
                act_tip.get(pose.act, (0,) * 8)[i],
                act_cape.get(pose.act, (0,) * 8)[i],
                -3 if pose.act.startswith("work_") else 0,
                act_scarf.get(pose.act, (0,) * 8)[i],
                0,
            )
        s = pose.state
        if s == "idle":
            return (idle_tip[i], idle_cape[i], 0, idle_scarf[i], 0)
        if s == "listening":
            return (listen_tip[i], 0, 0, 1 if i % 2 else 0, 0)
        if s == "thinking":
            return (think_tip[i], -1 if i in (2, 3, 4) else 0, 0, 0, 0)
        if s == "talking":
            return (0, talk_cape[i], 0, 1 if i in (1, 2) else 0, 0)
        if s == "success":
            return (-2 if 1 <= i <= 5 else 0, hop_cape[i], 0, 2 if 1 <= i <= 5 else 0, 0)
        if s == "error":
            return (3, i % 2, 0, -1 if i % 2 else 1, 0)
        if s == "sleeping":
            return (3, 2, -1, 0, 0)
        if s == "working":
            return (work_tip[i], work_cape[i], -4, 1 if i % 2 else 0, 0)
        if s == "searching":
            return (search_tip[i], -1 if i in (2, 3, 4) else 0, -2, 0, 0)
        if s == "held":
            return (-3, 5, -4, held_sway[i], 2)
        return (0, 0, 0, 0, 0)

    def nelson_pose(state: str, i: int) -> Pose:
        if state == "idle":
            return Pose(
                state,
                i,
                eyes="closed" if i == 7 else "open",
                stretch=1 if i in (2, 3, 4) else 0,
            )
        if state == "listening":
            return Pose(
                state,
                i,
                eyes="wide" if i in (1, 2, 3, 4) else "open",
                dy=-1 if i in (1, 2) else 0,
            )
        if state == "thinking":
            return Pose(state, i, eyes="up_right" if i < 5 else "up_left")
        if state == "talking":
            mouths = ("closed", "half", "open", "wide")
            return Pose(state, i, mouth=mouths[i % 4])
        if state == "success":
            return Pose(
                state,
                i,
                dy=hop_dy[i],
                eyes="happy",
                mouth="smile",
                stretch=1 if i in (2, 3) else (-1 if i == 6 else 0),
            )
        if state == "error":
            return Pose(
                state,
                i,
                dx=(-1 if i % 2 == 0 else 1) if i < 4 else 0,
                eyes="squint",
                mouth="frown",
            )
        if state == "sleeping":
            return Pose(state, i, eyes="sleep", stretch=-1 if i in (2, 3, 4) else 0)
        if state == "working":
            return Pose(state, i, eyes="look_left", dy=1 if i % 2 == 1 else 0)
        if state == "searching":
            return Pose(state, i, eyes="look_left" if i in (0, 1, 6, 7) else "down")
        if state == "held":
            return Pose(state, i, dx=held_sway[i], dy=-3 + (i % 2), eyes="wide")
        return Pose(state, i)

    # -- Core draw pass --------------------------------------------------------

    def draw(f, pose: Pose) -> None:
        tip, lift, reach, sway, drop = look_for(pose)
        with f.offset(pose.dx, pose.dy):
            parts = [cape(lift, reach), torso(), foot(16.5, drop), foot(27.5, drop), hood(tip)]
            for mask in parts:
                f.part(mask, shade(mask, cloak, light=cloak_light, dark=cloak_dark, rim=rim))
            f.paint(hood_lining(), rim)
            f.paint(face_mask(), face_void)
            # Signature bright cyan scarf & warm gold star clasp at the collar.
            scarf = scarf_mask(sway)
            f.part(scarf, shade(scarf, cyan, light=cyan_light, dark=cyan_dark, dark_depth=1))
            clasp = rect(19, 30, 22, 32)
            f.part(clasp, shade(clasp, gold, light=gold_core, dark=gold_dark, dark_depth=1))
            f.paint({(20, 31)}, gold_core)
            draw_eyes(f, pose.eyes)
            draw_mouth(f, pose.mouth)

    # -- Effects & props -------------------------------------------------------

    hand_l_y = (32, 35, 33, 35, 32, 35, 34, 32)
    hand_r_y = (35, 32, 35, 33, 35, 32, 33, 35)
    spark_streams = (
        (2, 29, 0, mint, mint_glow),
        (6, 27, 2, cyan, cyan_light),
        (9, 28, 4, gold, gold_core),
        (4, 26, 6, cyan, FX_WHITE),
    )

    def draw_laptop(f, i: int, *, turbo: bool = False) -> None:
        x, y = 3, 34
        mitten(f, x + 9, hand_l_y[(i * 2) % 8] if turbo else hand_l_y[i])
        mitten(f, x + 14, hand_r_y[(i * 2) % 8] if turbo else hand_r_y[i])
        lid = rounded_rect(x, y, x + 12, y + 7, 1)
        f.part(lid, shade(lid, laptop_lid, light=laptop_lid_light, dark=laptop_lid, dark_depth=1))
        logo_col = (
            cyan_light
            if (turbo and i % 2 == 0)
            else (cyan if (turbo or i % 4 != 3) else laptop_lid_light)
        )
        f.paint(rect(x + 5, y + 3, x + 7, y + 4), logo_col)
        base = rect(x - 1, y + 8, x + 14, y + 9)
        f.part(base, {p: (laptop_base if p[1] == y + 8 else laptop_base_dark) for p in base})
        f.paint(rect(x + 2, y - 1, x + 10, y - 1), cyan_light if turbo else cyan)
        for sx_off, base_y, phase, col_a, col_b in spark_streams:
            age = (i + phase) % 8
            if age >= 6 and not turbo:
                continue
            px = x + sx_off - (1 if age in (3, 4) else 0)
            py = base_y - age * 2
            if py < 6 or px < 2 or px > 12:
                continue
            if age in (1, 2):
                f.paint({(px, py)}, col_b)
                f.paint({(px - 1, py), (px + 1, py), (px, py - 1), (px, py + 1)}, col_a)
            else:
                f.paint({(px, py)}, col_a)
        if turbo:
            tx = x + 2 + ((i * 3) % 7)
            f.paint({(tx, y - 3), (tx, y - 4)}, gold_core)

    def thinking_fx(f, pose: Pose) -> None:
        i = pose.i
        up = (i // 2) % 3
        for k in range(3):
            x, y = 37 + 3 * k, 21 - (2 if k == up else 0)
            f.part(rect(x, y, x + 1, y + 1), FX_WHITE if k == up else FX_DIM)
        sx = 37 + 3 * up
        sy = 16 - (i % 2)
        f.paint({(sx, sy), (sx + 1, sy)}, cyan if i % 2 == 0 else cyan_light)

    def success_fx(f, pose: Pose) -> None:
        fx_sparkles(
            f,
            pose.i,
            ((6, 10, 0), (41, 10, 2), (10, 32, 4), (40, 28, 6)),
            {"#": gold, "o": gold_core},
        )

    def error_fx(f, pose: Pose) -> None:
        dy = pose.i % 2
        f.paint(rect(6, 10 + dy, 8, 12 + dy), SWEAT)
        f.paint({(7, 10 + dy)}, SWEAT_SHINE)
        f.part(rect(41, 5, 42, 10) | rect(41, 12, 42, 13), RED)

    def working_fx(f, pose: Pose) -> None:
        draw_laptop(f, pose.i, turbo=False)

    def searching_fx(f, pose: Pose) -> None:
        i = pose.i
        sweep = (-7, -5, -1, 3, 6, 3, -1, -5)
        gx = 18 + sweep[i]
        gy = 33 + (0 if i in (2, 4, 6) else 1)
        mitten(f, gx + 6, gy + 6)
        f.part(thick(line(gx + 3, gy + 3, gx + 6, gy + 6)), handle)
        lens = ellipse(gx, gy, 3.2, 3.2)
        ring = ellipse(gx, gy, 4.4, 4.4) - lens
        f.paint(lens, glass)
        f.paint({(gx - 2, gy - 1), (gx - 1, gy - 2), (gx - 1, gy - 1)}, glass_light)
        f.part(ring, shade(ring, laptop_base, light=FX_WHITE, dark=laptop_base_dark, dark_depth=1))
        if i in (4, 5):
            fx_sparkles(f, 1 if i == 4 else 2, ((gx + 5, gy - 6, 0),), {"#": gold, "o": gold_core})

    def held_fx(f, pose: Pose) -> None:
        moving = held_sway[pose.i] - held_sway[pose.i - 1]
        if not moving:
            return
        x, step = (4, -2) if moving > 0 else (44, 2)
        f.paint(line(x, 28, x, 33) | line(x + step, 29, x + step, 32), ARC_FADE)

    # -- Idle & work acts ------------------------------------------------------

    gusts = ((9, 1, 12, (1, 2, 3)), (33, 1, 7, (2, 3, 4)), (22, 36, 46, (3, 4, 5, 6)))
    peek_eyes = ("open", "closed", "hidden", "hidden", "peek", "peek", "wide", "open")
    peek_stretch = (0, -1, -1, -1, -1, 0, 1, 0)
    around_eyes = (
        "look_left",
        "look_left",
        "open",
        "look_right",
        "look_right",
        "up_right",
        "up_left",
        "open",
    )
    around_dx = (-1, -1, 0, 1, 1, 0, 0, 0)
    nod_eyes = ("open", "down", "closed", "sleep", "sleep", "wide", "open", "open")
    nod_stretch = (0, 0, -1, -1, -1, 1, 0, 0)

    def gust_fx(f, pose: Pose) -> None:
        for y, x0, x1, frames in gusts:
            if pose.i not in frames:
                continue
            head = x0 + (x1 - x0) * frames.index(pose.i) // (len(frames) - 1)
            f.paint(rect(max(x0, head - 4), y, head, y), FX_DIM)

    def nod_fx(f, pose: Pose) -> None:
        if pose.i in (3, 4):
            f.paint(from_rows(36, 12 - (pose.i - 3), ("###", "..#", ".#.", "###")), cyan_light)

    def work_turbo_fx(f, pose: Pose) -> None:
        draw_laptop(f, pose.i, turbo=True)

    def work_sip_fx(f, pose: Pose) -> None:
        i = pose.i
        lift = (0, -2, -4, -5, -5, -4, -2, 0)[i]
        mx, my = 8, 34 + lift
        cup = rounded_rect(mx, my, mx + 5, my + 5, 1)
        f.part(cup, shade(cup, mug, light=FX_WHITE, dark=mug_shade, dark_depth=1))
        f.paint(rect(mx + 1, my, mx + 4, my), coffee)
        f.paint(line(mx - 1, my + 1, mx - 1, my + 4) | {(mx, my + 1), (mx, my + 4)}, mug_shade)
        mitten(f, mx + 6, my + 3)
        # Rising cozy steam wisps.
        sy = my - 2 - (i % 3)
        if sy >= 6:
            f.paint(
                {(mx + 2, sy), (mx + 3, sy - 1), (mx + 2, sy - 2)},
                FX_WHITE if i % 2 == 0 else cyan_light,
            )

    def act_pose(name: str, i: int) -> Pose:
        if name == "cape_gust":
            return Pose("idle", i, eyes="look_right" if 2 <= i <= 5 else "open")
        if name == "peekaboo":
            return Pose("idle", i, eyes=peek_eyes[i], stretch=peek_stretch[i])
        if name == "look_around":
            return Pose("idle", i, dx=around_dx[i], eyes=around_eyes[i])
        if name == "nod_off":
            return Pose("idle", i, eyes=nod_eyes[i], stretch=nod_stretch[i])
        if name == "work_turbo":
            return Pose(
                "working",
                i,
                eyes="wide" if i % 2 == 0 else "look_left",
                dy=1 if i % 2 else 0,
            )
        return Pose(
            "idle",
            i,
            eyes="happy" if 2 <= i <= 5 else "open",
            mouth="smile" if i in (3, 4) else "rest",
        )

    def _safe_act(name: str, fps: int, fx=None):
        # IdleAct stores the pose/fx and sets pose.act automatically in build_acts_sheet.
        return IdleAct(name, 8, fps, lambda i, n=name: act_pose(n, i), fx)

    acts = (
        _safe_act("cape_gust", 9, gust_fx),
        _safe_act("peekaboo", 6),
        _safe_act("look_around", 5),
        _safe_act("nod_off", 5, nod_fx),
        _safe_act("work_turbo", 10, work_turbo_fx),
        _safe_act("work_sip", 7, work_sip_fx),
    )

    return bp.PetDesign(
        id="nelson",
        name="Nelson",
        description=(
            "A midnight-indigo hooded coder with a cyan scarf, gold star clasp,"
            " and a glowing laptop when hard at work."
        ),
        draw=draw,
        pose=nelson_pose,
        anchors=Anchors(
            arcs_left=(9, 12),
            arcs_right=(36, 22),
            dots=(35, 19),
            zzz=(35, 14),
            bang=(42, 6),
            sparkles=((6, 10, 0), (41, 10, 2), (10, 32, 4), (40, 28, 6)),
            laptop=(3, 34),
            magnifier=(18, 33),
        ),
        fps={"working": 10, "searching": 9},
        waist=36,
        fx={
            "thinking": thinking_fx,
            "success": success_fx,
            "error": error_fx,
            "working": working_fx,
            "searching": searching_fx,
            "held": held_fx,
        },
        acts=acts,
    )
