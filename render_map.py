"""Render a US Numbered Highway (or Interstate) grid map (PNG) over OpenFreeMap's Positron style.

Usage:
  .venv/bin/python render_map.py [output.png] [--network US|I] [--width 3840] [--ui 1.3] ...

--width  output image width in pixels (height follows from the map extent)
--ui     extra multiplier for shields, lines, text and the legend (default 1.3: big enough
         to read a 4K image shown full-screen on a 1440p monitor)

All symbol sizes below are "design pixels" for a 3840px-wide image; they scale with
--width so the map looks the same at any size, and with --ui on top of that.
Route data: data/routes (extract_routes.py), with gap repairs from bridge_gaps.py.
"""
import argparse, json, math, os, pathlib, re, subprocess, time
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
import freetype
import matplotlib
matplotlib.use("Agg")
matplotlib.rcParams.update({"text.hinting": "native", "text.hinting_factor": 1})
import matplotlib.pyplot as plt
from matplotlib.path import Path
from matplotlib.patches import PathPatch, FancyBboxPatch, FancyArrowPatch
from shapely.geometry import LineString, MultiLineString
from shapely.ops import unary_union, linemerge

from matplotlib.font_manager import FontProperties
from matplotlib.textpath import TextPath
from matplotlib.transforms import Affine2D
import geo
from geo import W, H, WEST, NORTH, WORLD, DATA, load_route, parts

HERE = pathlib.Path(__file__).parent
# Overpass (SIL OFL), a free typeface modeled on the "Highway Gothic" lettering of US road signs
SIGN_FONT = FontProperties(fname=str(HERE / "fonts" / "Overpass-Bold.ttf"))

# ---- styling (design px at 3840 wide) -----------------------------------------
# East-west / north-south colors, then their pale versions for secondary and other routes.
# Interstates take the red and blue of their shield. US route shields are plain black and white,
# so they get brown (the color of "Historic US Route" signs) and amber, to set the two apart.
COLORS = {
    "US": ("#6e3b1a", "#d08c00", "#b48a6c", "#e8c070"),   # brown / amber
    "I": ("#b3261e", "#1f4e9c", "#d98a80", "#86a3d1"),    # brick red / deep blue
}
EW_COLOR, NS_COLOR, EW_SECOND, NS_SECOND = COLORS["US"]   # set per network in main()
OTHER_W, OTHER_ALPHA = 1.2, 0.75             # all other US routes (--other-routes)
CONTEXT_COLOR, CONTEXT_W = "#a9a9a9", 1.8    # --other-network: the other network as plain gray lines
LINE_W = {True: 3.6, False: 2.4}           # primary / secondary route line width
CASING = 2.0                                # white outline added around route lines
SHIELD_H = 32                               # primary shield height (square sign, like the real 24"x24")
SHIELD_W = {1: 32, 2: 32, 3: 40}            # by number of digits (3-digit signs are 30"x24")
DIGIT_CONDENSE = 0.95                       # horizontal squeeze of shield numerals
SECONDARY_SHIELD = 0.82                     # secondary shields are this much smaller
SPACING = 250                               # design px between shields of one route
AVOID_OTHER_ROUTES = 45                     # keep shields this far (design px) from other routes' lines
# Per-network text and route choices. Legend route lists run left-to-right / top-to-bottom, and the
# legend arrows follow their order: US numbers grow westward and southward, Interstates the opposite.
NET_STYLE = {
    "US": dict(title="US Numbered Highways", subtitle="The original grid as signed today",
               legend_ns=(101, 71, 41, 11, 1), legend_ew=(10, 40, 70, 90),
               info_subtitle="Key routes of the original grid", info_routes=[20, 40, 60, 90, 1, 11, 41, 61, 81, 101],
               info_ns=(101, 81, 41, 11, 1), info_ew=(20, 40, 60, 90), others="Other US routes", context="Interstates, for context",
               note="Only key routes are highlighted. Other numbers usually fit between their neighbors, "
                    "e.g. US\u00a036 runs between US\u00a030 and US\u00a040."),
    "I": dict(title="Interstate Highways", subtitle="The grid of 0s and 5s",
              legend_ns=(5, 25, 55, 75, 95), legend_ew=(90, 70, 40, 10),
              info_subtitle="Key routes of the grid", info_routes=[10, 40, 70, 90, 5, 25, 35, 55, 75, 95],
              info_ns=(5, 25, 55, 75, 95), info_ew=(90, 70, 40, 10), others="Other Interstates", context="US routes, for context",
              note="Only key routes are highlighted. Other numbers usually fit between their neighbors, "
                   "e.g. I\u201164 runs between I\u201140 and I\u201170."),
}
NET, PRIMARY, SECONDARY = "US", [], []      # set by main()
TITLE_SCALE_INFO = 0.8                      # infographic: title panel relative to map symbols
LEGEND_SCALE_INFO = 0.62                    # infographic: legend panel (kept compact, clear of Florida)
LABEL_PR = 1.3                              # basemap label size (MapLibre pixel ratio at 3840)


def is_ew(ref):
    return ref % 2 == 0


# ---- basemap -------------------------------------------------------------------
FONTS = HERE / "fonts"
LABEL_FONTS = {"normal": FONTS / "NotoSans-Regular.ttf", "medium": FONTS / "NotoSans-Medium.ttf",
               "bold": FONTS / "NotoSans-Bold.ttf"}
# Our own label colors (text, halo): darker than Positron's for contrast at small sizes.
LABEL_COLORS = {"water_name_point_label": "#3f5487", "label_state": "#555555"}
LABEL_TEXT = "#1a1a1a"
MIN_TEXT_PX = 9                             # panel text never drops below this (small outputs, e.g. 1080p)
LABEL_BASELINE = 0.28        # bottom-anchored labels: baseline this many em above the anchor


