"""Join gaps in route geometry by following the major road network.

Where a US route shares a road with an Interstate, OSM often tags only the Interstate, so the
route's own relation has a gap. Each gap is joined by the shortest path over motorway, trunk,
primary and secondary roads (preferring the first two), read from osm/major_roads.osm.pbf, and
saved to data/bridges/<net>/<ref>.json, which geo.load_route adds automatically.

Prepare the input once (from the lower-48 extract made for extract_routes.py; for South Korea the
README makes osm/kr_major_roads.osm.pbf the same way):
  osmium tags-filter osm/conus.osm.pbf w/highway=motorway,trunk,primary,secondary,motorway_link,trunk_link \
      -o osm/major_roads.osm.pbf

Usage: bridge_gaps.py [US|KR] [--min-km N]   (default: the country's min_gap_km in geo.py)
"""
import heapq, json, math, re, shutil, sys
from collections import defaultdict
import osmium
from shapely.ops import unary_union, nearest_points

import geo

PAD = 0.2           # degrees of road network to search around each gap


def gaps(net, ref, min_km):
    """Gaps between a route's disconnected pieces: the long edges of a minimum spanning tree.
    Nearby pieces are grouped first; each gap is measured between the lines themselves, not their
    buffers (which would make every gap shorter by twice the buffer)."""
    pieces = geo.parts(geo.load_route(ref, net))
    if not pieces:
        return []
    # buffer at most half of min_km, so that no gap longer than min_km is swallowed into one group
    r = min(geo.COUNTRIES[geo.COUNTRY]["join_px"], min_km / geo.KM_PER_PX / 2)
    blobs = unary_union([p.buffer(r) for p in pieces])
    groups = [unary_union([p for p in pieces if blob.intersects(p)]) for blob in getattr(blobs, "geoms", [blobs])]
    joined, out = {0}, []
    while len(joined) < len(groups):          # Prim's algorithm
        i, j, d = min(((i, j, groups[i].distance(groups[j])) for i in joined for j in range(len(groups))
                       if j not in joined), key=lambda t: t[2])
        joined.add(j)
        if d * geo.KM_PER_PX > min_km:
            p, q = nearest_points(groups[i], groups[j])
            out.append((geo.to_lonlat(p.x, p.y), geo.to_lonlat(q.x, q.y), d * geo.KM_PER_PX))
    return out


class RoadsInBoxes(osmium.SimpleHandler):
    """Collect the major-road ways that touch any of the given lon/lat boxes."""

    def __init__(self, boxes, highways=None):
        super().__init__()
        self.boxes, self.ways, self.highways = boxes, [], highways

    def way(self, w):
        if self.highways and w.tags.get("highway") not in self.highways:
            return
        try:
            pts = [(round(n.lon, 6), round(n.lat, 6)) for n in w.nodes]
        except osmium.InvalidLocationError:
            return
        for (w0, s0, e0, n0) in self.boxes:
            if any(w0 <= x <= e0 and s0 <= y <= n0 for x, y in pts[::4] + pts[-1:]):
                self.ways.append((pts, 1.0 if w.tags.get("highway", "").startswith(FAST) else SLOW))
                return


def shortest_path(ways, a, b, max_snap=None):
    """Shortest road path from near a to near b (snapping only to the largest connected network),
    over (points, cost factor) ways. With max_snap (degrees), None if either end is farther than
    that from the network."""
    graph = defaultdict(list)
    for pts, factor in ways:
        for p, q in zip(pts, pts[1:]):
            d = factor * math.hypot((p[0] - q[0]) * math.cos(math.radians(p[1])), p[1] - q[1])
            graph[p].append((q, d)); graph[q].append((p, d))
    best, seen = set(), set()
    for start in graph:                       # largest connected component
        if start in seen:
            continue
        comp, stack = {start}, [start]
        while stack:
            for v, _ in graph[stack.pop()]:
                if v not in comp:
                    comp.add(v); stack.append(v)
        seen |= comp
        if len(comp) > len(best):
            best = comp
    if not best:
        return None
    near = lambda t: min(best, key=lambda p: (p[0] - t[0]) ** 2 + (p[1] - t[1]) ** 2)
    src, dst = near(a), near(b)
    if max_snap is not None and max(math.dist(src, a), math.dist(dst, b)) > max_snap:
        return None
    dist, prev, heap = {src: 0.0}, {}, [(0.0, src)]
    while heap:
        du, u = heapq.heappop(heap)
        if u == dst:
            break
        if du > dist.get(u, 1e18):
            continue
        for v, wt in graph[u]:
            if du + wt < dist.get(v, 1e18):
                dist[v] = du + wt; prev[v] = u
                heapq.heappush(heap, (du + wt, v))
    if dst != src and dst not in prev:
        return None
    path, node = [dst], dst
    while node != src:
        node = prev[node]; path.append(node)
    return path


