# SmartE monorepo. `make help` lists the targets.
PY      := .venv/bin/python
SKETCH  := demo/arduino/smarte_house
BUILD   := demo/wokwi/build

.PHONY: help setup test compile rehearse validate hwtest backend live demo ios video

help:
	@echo "make setup     create .venv, install the engine, install the Arduino core"
	@echo "make test      run the tests"
	@echo "make compile   compile the sketch for the Wokwi Uno"
	@echo "make validate  run 365 days for Germany and California and check every promise"
	@echo "make rehearse  run the demo day headless and print its story"
	@echo "make hwtest    real Arduino: upload the traffic-light sketch, test LEDs and photo sensor"
	@echo "make backend   backend + Director on http://localhost:8000 (real Arduino if one is plugged in)"
	@echo "make live      backend in live mode: real time, real weather and prices, the photo sensor (A0) is the sun"
	@echo "make video     backend + the split screen for the demo video (http://localhost:8000/video); DAY=cloudy SECONDS=240"
	@echo "make ios       build the iOS app, install and open it in the booted Simulator"
	@echo "make demo      both: backend, then the app (start the day from the app or the Director)"

setup:
	test -d .venv || python3 -m venv .venv
	$(PY) -m pip install -q --upgrade pip
	$(PY) -m pip install -q -e "engine[dev]"
	@command -v arduino-cli >/dev/null && arduino-cli core install arduino:avr arduino:renesas_uno && arduino-cli lib install Servo \
		|| echo "arduino-cli not found (brew install arduino-cli): only needed to put the sketch on the Arduino"
	$(PY) -m pip install -q -e "backend[dev]"
	@command -v xcodebuild >/dev/null || echo "Xcode not found: only needed for the iOS app"
	@command -v xcodegen >/dev/null || echo "xcodegen not found (brew install xcodegen): only needed for the iOS app"

test:
	$(PY) -m pytest -q engine/tests backend/tests

compile:
	arduino-cli compile --fqbn arduino:avr:uno --output-dir $(BUILD) $(SKETCH)

validate:
	$(PY) -m smarte validate

rehearse:
	$(PY) -m smarte rehearse

hwtest:
	$(PY) -m smarte hwtest

backend:
	$(PY) -m smarte_backend --port auto

live:
	$(PY) -m smarte_backend --port auto --day live

# the split screen for the demo video: DAY = demo-day-de-evening (the cloudy day with a grey evening) | sunny | cloudy | an imported
# day, SECONDS = real seconds per day
DAY ?= demo-day-de-evening
# 05:30 to midnight in one minute: 60 s * 24 h / 18.5 h
SECONDS ?= 77.8
video:
	@echo "Video: http://localhost:8000/video (the day starts at once; R restarts it, Space pauses)"
	(sleep 2 && open "http://localhost:8000/video") &
	$(PY) -m smarte_backend --port auto --day $(DAY) --day-seconds $(SECONDS)

IOS_APP := ios/build/DerivedData/Build/Products/Debug-iphonesimulator/SmartE.app
ios:
	cd ios && xcodegen generate --quiet
	xcrun simctl boot "iPhone 17" 2>/dev/null || true
	open -a Simulator
	xcodebuild -project ios/SmartE.xcodeproj -scheme SmartE -destination 'platform=iOS Simulator,name=iPhone 17' \
		-derivedDataPath ios/build/DerivedData build -quiet
	xcrun simctl install booted $(IOS_APP)
	xcrun simctl launch booted app.smarte.demo

demo: ios
	@echo "Director: http://localhost:8000/director — start a day there or in the app (Demo button)"
	open http://localhost:8000/director
	$(PY) -m smarte_backend --port auto