def disc(diameter, ss=8):
    """Anti-aliased disc mask centered on the middle of a pixel: (L image, offset from that pixel)."""
    n = 2 * math.ceil(diameter / 2 + 0.5) + 1                 # odd size, so the center is a pixel center
    big = Image.new("L", (n * ss, n * ss))
    c, r = n * ss / 2, diameter * ss / 2
    ImageDraw.Draw(big).ellipse((c - r, c - r, c + r, c + r), fill=255)
    return big.reduce(ss), n // 2


class HintedFont:
    """Text through FreeType's auto-hinter (freetype-py). Noto Sans' own hinting only snaps heights,
    so at 15 px a stem is ~1.6 px wide and always smears over two pixel columns; the auto-hinter in
    normal mode also fits stem widths and positions to whole pixels. Glyphs are placed at whole-pixel
    hinted advances, so every letter starts on the grid."""
    FLAGS = freetype.FT_LOAD_RENDER | freetype.FT_LOAD_FORCE_AUTOHINT | freetype.FT_LOAD_TARGET_NORMAL

    def __init__(self, path, size):
        self.face = freetype.Face(str(path))
        self.face.set_pixel_sizes(0, size)
        m = self.face.size
        self.asc, self.desc = (m.ascender + 32) >> 6, (-m.descender + 32) >> 6
        self.glyphs = {}

    def glyph(self, ch):
        if ch not in self.glyphs:
            self.face.load_char(ch, self.FLAGS)
            g = self.face.glyph; b = g.bitmap
            bmp = (np.array(b.buffer, np.uint8).reshape(b.rows, b.pitch)[:, :b.width] if b.rows
                   else np.zeros((0, 0), np.uint8))
            self.glyphs[ch] = (bmp, g.bitmap_left, g.bitmap_top, (g.advance.x + 32) >> 6)
        return self.glyphs[ch]

    def getlength(self, text):
        return sum(self.glyph(ch)[3] for ch in text)

    def getmetrics(self):
        return self.asc, self.desc

    def mask(self, text):
        """(L image of the text, its offset from the pen origin on the baseline)."""
        placed, pen = [], 0
        for ch in text:
            bmp, left, top, adv = self.glyph(ch)
            if bmp.size:
                placed.append((bmp, pen + left, -top))
            pen += adv
        if not placed:
            return None, 0, 0
        x0 = min(x for _, x, _ in placed); y0 = min(y for _, _, y in placed)
        x1 = max(x + b.shape[1] for b, x, _ in placed); y1 = max(y + b.shape[0] for b, _, y in placed)
        out = np.zeros((y1 - y0, x1 - x0), np.uint8)
        for b, x, y in placed:
            sl = out[y - y0:y - y0 + b.shape[0], x - x0:x - x0 + b.shape[1]]
            np.maximum(sl, b, out=sl)
        return Image.fromarray(out, "L"), x0, y0


def label_font(weight, size_px, _cache={}):
    key = (weight, size_px)
    if key not in _cache:
        _cache[key] = HintedFont(LABEL_FONTS[weight], size_px)
    return _cache[key]


def text_origin(font, text, x, y, ha="center", va="baseline"):
    """Whole-pixel (left, baseline) for text aligned at (x, y): centering a text of odd width would
    otherwise start it half a pixel off the grid."""
    width = font.getlength(text)
    left = round(x - {"left": 0, "center": width / 2, "right": width}[ha])
    asc, desc = font.getmetrics()
    base = round(y + {"baseline": 0, "top": asc, "center": (asc - desc) / 2}[va])
    return left, base


def halo_of(mask, stroke):
    """The text mask grown by a round brush of radius `stroke` px (a padded copy), and its offset."""
    a = np.pad(np.asarray(mask, np.uint8), stroke)
    out = a.copy()
    r = stroke + 0.5
    for dy in range(-stroke, stroke + 1):
        for dx in range(-stroke, stroke + 1):
            d = math.hypot(dx, dy)
            if d == 0 or d > r:
                continue
            w = min(1.0, r - d)                      # soften the rim of the brush
            shifted = np.roll(np.roll(a, dy, 0), dx, 1)
            np.maximum(out, (shifted * w).astype(np.uint8), out=out)
    out = np.minimum(out.astype(np.int32) * 2, 255).astype(np.uint8)   # opaque core, soft outer rim
    # fill enclosed holes (the insides of O, e, a...) so a route can't show through a letter
    solid = Image.fromarray(np.pad((out >= 250).astype(np.uint8) * 255, 1), "L").copy()   # writable copy
    ImageDraw.floodfill(solid, (0, 0), 128)
    holes = np.asarray(solid)[1:-1, 1:-1] == 0              # not reachable from outside
    out[holes] = 255
    return Image.fromarray(out, "L"), -stroke


