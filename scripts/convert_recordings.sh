#!/usr/bin/env bash
# Convert the Playwright recordings (make record) into docs/media/: an MP4 and a
# GIF each, sized for the README. Needs ffmpeg.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=docs/media
mkdir -p "$OUT"
for name in a-sabotage-caught-retry-approve b-killed-and-resumed; do
  src=$(find frontend/test-results/recordings -path "*${name}*" -name video.webm -print | head -1)
  # Speed up so each recording stays under 30 s, whatever this machine's timing was.
  dur=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$src")
  speed=$(python3 -c "print(max(1.0, $dur / 28))")
  echo "$name: ${dur%.*}s recorded, speed x$speed"
  ffmpeg -loglevel error -y -i "$src" -filter:v "setpts=PTS/${speed},fps=24,scale=1280:-2" \
    -c:v libx264 -pix_fmt yuv420p -crf 30 -preset slow -movflags +faststart -an "$OUT/$name.mp4"
  ffmpeg -loglevel error -y -i "$src" -filter_complex \
    "setpts=PTS/${speed},fps=8,scale=880:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle" \
    "$OUT/$name.gif"
done
ls -lh "$OUT"
