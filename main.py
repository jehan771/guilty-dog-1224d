#!/usr/bin/env python3
"""Caught Red-Pawed: a guilty dog beside the ruined Christmas dinner.

Pure-stdlib programmatic rasterizer. The scene is drawn with shapes on a
2x supersampled framebuffer, box-downsampled to 1024x1024 for anti-aliasing,
and encoded as PNG with zlib+struct. No assets, no network, deterministic.
"""
import math
import os
import struct
import zlib

W = H = 1024
S = 2                      # supersampling factor
CW, CH = W * S, H * S
OUTLINE = (43, 24, 18)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


class Canvas:
    def __init__(self):
        self.px = bytearray(CW * CH * 3)
        self._blend_cache = {}

    def span(self, y, x1, x2, color, alpha=1.0):
        if y < 0 or y >= CH:
            return
        x1 = max(0, int(round(x1)))
        x2 = min(CW - 1, int(round(x2)))
        if x2 < x1:
            return
        base = (y * CW + x1) * 3
        n = x2 - x1 + 1
        if alpha >= 1.0:
            self.px[base:base + n * 3] = bytes(color) * n
        else:
            # constant-colour alpha blend via per-channel translation tables
            key = (color, round(alpha, 4))
            tables = self._blend_cache.get(key)
            if tables is None:
                ia = 1.0 - alpha
                tables = [bytes(int(i * ia + color[ch] * alpha)
                                for i in range(256)) for ch in range(3)]
                self._blend_cache[key] = tables
            seg = bytearray(self.px[base:base + n * 3])
            for ch in range(3):
                seg[ch::3] = seg[ch::3].translate(tables[ch])
            self.px[base:base + n * 3] = seg

    def poly(self, pts, color, alpha=1.0):
        """Scanline polygon fill. pts in logical (1024) coordinates."""
        p = [(x * S, y * S) for x, y in pts]
        ys = [q[1] for q in p]
        y0 = max(0, int(math.floor(min(ys))))
        y1 = min(CH - 1, int(math.ceil(max(ys))))
        edges = list(zip(p, p[1:] + p[:1]))
        for y in range(y0, y1 + 1):
            yc = y + 0.5
            xs = []
            for (ax, ay), (bx, by) in edges:
                if (ay <= yc < by) or (by <= yc < ay):
                    xs.append(ax + (yc - ay) * (bx - ax) / (by - ay))
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                self.span(y, xs[i], xs[i + 1], color, alpha)

    def ellipse(self, cx, cy, rx, ry, color, alpha=1.0, deg=0.0):
        a = math.radians(deg)
        ca, sa = math.cos(a), math.sin(a)
        pts = []
        for i in range(72):
            t = 2 * math.pi * i / 72
            ex, ey = rx * math.cos(t), ry * math.sin(t)
            pts.append((cx + ex * ca - ey * sa, cy + ex * sa + ey * ca))
        self.poly(pts, color, alpha)

    def oellipse(self, cx, cy, rx, ry, color, deg=0.0, ow=5.0):
        self.ellipse(cx, cy, rx + ow, ry + ow, OUTLINE, deg=deg)
        self.ellipse(cx, cy, rx, ry, color, deg=deg)

    def circle(self, cx, cy, r, color, alpha=1.0):
        self.ellipse(cx, cy, r, r, color, alpha)

    def ocircle(self, cx, cy, r, color, ow=5.0):
        self.circle(cx, cy, r + ow, OUTLINE)
        self.circle(cx, cy, r, color)

    def capsule(self, x1, y1, x2, y2, width, color, alpha=1.0):
        dx, dy = x2 - x1, y2 - y1
        ln = math.hypot(dx, dy) or 1.0
        ux, uy = dx / ln, dy / ln
        px_, py_ = -uy, ux
        r = width / 2.0
        pts = []
        for i in range(17):          # cap around (x2,y2)
            t = math.pi * i / 16
            pts.append((x2 + r * (px_ * math.cos(t) + ux * math.sin(t)),
                        y2 + r * (py_ * math.cos(t) + uy * math.sin(t))))
        for i in range(17):          # cap around (x1,y1)
            t = math.pi * i / 16
            pts.append((x1 + r * (-px_ * math.cos(t) - ux * math.sin(t)),
                        y1 + r * (-py_ * math.cos(t) - uy * math.sin(t))))
        self.poly(pts, color, alpha)

    def ocapsule(self, x1, y1, x2, y2, width, color, ow=9.0):
        self.capsule(x1, y1, x2, y2, width + ow, OUTLINE)
        self.capsule(x1, y1, x2, y2, width, color)

    def line(self, pts, width, color, alpha=1.0):
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            self.capsule(ax, ay, bx, by, width, color, alpha)
        for x, y in pts:
            self.circle(x, y, width / 2.0, color, alpha)

    def bezier(self, p0, p1, p2, width, color, alpha=1.0, steps=28):
        pts = []
        for i in range(steps + 1):
            t = i / steps
            u = 1 - t
            pts.append((u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                        u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]))
        self.line(pts, width, color, alpha)
        return pts

    def blob(self, cx, cy, r, color, alpha=1.0, seed=0):
        # smooth sauce puddle: gentle radius wobble, never star-shaped
        pts = []
        for i in range(48):
            t = 2 * math.pi * i / 48 + seed
            f = (1.0 + 0.13 * math.sin(3 * t + seed * 2.0)
                 + 0.08 * math.sin(5 * t + 1.3) + 0.05 * math.cos(2 * t))
            pts.append((cx + r * f * math.cos(t), cy + r * 0.68 * f * math.sin(t)))
        self.poly(pts, color, alpha)
        # satellite droplets flung from the puddle
        for ang, dist, dr in ((0.4, 1.25, 0.16), (2.4, 1.3, 0.12),
                              (3.6, 1.22, 0.14), (5.5, 1.28, 0.1)):
            self.circle(cx + r * dist * math.cos(ang + seed),
                        cy + r * 0.68 * dist * math.sin(ang + seed),
                        max(3.0, r * dr), color, alpha)

    def soft_ellipse(self, cx, cy, rx, ry, color, alpha=0.16, steps=30):
        for i in range(steps, 0, -1):
            t = i / steps
            self.ellipse(cx, cy, rx * t, ry * t, color, alpha=alpha / steps * 1.6)

    def star(self, cx, cy, r, color, deg=0.0):
        pts = []
        for i in range(10):
            t = math.radians(deg) - math.pi / 2 + math.pi * i / 5
            rr = r if i % 2 == 0 else r * 0.45
            pts.append((cx + rr * math.cos(t), cy + rr * math.sin(t)))
        self.poly(pts, color)

    def paw_print(self, cx, cy, scale, color, alpha=0.92, deg=0.0):
        a = math.radians(deg)
        ca, sa = math.cos(a), math.sin(a)

        def rot(dx, dy):
            return (cx + (dx * ca - dy * sa) * scale,
                    cy + (dx * sa + dy * ca) * scale)
        x, y = rot(0, 8)
        self.ellipse(x, y, 20 * scale, 15 * scale, color, alpha, deg)
        for dx, dy in ((-24, -10), (-8, -18), (9, -18), (25, -9)):
            x, y = rot(dx, dy)
            self.ellipse(x, y, 8 * scale, 11 * scale, color, alpha, deg)