def freetype_labels(folder, out_w, out_h, pr):
    """Draw the labels MapLibre placed (labels.json) with FreeType hinting via Pillow: whole-pixel
    baselines and centers, a white halo, and pixel-snapped dots for cities. Returns an RGBA image."""
    doc = json.loads((folder / "labels.json").read_text())
    halo = Image.new("L", (out_w, out_h))                     # halo coverage
    ink = Image.new("L", (out_w, out_h))                      # text/dot coverage
    color = Image.new("RGB", (out_w, out_h), LABEL_TEXT)
    cd = ImageDraw.Draw(color)
    stroke = max(1, round(2.6 * pr))                      # halo radius: wide enough to cut routes cleanly
    fonts = {}
    for lab in doc["labels"]:
        rule = doc["layers"][lab["layer"]]
        key = (rule["font"], round(rule["size"]))
        if key not in fonts:
            # map labels in Medium: auto-hinted Regular comes out too light (1px stems)
            fonts[key] = label_font("bold" if "Bold" in rule["font"] else "medium", key[1])
        font = fonts[key]
        text = lab["text"].upper() if rule["uppercase"] else lab["text"]
        col = LABEL_COLORS.get(lab["layer"], LABEL_TEXT)
        x, y = lab["x"], lab["y"]
        if rule["icon"]:                                       # city dot, centered on a pixel center
            cx, cy = math.floor(x), math.floor(y)
            dia = max(2.5, rule["icon"] * 0.85)
            for img, extra in ((halo, 2.0), (ink, 0.0)):
                mask, off = disc(dia + extra)
                img.paste(255, (cx - off, cy - off), mask)
            cd.ellipse((cx - 3, cy - 3, cx + 3, cy + 3), fill=col)
        if rule["anchor"] == "bottom":
            pos = text_origin(font, text, x, y + rule["offset"][1] - LABEL_BASELINE * rule["size"])
        else:
            pos = text_origin(font, text, x, y, va="center")
        m, ox, oy = font.mask(text)
        if m is None:
            continue
        px, py = pos[0] + ox, pos[1] + oy
        hm, ho = halo_of(m, stroke)
        halo.paste(255, (px + ho, py + ho), hm)
        ink.paste(255, (px, py), m)
        color.paste(col, (px, py), m)
    # composite: white halo, then colored text on top
    h = np.asarray(halo, dtype=np.float32) / 255
    a = np.asarray(ink, dtype=np.float32) / 255
    rgb = np.asarray(color, dtype=np.float32)
    alpha = a + h * (1 - a)
    out_rgb = (rgb * a[..., None] + 255 * (h * (1 - a))[..., None]) / np.maximum(alpha, 1e-6)[..., None]
    return Image.fromarray(np.dstack([out_rgb, alpha * 255]).round().astype(np.uint8), "RGBA")


def basemap(out_w, out_h, scale, ui, label_scale=1.0, minimal=False, labels="freetype"):
    """Render (or reuse) Positron chunks for this output size; return (base, labels) RGBA."""
    pr = round(LABEL_PR * ui * out_w / 3840, 2)   # 1600 CSS px * 0.01 steps keeps chunk sizes integral
    world_out = WORLD * scale
    zoom = math.log2(world_out / (512 * pr))
    folder = DATA / (f"positron_{out_w}x{out_h}_{pr:g}_f{W}"
                     + (f"_labels{label_scale:g}" if label_scale != 1 else "") + ("_minimal" if minimal else ""))
    if not list(folder.glob("labels_*.png")):
        env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "DISPLAY")}
        subprocess.run(["node", str(HERE / "basemap" / "render_basemap.mjs"), str(WEST), str(NORTH),
                        str(out_w), str(out_h), str(folder), f"{zoom:.5f}", f"{pr:g}"]
                       + (["minimal"] if minimal else [])
                       + [f"labelscale={label_scale:g}"],
                       check=True, env=env)
    if labels == "freetype" and not minimal:
        if not (folder / "labels.json").exists():
            env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "DISPLAY")}
            subprocess.run(["node", str(HERE / "basemap" / "render_basemap.mjs"), str(WEST), str(NORTH),
                            str(out_w), str(out_h), str(folder), f"{zoom:.5f}", f"{pr:g}", "labeljson",
                            f"labelscale={label_scale:g}"], check=True, env=env)
    imgs = []
    for layer in ("base", "labels"):
        if layer == "labels" and labels == "freetype" and not minimal:
            imgs.append(freetype_labels(folder, out_w, out_h, pr))
            continue
        img = Image.new("RGBA", (out_w, out_h))
        for f in folder.glob(f"{layer}_*.png"):
            cx, cy = map(int, re.findall(r"_(\d+)_(\d+)\.png$", f.name)[0])
            img.paste(Image.open(f).convert("RGBA"), (cx, cy))
        imgs.append(img)
    return imgs


# ---- routes -----------------------------------------------------------------------
def smooth(line, tolerance, iterations=2):
    """Simplify then round off corners (Chaikin), keeping the end points: clean infographic strokes."""
    pts = np.asarray(line.simplify(tolerance).coords)
    for _ in range(iterations):
        if len(pts) < 3:
            break
        q = 0.75 * pts[:-1] + 0.25 * pts[1:]
        r = 0.25 * pts[:-1] + 0.75 * pts[1:]
        mid = np.empty((2 * len(q), 2)); mid[0::2] = q; mid[1::2] = r
        pts = np.vstack([pts[:1], mid, pts[-1:]])
    return LineString(pts)


# ---- drawing helpers ------------------------------------------------------------------
# Sign outlines from Wikimedia Commons (600 x 600 box, y down), converted to absolute curves:
# US route marker (MUTCD M1-4) from File:US_20.svg; Interstate marker (M1-1) from File:I-90.svg
# (white shield, red top band, blue body, each with the small offset the file applies).
I_SHIELD = {
    "us": ("M 300.00,10.00 C 323.56,30.08 354.12,42.19 387.50,42.19 C 420.88,42.19 451.44,30.08 475.00,10.00 "
           "L 590.00,125.00 C 568.84,155.08 556.41,191.75 556.41,231.33 C 556.41,259.79 562.84,286.75 574.32,310.84 "
           "C 584.24,331.66 590.00,355.39 590.00,380.00 C 590.00,468.37 518.37,540.00 430.00,540.00 L 404.89,540.00 "
           "C 362.54,540.00 324.75,559.50 300.00,590.00 C 275.25,559.50 237.46,540.00 195.11,540.00 L 170.00,540.00 "
           "C 81.63,540.00 10.00,468.37 10.00,380.00 C 10.00,355.39 15.76,331.66 25.68,310.84 "
           "C 37.16,286.75 43.59,259.79 43.59,231.33 C 43.59,191.75 31.16,155.08 10.00,125.00 L 125.00,10.00 "
           "C 148.56,30.08 179.12,42.19 212.50,42.19 C 245.88,42.19 276.44,30.08 300.00,10.00 Z", (1, 1, 0, 0)),
    "outer": ("M 80.75,0 C 115.43,10.58 152.24,16.28 190.38,16.28 C 228.52,16.28 265.32,10.58 300,0 "
              "C 334.68,10.58 371.48,16.28 409.62,16.28 C 447.76,16.28 484.57,10.58 519.25,0 "
              "C 569.81,63.91 600,144.68 600,232.5 C 600,413.92 471.17,565.25 300,600 "
              "C 128.83,565.25 0,413.92 0,232.5 C 0,144.68 30.19,63.91 80.75,0 Z", (1, 1, 0, 0)),
    "red": ("M 31.32,125 C 43.58,85.78 62.36,49.44 86.40,17.26 C 119.50,26.39 154.37,31.27 190.38,31.27 "
            "C 228.44,31.27 265.22,25.82 300,15.65 C 334.78,25.82 371.56,31.27 409.62,31.27 "
            "C 445.63,31.27 480.50,26.39 513.60,17.26 C 537.64,49.44 556.42,85.78 568.68,125 Z",
            (1.0125, 1.0271, -3.76, -3.10)),
    "blue": ("M 15,232.5 C 15,200.52 19.17,169.52 26.99,140 L 573.01,140 C 580.83,169.52 585,200.52 585,232.5 "
             "C 585,405.61 462.83,550.17 300,584.68 C 137.17,550.17 15,405.61 15,232.5 Z",
             (1.0071, 1.0103, -2.13, -3.67)),
}


