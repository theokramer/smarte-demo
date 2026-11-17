// SmartE light + washer — Arduino UNO R4 WiFi (also compiles for a classic Uno, without the LED matrix)
//
// The first real-hardware house: two LEDs, a servo as the washing machine and a photo sensor.
// The laptop decides, the Arduino only shows it.
//   GREEN = we use our own energy (sun, car) and sell what's left
//   RED   = we buy from the grid to power the house
//   SERVO = the washing machine: swings back and forth while it runs, rests in the middle when it's off
//
// Protocol (115200 baud, one command per line):
//   T <R|G|O>        light: red / green / off                 T G
//   M <0-255>        washing machine: 0 off, >0 runs (faster)  M 200
//   LED <R|G> <0|1>  one LED (hardware test)                   LED R 1
//   HELLO?           asks who's there -> "HELLO smarte-light 2"
//   PING             keep-alive -> "PONG"
// Sends back: "S <0..1023>" (photo sensor) every 200 ms, "RAW <A0> <A1> … <A5>" once a second (finds the sensor pin),
//             "OK", "ERR <reason>".
// Failsafe: nothing from the laptop for 5 s -> washer stops, red blinks ("the laptop isn't talking to me").
//
// Servo wiring: brown/black -> GND, red -> 5V, orange/yellow (signal) -> pin 9.

#include <Servo.h>

#if defined(ARDUINO_UNOR4_WIFI)
  #include "Arduino_LED_Matrix.h"
  #define HAS_MATRIX 1
#else
  #define HAS_MATRIX 0
#endif

// ---------- wiring ----------
const uint8_t RED_PIN    = 8;    // each LED with a resistor (220 Ω – 1 kΩ) to GND
const uint8_t SERVO_PIN  = 9;    // servo signal (the washing machine)
const uint8_t GREEN_PIN  = 10;
const uint8_t SENSOR_PIN = A0;   // photo resistor + 10 kΩ voltage divider
const uint8_t REST_DEG = 90, LOW_DEG = 35, HIGH_DEG = 145;   // washer: rest position and swing
// ----------------------------

const unsigned long FAILSAFE_MS = 5000;

#if HAS_MATRIX
ArduinoLEDMatrix matrix;
#endif
uint8_t frame[8][12];
Servo washer;

// 8 x 12 pictures for the built-in matrix
const char* SUN[8]   = {"..#..##..#..", "...#....#...", "....####....", ".##.####.##.",
                        ".##.####.##.", "....####....", "...#....#...", "..#..##..#.."};
const char* BOLT[8]  = {"......##....", ".....##.....", "....##......", "...######...",
                        "......##....", ".....##.....", "....##......", "...#........"};

String line;
unsigned long lastMsg = 0, lastSensor = 0, lastRaw = 0, lastBlink = 0, lastStep = 0;
bool talking = false, blinkOn = false;
char light = 'O';
int speed = 0;           // 0 = washer off
int angle = REST_DEG, dir = 1;

void draw(const char* pic[8]) {
#if HAS_MATRIX
  for (uint8_t r = 0; r < 8; r++)
    for (uint8_t c = 0; c < 12; c++) frame[r][c] = pic ? (pic[r][c] == '#') : 0;
  matrix.renderBitmap(frame, 8, 12);
#endif
}

void setLeds(bool r, bool g) {
  digitalWrite(RED_PIN, r ? HIGH : LOW);
  digitalWrite(GREEN_PIN, g ? HIGH : LOW);
}

void setLight(char c) {
  light = c;
  setLeds(c == 'R', c == 'G');
  draw(c == 'G' ? SUN : c == 'R' ? BOLT : nullptr);
}

void setWasher(int s) {
  speed = constrain(s, 0, 255);
  if (speed == 0) { angle = REST_DEG; washer.write(angle); }
}

void stepWasher(unsigned long now) {
  if (speed == 0) return;
  // faster speed -> shorter pause between steps (about 1 swing per second at 200)
  unsigned long every = map(speed, 1, 255, 25, 4);
  if (now - lastStep < every) return;
  lastStep = now;
  angle += dir * 2;
  if (angle >= HIGH_DEG) { angle = HIGH_DEG; dir = -1; }
  if (angle <= LOW_DEG)  { angle = LOW_DEG;  dir = 1; }
  washer.write(angle);
}

uint8_t pinFor(char c) {
  return c == 'R' ? RED_PIN : c == 'G' ? GREEN_PIN : 255;
}

void handle(String cmd) {
  cmd.trim();
  if (cmd.length() == 0) return;
  lastMsg = millis();
  if (!talking) { talking = true; setLight(light); }
  char c = 0; int v = 0;

  if (cmd == "PING") { Serial.println("PONG"); return; }
  if (cmd == "HELLO?") { Serial.println("HELLO smarte-light 2"); return; }
  if (cmd.startsWith("T ")) {
    if (sscanf(cmd.c_str(), "T %c", &c) == 1 && (c == 'R' || c == 'G' || c == 'O' || c == 'Y')) {
      setLight(c == 'Y' ? 'O' : c);
      Serial.println("OK");
    } else Serial.println("ERR bad T");
  } else if (cmd.startsWith("M ")) {
    if (sscanf(cmd.c_str(), "M %d", &v) == 1) { setWasher(v); Serial.println("OK"); }
    else Serial.println("ERR bad M");
  } else if (cmd.startsWith("LED ")) {
    if (sscanf(cmd.c_str(), "LED %c %d", &c, &v) == 2 && pinFor(c) != 255) {
      digitalWrite(pinFor(c), v ? HIGH : LOW);
      Serial.println("OK");
    } else Serial.println("ERR bad LED");
  } else {
    Serial.println("ERR unknown");
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(RED_PIN, OUTPUT);
  pinMode(GREEN_PIN, OUTPUT);
  washer.attach(SERVO_PIN);
  washer.write(REST_DEG);
#if HAS_MATRIX
  matrix.begin();
#endif
  setLight('R'); delay(250); setLight('G'); delay(250); setLight('O');   // lamp test
  Serial.println("HELLO smarte-light 2");
}

void loop() {
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n') { handle(line); line = ""; }
    else if (ch != '\r' && line.length() < 40) line += ch;
  }
  unsigned long now = millis();
  stepWasher(now);
  if (now - lastSensor >= 200) {
    lastSensor = now;
    Serial.print("S ");
    Serial.println(analogRead(SENSOR_PIN));
  }
  if (now - lastRaw >= 1000) {
    lastRaw = now;
    Serial.print("RAW");
    const uint8_t pins[] = {A0, A1, A2, A3, A4, A5};
    for (uint8_t i = 0; i < 6; i++) { Serial.print(' '); Serial.print(analogRead(pins[i])); }
    Serial.println();
  }
  // failsafe: the laptop went quiet -> washer stops, red blinks
  if (talking && now - lastMsg > FAILSAFE_MS) {
    talking = false;
    setWasher(0);
    draw(nullptr);
  }
  if (!talking && now - lastBlink >= 500) {
    lastBlink = now;
    blinkOn = !blinkOn;
    setLeds(blinkOn, false);
  }
}
