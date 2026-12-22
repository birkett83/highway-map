# GeoGuessr training maps for highway grids: the US and South Korea

The US has two rectangular highway grids, because of course it does. What could be more American than highways and [rectangular grids](https://en.wikipedia.org/wiki/Public_Land_Survey_System)? They liked rectangular grids and highways so much they put [grids](https://en.wikipedia.org/wiki/Interstate_Highway_System) in their [grids](https://en.wikipedia.org/wiki/United_States_Numbered_Highway_System). In one of those rare instances where American engineering aptitude overcame politics (presumably, there's always politics) the numbering of these highways is remarkably consistent. Unfortunately the two overlapping grids do it in opposite directions, proving once again that xkcd can never be ignored.

[![xkcd 927: Standards](https://imgs.xkcd.com/comics/standards.png "Fortunately, the charging one has been solved now that we've all standardized on mini-USB. Or is it micro-USB? Shit.")](https://xkcd.com/927/)

South Korea took one look at the Interstates and copied the homework: its expressways have the same grid, numbered the same way, under a red, white and blue shield. The only exception is Route 1, the Gyeongbu Expressway from Seoul to Busan, which was numbered before the grid existed.

This presents an opportunity for players of the popular online game [GeoGuessr](https://www.geoguessr.com): spot a route shield, and the number tells you roughly where in the country you are. These maps are for learning the grids: each is a pattern you can pick up in half an hour and glance back at after a wrong guess.

- **[US Numbered Highways](https://en.wikipedia.org/wiki/United_States_Numbered_Highway_System):** every route ending in 0 (east–west) and in 1 (north–south) as signed today, with US 85, US 89 and US 95 filling the wide gaps in the West (where US 91 is short), plus a few lighter gap-filling routes.
- **[Interstates](https://en.wikipedia.org/wiki/Interstate_Highway_System):** every route ending in 0 (east–west) and in 5 (north–south), plus a few long gap-fillers.
- **[South Korean expressways](https://en.wikipedia.org/wiki/Expressways_in_South_Korea):** every route ending in 0 and 5, Route 1, and the long Routes 12, 14 and 27, plus a few lighter gap-fillers. Mainland only: Jeju has no expressways.

The two US grids run in opposite directions, and South Korea's runs like the Interstates:

| | US routes | Interstates | South Korean expressways |
|---|---|---|---|
| Even numbers | run east–west, **increase southward** (US 2 near Canada, US 90 on the Gulf) | run east–west, **increase northward** (I-10 on the Gulf, I-90 near Canada) | run east–west, **increase northward** (10 on the south coast, 60 from Seoul to Yangyang) |
| Odd numbers | run north–south, **increase westward** (US 1 on the East Coast, US 101 on the West) | run north–south, **increase eastward** (I-5 on the West Coast, I-95 on the East) | run north–south, **increase eastward** (15 on the west coast, 65 on the east) |

## Images

[![The Interstate grid at 1080p](https://github.com/birkett83/highway-map/releases/download/v0.1/interstates_1080p.png)](https://birkett83.github.io/highway-map/)

See all the maps in the [gallery](https://birkett83.github.io/highway-map/), with downloads at 1080p, 1440p and 4K plus simplified infographics. The files themselves are attached to the [releases](https://github.com/birkett83/highway-map/releases).

## How it was made

This project was made by [Claude Code](https://claude.com/claude-code), prompted by me. All code, images and most of this README were written by Claude. I haven't read the code, I haven't checked the dependencies, I ran it in a dev-container to mitigate supply-chain risk. All vibes all the time, use at your own risk.

1. **Route data:** the routes come from OpenStreetMap route relations (`network=US:US`, `network=US:I` and `network=KR:expressway`), read from a local OSM extract. `extract_routes.py` gathers each route's roads, including its per-state child relations and directional splits such as US 31E/31W. It skips business, alternate and truck routes.
2. **Gap repair:** OSM's route tagging has a few breaks, for example through Yellowstone, at Memphis, and wherever a stretch of road is missing from its route's relation. `bridge_gaps.py` finds each break, on the thin "other routes" as well as the grid, and joins the ends along the shortest path on the real road network, preferring freeways. Real gaps are left alone (`geo.REAL_GAPS`, `geo.OPEN_ABOVE_KM`): US 2's break through Canada, US 422's two halves, Interstates still being built in pieces such as I-69, and numbers used twice such as the two I-76s. In South Korea most gaps are real (sections not built yet, such as Route 20 between Jangsu and Daegu), so there gaps are joined only along other expressways, anything else is left open, and the two longest are kept open by name (`geo.OPEN_ABOVE_KM`).
3. **Checks:** `check_routes.py` prints each route's two ends and any remaining breaks, to compare with the known termini.
4. **Basemap:** the [Positron](https://github.com/openmaptiles/positron-gl-style) style with [OpenFreeMap](https://openfreemap.org) vector tiles, rendered locally with MapLibre GL in headless Chromium (`basemap/render_basemap.mjs`). MapLibre decides which city and country labels fit and where. `render_map.py` then draws the text itself through FreeType's auto-hinter (via freetype-py), which snaps letter stems to whole pixels, so it's crisper than MapLibre's own text at this size. The panel text is drawn the same way. Labels sit above the routes, and the shields avoid them; labels that would touch a panel or be cut off by the frame's edge are left out.
5. **Map:** `render_map.py` draws the routes and shields and adds the legend. It places each shield where it avoids labels, crossings and other shields. The shield outlines come from the Wikimedia Commons sign drawings (`File:US_20.svg`, `File:I-90.svg`, `File:Korea_Expressway_No.10.svg`). They're grid-fitted to the pixel size they're drawn at, so they stay crisp.

## Requirements

These maps were made in a dev container built from this minimal `.devcontainer/devcontainer.json`, which gives Debian 13, Python 3.15 and Node.js:

```json
{
  "image": "mcr.microsoft.com/devcontainers/python:3-3.15-trixie",
  "features": { "ghcr.io/devcontainers/features/node:2.1.2": {} }
}
```

The rest is installed by the commands under [Setup](#setup).

- **[osmium-tool](https://osmcode.org/osmium-tool/)** cuts the OSM file down to the area and the roads needed.
- **Python 3**, with the packages in `requirements.txt` (pyosmium, shapely, matplotlib, freetype-py, Pillow, numpy).
- **Node.js**, with MapLibre GL and Playwright (`basemap/package.json`), to render the basemap.
- **Chromium**, which MapLibre runs in, headless and without a GPU. It isn't in the usual container images, so Playwright downloads its own build (about 700 MB) and the system libraries it needs, which takes root.
- **Disk:** about 11 GB for the US extract and 300 MB for South Korea's, or about 100 GB if you use a planet file.
- **Internet access** to download the OSM data and fonts, and to fetch the basemap tiles from OpenFreeMap. The rendered basemap is cached in `data/`, so later runs don't fetch it again.

### Setup

From the project folder:

```sh
sudo apt-get update && sudo apt-get install osmium-tool
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
(cd basemap && npm install && npx playwright install --with-deps chromium)
```

### Fonts

[Overpass](https://github.com/RedHatOfficial/Overpass) Bold is used for the shield numbers, and [Noto Sans](https://github.com/notofonts/latin-greek-cyrillic) for the labels and panel text. Both are under the SIL Open Font License 1.1. They aren't included in this repository; to download them into `fonts/`:

```sh
curl -L -o fonts/Overpass-Bold.ttf \
  https://raw.githubusercontent.com/RedHatOfficial/Overpass/HEAD/fonts/ttf/Overpass-Bold.ttf
for w in Regular Medium Bold; do curl -L -o fonts/NotoSans-$w.ttf \
  https://raw.githubusercontent.com/notofonts/notofonts.github.io/main/fonts/NotoSans/hinted/ttf/NotoSans-$w.ttf; done
```

## Running it

The US:

```sh
# OSM data: Geofabrik's US extract (about 11 GB) works, and so does a full planet file.
mkdir -p osm && curl -L -o osm/us-latest.osm.pbf https://download.geofabrik.de/north-america/us-latest.osm.pbf
osmium extract -b -126,23.5,-65.5,50.5 osm/us-latest.osm.pbf -o osm/conus.osm.pbf     # lower 48
osmium tags-filter osm/conus.osm.pbf r/network=US:US,US:I -o osm/us_routes.osm.pbf
osmium tags-filter osm/conus.osm.pbf w/highway=motorway,trunk,primary,secondary,motorway_link,trunk_link \
  -o osm/major_roads.osm.pbf

.venv/bin/python extract_routes.py US       # -> data/routes/{US,I}/<ref>.json
.venv/bin/python bridge_gaps.py US          # -> data/bridges/{US,I}
.venv/bin/python check_routes.py US         # optional: ends and remaining gaps (or: I, or a list of refs)

.venv/bin/python render_map.py us_highways_1440p.png --height 1440
.venv/bin/python render_map.py us_interstates_1440p.png --height 1440 --network I
.venv/bin/python render_map.py us_highways_1440p_all_routes_interstates.png --height 1440 --other-routes --other-network
```

South Korea:

```sh
# OSM data: Geofabrik's South Korea extract (about 300 MB), or a box cut from a planet file
# (osmium extract -b 124.5,33.0,131.0,38.7 osm/planet.osm.pbf -o osm/korea.osm.pbf).
curl -L -o osm/korea.osm.pbf https://download.geofabrik.de/asia/south-korea-latest.osm.pbf
osmium tags-filter osm/korea.osm.pbf r/network=KR:expressway -o osm/kr_routes.osm.pbf
osmium tags-filter osm/korea.osm.pbf w/highway=motorway,trunk,primary,secondary,motorway_link,trunk_link \
  -o osm/kr_major_roads.osm.pbf

.venv/bin/python extract_routes.py KR       # -> data/routes/KR/<ref>.json
.venv/bin/python bridge_gaps.py KR          # -> data/bridges/KR
.venv/bin/python check_routes.py KR         # optional

.venv/bin/python render_map.py kr_expressways_1440p.png --height 1440 --network KR
.venv/bin/python render_map.py kr_expressways_1440p_all_routes.png --height 1440 --network KR --other-routes
```

Each country's settings (its frame, networks, input files and how gaps are joined) are in `geo.COUNTRIES`.

Useful `render_map.py` options:

| Option | Effect |
|---|---|
| `--network US\|I\|KR` | US routes (default), Interstates, or South Korean expressways |
| `--height N` | Output height in pixels (default 2160). The width follows from the map's frame (16:9 for the US, 9:8 for South Korea), and every size scales with the height. |
| `--ui X` | Size of shields, lines and text (default 1.3) |
| `--label-scale X` | Size of city and state labels (default 1.25) |
| `--labels maplibre` | Use MapLibre's own (softer) label rendering instead of FreeType |
| `--other-network` | Show the other network as gray lines for context: Interstates on the US map, US routes on the Interstate map (US only) |
| `--other-routes` | Draw every other route of the network as faint lines, without shields |
| `--style infographic` | The simplified version (US only) |

On Linux inside VS Code, headless Chromium needs `WAYLAND_DISPLAY` and `DISPLAY` unset to get WebGL. The scripts do this themselves.

## License and attribution

- **Code and documentation:** CC0 1.0. They're dedicated to the public domain; see `LICENSE`.
- **Map data:** © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), under the [ODbL](https://opendatacommons.org/licenses/odbl/). The images are produced works under the ODbL, so if you reuse them, keep the OpenStreetMap credit.
- **Basemap:** the Positron style via OpenFreeMap, © [OpenMapTiles](https://openmaptiles.org). Keep this credit too; both are printed on the maps.
- **Shield outlines:** adapted from the US route, Interstate and South Korean expressway sign drawings on Wikimedia Commons, which are in the public domain. The Interstate shield is a registered trademark of AASHTO; it appears here only to identify the routes.
- **Fonts:** Overpass, © The Overpass Project Authors, and Noto Sans, © The Noto Project Authors, both under the SIL Open Font License 1.1. They aren't included in this repository.