def svg_path(name, fx, fy):
    """One I_SHIELD outline (absolute M/L/C/Z only), with each SVG coordinate mapped by fx / fy."""
    d, (sx, sy, tx, ty) = I_SHIELD[name]
    ops = {"M": (Path.MOVETO, 1), "L": (Path.LINETO, 1), "C": (Path.CURVE4, 3)}
    verts, codes, tok = [], [], d.replace(",", " ").split()
    i = 0
    while i < len(tok):
        op = tok[i]; i += 1
        if op == "Z":
            verts.append(verts[0]); codes.append(Path.CLOSEPOLY)
            continue
        code, n = ops[op]
        for _ in range(n):
            x, y = float(tok[i]) * sx + tx, float(tok[i + 1]) * sy + ty
            i += 2
            verts.append((fx(x), fy(y))); codes.append(code)
    return Path(verts, codes)


def hinted_axis(size_px, knots):
    """Piecewise-linear map from SVG units (0-600) to output px within a size_px box, moving each
    knot (svg value, wanted px) onto a whole pixel, so stripes and rims stay >= 1px and land on
    pixel boundaries instead of being smeared across two half-covered pixels."""
    src, dst = [0.0], [0.0]
    for v, want in knots:
        p = min(max(round(want), dst[-1] + 1), size_px - 1)
        src.append(v); dst.append(p)
    src.append(600.0); dst.append(float(size_px))
    return lambda v: float(np.interp(v, src, dst))


