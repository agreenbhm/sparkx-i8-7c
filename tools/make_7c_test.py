#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate a small 7-colour test print for the SPARKX i8 + i8-7c add-on.

Seven 10 x 60 mm stripes (T0..T6, left to right), a few layers thick,
printed as one 70 x 60 mm plate.  Tool changes use the same pattern as
Creality Print's i8 output: lift, park at the purge chute, Tn, flush, wipe.

Start/end G-code is copied from a template G-code file sliced for the i8
(e.g. any Creality Print 4-colour job), so print start stays stock.

    python3 tools/make_7c_test.py template.gcode out.gcode [--layers 2]
"""
import argparse
import math
import re

FIL_AREA = math.pi * (1.75 / 2) ** 2
CHUTE_X, CHUTE_PRE_X = 277, 266
COLOURS = ["#FFFFFF", "#000000", "#FF0000", "#FF8000", "#FFFF00", "#00C000",
           "#0060FF"]


def e_for(length, width, height):
    return length * width * height / FIL_AREA


class Gen:
    def __init__(self, x0, y0, stripe_w, stripe_h, layer_h, flush):
        self.x0, self.y0 = x0, y0
        self.sw, self.sh = stripe_w, stripe_h
        self.lh = layer_h
        self.flush = flush
        self.out = []
        self.used = [0.0] * 7

    def g(self, s):
        self.out.append(s)

    def tool_change(self, tool, z):
        g = self.g
        g("G1 E-.8 F1800")
        g("G1 Z%.2f F30000" % (z + 0.4))
        g("SET_VELOCITY_LIMIT ACCEL=10000 ACCEL_TO_DECEL=10000")
        g("G0 X%d F30000" % CHUTE_PRE_X)
        g("G0 X%d F2400" % CHUTE_X)
        g("T%d" % tool)
        g("M83")
        g("; FLUSH_START")
        g("SET_VELOCITY_LIMIT ACCEL=5000 ACCEL_TO_DECEL=5000")
        g("M106 S70")
        g("M104 S220")
        g("M400")
        g("G1 E%.1f F418.4" % self.flush)
        g("M400")
        g("G1 E-0.8 F1800")
        g("M106 S200")
        g("G4 P2000")
        g("M106 S70")
        g("; FLUSH_END")
        g("SET_VELOCITY_LIMIT ACCEL=10000 ACCEL_TO_DECEL=10000")
        g("G0 X%d F30000" % CHUTE_PRE_X)
        g("G0 X%d F2400" % CHUTE_X)
        g("G0 X%d F30000" % CHUTE_PRE_X)
        self.used[tool] += self.flush

    def stripe(self, tool, layer, z):
        g = self.g
        w = 0.5 if layer == 0 else 0.45
        speed = 3000 if layer == 0 else 6000
        xa = self.x0 + tool * self.sw + w / 2
        xb = self.x0 + (tool + 1) * self.sw - w / 2
        ya, yb = self.y0 + w / 2, self.y0 + self.sh - w / 2
        g("; stripe T%d layer %d" % (tool, layer + 1))
        g("G0 X%.3f Y%.3f F30000" % (xa, ya))
        g("G1 Z%.2f F600" % z)
        g("G1 E.8 F1800")
        g("G1 F%d" % speed)
        # one perimeter
        x, y = xa, ya
        for nx, ny in ((xb, ya), (xb, yb), (xa, yb), (xa, ya)):
            ln = math.hypot(nx - x, ny - y)
            e = e_for(ln, w, self.lh)
            g("G1 X%.3f Y%.3f E%.5f" % (nx, ny, e))
            self.used[tool] += e
            x, y = nx, ny
        # zig-zag infill, inset one line width; Y lines on odd layers, X on even
        ia, ib = xa + w * 0.85, xb - w * 0.85
        ja, jb = ya + w * 0.85, yb - w * 0.85
        g("G0 X%.3f Y%.3f" % (ia, ja))
        x, y = ia, ja
        if layer % 2 == 0:
            n = int((ib - ia) / w) + 1
            for i in range(n):
                cx = min(ia + i * w, ib)
                ty = jb if i % 2 == 0 else ja
                if i:
                    g("G1 X%.3f Y%.3f E%.5f" % (cx, y, e_for(abs(cx - x), w, self.lh)))
                    self.used[tool] += e_for(abs(cx - x), w, self.lh)
                    x = cx
                e = e_for(abs(ty - y), w, self.lh)
                g("G1 X%.3f Y%.3f E%.5f" % (x, ty, e))
                self.used[tool] += e
                y = ty
        else:
            n = int((jb - ja) / w) + 1
            for i in range(n):
                cy = min(ja + i * w, jb)
                tx = ib if i % 2 == 0 else ia
                if i:
                    g("G1 X%.3f Y%.3f E%.5f" % (x, cy, e_for(abs(cy - y), w, self.lh)))
                    self.used[tool] += e_for(abs(cy - y), w, self.lh)
                    y = cy
                e = e_for(abs(tx - x), w, self.lh)
                g("G1 X%.3f Y%.3f E%.5f" % (tx, y, e))
                self.used[tool] += e
                x = tx
        g("G1 E-.8 F1800")
        g("G1 Z%.2f F30000" % (z + 0.4))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("template")
    ap.add_argument("out")
    ap.add_argument("--layers", type=int, default=2)
    ap.add_argument("--flush", type=float, default=40.)
    ap.add_argument("--lane4-first", default="T4",
                    help="slot loaded on lane 4 now (saves one swap)")
    a = ap.parse_args()

    lines = open(a.template, encoding="utf-8", errors="ignore").read().split("\n")
    first_layer = next(i for i, l in enumerate(lines) if l.startswith(";LAYER_CHANGE"))
    end_i = max(i for i, l in enumerate(lines) if l.startswith("; filament end gcode"))
    # the end block starts at the ';TYPE:Custom' just before the last filament end
    while not lines[end_i].startswith(";TYPE:Custom"):
        end_i -= 1
    exec_end = next(i for i, l in enumerate(lines) if l.startswith("; EXECUTABLE_BLOCK_END"))
    footer_start = next(i for i, l in enumerate(lines) if l.startswith("; filament used [mm]"))

    sw, sh, lh = 10., 60., 0.2
    cx, cy = 124., 130.
    x0, y0 = cx - 3.5 * sw, cy - sh / 2
    zmax = lh * a.layers

    # ---- preamble: stock start, first tool forced to T0
    pre, seen_tool = [], False
    for l in lines[:first_layer]:
        if l.startswith("EXCLUDE_OBJECT_DEFINE"):
            l = ("EXCLUDE_OBJECT_DEFINE NAME=SevenColourTest CENTER=%.0f,%.0f "
                 "POLYGON=[[%.1f,%.1f],[%.1f,%.1f],[%.1f,%.1f],[%.1f,%.1f]]"
                 % (cx, cy, x0, y0, x0 + 7 * sw, y0, x0 + 7 * sw, y0 + sh, x0, y0 + sh))
        elif not seen_tool and re.match(r"^T\d+\s*$", l):
            l, seen_tool = "T0", True
        elif l.startswith("; total layer number:"):
            l = "; total layer number: %d" % a.layers
        elif l.startswith("; max_z_height:"):
            l = "; max_z_height: %.2f" % zmax
        elif l.startswith("; generated by"):
            l += " | body: i8-7c tools/make_7c_test.py (7-colour test)"
        elif re.match(r"^; (MINX|MINY|MAXX|MAXY|MAXZ) = ", l):
            k = l[2:6]
            v = {"MINX": x0, "MINY": y0, "MAXX": x0 + 7 * sw,
                 "MAXY": y0 + sh, "MAXZ": zmax}[k]
            l = "; %s = %.2f" % (k, v)
        elif l.startswith("; OBJECTS_BOUNDING"):
            l = "; OBJECTS_BOUNDING = %.2f,%.2f,0.00,%.2f,%.2f,%.2f" % (
                x0, y0, x0 + 7 * sw, y0 + sh, zmax)
        pre.append(l)
    assert seen_tool, "template has no first tool command"

    # ---- body
    gen = Gen(x0, y0, sw, sh, lh, a.flush)
    lane4 = ["T3", "T4", "T5", "T6"]
    k = lane4.index(a.lane4_first)
    lane4_order = [int(t[1]) for t in lane4[k:] + lane4[:k]]
    cur = 0
    gen.g("M73 P0")
    for layer in range(a.layers):
        z = lh * (layer + 1)
        order = [0, 1, 2] + lane4_order
        if layer % 2:
            order = order[::-1]
        gen.g(";LAYER_CHANGE")
        gen.g(";Z:%.2f" % z)
        gen.g(";HEIGHT:%.2f" % lh)
        gen.g("G92 E0")
        gen.g("M106 S%d" % (0 if layer == 0 else 180))
        gen.g("EXCLUDE_OBJECT_START NAME=SevenColourTest")
        for t in order:
            if t != cur:
                gen.tool_change(t, z)
                gen.g("M106 S%d" % (0 if layer == 0 else 180))
                cur = t
            gen.stripe(t, layer, z)
        gen.g("EXCLUDE_OBJECT_END NAME=SevenColourTest")
        gen.g("M73 P%d" % int(100 * (layer + 1) / a.layers))
        lane4_order = lane4_order  # same set each layer; reversal handles order

    # ---- end + footer
    end = lines[end_i:exec_end + 1]
    footer = []
    mm = gen.used
    for l in lines[footer_start:]:
        if l.startswith("; filament used [mm]"):
            l = "; filament used [mm] = " + ", ".join("%.2f" % v for v in mm)
        elif l.startswith("; filament used [cm3]"):
            l = "; filament used [cm3] = " + ", ".join("%.2f" % (v * FIL_AREA / 1000) for v in mm)
        elif l.startswith("; filament used [g]"):
            l = "; filament used [g] = " + ", ".join("%.2f" % (v * FIL_AREA / 1000 * 1.24) for v in mm)
        elif l.startswith("; total filament used [g]"):
            l = "; total filament used [g] = %.2f" % (sum(mm) * FIL_AREA / 1000 * 1.24)
        elif l.startswith("; total layers count"):
            l = "; total layers count = %d" % a.layers
        elif l.startswith("; filament_colour ="):
            l = "; filament_colour = " + ";".join(COLOURS)
        elif l.startswith("; filament_type ="):
            l = "; filament_type = " + ";".join(["PLA"] * 7)
        footer.append(l)

    with open(a.out, "w") as f:
        f.write("\n".join(pre + gen.out + [""] + end + [""] + footer) + "\n")
    changes = sum(1 for l in gen.out if re.match(r"^T\d$", l))
    print("wrote %s: %d layers, %d tool changes" % (a.out, a.layers, changes))


if __name__ == "__main__":
    main()
