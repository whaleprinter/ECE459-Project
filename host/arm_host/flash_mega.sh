#!/bin/bash
# Flashes a compiled sketch (.hex) onto the Mega from the Jetson.
#   ./flash_mega.sh j_mega.ino.hex [port]
# The port defaults to the first /dev/ttyACM*. The web page holds the port,
# so it is stopped first and started again afterwards if it was running.
# avrdude lives in ~/arm/avrdude (the Arduino build for 64-bit ARM, copied
# from the Mac: the Jetson has no internet).
set -e
HEX="$1"
PORT="${2:-$(ls /dev/ttyACM* 2>/dev/null | head -1)}"
AVRDUDE="$HOME/arm/avrdude/bin/avrdude"
CONF="$HOME/arm/avrdude/etc/avrdude.conf"
HOST_DIR="$(cd "$(dirname "$0")" && pwd)"

if [ -z "$HEX" ] || [ ! -f "$HEX" ]; then
  echo "usage: $0 <file.hex> [port]" >&2
  exit 1
fi
if [ -z "$PORT" ]; then
  echo "no /dev/ttyACM* found: is the Mega plugged into the Jetson?" >&2
  exit 1
fi

ui_was_running=0
if pgrep -f "[a]rm_host.py ui" > /dev/null; then
  ui_was_running=1
  echo "stopping the web page (it holds the port)"
  pkill -f "[a]rm_host.py ui"
  sleep 1
fi

echo "flashing $HEX to the Mega on $PORT"
status=0
"$AVRDUDE" -C "$CONF" -p atmega2560 -c wiring -P "$PORT" -b 115200 -D -U "flash:w:$HEX:i" || status=$?

if [ "$ui_was_running" = 1 ]; then
  echo "starting the web page again"
  cd "$HOST_DIR" && (setsid nohup python3 -u arm_host.py ui > "$HOME/arm/arm_ui.log" 2>&1 < /dev/null &)
fi
if [ "$status" != 0 ]; then
  echo "FLASH FAILED (avrdude exit $status)" >&2
  exit "$status"
fi
echo "flashed OK"
