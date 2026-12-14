"""AYVID logo geometry: one source of truth for SVG and PNG output.
Units: cap height H=100, y grows downward."""

import math

from PIL import Image, ImageDraw

H = 100.0
S = 17.0  # stroke weight
INK = "#0A0A0A"
IVORY = "#F5F7FB"
GOLD = "#2F69FF"  # the point: cobalt (name kept for history)
CREAM = "#F7FAFC"
INKTXT = "#0A0A0A"


def para(xt0, xt1, yt, xb0, xb1, yb):
    return [(xt0, yt), (xt1, yt), (xb1, yb), (xb0, yb)]


def hw(dx, dy, s=S):
    """horizontal width giving perpendicular thickness s for a leg spanning dx, dy"""
    ang = math.atan2(abs(dy), abs(dx))
    return s / math.sin(ang)


def glyph_A(x, W=86, apex_dx=0.0, s=None, yt=0.64, fill=0.58):
    """Λ with a gold point at crossbar height. The point fills `fill` of the
    counter's width there, leaving equal clear space either side.
    Returns (polys, holes, width, dot_center, dot_r)"""
    s = s or S
    cx = x + W / 2 + apex_dx
    w = hw(W / 2, H, s)
    left = para(cx - w / 2, cx + w / 2, 0, x, x + w, H)
    right = para(cx - w / 2, cx + w / 2, 0, x + W - w, x + W, H)
    li = (cx + w / 2) + ((x + w) - (cx + w / 2)) * yt
    ri = (cx - w / 2) + ((x + W - w) - (cx - w / 2)) * yt
    r = (ri - li) * fill / 2
    return [left, right], [], W, ((li + ri) / 2, yt * H), r


def glyph_V(x, W=84):
    cx = x + W / 2
    w = hw(W / 2, H)
    l = para(x, x + w, 0, cx - w / 2, cx + w / 2, H)
    r = para(x + W - w, x + W, 0, cx - w / 2, cx + w / 2, H)
    return [l, r], [], W


def glyph_Y(x, W=84, j=0.50):
    cx = x + W / 2
    yj = H * j
    w = hw(W / 2, yj, S * 0.98)
    l = para(x, x + w, 0, cx - S / 2, cx + S / 2, yj)
    r = para(x + W - w, x + W, 0, cx - S / 2, cx + S / 2, yj)
    stem = [(cx - S / 2, yj - 1), (cx + S / 2, yj - 1), (cx + S / 2, H), (cx - S / 2, H)]
    return [l, r, stem], [], W


def glyph_I(x):
    return [[(x, 0), (x + S, 0), (x + S, H), (x, H)]], [], S


def arc(cx, cy, r, a0, a1, n=48):
    return [
        (cx + r * math.cos(a0 + (a1 - a0) * i / n), cy + r * math.sin(a0 + (a1 - a0) * i / n))
        for i in range(n + 1)
    ]


def glyph_D(x, W=80):
    R = H / 2
    ccx = x + W - R
    outer = [(x, 0)] + arc(ccx, R, R, -math.pi / 2, math.pi / 2) + [(x, H)]
    ri = R - S * 1.04
    inner = [(x + S, S)] + arc(ccx, R, ri, -math.pi / 2, math.pi / 2) + [(x + S, H - S)]
    return [outer], [inner], W


def wordmark(gap=15):
    """returns list of (polys, holes, color_key), dot, total width"""
    items = []
    x = 0
    pa, ha, wa, dot, cw = glyph_A(x)
    items.append((pa, ha))
    x += wa + gap * 0.55
    p, h, w = glyph_Y(x)
    items.append((p, h))
    x += w + gap * 0.55
    p, h, w = glyph_V(x)
    items.append((p, h))
    x += w + gap * 1.0
    p, h, w = glyph_I(x)
    items.append((p, h))
    x += w + gap * 1.05
    p, h, w = glyph_D(x)
    items.append((p, h))
    x += w
    return items, dot, cw, x


# ---------- SVG ----------
def pstr(poly, tx=0, ty=0, sc=1):
    return "M" + " L".join(f"{(px * sc + tx):.2f} {(py * sc + ty):.2f}" for px, py in poly) + " Z"


def svg_paths(items, color, tx=0, ty=0, sc=1):
    out = []
    for polys, holes in items:
        if holes:
            d = " ".join(pstr(p, tx, ty, sc) for p in polys + holes)
            out.append(f'<path fill="{color}" fill-rule="evenodd" d="{d}"/>')
        else:
            for p in polys:
                out.append(f'<path fill="{color}" d="{pstr(p, tx, ty, sc)}"/>')
    return "\n  ".join(out)


def svg_dot(dot, r, color, tx=0, ty=0, sc=1):
    return f'<circle cx="{dot[0] * sc + tx:.2f}" cy="{dot[1] * sc + ty:.2f}" r="{r * sc:.2f}" fill="{color}"/>'


# ---------- PNG via supersampled masks ----------
def raster(img, items, color, tx, ty, sc, ss=4):
    W, Hh = img.size
    m = Image.new("L", (W * ss, Hh * ss), 0)
    d = ImageDraw.Draw(m)
    for polys, holes in items:
        for p in polys:
            d.polygon([((px * sc + tx) * ss, (py * sc + ty) * ss) for px, py in p], fill=255)
        for p in holes:
            d.polygon([((px * sc + tx) * ss, (py * sc + ty) * ss) for px, py in p], fill=0)
    m = m.resize((W, Hh), Image.LANCZOS)
    layer = Image.new("RGBA", img.size, color)
    img.paste(layer, (0, 0), m)


def raster_circle(img, c, r, color, ss=4):
    W, Hh = img.size
    m = Image.new("L", (W * ss, Hh * ss), 0)
    d = ImageDraw.Draw(m)
    d.ellipse([(c[0] - r) * ss, (c[1] - r) * ss, (c[0] + r) * ss, (c[1] + r) * ss], fill=255)
    m = m.resize((W, Hh), Image.LANCZOS)
    img.paste(Image.new("RGBA", img.size, color), (0, 0), m)


def raster_rrect(img, box, rad, color, ss=4):
    W, Hh = img.size
    m = Image.new("L", (W * ss, Hh * ss), 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle([v * ss for v in box], radius=rad * ss, fill=255)
    m = m.resize((W, Hh), Image.LANCZOS)
    img.paste(Image.new("RGBA", img.size, color), (0, 0), m)
