#!/usr/bin/env bash
(mkdir -p /data/params/d && echo -n 0 > /data/params/d/StarPortEnabled) && (pgrep -x tailscaled >/dev/null || sudo nohup /data/tailscale/tailscaled --state=/data/tailscale/tailscaled.state --socket=/data/tailscale/tailscaled.sock >/dev/null 2>&1 &) && (pgrep -f custom/cam_stream.py >/dev/null || nohup python3 -u /data/openpilot/custom/cam_stream.py >/tmp/cam_stream.log 2>&1 &) && (pgrep -f custom/sentry_monitor.py >/dev/null || PYTHONPATH=/data/openpilot:/data/openpilot/msgq_repo:/data/openpilot/openpilot:/data/openpilot/opendbc_repo nohup python3 -u /data/openpilot/custom/sentry_monitor.py >/tmp/sentry.log 2>&1 &)

exec ./launch_chffrplus.sh
