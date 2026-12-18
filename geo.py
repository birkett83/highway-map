"""Shared bits: map projection, which routes to draw, and loading route geometry.

Route geometry comes from data/routes/<net>/<ref>.json (extract_routes.py). Gap repairs from
bridge_gaps.py are in data/bridges/<net>/<ref>.json and are added automatically.
"""
import json, pathlib, re
import numpy as np
from shapely.geometry import LineString
from shapely.ops import unary_union, linemerge

HERE = pathlib.Path(__file__).parent
DATA = HERE / "data"
ROUTES = DATA / "routes"
BRIDGES = DATA / "bridges"

# ---- which routes ---------------------------------------------------------------------
# "US" = US Numbered Highways, "I" = Interstates.
# primary: the grid (big shields); secondary: gap fillers (lighter lines, smaller shields).
NETWORKS = {
    "US": {"primary": [10, 20, 30, 40, 50, 60, 70, 80, 90, 1, 11, 21, 31, 41, 51, 61, 71, 81, 85, 89, 95, 101],
           "secondary": [2, 12, 91, 93, 97, 191, 395]},
    "I": {"primary": [10, 20, 30, 40, 70, 80, 90, 5, 15, 25, 35, 45, 55, 65, 75, 85, 95],
          "secondary": [8, 26, 29, 59, 64, 81, 84, 94]},
}

# Gaps that are real and must not be joined.
REAL_GAPS = {
    "US": {2},                      # US 2 is in two parts; its old route between them ran through Canada
    # Interstates still being built in separate pieces (99: Bald Eagle-Williamsport is still US 220), plus numbers used twice in different regions
    # (76: CO-NE and OH-NJ, 84: OR-UT and PA-MA, 86: ID and PA-NY, 87: NY and NC, 88: IL and NY)
    "I": {69, 49, 73, 74, 11, 22, 57, 99, 76, 84, 86, 87, 88},
}

# ---- projection: Web Mercator "map px" (256px tiles at zoom 8), lower 48 ----------------
PX_Z = 8
WORLD = 256 * 2 ** PX_Z
# The lower 48 (west/east edges, top edge at the border); the frame adds HEADROOM around it, all of
# the extra height going to the top, where the title sits over Canada.
BASE_WEST, BASE_EAST, BASE_NORTH = -125.5, -66.0, 50.0
HEADROOM = 1.08


def lonlat_to_px(lon, lat):
    lon = np.asarray(lon, float); lat = np.asarray(lat, float)
    x = (lon + 180.0) / 360.0 * WORLD
    s = np.sin(np.radians(lat))
    y = (0.5 - np.log((1 + s) / (1 - s)) / (4 * np.pi)) * WORLD
    return x, y


_bx0, _by0 = [float(v) for v in lonlat_to_px(BASE_WEST, BASE_NORTH)]
_bx1 = float(lonlat_to_px(BASE_EAST, 0)[0])
_base_w = _bx1 - _bx0
_bottom = _by0 + _base_w * 9 / 16                     # bottom edge stays put (Florida Keys)
W = int(_base_w * HEADROOM)
H = round(W * 9 / 16)                # exact 16:9, so 3840x2160 / 2560x1440 fit screens exactly
X0 = _bx0 - (W - _base_w) / 2
Y0 = _bottom - H
Y1 = Y0 + H
KM_PER_PX = 0.6 * 0.78               # rough: ~0.6 km/px at the equator at this zoom, x cos(39 deg)


def to_img(lon, lat):
    x, y = lonlat_to_px(lon, lat)
    return x - X0, y - Y0


def to_lonlat(x, y):
    lon = (x + X0) / WORLD * 360 - 180
    lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * (y + Y0) / WORLD))))
    return float(lon), float(lat)


WEST, NORTH = to_lonlat(0, 0)        # the frame's top-left corner


# ---- loading ------------------------------------------------------------------------------
def available(net):
    """All route numbers extracted for a network, as strings (e.g. '40', '31E')."""
    return sorted((p.stem for p in (ROUTES / net).glob("*.json")), key=lambda r: (len(r), r))


def raw_ways(net, ref):
    """Lists of (lon, lat) for a route, including split variants (11E/11W are drawn as US 11)
    and any gap repairs."""
    ref = str(ref)
    ways = []
    for r in available(net):
        if r == ref or re.fullmatch(re.escape(ref) + r"[EWNSC]", r):
            ways += json.loads((ROUTES / net / f"{r}.json").read_text())["ways"]
    bridge = BRIDGES / net / f"{ref}.json"
    if bridge.exists():
        ways += json.loads(bridge.read_text())["ways"]
    return ways


def load_route(ref, net="US"):
    """A route as merged, slightly simplified lines in map px (None if there's no data)."""
    lines = []
    for way in raw_ways(net, ref):
        if len(way) >= 2:
            x, y = to_img([p[0] for p in way], [p[1] for p in way])
            lines.append(LineString(np.column_stack([x, y])))
    if not lines:
        return None
    merged = unary_union(lines)
    if merged.geom_type == "MultiLineString":     # linemerge rejects a single LineString
        merged = linemerge(merged)
    return merged.simplify(1.5)


def parts(geom):
    if geom is None:
        return []
    if isinstance(geom, LineString):
        return [geom]
    return [g for g in getattr(geom, "geoms", []) if isinstance(g, LineString)]