class Canvas:
    """Matplotlib axes in map px, with sizes given in design px (k = output px per design px)."""

    def __init__(self, out_w, out_h, scale, k):
        self.scale, self.k = scale, k              # scale: output px per map px
        # dpi 72 => 1 pt == 1 output px, so font sizes / line widths are in output px
        self.fig = plt.figure(figsize=(out_w / 72, out_h / 72), dpi=72)
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set_xlim(0, W); self.ax.set_ylim(H, 0); self.ax.axis("off")
        self.texts = []

    def d(self, v):   # design px -> map px (for geometry)
        return v * self.k / self.scale

    def pt(self, v):  # design px -> points (for fonts / line widths)
        return v * self.k

    def px(self, v):  # map px -> output px
        return v * self.scale

    def shield_size(self, ref, size=1.0):
        """Shield width/height in map px, rounded to whole output pixels so edges can sit on the pixel grid."""
        n = len(str(ref))
        w = max(1, round(self.pt(SHIELD_W[n] * size)))
        h = max(1, round(self.pt(SHIELD_H * size)))
        return w / self.scale, h / self.scale

    def pixel_box(self, cx, cy, w, h):
        """Whole-pixel size and top-left corner (output px, on pixel boundaries) of a w x h box at (cx, cy)."""
        wp, hp = round(self.px(w)), round(self.px(h))
        return wp, hp, round(self.px(cx) - wp / 2), round(self.px(cy) - hp / 2)

    def numerals(self, ref, x0, y0, wp, hp, mid, height, max_w, color, z):
        """Route number as outlines: whole-pixel height, top/left edges on pixel boundaries, centered
        horizontally in the box and vertically on output-px row mid."""
        tp = TextPath((0, 0), str(ref), size=1, prop=SIGN_FONT)
        bb = tp.get_extents()
        th = round(height)
        sy = th / bb.height
        sx = min(sy * DIGIT_CONDENSE, max_w / bb.width)
        tf = (Affine2D().translate(-bb.x0, -bb.y1).scale(sx, -sy)
              .translate(x0 + round((wp - bb.width * sx) / 2), y0 + round(mid - th / 2)).scale(1 / self.scale))
        self.ax.add_patch(PathPatch(tf.transform_path(tp), facecolor=color, edgecolor="none", zorder=z))

    def shield(self, ref, cx, cy, size=1.0, z=9, dark=None):
        """US route marker: white shield on a black rounded square (dark gray for secondary routes),
        with a 1px white outline. The black margin is thicker than on the real sign (10/600 of it,
        under half a pixel here) so the square still reads at map size; everything is grid-fitted."""
        if NET == "I":
            return self.interstate_shield(ref, cx, cy, size, z, dark)
        ax = self.ax
        wp, hp, x0, y0 = self.pixel_box(cx, cy, *self.shield_size(ref, size))
        dark = ref in PRIMARY if dark is None else dark
        bg = "#111111" if dark else "#555555"
        m = lambda v: v / self.scale                                   # output px -> map px
        r = max(1.0, hp * 50 / 600)                                    # corner radius as on the sign
        for pad, col, zz in ((1, "white", z), (0, bg, z + 0.05)):      # 1px white outline, then the square
            ax.add_patch(FancyBboxPatch((m(x0 - pad + r), m(y0 - pad + r)), m(wp + 2 * pad - 2 * r),
                                        m(hp + 2 * pad - 2 * r), boxstyle=f"round,pad={m(r)},rounding_size={m(r)}",
                                        facecolor=col, edgecolor="none", zorder=zz))
        rim = max(2, round(0.07 * hp))                                 # black margin, whole px
        hx = hinted_axis(wp, [(10, rim), (300, wp / 2), (590, wp - rim)])
        hy = hinted_axis(hp, [(10, rim), (590, hp - rim)])
        ax.add_patch(PathPatch(svg_path("us", lambda v: m(x0 + hx(v)), lambda v: m(y0 + hy(v))),
                               facecolor="white", edgecolor="none", zorder=z + 0.1))
        self.numerals(ref, x0, y0, wp, hp, mid=hy(292), height=0.50 * hp, max_w=0.76 * (wp - 2 * rim),
                      color="#111111", z=z + 0.2)

    def interstate_shield(self, ref, cx, cy, size=1.0, z=9, dark=None):
        """Interstate marker (MUTCD M1-1): red band over a blue body inside a white shield, white numerals.
        The outline is grid-fitted (hinted) for the pixel size it is drawn at."""
        ax = self.ax
        w, h = self.shield_size(ref, size)
        wp, hp = round(self.px(w)), round(self.px(h))              # whole output px
        x0 = round(self.px(cx) - wp / 2); y0 = round(self.px(cy) - hp / 2)   # box on pixel boundaries
        rim = max(1, round(15 / 600 * hp))                          # white rim / stripe thickness
        band = round(125 / 600 * hp)
        hx = hinted_axis(wp, [(15, rim), (300, wp / 2), (585, wp - rim)])
        hy = hinted_axis(hp, [(15.65, rim), (125, band), (140, band + rim)])
        to_x = lambda v: (x0 + hx(v)) / self.scale                  # SVG units -> map px
        to_y = lambda v: (y0 + hy(v)) / self.scale
        dark = ref in PRIMARY if dark is None else dark
        blue, red = ("#003f87", "#af1e2d") if dark else ("#5d83b8", "#cf6f79")
        edge = "#8a8a8a" if dark else "#a8a8a8"
        # 1px gray edge: the same outline one pixel bigger all around, behind the white
        gx = lambda v: (x0 - 1 + v / 600 * (wp + 2)) / self.scale
        gy = lambda v: (y0 - 1 + v / 600 * (hp + 2)) / self.scale
        ax.add_patch(PathPatch(svg_path("outer", gx, gy), facecolor=edge, edgecolor="none", zorder=z))
        ax.add_patch(PathPatch(svg_path("outer", to_x, to_y), facecolor="white", edgecolor="none", zorder=z + 0.05))
        ax.add_patch(PathPatch(svg_path("red", to_x, to_y), facecolor=red, edgecolor="none", zorder=z + 0.1))
        ax.add_patch(PathPatch(svg_path("blue", to_x, to_y), facecolor=blue, edgecolor="none", zorder=z + 0.1))
        body_mid = (band + rim + hp * 0.93) / 2                     # blue body: below stripe, above the point
        self.numerals(ref, x0, y0, wp, hp, mid=body_mid, height=0.40 * hp, max_w=0.72 * wp, color="white", z=z + 0.2)

    def panel(self, x0, y0, x1, y1):
        self.ax.add_patch(FancyBboxPatch((x0, y0), x1 - x0, y1 - y0,
                                         boxstyle=f"round,pad=0,rounding_size={self.d(10)}",
                                         facecolor="white", edgecolor="#c8c8c8", alpha=0.97,
                                         lw=self.pt(1), zorder=15))

    def text(self, x, y, s, size, color="#222222", ha="left", va="center", fontweight="normal", rotation=0):
        """Panel text. Collected here and drawn onto the saved PNG by draw_texts() with FreeType
        hinting (Noto Sans, like the map labels), at whole-pixel positions."""
        self.texts.append(dict(x=self.px(x), y=self.px(y), s=s, size=self.text_px(size), color=color,
                               ha=ha, va=va, weight=fontweight, rotation=rotation))

    def text_px(self, size):
        """Font size in output px for a design size, at least MIN_TEXT_PX so it stays legible."""
        return max(MIN_TEXT_PX, round(self.pt(size)))

    def text_w(self, s, size, weight="normal"):
        """Width of c.text(s, size) in map px."""
        return label_font(weight, self.text_px(size)).getlength(s) / self.scale

    def draw_texts(self, path):
        im = Image.open(path).convert("RGB")
        for t in self.texts:
            font = label_font(t["weight"], t["size"])
            m, ox, oy = font.mask(t["s"])
            if m is None:
                continue
            if t["rotation"]:                     # -90: reads top to bottom, centered on (x, y)
                m = m.transpose(Image.Transpose.ROTATE_270)
                im.paste(t["color"], (round(t["x"] - m.width / 2), round(t["y"] - m.height / 2)), m)
            else:
                left, base = text_origin(font, t["s"], t["x"], t["y"], t["ha"], t["va"])
                im.paste(t["color"], (left + ox, base + oy), m)
        im.save(path)

    def line(self, xs, ys, color, width, **kw):
        kw.setdefault("zorder", 16.5); kw.setdefault("solid_capstyle", "round")
        self.ax.plot(xs, ys, color=color, lw=self.pt(width), **kw)


