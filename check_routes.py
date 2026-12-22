"""Sanity checks: each route's two ends (compare with its known termini) and any remaining gaps.

Usage: check_routes.py [US|I|KR] [REF ...]
"""
import itertools, math, sys

import geo
from bridge_gaps import gaps


def ends(ref, net):
    """The two farthest-apart line ends of a route, as (lat, lon)."""
    pts = [p.coords[i] for p in geo.parts(geo.load_route(ref, net)) for i in (0, -1)]
    pts = pts[::max(1, len(pts) // 300)]
    a, b = max(itertools.combinations(pts, 2), key=lambda ab: math.dist(*ab))
    return [tuple(reversed(geo.to_lonlat(*p))) for p in (a, b)]


if __name__ == "__main__":
    args = sys.argv[1:]
    net = args.pop(0) if args and args[0] in geo.NETWORKS else "US"
    cfg = geo.NETWORKS[net]
    geo.use(geo.COUNTRY_OF[net])
    for ref in [int(a) for a in args] or cfg["primary"] + cfg["secondary"]:
        if not (geo.ROUTES / net / f"{ref}.json").exists():
            print(f"{net} {ref:>3}: no data"); continue
        (la1, lo1), (la2, lo2) = ends(ref, net)
        g = gaps(net, ref, geo.COUNTRIES[geo.COUNTRY]["min_gap_km"])
        note = "" if not g else "  gaps: " + ", ".join(f"{km:.0f} km near ({a[1]:.2f}, {a[0]:.2f})" for a, _, km in g)
        print(f"{net} {ref:>3}: ({la1:6.2f}, {lo1:8.2f}) <-> ({la2:6.2f}, {lo2:8.2f}){note}")
