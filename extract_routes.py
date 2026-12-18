"""Turn osm/us_routes.osm.pbf (route relations cut from the planet) into one JSON file per route.

Output: data/routes/US/<ref>.json and data/routes/I/<ref>.json, each
  {"network": "US:US", "ref": "40", "relations": [{"id", "tags"}...], "ways": [[[lon, lat], ...], ...]}

Business/alternate/truck routes (a "modifier" tag other than a direction, as on US 31W) are skipped. A route's ways come from its
relations and their child relations (US routes are usually split into one relation per state).

Prepare the input once from a planet (or any) extract:
  osmium extract -b -126,23.5,-65.5,50.5 osm/planet.osm.pbf -o osm/conus.osm.pbf
  osmium tags-filter osm/conus.osm.pbf r/network=US:US,US:I -o osm/us_routes.osm.pbf
"""
import json, pathlib, re, shutil, sys
from collections import defaultdict
import osmium

HERE = pathlib.Path(__file__).parent
SRC = HERE / "osm" / "us_routes.osm.pbf"
OUT = HERE / "data" / "routes"
NETWORKS = {"US:US": "US", "US:I": "I"}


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


def main(src=SRC):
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
        net, ref = NETWORKS.get(tags.get("network")), tags.get("ref", "").strip()
        if not net or tags.get("modifier", "") not in ("", "E", "W", "N", "S") or not re.fullmatch(r"\d+[A-Z]?", ref):
            continue
        r = routes[(net, ref)]
        r["relations"].append({"id": rid, "tags": tags})
        r["ways"] |= way_ids(rid, set())

    if OUT.exists():
        shutil.rmtree(OUT)
    for (net, ref), r in sorted(routes.items()):
        d = OUT / net
        d.mkdir(parents=True, exist_ok=True)
        ways = [h.ways[i] for i in sorted(r["ways"]) if i in h.ways]
        (d / f"{ref}.json").write_text(json.dumps(
            {"network": {"US": "US:US", "I": "US:I"}[net], "ref": ref, "relations": r["relations"], "ways": ways}))
    counts = defaultdict(int)
    for net, _ in routes:
        counts[net] += 1
    print(f"wrote {counts['US']} US routes and {counts['I']} Interstates to {OUT}")


if __name__ == "__main__":
    main(*(pathlib.Path(a) for a in sys.argv[1:2]))
