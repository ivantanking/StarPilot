#!/usr/bin/env bash
(mkdir -p /data/params/d && echo -n 0 > /data/params/d/StarPortEnabled) && (pgrep -x tailscaled >/dev/null || sudo nohup /data/tailscale/tailscaled --state=/data/tailscale/tailscaled.state --socket=/data/tailscale/tailscaled.sock >/dev/null 2>&1 &) && (pgrep -f custom/cam_stream.py >/dev/null || nohup python3 -u /data/openpilot/custom/cam_stream.py >/tmp/cam_stream.log 2>&1 &) && (pgrep -f custom/sentry_monitor.py >/dev/null || PYTHONPATH=/data/openpilot:/data/openpilot/msgq_repo:/data/openpilot/openpilot:/data/openpilot/opendbc_repo nohup python3 -u /data/openpilot/custom/sentry_monitor.py >/tmp/sentry.log 2>&1 &)

export PASSIVE="0"
export NOBOARD="1"
export SIMULATION="1"
export SKIP_FW_QUERY="1"
export FINGERPRINT="HONDA_CIVIC_2022"

export BLOCK="${BLOCK},camerad,loggerd,encoderd,micd,logmessaged,manage_athenad"
if [[ "$CI" ]]; then
  # TODO: offscreen UI should work
  export BLOCK="${BLOCK},ui"
fi

python3 -c "from openpilot.selfdrive.test.helpers import set_params_enabled; set_params_enabled()"

SCRIPT_DIR=$(dirname "$0")
OPENPILOT_DIR=$SCRIPT_DIR/../../

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null && pwd )"
cd "$OPENPILOT_DIR/system/manager" && exec ./manager.py
