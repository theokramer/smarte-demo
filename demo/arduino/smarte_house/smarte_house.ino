// SmartE demo house — Arduino UNO R4 WiFi
//
// The Arduino is deliberately "dumb": it reads the photo sensor and switches LEDs and the motor.
// All decisions are made by the Python program on the laptop (python -m smarte run --port ...).
//
// Protocol (115200 baud, one command per line):
//   L <n> <0|1>         LED channel on/off          L 1 1
//                       1-3 rooms, 4 heat pump, 5 water heater, 6 dryer, 7 dishwasher, 8 someone home
//   M <0-255>           motor = washing machine     M 200
//   EV <level> <C|D|I>  EV battery bar + mode       EV 2 C   (C charging, D powering house, I idle)
//   G <B|S|O>           grid: buying / selling / off
//   PING                keep-alive
// Sends back:  "S <0..1023>" (sensor) every 200 ms, "OK", "PONG", "ERR <reason>".
// Failsafe: no message for 5 s -> motor off, grid LEDs off.

// The built-in LED matrix only exists on the UNO R4 WiFi. On a classic Uno (e.g. in Wokwi) it is skipped.
#if defined(ARDUINO_UNOR4_WIFI)
  #include "Arduino_LED_Matrix.h"
  #define HAS_MATRIX 1
#else
  #define HAS_MATRIX 0
#endif

// ---------- wiring: change these to match your house ----------
// LED channels L 1 .. L 8 (each LED with a ~220 Ω resistor). Leave a channel out by using 255.
//                              1 living  2 kitchen  3 office  4 heat pump  5 water heater  6 dryer  7 dishwasher  8 home
const uint8_t ROOM_LED_PINS[] = {2,        3,         4,        10,          13,             A1,      A2,          A3};
const uint8_t EV_LED_PINS[]   = {5, 6, 7, 8};   // EV battery bar, bottom -> top
const uint8_t GRID_BUY_PIN    = 12;             // red LED   = buying from the grid
const uint8_t GRID_SELL_PIN   = 11;             // green LED = selling to the grid
const uint8_t MOTOR_PIN       = 9;              // PWM pin -> transistor / motor driver (NEVER the motor directly)
const uint8_t SENSOR_PIN      = A0;             // photo resistor in a voltage divider (e.g. with 10 kΩ)
const bool    USE_MATRIX      = HAS_MATRIX;     // show the EV battery on the R4's built-in 12x8 LED matrix
// ---------------------------------------------------------------

const uint8_t N_ROOMS = sizeof(ROOM_LED_PINS);
const uint8_t N_EV    = sizeof(EV_LED_PINS);

#if HAS_MATRIX
ArduinoLEDMatrix matrix;
#endif
uint8_t frame[8][12];

String line;
unsigned long lastMsg = 0, lastSensor = 0, lastBlink = 0;
bool blinkOn = false;
uint8_t evLevel = 0;
char evMode = 'I';
char grid = 'O';

void setGrid(char g) {
  grid = g;
  digitalWrite(GRID_BUY_PIN,  g == 'B' ? HIGH : LOW);
  digitalWrite(GRID_SELL_PIN, g == 'S' ? HIGH : LOW);
}

void drawEv() {
  // LED bar: `evLevel` LEDs on. Charging: the next LED blinks. Powering the house: the top lit LED blinks.
  for (uint8_t i = 0; i < N_EV; i++) {
    bool on = i < evLevel;
    if (evMode == 'C' && i == evLevel) on = blinkOn;
    if (evMode == 'D' && evLevel > 0 && i == evLevel - 1) on = blinkOn;
    digitalWrite(EV_LED_PINS[i], on ? HIGH : LOW);
  }
  if (!USE_MATRIX) return;
  // Battery icon on the matrix: outline cols 0..10, rows 1..6, terminal at col 11; fill = level
  memset(frame, 0, sizeof(frame));
  for (uint8_t c = 0; c <= 10; c++) { frame[1][c] = 1; frame[6][c] = 1; }
  for (uint8_t r = 1; r <= 6; r++) { frame[r][0] = 1; frame[r][10] = 1; }
  frame[3][11] = frame[4][11] = 1;
  uint8_t fillCols = (uint8_t)(9.0 * evLevel / N_EV + 0.5);
  if (evMode == 'C' && blinkOn && fillCols < 9) fillCols++;
  for (uint8_t c = 1; c <= fillCols; c++)
    for (uint8_t r = 2; r <= 5; r++) frame[r][c] = 1;
#if HAS_MATRIX
  matrix.renderBitmap(frame, 8, 12);
#endif
}

