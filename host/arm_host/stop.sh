#!/bin/bash
# Stops the app and the book camera on the Jetson.
#   ~/arm/arm_host/stop.sh
# A running session ends here, though everything scanned so far is kept. The
# next start resets the Mega. This does not stop the arm: use the emergency stop
# first, because moves already queued on the Mega keep running without the app.
pkill -f "[k]eypad.py" && echo "keypad reader stopped" || echo "keypad reader was not running"
pkill -f "[a]rm_host.py ui" && echo "app stopped" || echo "app was not running"
pkill -f "[b]ookcam.py serve" && echo "book camera stopped" || echo "book camera was not running"
