#!/bin/bash
# SmartE video screen — double-click me (Mac).
# Sets everything up the first time, then starts the house and opens the video screen in your browser.
# Optional: bash start_video.command cloudy 180   (which day, and how many real seconds a whole day takes)
cd "$(dirname "$0")" || exit 1
DAY="${1:-demo-day-de-evening}"
DAY_SECONDS="${2:-77.8}"          # 77.8 s per 24 h = 05:30 to midnight in one minute

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 is missing. Install it from https://www.python.org/downloads/ and double-click me again."
  read -r -p "Press Enter to close"; exit 1
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'; then
  echo "Python 3.9 or newer is needed (you have $(python3 --version)). Install it from https://www.python.org/downloads/"
  read -r -p "Press Enter to close"; exit 1
fi

echo "1/2 Setting up (the first time takes about a minute) …"
[ -d .venv ] || python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install -q --upgrade pip >/dev/null 2>&1
python -m pip install -q -e "engine[dev]" -e "backend[dev]" || { echo "Installing packages failed."; read -r -p "Press Enter"; exit 1; }

echo "2/2 Starting the house. Your browser opens the video screen."
echo "    Keys in the browser: R restart the day · Space pause · F full screen · G green house area · D pick another day"
echo "    Stop with Ctrl+C here."
echo
(sleep 3 && open "http://localhost:8000/video") &
python -m smarte_backend --port auto --day "$DAY" --day-seconds "$DAY_SECONDS"
