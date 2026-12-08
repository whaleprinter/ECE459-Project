#!/bin/bash
# Starts the page turner on the Jetson: the book camera, then the app.
#   ~/arm/arm_host/start.sh
# Safe to run again: whatever is already running is left alone. That matters,
# because starting the app opens the port, which resets the Mega.
# The app listens on 192.168.55.1 (the USB link to the Mac) and 127.0.0.1 (the
# display on the Jetson); PAGE_TURNER_HOST replaces that list. The camera only
# needs to answer the app, so it listens on 127.0.0.1.
VISION="$HOME/vision"
APP="$HOME/arm/arm_host"
HOSTS="${PAGE_TURNER_HOST:-192.168.55.1,127.0.0.1}"
FIRST="${HOSTS%%,*}"

answers() {   # answers URL: true once something replies
  python3 - "$1" <<'P' 2>/dev/null
import sys, urllib.request
urllib.request.urlopen(sys.argv[1], timeout=2).read()
P
}
wait_for() {  # wait_for URL SECONDS NAME
  for _ in $(seq 1 "$2"); do
    answers "$1" && { echo "$3 is up"; return 0; }
    sleep 1
  done
  echo "$3 did not answer after $2 s: see its log" >&2
  return 1
}

status=0
if pgrep -f "[b]ookcam.py serve" > /dev/null; then
  echo "book camera already running"
else
  echo "starting the book camera"
  # exec: the subshell becomes the program, so nothing is left holding this script's output (an ssh session would hang)
  (cd "$VISION" && exec setsid nohup python3 -u bookcam.py serve --host 127.0.0.1 > "$VISION/serve.log" 2>&1 < /dev/null) &
  wait_for "http://127.0.0.1:8001/api/status" 30 "book camera" || status=1
fi

if pgrep -f "[a]rm_host.py ui" > /dev/null; then
  echo "app already running (the Mega was not reset)"
else
  echo "starting the app (this resets the Mega: set the arm up again)"
  (cd "$APP" && exec setsid nohup python3 -u arm_host.py ui --host "$HOSTS" > "$HOME/arm/arm_ui.log" 2>&1 < /dev/null) &
  wait_for "http://$FIRST:8000/api/state" 20 "app" || status=1
fi

if pgrep -f "[k]eypad.py" > /dev/null; then
  echo "keypad reader already running"
else
  echo "starting the keypad reader"
  (cd "$APP" && exec setsid nohup python3 -u keypad.py > "$HOME/arm/keypad.log" 2>&1 < /dev/null) &
fi

"$APP/display.sh"       # the panel on the HDMI screen; does nothing if it is already up

echo
echo "main screen     http://$FIRST:8000"
echo "console screen  http://$FIRST:8000/console"
exit $status
