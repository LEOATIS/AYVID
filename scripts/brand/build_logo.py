"""Builds every AYVID logo file in frontend/public/brand from one source.

The mark is a sweeping A: a tall blade with a bright fold, and a smaller blade
for the right foot, in the site's cobalt blues. The name is set in Montserrat
Bold and converted to outlines, so the SVGs need no fonts.

    pip install cairosvg fonttools pillow
    python scripts/brand/build_logo.py --font path/to/Montserrat[wght].ttf
"""
import argparse
import io
import os

import cairosvg
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer
from PIL import Image

OUT = os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "public", "brand")
NAVY, INK, PAPER = "#020820", "#0A0A0A", "#F5F7FB"
TAGLINE = "EVIDENCE-FIRST FINANCIAL RESEARCH"

# ---- the mark (512 grid)
LEFT = "M 60,406 C 120,300 200,160 263,64 C 250,150 236,240 221,312 C 170,350 112,384 60,406 Z"
FOLD = "M 263,64 C 322,108 352,170 332,222 C 314,264 268,298 221,312 C 236,240 250,150 263,64 Z"
WING = "M 246,336 C 300,298 362,262 402,280 C 432,298 450,360 460,410 C 420,362 340,330 246,336 Z"
WING_SHADE = "M 246,336 C 340,330 420,362 460,410 C 456,390 451,372 446,356 C 400,328 320,318 246,336 Z"
# tight box around the drawing, used when the mark sits beside text
MARK_BOX = (56, 60, 408, 354)


def mark(uid, mono=None):
    if mono:
        # a hairline stroke in the same colour hides the seam between the blades
        st = f'stroke="{mono}" stroke-width="1.5" stroke-linejoin="round"'
        return (f'<path d="{LEFT}" fill="{mono}" {st}/><path d="{FOLD}" fill="{mono}" {st}/>'
                f'<path d="{WING}" fill="{mono}"/>')
    return (f'<defs>'
            f'<linearGradient id="l{uid}" x1="60" y1="406" x2="263" y2="64" gradientUnits="userSpaceOnUse">'
            f'<stop offset="0" stop-color="#0E2AC5"/><stop offset="1" stop-color="#2F69FF"/></linearGradient>'
            f'<linearGradient id="d{uid}" x1="221" y1="312" x2="300" y2="80" gradientUnits="userSpaceOnUse">'
            f'<stop offset="0" stop-color="#3D6BFF"/><stop offset="1" stop-color="#A9BCFF"/></linearGradient>'
            f'<linearGradient id="w{uid}" x1="300" y1="400" x2="390" y2="270" gradientUnits="userSpaceOnUse">'
            f'<stop offset="0" stop-color="#0E2AC5"/><stop offset="1" stop-color="#7393FF"/></linearGradient>'
            f'</defs>'
            f'<path d="{LEFT}" fill="url(#l{uid})"/><path d="{FOLD}" fill="url(#d{uid})"/>'
            f'<path d="{WING}" fill="url(#w{uid})"/><path d="{WING_SHADE}" fill="#081C8F" fill-opacity="0.5"/>')


# ---- outlined text
class Text:
    def __init__(self, font_path):
        self.path = font_path
        self.cache = {}

    def font(self, wght):
        if wght not in self.cache:
            f = TTFont(self.path)
            self.cache[wght] = instancer.instantiateVariableFont(f, {"wght": wght}) if "fvar" in f else f
        return self.cache[wght]

    def path_d(self, text, size, wght=700, tracking=0.0):
        f = self.font(wght)
        gs, cmap, upm = f.getGlyphSet(), f.getBestCmap(), f["head"].unitsPerEm
        s = size / upm
        pen, x = SVGPathPen(gs), 0.0
        for ch in text:
            g = cmap[ord(ch)]
            gs[g].draw(TransformPen(pen, (s, 0, 0, -s, x, 0)))
            x += gs[g].width * s + tracking
        return pen.getCommands(), x - tracking


def svg(w, h, body, vb=None, bg=None, rx=0):
    b = f'<rect width="{w}" height="{h}" rx="{rx}" fill="{bg}"/>' if bg else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vb or f"0 0 {w} {h}"}" '
            f'role="img" aria-label="AYVID"><title>AYVID</title>{b}{body}</svg>\n')


def nest(inner, x, y, w, h, box="0 0 512 512"):
    return f'<svg x="{x}" y="{y}" width="{w}" height="{h}" viewBox="{box}">{inner}</svg>'


def write(name, data):
    with open(os.path.join(OUT, name), "w") as f:
        f.write(data)


