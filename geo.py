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
# "US" = US Numbered Highways, "I" = Interstates, "KR" = South Korean expressways.
# primary: the grid (big shields); secondary: gap fillers (lighter lines, smaller shields).
NETWORKS = {
    "US": {"primary": [10, 20, 30, 40, 50, 60, 70, 80, 90, 1, 11, 21, 31, 41, 51, 61, 71, 81, 85, 89, 95, 101],
           "secondary": [2, 12, 91, 93, 97, 191, 395]},
    "I": {"primary": [10, 20, 30, 40, 70, 80, 90, 5, 15, 25, 35, 45, 55, 65, 75, 85, 95],
          "secondary": [8, 26, 29, 59, 64, 81, 84, 94]},
    # the 0s and 5s, plus Route 1 (Gyeongbu, Seoul-Busan), numbered before the grid existed, and three
    # long routes between them
    "KR": {"primary": [10, 20, 30, 40, 50, 60, 1, 15, 25, 35, 45, 55, 65, 12, 14, 27],
           "secondary": [17, 29, 32, 52]},
}

# Gaps that are real and must not be joined.
REAL_GAPS = {
    "US": {422},                    # US 422 is in two parts, Cleveland-Ebensburg and Hershey-King of Prussia
    # Interstates still being built in separate pieces (99: Bald Eagle-Williamsport is still US 220), plus numbers used twice in different regions
    # (76: CO-NE and OH-NJ, 84: OR-UT and PA-MA, 86: ID and PA-NY, 87: NY and NC, 88: IL and NY)
    "I": {69, 49, 73, 74, 11, 22, 42, 57, 99, 76, 84, 86, 87, 88},
    "KR": set(),
}
# Routes with real gaps that are long and short breaks that are only mapping: gaps longer than this
# many km are left open, shorter ones are still joined.
OPEN_ABOVE_KM = {
    # US 2 is in two parts; its old route between them ran through Canada (it has short mapping gaps too)
    "US": {2: 300},
    # KR 20 isn't built between Jangsu and Daegu (traffic uses Route 12); KR 65 isn't finished
    # between Samcheok and Yeongdeok
    "KR": {20: 50, 65: 50},
}

# ---- countries ----------------------------------------------------------------------------
# networks: the networks drawn for the country, by their OSM network tag.
# frame: the map's extent. "US": the lower 48's west/east edges and top edge, with headroom around
# it (all of the extra height going to the top, where the title sits over Canada). "KR": the south and
# north edges, the width from the aspect ratio, and the west or east edge. Mainland South Korea only,
# 9:8 with both panels at the left over the Yellow Sea; the east edge is chosen by eye, a little
# right of centering Mokpo-to-Pohang (their labels' outer edges) in the space right of the panels.
# routes / roads: the osmium-filtered inputs for extract_routes.py and bridge_gaps.py (see README).
# km_scale: cos(typical latitude), for distances (cos 39 deg in the US, cos 36 deg in Korea).
# join_px, min_gap_km: gaps between route pieces longer than min_gap_km are joined (bridge_gaps.py);
# join_px caps the buffer used to group nearby pieces first. Korea is drawn about 3x larger, so it needs finer values.
# header: where the title panel goes: "center" (default) or "left" at the top, or "stacked" at the top
# right, above the legend. panel_side: "left" puts the legend (and a stacked header) at the left.
# bridge_roads: if given, gaps are joined only along these highway types, and a gap with no such
# path stays open. In Korea the OSM data is good and most gaps are real (sections not built yet),
# so only expressway-to-expressway joins (shared stretches, e.g. Route 35 on Route 1) are made.
# drop_labels: basemap label layers to leave out. Korea: state names (only North Korea's provinces
# showed), towns (at this zoom, -myeon townships and city districts such as "Buk" and "Seo"), and seas
# ("Yellow Sea" landed against the frame's edge).
# hide_label: the country's own name, left off the basemap because it would sit in the middle of the grid.
COUNTRIES = {
    "US": dict(networks={"US:US": "US", "US:I": "I"}, frame=dict(west=-125.5, east=-66.0, north=50.0, headroom=1.08),
               km_scale=0.78, join_px=12, min_gap_km=5, routes="us_routes.osm.pbf", roads="major_roads.osm.pbf", hide_label="United States"),
    "KR": dict(networks={"KR:expressway": "KR"}, frame=dict(east=129.85, south=34.05, north=38.4, aspect=9 / 8),
               km_scale=0.81, join_px=1.5, min_gap_km=0.5, bridge_roads=("motorway", "motorway_link"),
               routes="kr_routes.osm.pbf", roads="kr_major_roads.osm.pbf", hide_label="South Korea",
               drop_labels=("label_state", "label_town", "water_name_point_label"), header="stacked", panel_side="left"),
}
COUNTRY_OF = {net: c for c, cfg in COUNTRIES.items() for net in cfg["networks"].values()}

# ---- projection: Web Mercator "map px" (256px tiles at zoom 8) ----------------------------
PX_Z = 8
WORLD = 256 * 2 ** PX_Z


def lonlat_to_px(lon, lat):
    lon = np.asarray(lon, float); lat = np.asarray(lat, float)
    x = (lon + 180.0) / 360.0 * WORLD
    s = np.sin(np.radians(lat))
    y = (0.5 - np.log((1 + s) / (1 - s)) / (4 * np.pi)) * WORLD
    return x, y


COUNTRY = None
W = H = X0 = Y0 = Y1 = KM_PER_PX = WEST = NORTH = None


def use(country):
    """Set the frame (W, H, X0, Y0, ...) for a country. Call it before any other function here;
    importing this module sets up the US."""
    global COUNTRY, W, H, X0, Y0, Y1, KM_PER_PX, WEST, NORTH
    cfg = COUNTRIES[country]
    f = cfg["frame"]
    if "headroom" in f:
        bx0, by0 = [float(v) for v in lonlat_to_px(f["west"], f["north"])]
        base_w = float(lonlat_to_px(f["east"], 0)[0]) - bx0
        bottom = by0 + base_w * 9 / 16                   # bottom edge stays put (Florida Keys)
        W = int(base_w * f["headroom"])
        H = round(W * 9 / 16)            # exact 16:9, so 3840x2160 / 2560x1440 fit screens exactly
        X0 = bx0 - (W - base_w) / 2
        Y0 = bottom - H
    else:
        top, bottom = (float(lonlat_to_px(0, f[k])[1]) for k in ("north", "south"))
        W = int((bottom - top) * f["aspect"])
        H = round(W / f["aspect"])
        X0 = (float(lonlat_to_px(f["west"], 0)[0]) if "west" in f        # pinned at the west edge
              else float(lonlat_to_px(f["east"], 0)[0]) - W)              # or at the east edge
        Y0 = top
    Y1 = Y0 + H
    KM_PER_PX = 0.6 * cfg["km_scale"]    # rough: ~0.6 km/px at the equator at this zoom, x cos(latitude)
    COUNTRY = country
    WEST, NORTH = to_lonlat(0, 0)        # the frame's top-left corner


def to_img(lon, lat):
    x, y = lonlat_to_px(lon, lat)
    return x - X0, y - Y0


def to_lonlat(x, y):
    lon = (x + X0) / WORLD * 360 - 180
    lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * (y + Y0) / WORLD))))
    return float(lon), float(lat)


use("US")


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
