#!/usr/bin/env bash
# Render every map (26 images) into a new folder, e.g.:
#   ./build_all.sh labelsort-build
# The folder's build.log starts with the git commit the build was made from; uncommitted changes
# to tracked files are saved alongside as uncommitted.diff, and the tree line identifies the
# commit that later matches this exact state, to allow for building first then committing after
# if we're satisfied with the results (see below).
set -euo pipefail
cd "$(dirname "$0")"
out=${1:?usage: ./build_all.sh <folder>}
mkdir -p "$out"
py=.venv/bin/python

{
  if git diff --quiet HEAD; then
    echo "commit: $(git rev-parse --short HEAD)"
  else
    git diff HEAD > "$out/uncommitted.diff"
    echo "commit: $(git rev-parse --short HEAD), plus the uncommitted changes in uncommitted.diff"
  fi
  # The tree hash of the working directory (tracked files plus new, non-ignored ones), computed
  # with a scratch index so the real one is untouched. Committing exactly this state later gives a
  # commit with the same tree: find it with  git log --format='%h %T' | grep <tree>
  idx=$(mktemp); trap 'rm -f "$idx"' EXIT
  GIT_INDEX_FILE=$idx git read-tree HEAD
  GIT_INDEX_FILE=$idx git add -A
  echo "tree: $(GIT_INDEX_FILE=$idx git write-tree)"
  echo "date: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  for size in 1080:1080p 1440:1440p 2160:4k; do
    h=${size%%:*} name=${size##*:}
    $py render_map.py "$out/us_highways_$name.png" --height "$h"
    $py render_map.py "$out/us_highways_${name}_all_routes.png" --height "$h" --other-routes
    $py render_map.py "$out/us_highways_${name}_all_routes_interstates.png" --height "$h" --other-routes --other-network
    $py render_map.py "$out/us_interstates_$name.png" --height "$h" --network I
    $py render_map.py "$out/us_interstates_${name}_all_routes.png" --height "$h" --network I --other-routes
    $py render_map.py "$out/us_interstates_${name}_all_routes_us_routes.png" --height "$h" --network I --other-routes --other-network
    $py render_map.py "$out/kr_expressways_$name.png" --height "$h" --network KR
    $py render_map.py "$out/kr_expressways_${name}_all_routes.png" --height "$h" --network KR --other-routes
  done
  $py render_map.py "$out/us_highways_infographic.png" --style infographic
  $py render_map.py "$out/us_interstates_infographic.png" --style infographic --network I
} 2>&1 | tee "$out/build.log"