def png(svg_text, name, w, h=None):
    cairosvg.svg2png(bytestring=svg_text.encode(), write_to=os.path.join(OUT, name),
                     output_width=w, output_height=h or w)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--font", required=True, help="Montserrat variable or Bold TTF")
    T = Text(ap.parse_args().font)
    bx, by, bw, bh = MARK_BOX
    box = f"{bx} {by} {bw} {bh}"

    # symbol on its own (tight box, transparent)
    def sym(uid, mono=None):
        return svg(bw, bh, mark(uid, mono), vb=box)

    write("ayvid-symbol.svg", sym("s"))
    write("mark-light.svg", sym("ml"))
    write("mark-dark.svg", sym("md"))

    # app icon / favicon: the mark on a navy rounded square
    def icon(uid):
        return svg(512, 512, nest(mark(uid), 46, 52, 420, 420, box), bg=NAVY, rx=112)
    write("favicon.svg", icon("f"))
    write("ayvid-favicon.svg", icon("af"))
    png(icon("p1"), "favicon-32.png", 32)
    png(icon("p2"), "apple-touch-icon.png", 180)
    png(icon("p3"), "icon-192.png", 192)
    png(icon("p4"), "icon-512.png", 512)

    # horizontal lockup: mark + AYVID (nav, footer, README)
    name_d, name_w = T.path_d("AYVID", 120, 700, 4)
    mh = 150
    mw = mh * bw / bh
    gap = 34
    W, H = mw + gap + name_w, mh

    def horizontal(uid, text_fill, mono=None):
        body = nest(mark(uid, mono), 0, 0, mw, mh, box)
        body += f'<path transform="translate({mw + gap:.1f},{(mh + 86) / 2:.1f})" d="{name_d}" fill="{text_fill}"/>'
        return svg(f"{W:.0f}", f"{H:.0f}", body, vb=f"0 0 {W:.1f} {H:.1f}")
    write("wordmark-horizontal-light.svg", horizontal("hl", INK))
    write("wordmark-horizontal-dark.svg", horizontal("hd", PAPER))
    write("ayvid-logo-primary-horizontal.svg", horizontal("hp", INK))
    write("ayvid-wordmark.svg", horizontal("hw", INK))
    write("ayvid-logo-black.svg", horizontal("hb", INK, mono=INK))
    write("ayvid-logo-white.svg", horizontal("hwh", "#FFFFFF", mono="#FFFFFF"))

    # stacked lockup: mark over AYVID
    sname_d, sname_w = T.path_d("AYVID", 80, 700, 3)
    smh = 180
    smw = smh * bw / bh
    SW = max(smw, sname_w) + 20
    SH = smh + 24 + 58 + 10

    def stacked(uid, text_fill):
        body = nest(mark(uid), (SW - smw) / 2, 0, smw, smh, box)
        body += f'<path transform="translate({(SW - sname_w) / 2:.1f},{smh + 24 + 58:.1f})" d="{sname_d}" fill="{text_fill}"/>'
        return svg(f"{SW:.0f}", f"{SH:.0f}", body, vb=f"0 0 {SW:.1f} {SH:.1f}")
    write("wordmark-stacked-light.svg", stacked("sl", INK))
    write("wordmark-stacked-dark.svg", stacked("sd", PAPER))

    # social share image 1200x630
    od, ow = T.path_d("AYVID", 150, 700, 6)
    td, tw = T.path_d(TAGLINE, 30, 500, 7)
    omh = 250
    omw = omh * bw / bh
    og = (f'<defs><radialGradient id="ogbg" cx="0.5" cy="0.35" r="0.8"><stop offset="0" stop-color="#0E2AC5"/>'
          f'<stop offset="1" stop-color="{NAVY}"/></radialGradient></defs>'
          f'<rect width="1200" height="630" fill="url(#ogbg)"/>'
          + nest(mark("og"), (1200 - omw) / 2, 70, omw, omh, box)
          + f'<path transform="translate({(1200 - ow) / 2:.1f},462)" d="{od}" fill="{PAPER}"/>'
          + f'<path transform="translate({(1200 - tw) / 2:.1f},540)" d="{td}" fill="#8AA4FF"/>')
    og_svg = svg(1200, 630, og)
    buf = io.BytesIO(cairosvg.svg2png(bytestring=og_svg.encode(), output_width=1200, output_height=630))
    Image.open(buf).convert("RGB").save(os.path.join(OUT, "og-image.png"), optimize=True)
    print("brand files written to", os.path.abspath(OUT))


if __name__ == "__main__":
    main()