# ---- title & legend -------------------------------------------------------------------
def draw_header(c, context=False, subtitle=None, others=False):
    """Top-center panel (over Canada): title, subtitle, and the line key in one row."""
    d = c.d
    st = NET_STYLE[NET]
    sub = subtitle or st["subtitle"]
    keys = [(EW_COLOR, None, "Even numbers run east–west"), (NS_COLOR, None, "Odd numbers run north–south")]
    if others:
        keys.append((EW_SECOND, NS_SECOND, st["others"]))
    if context:
        keys.append((CONTEXT_COLOR, None, st["context"]))
    swatch, gap, between = d(40), d(12), d(34)
    key_w = sum(swatch + gap + c.text_w(k[2], 17) for k in keys) + between * (len(keys) - 1)
    width = max(c.text_w(st["title"], 36, "bold"), c.text_w(sub, 18), key_w) + 2 * d(30)
    x0, x1 = W / 2 - width / 2, W / 2 + width / 2
    y0, y1 = d(10), d(10 + 138)
    c.panel(x0, y0, x1, y1)
    c.text(W / 2, y0 + d(36), st["title"], 36, fontweight="bold", ha="center")
    c.text(W / 2, y0 + d(72), sub, 18, color="#444444", ha="center")
    x, y = W / 2 - key_w / 2, y0 + d(112)
    for col, col2, label in keys:
        if col2:                                  # "other routes": both pale colors, thin
            c.line([x, x + swatch / 2 - d(4)], [y, y], col, OTHER_W * 1.3, alpha=OTHER_ALPHA)
            c.line([x + swatch / 2 + d(4), x + swatch], [y, y], col2, OTHER_W * 1.3, alpha=OTHER_ALPHA)
        elif col == CONTEXT_COLOR:
            c.line([x, x + swatch], [y, y], col, CONTEXT_W)
        else:
            c.line([x, x + swatch], [y, y], col, LINE_W[True] * 1.3)
        c.text(x + swatch + gap, y, label, 17)
        x += swatch + gap + c.text_w(label, 17) + between
    return (x0, y0, x1, y1)


CREDITS = ["Route data © OpenStreetMap contributors (ODbL)",
           "Basemap: Positron style via OpenFreeMap · © OpenMapTiles"]


def wrap(c, text, size, width):
    """Split text into lines no wider than width (map px) at this size."""
    lines, cur = [], ""
    for word in text.split(" "):             # not split(): that would break at no-break spaces too
        trial = f"{cur} {word}".strip()
        if cur and c.text_w(trial, size) > width:
            lines.append(cur); cur = word
        else:
            cur = trial
    return lines + [cur]


def no_widow(text):
    """Tie the last two words together, so a wrapped note never ends with one word on its own line."""
    head, _, last = text.rpartition(" ")
    return f"{head}\u00a0{last}" if head else text


def draw_legend(c, x1, y1, ns, ew, note="", credit_size=11):
    """Bottom-right panel (over the Atlantic): the grid diagram, a short note under it, and the
    credits along its foot."""
    d = c.d
    # text scale relative to the panel (bigger on the infographic). On small outputs it grows so the
    # credits stay at least MIN_TEXT_PX; the note and the spacing around them grow with it.
    k = max(credit_size / 11, MIN_TEXT_PX / c.pt(11))
    foot = d(58) * k                           # room for the two credit lines
    note_size = 14 * k
    note_lines = wrap(c, no_widow(note), note_size, d(590 - 48)) if note else []
    note_h = d(10 + 21 * len(note_lines)) * k if note_lines else 0
    x0, y0 = x1 - d(590), y1 - d(400) - note_h - foot
    c.panel(x0, y0, x1, y1)
    c.line([x0 + d(24), x1 - d(24)], [y1 - foot, y1 - foot], "#dddddd", 1, solid_capstyle="butt")
    for i, t in enumerate(CREDITS):
        c.text(x0 + d(24), y1 - foot + d(20 + 20 * i) * k, t, credit_size, color="#666666")
    for i, t in enumerate(note_lines):
        c.text(x0 + d(24), y1 - foot - note_h + d(4 + 21 * i) * k, t, note_size, color="#333333", va="top")
    box = (x0, y0, x1, y1)
    y1 -= foot + note_h
    c.text(x0 + d(24), y0 + d(36), "Reading the grid", 22, fontweight="bold")

    sx0, sx1 = x0 + d(74), x1 - d(78)
    sy0, sy1 = y0 + d(104), y1 - d(74)
    c.ax.add_patch(FancyBboxPatch((sx0, sy0), sx1 - sx0, sy1 - sy0, boxstyle=f"round,pad=0,rounding_size={d(6)}",
                                  facecolor="#f3f3f1", edgecolor="#bbbbbb", lw=c.pt(0.8), zorder=16))
    for i, r in enumerate(ns):
        xx = sx0 + (i + 0.5) * (sx1 - sx0) / len(ns)
        c.line([xx, xx], [sy0 + d(8), sy1 - d(8)], NS_COLOR, 2.9)
        c.shield(r, xx, sy0 - d(20), 0.9, z=17, dark=True)
    for i, r in enumerate(ew):
        yy = sy0 + (i + 0.5) * (sy1 - sy0) / len(ew)
        c.line([sx0 + d(8), sx1 - d(8)], [yy, yy], EW_COLOR, 2.9)
        c.shield(r, sx0 - d(26), yy, 0.9, z=17, dark=True)
    arrow = dict(arrowstyle=f"-|>,head_width={c.pt(5)},head_length={c.pt(9)}", lw=c.pt(2.2),
                 color="#444444", zorder=16)
    down = ew[-1] > ew[0]                     # numbers grow downward (south) on the diagram?
    left = ns[0] > ns[-1]                     # numbers grow to the left (west)?
    v = ((sx1 + d(28), sy0 + d(4)), (sx1 + d(28), sy1 - d(4)))
    c.ax.add_patch(FancyArrowPatch(*(v if down else v[::-1]), **arrow))
    c.text(sx1 + d(52), (sy0 + sy1) / 2, "increase " + ("southward" if down else "northward"), 13,
           rotation=-90, ha="center", color="#444444")
    hz = ((sx1 - d(4), sy1 + d(24)), (sx0 + d(4), sy1 + d(24)))
    c.ax.add_patch(FancyArrowPatch(*(hz if left else hz[::-1]), **arrow))
    c.text((sx0 + sx1) / 2, sy1 + d(48), "increase " + ("westward" if left else "eastward"), 13,
           ha="center", color="#444444")
    return box


