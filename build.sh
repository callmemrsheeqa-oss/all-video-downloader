#!/usr/bin/env bash
set -eu
python -m pip install -r requirements.txt
if ! command -v ffmpeg >/dev/null; then
  mkdir -p .bin
  ln -sf "$(python -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())')" .bin/ffmpeg
fi
