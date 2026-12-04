#!/bin/bash
# Starts the page turner when the Jetson boots. The desktop's startup entry
# (page-turner.desktop, in ~/.config/autostart) runs this when lalitha logs in,
# and the Jetson logs lalitha in by itself at power-on, so this runs at boot,
# inside the screen session the display needs. It runs start.sh: the book
# camera, the app, the keypad reader and the display. Each boot is logged in
# ~/arm/autostart.log.
#
# Install or remove (docs/GUIDE.md):
#   cp ~/arm/arm_host/page-turner.desktop ~/.config/autostart/
#   rm ~/.config/autostart/page-turner.desktop
LOG="$HOME/arm/autostart.log"
mkdir -p "$HOME/arm"
{
  echo "=== $(date) boot start"
  # The Mega and the camera show up on USB a few seconds after login; the app
  # finds the Mega again by itself, and the camera is retried by start.sh's wait.
  sleep 5
  "$HOME/arm/arm_host/start.sh"
  echo "=== $(date) start.sh exited $?"
} >> "$LOG" 2>&1
# keep the log from growing without end
tail -n 400 "$LOG" > "$LOG.tmp" 2>/dev/null && mv "$LOG.tmp" "$LOG"
