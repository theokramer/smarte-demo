# SmartE monorepo. `make help` lists the targets.
PY      := .venv/bin/python
SKETCH  := demo/arduino/smarte_house
BUILD   := demo/wokwi/build

.PHONY: help setup test compile rehearse

help:
	@echo "make setup     create .venv, install the engine, install the Arduino core"
	@echo "make test      run the tests"
	@echo "make compile   compile the sketch for the Wokwi Uno"
	@echo "make rehearse  run the demo day headless and print its story (arrives in M1)"

setup:
	test -d .venv || python3 -m venv .venv
	$(PY) -m pip install -q --upgrade pip
	$(PY) -m pip install -q -e "engine[dev]"
	@command -v arduino-cli >/dev/null && arduino-cli core install arduino:avr \
		|| echo "arduino-cli not found (brew install arduino-cli): only needed for the Wokwi house"
	@command -v xcodebuild >/dev/null || echo "Xcode not found: only needed for the iOS app"

test:
	$(PY) -m pytest -q engine/tests

compile:
	arduino-cli compile --fqbn arduino:avr:uno --output-dir $(BUILD) $(SKETCH)

rehearse:
	@echo "make rehearse arrives in milestone 1" && exit 1