def draw(c):
    # ---- room: burgundy wall, warm glow, wood floor, rug ----
    for yy in range(CH):
        t = yy / CH
        col = lerp((96, 42, 44), (52, 22, 26), t) if t < 0.78 else \
            lerp((110, 66, 38), (74, 42, 24), (t - 0.78) / 0.22)
        c.span(yy, 0, CW - 1, col)
    c.soft_ellipse(470, 430, 560, 460, (255, 190, 110), alpha=0.20)
    c.soft_ellipse(880, 300, 280, 320, (255, 205, 130), alpha=0.14)
    c.poly([(0, 800), (1024, 800), (1024, 824), (0, 824)], (40, 20, 18))
    for x in range(-200, 1200, 150):   # floor plank seams
        c.line([(x, 824), (x - 90, 1024)], 5, (58, 34, 20), alpha=0.8)
    c.oellipse(470, 955, 430, 105, (150, 40, 42), ow=4)
    c.ellipse(470, 955, 385, 84, (172, 52, 50))
    c.ellipse(470, 955, 320, 62, (150, 40, 42))

    # crooked wreath on the left wall (knocked askew in the commotion)
    for i in range(16):
        t = 2 * math.pi * i / 16
        c.circle(112 + 66 * math.cos(t), 178 + 70 * math.sin(t), 27,
                 (36, 106, 58) if i % 2 else (30, 92, 50))
    c.circle(112, 178, 47, (88, 40, 42))
    c.soft_ellipse(112, 178, 47, 47, (255, 190, 110), alpha=0.10, steps=8)
    for i in range(0, 16, 2):
        t = 2 * math.pi * i / 16 + 0.2
        c.ocircle(112 + 66 * math.cos(t), 178 + 70 * math.sin(t), 8,
                  (216, 56, 66), ow=2)
    c.poly([(112, 252), (72, 228), (76, 272)], (196, 42, 52))   # bow
    c.poly([(112, 252), (152, 228), (148, 272)], (176, 34, 46))
    c.ocircle(112, 252, 12, (216, 56, 66), ow=3)

    # soft contact shadows
    c.soft_ellipse(400, 982, 330, 52, (20, 8, 8), alpha=0.35, steps=10)
    c.soft_ellipse(812, 958, 240, 40, (20, 8, 8), alpha=0.32, steps=10)

    # ---- garland: two sagging swags across the top, with lights ----
    light_cols = [(255, 84, 84), (255, 205, 80), (110, 210, 255), (255, 150, 220)]
    swags = [((-30, 26), (250, 150), (530, 30)), ((510, 30), (790, 150), (1054, 16))]
    bulb = 0
    for p0, p1, p2 in swags:
        pts = c.bezier(p0, p1, p2, 30, (30, 86, 48))
        for i in range(0, len(pts), 2):        # foliage bumps
            x, y = pts[i]
            c.circle(x, y - 4, 17, (38, 104, 56) if i % 4 else (46, 120, 64))
        for i in range(3, len(pts) - 2, 4):
            x, y = pts[i]
            col = light_cols[bulb % 4]
            bulb += 1
            c.soft_ellipse(x, y + 20, 30, 30, col, alpha=0.30, steps=6)
            c.ocircle(x, y + 20, 10, col, ow=3)
            c.circle(x - 3, y + 16, 3.5, (255, 255, 255))

    # ---- Christmas tree, leaning drunkenly (right background) ----
    lean = 44
    c.poly([(838, 560), (896, 560), (888, 640), (846, 640)], (92, 56, 32))
    layers = [(866, 120, 92), (860, 250, 140), (852, 395, 185), (846, 520, 215)]
    for i, (tx, ty, half) in enumerate(layers):
        shift = lean * (3 - i) / 3
        base = (30, 96, 54) if i % 2 == 0 else (36, 110, 60)
        c.poly([(tx + shift, ty - 95), (tx - half, ty + 95), (tx + half, ty + 95)], base)
        c.poly([(tx + shift, ty - 95), (tx + half, ty + 95), (tx + half * 0.25, ty + 95)],
               (24, 78, 44))
        for k in range(7):                     # scalloped foliage hem
            fx = tx - half + (2 * half) * k / 6
            c.circle(fx, ty + 88, half * 0.16, base)
            c.circle(fx - half * 0.05, ty + 78, half * 0.09, (52, 132, 72))
    for p0, p1, p2 in (((800, 210), (880, 262), (950, 205)),
                       ((745, 360), (855, 425), (968, 350)),
                       ((700, 505), (845, 575), (990, 495))):
        beads = c.bezier(p0, p1, p2, 5, (212, 164, 62), alpha=0.9)
        for x, y in beads[::3]:
            c.circle(x, y, 6, (245, 196, 70))
    orn = [(872, 190, (230, 60, 60)), (820, 300, (255, 200, 70)),
           (905, 315, (110, 200, 255)), (790, 440, (255, 200, 70)),
           (880, 455, (230, 60, 60)), (955, 470, (255, 150, 220)),
           (845, 545, (110, 200, 255)), (740, 560, (230, 60, 60))]
    for x, y, col in orn:
        c.circle(x, y, 20, col, alpha=0.3)
        c.ocircle(x, y, 13, col, ow=3)
        c.circle(x - 4, y - 5, 4, (255, 255, 255))
    c.star(900, 78, 42, (255, 205, 70), deg=24)     # star knocked crooked
    c.star(900, 78, 30, (255, 226, 130), deg=24)

    # ---- table with cloth (right foreground) ----
    c.poly([(600, 700), (1010, 700), (985, 945), (625, 945)], (238, 226, 205))
    c.poly([(600, 700), (1010, 700), (1002, 780), (608, 780)], (248, 238, 220))
    for x in (665, 760, 855, 945):                  # cloth folds
        c.line([(x, 715), (x - 12, 935)], 7, (205, 190, 168), alpha=0.8)
    c.poly([(600, 700), (1010, 700), (1006, 728), (604, 728)], (178, 44, 48))
    c.oellipse(805, 698, 235, 72, (250, 242, 226), ow=5)
    c.poly([(648, 664), (968, 664), (1000, 706), (612, 706)], (178, 44, 48),
           alpha=0.92)                                    # table runner
    c.poly([(648, 664), (968, 664), (978, 680), (638, 680)], (198, 58, 62))
    for x in range(640, 990, 50):                         # scalloped cloth hem
        c.circle(x, 942, 26, (238, 226, 205))

    # ruined turkey on a tilted platter
    c.oellipse(858, 652, 138, 44, (214, 220, 228), deg=-7, ow=4)
    c.oellipse(858, 618, 112, 72, (168, 96, 44), deg=-9, ow=6)
    c.ellipse(830, 592, 72, 40, (196, 122, 58), deg=-14)
    c.ellipse(812, 578, 40, 20, (222, 158, 86), deg=-18)
    c.capsule(930, 580, 982, 528, 30, (150, 82, 38))          # drumstick meat
    c.capsule(972, 538, 1002, 500, 15, (246, 238, 222))       # bare bone
    c.ocircle(1006, 494, 15, (246, 238, 222), ow=3)
    c.ocircle(990, 486, 13, (246, 238, 222), ow=3)
    c.blob(790, 640, 34, (120, 62, 28))                        # gravy splat
    # THE BITE: pale meat exposed on the side facing the dog
    c.ellipse(800, 598, 37, 33, (240, 208, 162), deg=-16)
    c.ellipse(808, 604, 23, 19, (230, 188, 138), deg=-16)
    for bx, by in ((782, 580), (776, 604), (786, 626)):        # tooth dents
        c.circle(bx, by, 7, (222, 178, 128))
    c.oellipse(690, 726, 34, 20, (196, 122, 58), deg=24, ow=4)  # torn-off chunk
    c.ellipse(682, 720, 18, 10, (243, 214, 170), deg=24)
    # tipped cranberry bowl + sauce flood across the cloth
    c.blob(700, 700, 62, (188, 34, 56))
    c.blob(700, 700, 44, (216, 56, 76))
    # cranberry bowl knocked clean off the table, spilling on the rug
    c.blob(722, 980, 38, (188, 34, 56), alpha=0.95)
    for x, y in ((700, 962), (748, 990), (688, 988), (852, 986)):
        c.ocircle(x, y, 10, (216, 56, 76), ow=2.5)
        c.circle(x - 3, y - 3, 3, (255, 255, 255))
    for x, y in ((620, 700), (760, 730), (660, 752), (800, 690), (725, 668)):
        c.ocircle(x, y, 10, (196, 36, 52), ow=2.5)
    # tilted plate, escaping peas, fallen candle
    c.oellipse(928, 726, 74, 26, (235, 240, 246), deg=16, ow=4)
    c.ellipse(928, 726, 48, 15, (205, 216, 228), deg=16)
    for x, y in ((862, 744), (892, 756), (838, 732), (952, 758), (618, 726),
                 (812, 978), (648, 992)):
        c.ocircle(x, y, 9, (96, 176, 76), ow=2.5)

    # sauce paw-prints climbing the tablecloth: the route of the crime
    prints = [(676, 902, 0.95, -18), (752, 836, 0.9, 14),
              (588, 978, 0.9, -80)]
    for x, y, sc, dg in prints:
        c.paw_print(x, y, sc, (188, 34, 56), alpha=0.9, deg=dg)

    # ---- the dog ----
    fur, fur_d, cream = (222, 158, 82), (196, 128, 58), (247, 224, 182)
    # wagging tail + motion arcs (he is VERY pleased with himself)
    tail = [(205, 845), (120, 800), (66, 722), (58, 664), (92, 640),
            (128, 676), (158, 748), (225, 792)]
    c.poly([(x - 5, y + 5) for x, y in tail], OUTLINE)
    c.poly(tail, fur)
    c.ellipse(82, 668, 30, 38, cream, deg=24)
    for r in (64, 94):
        pts = [(128 + r * math.cos(math.radians(a)),
                688 + r * math.sin(math.radians(a))) for a in range(128, 202, 8)]
        c.line(pts, 7, (255, 220, 170), alpha=0.6)
    # body + chest
    c.oellipse(395, 772, 252, 228, fur, ow=7)
    c.ellipse(470, 800, 190, 195, fur_d, alpha=0.55)
    c.ellipse(405, 800, 148, 185, cream)
    c.blob(430, 822, 48, (188, 34, 56))               # sauce on chest
    c.blob(415, 806, 32, (216, 56, 76))
    c.ellipse(408, 796, 17, 8, (255, 160, 175), alpha=0.85, deg=-24)  # gloss
    c.ocircle(452, 826, 9, (216, 56, 76), ow=2)       # a whole cranberry in it
    c.capsule(448, 848, 451, 886, 13, (188, 34, 56))  # drip
    c.circle(452, 892, 9, (188, 34, 56))
    # hind + front floor paws (front one also saucy)
    c.oellipse(185, 948, 92, 44, fur, deg=-8, ow=6)
    for dx in (-38, 0, 38):
        c.line([(185 + dx, 922), (185 + dx, 952)], 6, OUTLINE, alpha=0.55)
    leg = [(266, 862), (270, 824), (288, 802), (316, 794), (342, 804), (356, 832), (352, 946), (272, 946)]
    c.poly([(x - 5, y + 4) for x, y in leg], OUTLINE)
    c.poly(leg, fur)
    c.ellipse(282, 872, 22, 66, fur_d, alpha=0.5)
    c.oellipse(306, 962, 66, 36, cream, ow=6)
    c.blob(330, 950, 30, (188, 34, 56), alpha=0.9)
    for dx in (-30, 4, 36):
        c.line([(306 + dx, 940), (306 + dx, 966)], 6, OUTLINE, alpha=0.55)
    # guilty arm: paw STILL planted in the sauce on the table
    c.ocapsule(545, 688, 700, 700, 102, fur, ow=10)
    c.oellipse(722, 702, 74, 48, cream, deg=-8, ow=6)
    c.blob(712, 716, 40, (188, 34, 56), alpha=0.95)
    for dx, dy in ((-44, -16), (-14, -26), (18, -26), (46, -12)):
        c.oellipse(722 + dx, 702 + dy, 15, 19, cream, ow=3.5)
        c.ellipse(722 + dx, 706 + dy, 8, 10, (188, 34, 56))
    # red collar + gold bell
    c.bezier((268, 618), (405, 700), (548, 606), 34, (190, 42, 48))
    c.ocircle(408, 678, 27, (245, 196, 70), ow=4)
    c.line([(390, 690), (426, 690)], 6, (150, 108, 30))
    c.circle(408, 700, 6, (120, 84, 24))

    # ears first (behind head), drooping guiltily
    c.oellipse(198, 468, 76, 172, (146, 90, 44), deg=14, ow=7)
    c.ellipse(205, 492, 46, 128, (172, 112, 58), deg=14)
    c.oellipse(612, 458, 70, 158, (146, 90, 44), deg=-16, ow=7)
    c.ellipse(606, 482, 42, 116, (172, 112, 58), deg=-16)
    # head
    c.oellipse(408, 422, 238, 218, fur, ow=8)
    c.ellipse(408, 300, 190, 110, (236, 182, 104), alpha=0.8)
    c.ellipse(408, 560, 185, 105, cream, alpha=0.9)
    # forehead worry wrinkles
    c.bezier((320, 300), (408, 272), (496, 300), 7, (170, 112, 52), alpha=0.8)
    c.bezier((345, 332), (408, 312), (472, 332), 6, (170, 112, 52), alpha=0.65)
    # muzzle + nose
    c.oellipse(438, 548, 150, 98, cream, ow=6)
    c.oellipse(462, 498, 60, 40, (44, 28, 24), ow=4)
    c.ellipse(440, 484, 20, 11, (255, 255, 255), alpha=0.85, deg=-18)
    c.line([(462, 536), (462, 562)], 7, OUTLINE, alpha=0.7)
    # nervous toothy grin
    c.oellipse(462, 602, 108, 46, (96, 36, 34), ow=5)
    c.poly([(372, 578), (552, 578), (544, 612), (380, 612)], (252, 250, 244))
    for x in (408, 444, 480, 516):
        c.line([(x, 580), (x - 2, 610)], 5, (190, 180, 168))
    c.ellipse(462, 632, 52, 20, (238, 128, 140))
    c.blob(372, 596, 34, (188, 34, 56))               # sauce smeared on muzzle
    c.blob(548, 584, 26, (216, 56, 76))
    c.capsule(386, 614, 389, 642, 12, (188, 34, 56))
    c.circle(390, 648, 8, (188, 34, 56))
    c.ellipse(360, 584, 13, 6, (255, 160, 175), alpha=0.85, deg=-24)
    c.ocircle(505, 648, 12, (216, 56, 76), ow=2.5)    # cranberry stuck to chin
    c.circle(501, 644, 3.5, (255, 255, 255))
    for x, y in ((352, 540), (368, 522), (338, 562), (560, 540), (576, 562)):
        c.circle(x, y, 5, (150, 104, 58))             # whisker dots
    # eyes: huge, pupils slid sideways toward the turkey
    for ex, ey, rx, ry in ((322, 398, 60, 72), (508, 392, 64, 76)):
        c.oellipse(ex, ey, rx, ry, (255, 255, 255), ow=6)
        c.circle(ex + 37, ey - 2, 27, (38, 24, 20))   # pupils slid to the turkey
        c.circle(ex + 46, ey - 12, 9, (255, 255, 255))
        c.circle(ex + 25, ey + 12, 5, (255, 255, 255), alpha=0.9)
    # raised, asymmetric guilty brows (right one crumpled higher)
    c.bezier((260, 326), (322, 292), (386, 318), 18, (110, 66, 32))
    c.bezier((446, 306), (514, 274), (578, 330), 18, (110, 66, 32))
    # sweat drops of pure innocence
    for x, y, sc in ((150, 330, 1.0), (668, 320, 0.85), (128, 428, 0.7)):
        c.poly([(x, y - 34 * sc), (x + 20 * sc, y + 14 * sc),
                (x + 12 * sc, y + 30 * sc), (x - 12 * sc, y + 30 * sc),
                (x - 20 * sc, y + 14 * sc)], (140, 210, 245))
        c.circle(x - 6 * sc, y + 12 * sc, 5 * sc, (255, 255, 255), alpha=0.9)
    # a bauble snagged on his ear during the raid
    c.line([(196, 618), (178, 676)], 5, (245, 196, 70))
    c.ocircle(176, 700, 25, (216, 56, 66), ow=4)
    c.circle(167, 690, 7, (255, 255, 255))
    c.poly([(166, 678), (186, 678), (182, 664), (170, 664)], (212, 164, 62))
    # Santa hat, knocked sideways and flopping over
    hat = [(248, 258), (272, 176), (330, 104), (420, 66), (512, 70),
           (588, 116), (634, 182), (612, 216), (548, 196), (492, 168),
           (470, 214), (400, 232), (316, 244)]
    c.poly([(x, y + 7) for x, y in hat], OUTLINE)
    c.poly(hat, (205, 44, 52))
    c.poly([(512, 70), (588, 116), (634, 182), (612, 216), (548, 196),
            (492, 168), (505, 110)], (176, 34, 44))
    c.bezier((330, 104), (420, 150), (492, 168), 8, (176, 34, 44), alpha=0.7)
    c.oellipse(402, 240, 188, 43, (250, 247, 240), deg=-9, ow=6)
    for x in range(252, 566, 42):
        c.circle(x, 232 - (x - 402) * 0.16, 24, (250, 247, 240))
    c.ocircle(634, 204, 47, (250, 247, 240), ow=5)
    c.circle(616, 186, 15, (255, 255, 255))

    # stray cranberries on the floorboards
    for x, y in ((942, 922), (902, 986)):
        c.ocircle(x, y, 11, (196, 36, 52), ow=2.5)
    c.ellipse(512, 512, 560, 560, (0, 0, 0), alpha=0.0)  # no-op anchor


def downsample(c):
    src, out = c.px, bytearray(W * H * 3)
    row = CW * 3
    for y in range(H):
        s0 = (2 * y) * row
        s1 = s0 + row
        o = y * W * 3
        for x in range(W):
            i0 = s0 + x * 6
            i1 = s1 + x * 6
            j = o + x * 3
            out[j] = (src[i0] + src[i0 + 3] + src[i1] + src[i1 + 3] + 2) >> 2
            out[j + 1] = (src[i0 + 1] + src[i0 + 4] + src[i1 + 1] + src[i1 + 4] + 2) >> 2
            out[j + 2] = (src[i0 + 2] + src[i0 + 5] + src[i1 + 2] + src[i1 + 5] + 2) >> 2
    return out


def png_bytes(rgb):
    raw = bytearray()
    stride = W * 3
    for y in range(H):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def main():
    canvas = Canvas()
    draw(canvas)
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "entry.png"), "wb") as fh:
        fh.write(png_bytes(downsample(canvas)))


if __name__ == "__main__":
    main()
