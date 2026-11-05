#!/bin/bash
# SmartE demo — double-click me (or run: bash start_mac.command [arduino-port])
cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is missing. Install it from https://www.python.org/downloads/ and double-click me again."
  read -r -p "Press Enter to close"; exit 1
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'; then
  echo "Python 3.9 or newer is needed (you have $(python3 --version)). Install it from https://www.python.org/downloads/"
  read -r -p "Press Enter to close"; exit 1
fi

echo "1/3 Setting up (first time takes ~30 s) …"
[ -d .venv ] || python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install -q --upgrade pip >/dev/null 2>&1
python -m pip install -q -r requirements.txt || { echo "Installing packages failed."; read -r -p "Press Enter"; exit 1; }

echo "2/3 Running the tests …"
python -m pytest -q -p no:cacheprovider || echo "(some tests failed — the demo will still start)"

PORT_ARG=()
if [ -n "$1" ]; then
  PORT_ARG=(--port "$1")
else
  # use the Arduino automatically if one is plugged in
  ARDUINO=$(ls /dev/cu.usbmodem* 2>/dev/null | head -1)
  [ -n "$ARDUINO" ] && PORT_ARG=(--port "$ARDUINO") && echo "Found an Arduino at $ARDUINO"
fi

echo "3/3 Starting the demo house (1 day = 3 minutes). Your browser opens the dashboard."
echo "    Stop with Ctrl+C."
echo
python -m smarte run --config config/germany.yaml --demo --start 06:00 --open "${PORT_ARG[@]}"
