#!/usr/bin/env bash
# Build a contact sheet (a grid of frames) of a video's scene changes, plus a list of when each
# frame occurs, so what is on screen can be judged from one image.
#
# Usage:
#   contact_sheet.sh VIDEO OUT.png [SCENE_THRESHOLD]
#
# - Picks the first frame and every frame whose scene score is above SCENE_THRESHOLD
#   (default 0.25; lower finds more cuts), scaled to CONTACT_WIDTH pixels wide (default 320),
#   tiled CONTACT_COLS across (default 4), at most CONTACT_MAX frames (default 48; evenly
#   thinned when there are more).
# - Writes OUT.png and OUT.txt: one line per cell, "cell N  t=SECONDS", left to right, top
#   to bottom. The same list is printed.
# - For a closer look around a moment, run ffmpeg at 1 fps on that span instead, for example
#   ffmpeg -ss 75 -to 85 -i VIDEO -vf fps=1,scale=320:-2 frame_%02d.png
#
# Needs ffmpeg (no drawtext: labels go in OUT.txt). Exit status: 0 written, 1 ffmpeg failed
# or found no frames, 2 usage error.
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
  sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
fi
video=$1
out=$2
threshold=${3:-0.25}
cols=${CONTACT_COLS:-4}
width=${CONTACT_WIDTH:-320}
max=${CONTACT_MAX:-48}

if [[ ! -f "$video" ]]; then
  echo "contact_sheet: no such file: $video" >&2
  exit 2
fi
command -v ffmpeg >/dev/null || { echo "contact_sheet: ffmpeg not found" >&2; exit 1; }

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

filter="select='gt(scene,${threshold})+eq(n\,0)',showinfo,scale=${width}:-2"
# -fps_mode needs ffmpeg 5.1+; older builds only know -vsync.
if ! ffmpeg -hide_banner -nostdin -i "$video" -vf "$filter" -fps_mode vfr \
      "$tmp/f_%04d.png" 2>"$tmp/log"; then
  ffmpeg -hide_banner -nostdin -i "$video" -vf "$filter" -vsync vfr \
      "$tmp/f_%04d.png" 2>"$tmp/log" || { tail -5 "$tmp/log" >&2; exit 1; }
fi
grep -o 'pts_time:[0-9.]*' "$tmp/log" | cut -d: -f2 >"$tmp/times" || true

frames=()
while IFS= read -r f; do frames+=("$f"); done < <(ls "$tmp"/f_*.png 2>/dev/null | sort)
count=${#frames[@]}
if [[ $count -eq 0 ]]; then
  echo "contact_sheet: no frames selected" >&2
  exit 1
fi

times=()
while IFS= read -r t; do times+=("$t"); done <"$tmp/times"

stride=$(( (count + max - 1) / max ))
kept=0
: >"$tmp/list"
for (( i = 0; i < count; i += stride )); do
  kept=$((kept + 1))
  cp "${frames[$i]}" "$(printf '%s/g_%04d.png' "$tmp" "$kept")"
  printf 'cell %d  t=%s\n' "$kept" "${times[$i]:-?}" >>"$tmp/list"
done

if (( kept < cols )); then cols=$kept; fi
rows=$(( (kept + cols - 1) / cols ))
mkdir -p "$(dirname "$out")"
ffmpeg -hide_banner -nostdin -loglevel error -y -i "$tmp/g_%04d.png" \
  -vf "tile=${cols}x${rows}:padding=4:margin=4:color=black" \
  -frames:v 1 -update 1 "$out"

list="${out%.*}.txt"
cp "$tmp/list" "$list"
cat "$list"
note=""
if (( stride > 1 )); then note=" (thinned from $count: 1 in every ${stride})"; fi
echo "contact sheet: $out  ${kept} frames, ${cols}x${rows}${note}; times in $list"
