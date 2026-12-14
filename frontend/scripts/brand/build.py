"""Builds every AYVID brand file in frontend/public/brand from geo.py.

    python3 frontend/scripts/brand/build.py [path/to/InterDisplay-SemiBold.otf]

Needs Pillow. The font is only used for the share image's headline."""

import os
import sys

from geo import (
    GOLD,
    INK,
    INKTXT,
    IVORY,
    H,
    S,
    glyph_A,
    raster,
    raster_circle,
    raster_rrect,
    svg_dot,
    svg_paths,
    wordmark,
)
from PIL import Image, ImageDraw, ImageFont

OUT = os.path.join(os.path.dirname(__file__), "..", "..", "public", "brand")
os.makedirs(OUT, exist_ok=True)
FONT = (
    sys.argv[1]
    if len(sys.argv) > 1
    else "/usr/share/fonts/opentype/inter/InterDisplay-SemiBold.otf"
)
FONT_R = FONT.replace("SemiBold", "Regular")


def write(name, s):
    open(os.path.join(OUT, name), "w").write(s.strip() + "\n")


# ---------------- wordmark ----------------
items, dot, dr, TW = wordmark()
# Clear space: the letters fill two thirds of the file's height, so the
# wordmark sits at the same optical size as the old lockup wherever the
# <Wordmark height={...}> component is used.
PX, PY = 4, 25


def wordmark_svg(color, title):
    vb_w = TW + PX * 2
    vb_h = H + PY * 2
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb_w:.0f} {vb_h:.0f}" role="img" aria-label="AYVID">
  <title>{title}</title>
  {svg_paths(items, color, PX, PY)}
  {svg_dot(dot, dr, GOLD, PX, PY)}
</svg>"""


write("wordmark-horizontal-light.svg", wordmark_svg(INKTXT, "AYVID"))
write("wordmark-horizontal-dark.svg", wordmark_svg(IVORY, "AYVID"))
write("ayvid-wordmark.svg", wordmark_svg(INKTXT, "AYVID"))
write("ayvid-logo-primary-horizontal.svg", wordmark_svg(INKTXT, "AYVID"))
write("ayvid-logo-black.svg", wordmark_svg("#000000", "AYVID"))
write("ayvid-logo-white.svg", wordmark_svg("#FFFFFF", "AYVID"))


# ---------------- symbol (the A with its cobalt point) ----------------
def symbol(s=S * 1.3, W=100, yt=0.64, fill=0.62):
    return glyph_A(0, W=W, s=s, yt=yt, fill=fill)


def symbol_svg(color):
    pa, ha, wa, d, r = symbol()
    m = 12
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="{-m} {-m} {wa + 2 * m:.0f} {H + 2 * m:.0f}" role="img" aria-label="AYVID">
  <title>AYVID</title>
  {svg_paths([(pa, ha)], color, 0, 0)}
  {svg_dot(d, r, GOLD)}
</svg>'''


write("ayvid-symbol.svg", symbol_svg(INKTXT))
write("mark-light.svg", symbol_svg(INKTXT))
write("mark-dark.svg", symbol_svg(IVORY))


# ---------------- app tile (favicon / app icon) ----------------
def tile_geometry(size, small=False):
    kw = (
        dict(s=S * 1.56, W=112, yt=0.68, fill=0.7)
        if small
        else dict(s=S * 1.3, W=100, yt=0.64, fill=0.66)
    )
    pa, ha, wa, d, r = glyph_A(0, **kw)
    k = 0.62 if small else 0.54
    sc = size * k / H
    ox = (size - wa * sc) / 2
    oy = (size - H * sc) / 2
    return pa, ha, d, r, sc, ox, oy


def tile_svg(small=False):
    size = 96
    pa, ha, d, r, sc, ox, oy = tile_geometry(size, small)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" role="img" aria-label="AYVID">
  <title>AYVID</title>
  <rect width="{size}" height="{size}" rx="{size * 0.225:.1f}" fill="{INK}"/>
  {svg_paths([(pa, ha)], IVORY, ox, oy, sc)}
  {svg_dot(d, r, GOLD, ox, oy, sc)}
</svg>'''


write("favicon.svg", tile_svg(small=True))
write("ayvid-favicon.svg", tile_svg(small=True))


def tile_png(size, rounded=True, small=False):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    if rounded:
        raster_rrect(img, (0, 0, size, size), size * 0.225, INK)
    else:
        img.paste(Image.new("RGBA", (size, size), INK))
    pa, ha, d, r, sc, ox, oy = tile_geometry(size, small)
    raster(img, [(pa, ha)], IVORY, ox, oy, sc)
    raster_circle(img, (d[0] * sc + ox, d[1] * sc + oy), r * sc, GOLD)
    return img


# iOS rounds the corners itself, so the apple icon is a full square.
tile_png(180, rounded=False).save(os.path.join(OUT, "apple-touch-icon.png"))
tile_png(192).save(os.path.join(OUT, "icon-192.png"))
tile_png(512).save(os.path.join(OUT, "icon-512.png"))
tile_png(32, small=True).save(os.path.join(OUT, "favicon-32.png"))


# ---------------- stacked lockup ----------------
def stacked_svg(color):
    size = 96
    pa, ha, d, r, sc, ox, oy = tile_geometry(size)
    ws = 0.36
    gap = 26
    w = max(size, TW * ws)
    x0 = (w - TW * ws) / 2
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {size + gap + H * ws:.0f}" role="img" aria-label="AYVID">
  <title>AYVID</title>
  <rect x="{(w - size) / 2:.1f}" width="{size}" height="{size}" rx="{size * 0.225:.1f}" fill="{INK}"/>
  {svg_paths([(pa, ha)], IVORY, ox + (w - size) / 2, oy, sc)}
  {svg_dot(d, r, GOLD, ox + (w - size) / 2, oy, sc)}
  {svg_paths(items, color, x0, size + gap, ws)}
  {svg_dot(dot, dr, GOLD, x0, size + gap, ws)}
</svg>'''


write("wordmark-stacked-dark.svg", stacked_svg(IVORY))
write("wordmark-stacked-light.svg", stacked_svg(INKTXT))


# ---------------- share image (1200x630 PNG) ----------------
def og():
    W_, H_ = 1200, 630
    img = Image.new("RGBA", (W_, H_), INK)
    sc = 1.15
    tx = 96
    ty = 150
    raster(img, items, IVORY, tx, ty, sc)
    raster_circle(img, (dot[0] * sc + tx, dot[1] * sc + ty), dr * sc, GOLD)
    d = ImageDraw.Draw(img)
    f1 = ImageFont.truetype(FONT, 50)
    f2 = ImageFont.truetype(FONT_R, 26)
    d.text((tx, 345), "Evidence-first financial research.", font=f1, fill=IVORY)
    d.text(
        (tx, 412),
        "Every claim cited to a filing or a deterministic calculation.",
        font=f2,
        fill="#A0A7B8",
    )
    d.rectangle([tx, 520, tx + 56, 523], fill=GOLD)
    d.text((tx, 540), "ayvid.ai", font=f2, fill="#A0A7B8")
    img.convert("RGB").save(os.path.join(OUT, "og-image.png"), optimize=True)


og()
print("brand files written to", os.path.abspath(OUT))