def repair_refs(net):
    """Every route number the maps draw: the grid routes and the thin "other routes" (split variants
    such as 31E/31W are joined as 31), but not 3-digit Interstate spurs, whose numbers are reused
    from state to state and are drawn only as gray context."""
    refs = {int(re.match(r"\d+", r).group()) for r in geo.available(net)}
    if net == "I":
        refs = {r for r in refs if r < 100}
    grid = geo.NETWORKS[net]["primary"] + geo.NETWORKS[net]["secondary"]
    return grid + sorted(refs - set(grid))


# Path costs: motorways and trunk roads at their length, other roads a little dearer, so that a
# route sharing a freeway follows it rather than an old road alongside (US 61 at Memphis, US 67/I-57).
FAST, SLOW = ("motorway", "trunk"), 1.3
DETOUR = 2.5        # a short gap whose road path is this much longer is a dead end: join it straight


def path_km(path):
    return sum(math.hypot((p[0] - q[0]) * math.cos(math.radians(p[1])), p[1] - q[1]) * 111.2
               for p, q in zip(path, path[1:]))


MAX_KM = 250   # mapping gaps seen so far are up to ~150 km (US 11, Knoxville-Bristol)


def main(country="US", min_km=None):
    geo.use(country)
    cfg = geo.COUNTRIES[country]
    min_km = cfg["min_gap_km"] if min_km is None else min_km
    nets = list(cfg["networks"].values())
    for net in nets:                          # this country's networks only
        if (geo.BRIDGES / net).exists():
            shutil.rmtree(geo.BRIDGES / net)
    for round_no in range(1, 4):              # joining one gap can expose a smaller one next to it
        todo = []
        for net in nets:
            for ref in repair_refs(net):
                if ref in geo.REAL_GAPS[net] or not geo.raw_ways(net, ref):
                    continue
                for a, b, km in gaps(net, ref, min_km):
                    if km > geo.OPEN_ABOVE_KM.get(net, {}).get(ref, 1e9):
                        if round_no == 1:
                            print(f"  {net} {ref}: {km:.0f} km gap near ({a[1]:.2f}, {a[0]:.2f}) left open: a real gap")
                    elif km > MAX_KM:           # longer than any real mapping gap: report it, don't guess
                        print(f"  {net} {ref}: {km:.0f} km gap near ({a[1]:.2f}, {a[0]:.2f}) left open: check by hand")
                    else:
                        todo.append((net, ref, a, b, km))
        if not todo:
            break
        print(f"round {round_no}: {len(todo)} gaps", flush=True)
        boxes = [(min(a[0], b[0]) - PAD, min(a[1], b[1]) - PAD, max(a[0], b[0]) + PAD, max(a[1], b[1]) + PAD)
                 for _, _, a, b, _ in todo]
        h = RoadsInBoxes(boxes, cfg.get("bridge_roads"))
        h.apply_file(str(geo.HERE / "osm" / cfg["roads"]), locations=True)
        added = 0
        for (net, ref, a, b, km), (w0, s0, e0, n0) in zip(todo, boxes):
            local = [(pts, f) for pts, f in h.ways if any(w0 <= x <= e0 and s0 <= y <= n0 for x, y in pts)]
            path = shortest_path(local, a, b, 0.005 if cfg.get("bridge_roads") else None)   # ~0.5 km
            if path and km <= 30 and path_km(path) > DETOUR * km and not cfg.get("bridge_roads"):
                print(f"  {net} {ref}: {km:.0f} km gap near ({a[1]:.2f}, {a[0]:.2f}): road path is "
                      f"{path_km(path):.0f} km, joined straight")
                path = []
            if path is None:
                if cfg.get("bridge_roads"):           # only joins along these roads: otherwise a real gap
                    if round_no == 1:
                        print(f"  {net} {ref}: {km:.0f} km gap near ({a[1]:.2f}, {a[0]:.2f}) left open: no {cfg['bridge_roads'][0]} path")
                    continue
                if km > 30:
                    print(f"  {net} {ref}: {km:.0f} km gap near ({a[1]:.2f}, {a[0]:.2f}) left open: no road path")
                    continue
                path = []                     # small gap without a road path: a straight join is invisible enough
            line = [list(a)] + [list(p) for p in reversed(path)] + [list(b)]   # tie to the exact gap ends
            f = geo.BRIDGES / net / f"{ref}.json"
            f.parent.mkdir(parents=True, exist_ok=True)
            data = json.loads(f.read_text()) if f.exists() else {"ways": []}
            data["ways"].append(line)
            f.write_text(json.dumps(data))
            added += 1
            print(f"  {net} {ref}: joined {km:.0f} km gap near ({a[1]:.2f}, {a[0]:.2f})")
        if not added:
            break


if __name__ == "__main__":
    args = sys.argv[1:]
    country = next((a for a in args if a in geo.COUNTRIES), "US")
    main(country, float(args[args.index("--min-km") + 1]) if "--min-km" in args else None)
