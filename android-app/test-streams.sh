#!/usr/bin/env bash
set -eu
# Material sintético local de prueba. Este directorio se crea solo en el emulador.
for codec in mp2 aac; do
  out="app/src/debug/assets/samples/$codec"
  mkdir -p "$out"
  ffmpeg -v error -y -f lavfi -i 'testsrc2=size=640x360:rate=25' \
    -f lavfi -i 'sine=frequency=440:sample_rate=48000' -t 24 \
    -c:v libx264 -preset ultrafast -threads 2 -g 50 -sc_threshold 0 -b:v 800k \
    -c:a "$codec" -ar 48000 -ac 2 -b:a 128k -f hls -hls_playlist_type vod \
    -hls_time 2 "$out/stream.m3u8"
done
