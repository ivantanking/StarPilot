#!/usr/bin/env bash
pkill -f custom/cam_stream.py || true; python3 /data/openpilot/custom/cam_stream.py &

exec ./launch_chffrplus.sh
