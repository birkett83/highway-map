"""Turn a country's route relations (cut from the planet) into one JSON file per route.

Usage: extract_routes.py [US|KR]   (default US; reads osm/us_routes.osm.pbf or osm/kr_routes.osm.pbf)

Output: data/routes/<net>/<ref>.json (net: US and I, or KR), each
  {"network": "US:US", "ref": "40", "relations": [{"id", "tags"}...], "ways": [[[lon, lat], ...], ...]}

Business/alternate/truck routes (a "modifier" tag other than a direction, as on US 31W) are skipped. A route's ways come from its
relations and their child relations (US routes are usually split into one relation per state).

Prepare the input once from a planet (or any) extract:
  osmium extract -b -126,23.5,-65.5,50.5 osm/planet.osm.pbf -o osm/conus.osm.pbf
  osmium tags-filter osm/conus.osm.pbf r/network=US:US,US:I -o osm/us_routes.osm.pbf
(the README has the commands for South Korea)
"""
import json, pathlib, re, shutil, sys
from collections import defaultdict
import osmium

import geo

HERE = pathlib.Path(__file__).parent
OUT = geo.ROUTES


class Collector(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.ways, self.rels = {}, {}

    def way(self, w):
        try:
            self.ways[w.id] = [(round(n.lon, 6), round(n.lat, 6)) for n in w.nodes]
        except osmium.InvalidLocationError:          # a node outside the extract: keep the valid part
            pts = [(round(n.lon, 6), round(n.lat, 6)) for n in w.nodes if n.location.valid()]
            if len(pts) >= 2:
                self.ways[w.id] = pts

    def relation(self, r):
        self.rels[r.id] = ({t.k: t.v for t in r.tags}, [(m.type, m.ref) for m in r.members])


def main(country="US"):
    cfg = geo.COUNTRIES[country]
    networks, src = cfg["networks"], HERE / "osm" / cfg["routes"]
    h = Collector()
    h.apply_file(str(src), locations=True)
    print(f"{len(h.rels)} relations, {len(h.ways)} ways")

    def way_ids(rid, seen):
        if rid in seen or rid not in h.rels:
            return set()
        seen.add(rid)
        ids = set()
        for typ, ref in h.rels[rid][1]:
            if typ == "w":
                ids.add(ref)
            elif typ == "r":
                ids |= way_ids(ref, seen)
        return ids

    routes = defaultdict(lambda: {"relations": [], "ways": set()})
    for rid, (tags, _) in h.rels.items():
        net, ref = networks.get(tags.get("network")), tags.get("ref", "").strip()
        if not net or tags.get("modifier", "") not in ("", "E", "W", "N", "S") or not re.fullmatch(r"\d+[A-Z]?", ref):
            continue
        r = routes[(net, ref)]
        r["relations"].append({"id": rid, "tags": tags})
        r["ways"] |= way_ids(rid, set())

    for net in networks.values():           # this country's networks only
        if (OUT / net).exists():
            shutil.rmtree(OUT / net)
    tag_of = {v: k for k, v in networks.items()}
    for (net, ref), r in sorted(routes.items()):
        d = OUT / net
        d.mkdir(parents=True, exist_ok=True)
        ways = [h.ways[i] for i in sorted(r["ways"]) if i in h.ways]
        (d / f"{ref}.json").write_text(json.dumps(
            {"network": tag_of[net], "ref": ref, "relations": r["relations"], "ways": ways}))
    counts = defaultdict(int)
    for net, _ in routes:
        counts[net] += 1
    print("wrote " + ", ".join(f"{counts[n]} {n}" for n in networks.values()) + f" routes to {OUT}")


if __name__ == "__main__":
    main(*sys.argv[1:2])
