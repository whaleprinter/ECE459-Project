#!/bin/bash
# Shows the keypad panel full screen on the Jetson's HDMI display.
#   ~/arm/arm_host/display.sh          start it (it waits for the app)
#   ~/arm/arm_host/display.sh stop     take it off the screen
# It runs Chromium in its own profile, starts it again if it crashes, and keeps
# the screen from blanking while it is up (as a video player does). It also
# turns the desktop's lock screen off and unlocks it: there is no keyboard.
# The display itself takes no input: the number pad drives it (keypad.py).
PROFILE="$HOME/.config/page-turner-display"
STOPFILE="$PROFILE.stop"
SCALE="${PAGE_TURNER_DISPLAY_SCALE:-1.25}"   # 1024 x 768 shows as 819 x 614
export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-/run/user/$(id -u)/gdm/Xauthority}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=/run/user/$(id -u)/bus}"

answers() {
  python3 - "$1" <<'P' 2>/dev/null
import sys, urllib.request
urllib.request.urlopen(sys.argv[1], timeout=2).read()
P
}

case "$1" in
  stop)
    touch "$STOPFILE"
    pkill -f "[d]isplay.sh run"
    pkill -f "[p]age-turner-display" && echo "display stopped" || echo "display was not running"
    exit 0 ;;
  run) ;;
  *)
    if pgrep -f "[d]isplay.sh run" > /dev/null; then echo "display already running"; exit 0; fi
    rm -f "$STOPFILE"
    setsid nohup "$0" run > "$HOME/arm/display.log" 2>&1 < /dev/null &
    echo "display starting: it shows once the app answers (log: ~/arm/display.log)"
    exit 0 ;;
esac

# The machine has no keyboard, so the desktop must never sit behind its lock
# screen: the Jetson logs in by itself and then locks at once. Turn the lock
# off, and unlock the screen session, now and every 50 s while this runs.
unlock() {
  gsettings set org.gnome.desktop.lockdown disable-lock-screen true 2>/dev/null
  gsettings set org.gnome.desktop.screensaver lock-enabled false 2>/dev/null
  seat=$(loginctl list-sessions --no-legend 2>/dev/null | awk '$4 == "seat0" {print $1; exit}')
  [ -n "$seat" ] && loginctl unlock-session "$seat" 2>/dev/null
}
unlock
( while [ ! -e "$STOPFILE" ]; do unlock; xdg-screensaver reset 2>/dev/null; sleep 50; done ) &

while [ ! -e "$STOPFILE" ]; do
  URL=""
  for host in 127.0.0.1 192.168.55.1; do
    if answers "http://$host:8000/api/state?client=display"; then URL="http://$host:8000/panel"; break; fi
  done
  if [ -z "$URL" ]; then sleep 3; continue; fi
  echo "$(date) showing $URL"
  chromium-browser --kiosk "$URL" --user-data-dir="$PROFILE" --no-first-run --noerrdialogs \
    --disable-infobars --disable-session-crashed-bubble --disable-translate --disable-features=TranslateUI \
    --password-store=basic --check-for-update-interval=31536000 --overscroll-history-navigation=0 \
    --force-device-scale-factor="$SCALE" > /dev/null 2>&1
  echo "$(date) Chromium exited"
  sleep 3
done