void handle(String cmd) {
  cmd.trim();
  if (cmd.length() == 0) return;
  lastMsg = millis();
  char type[4] = {0};
  int a = 0; char b = 0;

  if (cmd == "PING") { Serial.println("PONG"); return; }
  if (cmd.startsWith("L ")) {
    int led, on;
    if (sscanf(cmd.c_str(), "L %d %d", &led, &on) == 2 && led >= 1 && led <= N_ROOMS) {
      if (ROOM_LED_PINS[led - 1] != 255) digitalWrite(ROOM_LED_PINS[led - 1], on ? HIGH : LOW);
      Serial.println("OK");
    } else Serial.println("ERR bad L");
  } else if (cmd.startsWith("M ")) {
    if (sscanf(cmd.c_str(), "M %d", &a) == 1) {
      analogWrite(MOTOR_PIN, constrain(a, 0, 255));
      Serial.println("OK");
    } else Serial.println("ERR bad M");
  } else if (cmd.startsWith("EV ")) {
    if (sscanf(cmd.c_str(), "EV %d %c", &a, &b) == 2) {
      evLevel = constrain(a, 0, N_EV);
      evMode = (b == 'C' || b == 'D') ? b : 'I';
      drawEv();
      Serial.println("OK");
    } else Serial.println("ERR bad EV");
  } else if (cmd.startsWith("G ")) {
    if (sscanf(cmd.c_str(), "%3s %c", type, &b) == 2 && (b == 'B' || b == 'S' || b == 'O')) {
      setGrid(b);
      Serial.println("OK");
    } else Serial.println("ERR bad G");
  } else {
    Serial.println("ERR unknown");
  }
}

void setup() {
  Serial.begin(115200);
  for (uint8_t i = 0; i < N_ROOMS; i++) if (ROOM_LED_PINS[i] != 255) pinMode(ROOM_LED_PINS[i], OUTPUT);
  for (uint8_t i = 0; i < N_EV; i++)    pinMode(EV_LED_PINS[i], OUTPUT);
  pinMode(GRID_BUY_PIN, OUTPUT);
  pinMode(GRID_SELL_PIN, OUTPUT);
  pinMode(MOTOR_PIN, OUTPUT);
  analogWrite(MOTOR_PIN, 0);
#if HAS_MATRIX
  matrix.begin();
#endif
  drawEv();
  Serial.println("HELLO smarte-house 1");
}

void loop() {
  // read commands (non-blocking)
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') { handle(line); line = ""; }
    else if (c != '\r' && line.length() < 40) line += c;
  }

  unsigned long now = millis();

  // photo sensor, averaged, 5x per second
  if (now - lastSensor >= 200) {
    lastSensor = now;
    long sum = 0;
    for (uint8_t i = 0; i < 8; i++) sum += analogRead(SENSOR_PIN);
    Serial.print("S ");
    Serial.println(sum / 8);
  }

  // blink for charging / powering the house
  if (now - lastBlink >= 400) {
    lastBlink = now;
    blinkOn = !blinkOn;
    if (evMode != 'I') drawEv();
  }

  // failsafe: laptop gone quiet -> stop the motor
  if (lastMsg && now - lastMsg > 5000) {
    analogWrite(MOTOR_PIN, 0);
    setGrid('O');
    lastMsg = 0;
    Serial.println("ERR failsafe: no commands for 5 s, motor stopped");
  }
}
