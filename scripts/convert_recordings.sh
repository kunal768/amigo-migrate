#!/usr/bin/env bash
# Convert the Playwright recordings (make record) into docs/media/: an MP4 and a
# GIF each, sized for the README. Needs ffmpeg.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=docs/media
MAX_GIF_MB=5
mkdir -p "$OUT"
# Names on the command line convert only those (e.g. c-goal-to-cutover); none: all three.
[ $# -gt 0 ] || set -- a-sabotage-caught-retry-approve b-killed-and-resumed c-goal-to-cutover
for name in "$@"; do
  src=$(find frontend/test-results/recordings -path "*${name}*" -name video.webm -print | head -1)
  # Speed up so each recording stays under 30 s, whatever this machine's timing was.
  dur=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$src")
  speed=$(python3 -c "print(max(1.0, $dur / 28))")
  echo "$name: ${dur%.*}s recorded, speed x$speed"
  ffmpeg -loglevel error -y -i "$src" -filter:v "setpts=PTS/${speed},fps=24,scale=1280:-2" \
    -c:v libx264 -pix_fmt yuv420p -crf 30 -preset slow -movflags +faststart -an "$OUT/$name.mp4"
  # The README embeds the GIFs: each stays under 5 MB, with fewer frames and colours if it has to.
  for try in "8 96" "6 80" "5 64"; do
    read -r fps colours <<< "$try"
    ffmpeg -loglevel error -y -i "$src" -filter_complex \
      "setpts=PTS/${speed},fps=$fps,scale=880:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=$colours:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle" \
      "$OUT/$name.gif"
    size=$(wc -c < "$OUT/$name.gif")
    [ "$size" -lt $((MAX_GIF_MB * 1024 * 1024)) ] && break
    echo "$name.gif: $((size / 1024)) KB at $fps fps, $colours colours, over ${MAX_GIF_MB} MB: trying smaller"
  done
  if [ "$size" -ge $((MAX_GIF_MB * 1024 * 1024)) ]; then
    echo "$name.gif is still over ${MAX_GIF_MB} MB" >&2
    exit 1
  fi
done
ls -lh "$OUT"