# ---- main ----------------------------------------------------------------------------
def main(out, out_w, ui, other_network=False, label_scale=1.0, style="detailed", other_routes=False, net="US",
         labels="freetype"):
    global NET, PRIMARY, SECONDARY, EW_COLOR, NS_COLOR, EW_SECOND, NS_SECOND
    NET, PRIMARY, SECONDARY = net, geo.NETWORKS[net]["primary"], geo.NETWORKS[net]["secondary"]
    EW_COLOR, NS_COLOR, EW_SECOND, NS_SECOND = COLORS[net]
    st = NET_STYLE[net]
    t0 = time.time()
    info = style == "infographic"
    scale = out_w / W
    out_h = round(H * scale)
    k = ui * out_w / 3840
    print(f"output {out_w}x{out_h}px (scale {scale:.3f}, ui {k:.2f})")
    base, labels = basemap(out_w, out_h, scale, ui, label_scale, minimal=info, labels=labels)

    c = Canvas(out_w, out_h, scale, k)
    ax = c.ax
    ax.imshow(base, extent=(0, W, H, 0), interpolation="none", zorder=0)
    ax.imshow(labels, extent=(0, W, H, 0), interpolation="none", zorder=6)
    label_sum = (np.asarray(labels)[:, :, 3] > 40).astype(np.int32).cumsum(0).cumsum(1)

    def label_px(box):  # label pixels under a map-px box (via summed-area table)
        x0, y0, x1, y1 = (int(v * scale) for v in box)
        x0, y0 = max(x0, 1), max(y0, 1); x1, y1 = min(x1, out_w - 1), min(y1, out_h - 1)
        return label_sum[y1, x1] - label_sum[y0 - 1, x1] - label_sum[y1, x0 - 1] + label_sum[y0 - 1, x0 - 1]

    routes = {ref: g for ref in PRIMARY + SECONDARY if (g := load_route(ref, net)) is not None}
    if info:   # fewer routes, as clean strokes: simplify and round off
        routes = {ref: g for ref, g in routes.items() if ref in st["info_routes"]}
        routes = {ref: linemerge(MultiLineString([smooth(p, c.d(3)) for p in parts(g)]))
                  for ref, g in routes.items()}
    line_w = {kk: v * (1.6 if info else 1.0) for kk, v in LINE_W.items()}
    print(f"routes: {sorted(routes)}")

    # every other US route: faint thin lines, no casing, no shields
    if other_routes:
        drawn = {str(r) for r in routes}
        files = [r for r in geo.available(net) if re.sub(r"[EWNSC]$", "", r) not in drawn
                 and (net == "US" or len(re.match(r"\d+", r).group()) <= 2)]   # skip 3-digit Interstate spurs
        for ref in files:
            col = EW_SECOND if int(re.match(r"\d+", ref).group()) % 2 == 0 else NS_SECOND
            for p in parts(load_route(ref, net)):
                x, y = p.xy
                ax.plot(x, y, color=col, lw=c.pt(OTHER_W), alpha=OTHER_ALPHA, solid_capstyle="round",
                        solid_joinstyle="round", zorder=1.5)
        print(f"other routes: {len(files)}")

    # the other network (Interstates on the US map, US routes on the Interstate map): plain gray
    # lines for context, above the pale other routes and below the main grid
    if other_network:
        other_net = {"US": "I", "I": "US"}[net]
        refs = geo.available(other_net)
        for ref in refs:
            for p in parts(load_route(ref, other_net)):
                x, y = p.xy
                ax.plot(x, y, color=CONTEXT_COLOR, lw=c.pt(CONTEXT_W), solid_capstyle="round",
                        solid_joinstyle="round", zorder=1.7)
        print(f"context ({other_net}): {len(refs)} routes")

    # lines: secondary underneath, each with a white casing
    for primary in (False, True):
        for ref, geom in routes.items():
            if (ref in PRIMARY) != primary:
                continue
            col = (EW_COLOR if is_ew(ref) else NS_COLOR) if primary else (EW_SECOND if is_ew(ref) else NS_SECOND)
            lw, z = line_w[primary], (4 if primary else 2)
            for p in parts(geom):
                x, y = p.xy
                ax.plot(x, y, color="white", lw=c.pt(lw + CASING), alpha=0.85, solid_capstyle="round",
                        solid_joinstyle="round", zorder=z)
                ax.plot(x, y, color=col, lw=c.pt(lw), solid_capstyle="round", solid_joinstyle="round", zorder=z + 0.5)

    # panels first, so shields avoid them
    if info:   # panels are scaled down relative to the map symbols
        c.k = k * TITLE_SCALE_INFO
        placed = [draw_header(c, other_network, st["info_subtitle"])]
        c.k = k * LEGEND_SCALE_INFO
        placed.append(draw_legend(c, W - c.d(10), H - c.d(10), st["info_ns"], st["info_ew"], st["note"],
                                  credit_size=11 * TITLE_SCALE_INFO / LEGEND_SCALE_INFO))
        c.k = k
    else:
        placed = [draw_header(c, other_network, others=other_routes),
                  draw_legend(c, W - c.d(10), H - c.d(10), st["legend_ns"], st["legend_ew"],
                              st["note"] + (" The rest are drawn as faint lines." if other_routes else ""))]
    c.k = k

    def collides(box, pad):
        x0, y0, x1, y1 = box
        return any(x0 - pad < cx1 and cx0 < x1 + pad and y0 - pad < cy1 and cy0 < y1 + pad
                   for cx0, cy0, cx1, cy1 in placed)

    # spatial index of every route's lines, to keep shields away from other routes
    from shapely import STRtree
    from shapely.geometry import Point
    all_parts, part_ref = [], []
    for ref, geom in routes.items():
        for p in parts(geom):
            all_parts.append(p); part_ref.append(ref)
    tree = STRtree(all_parts)
    shields_of = {ref: [] for ref in routes}

    def other_route_dist(ref, cx, cy, radius):
        """Distance to the nearest other route's line, capped at radius."""
        pt = Point(cx, cy)
        hits = tree.query(pt, predicate="dwithin", distance=radius)
        return min([all_parts[i].distance(pt) for i in hits if part_ref[i] != ref], default=radius)

    def place_route(ref, size, spacing, strict):
        """Walk each line in windows; in each window put the shield at the lowest-cost spot.

        Cost = label pixels under the (padded) shield + closeness to other routes.
        strict pass: only spots with no label overlap and no other route nearby.
        relaxed pass: fills long unlabeled stretches, still picking the least-bad spot.
        """
        w, h = c.shield_size(ref, size)
        mine = shields_of[ref]
        pad = 2 / scale                                      # 2 output px of clearance around labels
        area = (w + 2 * pad) * (h + 2 * pad) * scale * scale
        radius = c.d(AVOID_OTHER_ROUTES * size)
        min_gap = spacing if strict else spacing * 1.6       # relaxed pass: only fill real holes
        step, window = c.d(6), spacing * 0.6
        for p in sorted(parts(routes[ref]), key=lambda p: -p.length):
            if p.length < c.d(20):
                continue
            d = min(spacing / 4, p.length / 2)
            while d < p.length:
                best = None
                for dist in np.arange(d, min(d + window, p.length), step):
                    pt = p.interpolate(dist)
                    cx, cy = pt.x, pt.y
                    if not (w < cx < W - w and h < cy < H - h):
                        continue
                    if any(math.hypot(cx - a, cy - b) < min_gap for a, b in mine):
                        continue
                    box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
                    if collides(box, c.d(3)):
                        continue
                    lab = label_px((box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad)) / area
                    near = 1 - other_route_dist(ref, cx, cy, radius) / radius   # 0 = clear, 1 = on it
                    if strict and (lab > 0 or near > 0):
                        continue
                    if not strict and lab > 0.06:
                        continue
                    cost = lab * 8 + near
                    if best is None or cost < best[0]:
                        best = (cost, dist, cx, cy, box)
                if best is None:
                    d += window
                    continue
                _, dist, cx, cy, box = best
                placed.append(box)
                mine.append((cx, cy))
                c.shield(ref, cx, cy, size)
                d = dist + spacing

    def place_termini(ref, size):
        """Infographic: a shield near each end of each separate piece of the route."""
        w, h = c.shield_size(ref, size)
        radius, reach, step = c.d(AVOID_OTHER_ROUTES * size), c.d(200), c.d(5)
        ps = parts(routes[ref])
        blobs = unary_union([p.buffer(c.d(10)) for p in ps])
        for blob in getattr(blobs, "geoms", [blobs]):
            mine = [p for p in ps if p.intersects(blob)]
            if sum(p.length for p in mine) < c.d(120):
                continue
            ends = [p.coords[i] for p in mine for i in (0, -1)]
            ends = ends[::max(1, len(ends) // 150)]
            a, b = max(((a, b) for a in ends for b in ends), key=lambda ab: math.dist(*ab))
            # candidate spots: every sample along the route within `reach` of the end point
            samples = [(q.x, q.y) for p in mine for q in (p.interpolate(t) for t in np.arange(0, p.length, step))]
            for end in (a, b):
                best = None
                for cx, cy in samples:
                    r = math.dist((cx, cy), end)
                    if not (c.d(8) < r < reach) or not (w < cx < W - w and h < cy < H - h):
                        continue
                    box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
                    if collides(box, c.d(3)):
                        continue
                    cost = (1 - other_route_dist(ref, cx, cy, radius) / radius) + r / reach * 0.6
                    if best is None or cost < best[0]:
                        best = (cost, cx, cy, box)
                if best:
                    _, cx, cy, box = best
                    placed.append(box); shields_of[ref].append((cx, cy)); c.shield(ref, cx, cy, size)

    if info:
        for ref in PRIMARY + SECONDARY:
            if ref in routes: place_termini(ref, 1.0 if ref in PRIMARY else SECONDARY_SHIELD)
        for strict in (True, False):   # an extra shield or two along long routes
            for ref in PRIMARY:
                if ref in routes: place_route(ref, 1.0, c.d(SPACING * 3.2), strict)
    else:
        for strict in (True, False):
            for ref in PRIMARY:
                if ref in routes: place_route(ref, 1.0, c.d(SPACING), strict)
            for ref in SECONDARY:
                if ref in routes: place_route(ref, SECONDARY_SHIELD, c.d(SPACING * 1.25), strict)
    print(f"shields: {len(placed) - 2}")

    c.fig.savefig(out, dpi=72)
    c.draw_texts(out)
    plt.close(c.fig)
    Image.open(out).convert("RGB").save(out, optimize=True)
    print(f"wrote {out} in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("output", nargs="?", default=str(HERE / "us_highways.png"))
    ap.add_argument("--network", choices=["US", "I"], default="US", help="US routes or Interstates")
    ap.add_argument("--style", choices=["detailed", "infographic"], default="detailed")
    ap.add_argument("--width", type=int, help="default 3840 (detailed) / 1600 (infographic)")
    ap.add_argument("--ui", type=float, help="default 1.3 (detailed) / 2.2 (infographic)")
    ap.add_argument("--label-scale", type=float, default=1.25, help="multiply basemap (city/state) label sizes")
    ap.add_argument("--other-routes", action="store_true", help="draw every other route of the network as faint lines")
    ap.add_argument("--labels", choices=["freetype", "maplibre"], default="freetype",
                    help="draw basemap labels with FreeType hinting (crisper) or keep MapLibre's own")
    ap.add_argument("--other-network", action="store_true",
                    help="show the other network for context as gray lines: Interstates on the US map, "
                         "US routes on the Interstate map")
    a = ap.parse_args()
    info = a.style == "infographic"
    main(a.output, a.width or (1600 if info else 3840), a.ui or (2.2 if info else 1.3),
         a.other_network, a.label_scale, a.style, a.other_routes, a.network, a.labels)
