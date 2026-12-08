#include <Arduino.h>

// Pin map from the Page Turner Mega Shield PCB design.
constexpr uint8_t THETA_DIR_PIN = 45;
constexpr uint8_t THETA_STEP_PIN = 47;
constexpr uint8_t THETA_ENABLE_PIN = 35;
constexpr uint8_t THETA_MS_PINS[] = {53, 51, 49};
constexpr uint8_t RADIAL_DIR_PIN = 33;
constexpr uint8_t RADIAL_STEP_PIN = 31;
constexpr uint8_t RADIAL_ENABLE_PIN = 23;
constexpr uint8_t RADIAL_MS_PINS[] = {25, 27, 29};
constexpr uint8_t PUMP_PIN = 4;  // Active-high shield relay

constexpr unsigned int TEST_STEPS = 200;
constexpr unsigned int PULSE_HIGH_US = 10;
constexpr unsigned int PULSE_LOW_US = 1990;
constexpr unsigned long PUMP_TEST_MS = 3000;

// PCB design uses normally closed contacts to GND.
// Released = LOW; pressed or disconnected = HIGH.
// Diagnostic reporting only: switches do not stop motor motion.
constexpr uint8_t LIMIT_PINS[] = {9, 22, 10, 48};
const char* const LIMIT_NAMES[] = {"Theta MIN", "Theta MAX", "R MIN", "R MAX"};
constexpr uint8_t LIMIT_COUNT = 4;
constexpr unsigned long DEBOUNCE_MS = 25;
uint8_t lastLimitRead[LIMIT_COUNT];
uint8_t stableLimitRead[LIMIT_COUNT];
unsigned long limitChangedAt[LIMIT_COUNT];

void printLimit(uint8_t index, uint8_t level) {
  Serial.print(LIMIT_NAMES[index]);
  Serial.print(F(" (D"));
  Serial.print(LIMIT_PINS[index]);
  Serial.print(F("): "));
  Serial.println(level == HIGH ? F("OPEN - pressed or disconnected")
                               : F("CLOSED - released"));
}

void pollLimits() {
  const unsigned long now = millis();
  for (uint8_t index = 0; index < LIMIT_COUNT; ++index) {
    const uint8_t level = digitalRead(LIMIT_PINS[index]);
    if (level != lastLimitRead[index]) {
      lastLimitRead[index] = level;
      limitChangedAt[index] = now;
    }
    if (level != stableLimitRead[index] &&
        now - limitChangedAt[index] >= DEBOUNCE_MS) {
      stableLimitRead[index] = level;
      printLimit(index, level);
    }
  }
}

void printAllLimits() {
  Serial.println(F("Limit inputs (instantaneous readings):"));
  for (uint8_t index = 0; index < LIMIT_COUNT; ++index) {
    printLimit(index, digitalRead(LIMIT_PINS[index]));
  }
}

void jog(uint8_t dirPin, uint8_t stepPin, uint8_t enablePin, uint8_t direction) {
  digitalWrite(dirPin, direction);
  digitalWrite(enablePin, LOW);
  delayMicroseconds(10);

  for (unsigned int step = 0; step < TEST_STEPS; ++step) {
    digitalWrite(stepPin, HIGH);
    delayMicroseconds(PULSE_HIGH_US);
    digitalWrite(stepPin, LOW);
    delayMicroseconds(PULSE_LOW_US);
    pollLimits();
  }

  Serial.println(F("Jog complete. Driver remains enabled."));
}

void setup() {
  digitalWrite(PUMP_PIN, LOW);
  pinMode(PUMP_PIN, OUTPUT);

  // Start with both A4988 outputs disabled.
  digitalWrite(THETA_ENABLE_PIN, HIGH);
  pinMode(THETA_ENABLE_PIN, OUTPUT);
  digitalWrite(RADIAL_ENABLE_PIN, HIGH);
  pinMode(RADIAL_ENABLE_PIN, OUTPUT);

  // A4988 MS1/MS2/MS3 all HIGH selects 1/16 microstepping.
  for (uint8_t pin : THETA_MS_PINS) {
    pinMode(pin, OUTPUT);
    digitalWrite(pin, HIGH);
  }
  for (uint8_t pin : RADIAL_MS_PINS) {
    pinMode(pin, OUTPUT);
    digitalWrite(pin, HIGH);
  }

  pinMode(THETA_DIR_PIN, OUTPUT);
  pinMode(THETA_STEP_PIN, OUTPUT);
  digitalWrite(THETA_STEP_PIN, LOW);
  pinMode(RADIAL_DIR_PIN, OUTPUT);
  pinMode(RADIAL_STEP_PIN, OUTPUT);
  digitalWrite(RADIAL_STEP_PIN, LOW);

  // Keep both drivers energized for holding-torque and ENABLE measurements.
  digitalWrite(THETA_ENABLE_PIN, LOW);
  digitalWrite(RADIAL_ENABLE_PIN, LOW);

  for (uint8_t index = 0; index < LIMIT_COUNT; ++index) {
    pinMode(LIMIT_PINS[index], INPUT_PULLUP);
    lastLimitRead[index] = digitalRead(LIMIT_PINS[index]);
    stableLimitRead[index] = lastLimitRead[index];
    limitChangedAt[index] = millis();
  }

  Serial.begin(115200);
  Serial.println(F("Both drivers enabled. e = enable both; d = disable both"));
  Serial.println(F("1 = theta enable; 2 = theta disable"));
  Serial.println(F("3 = radial enable; 4 = radial disable"));
  Serial.println(F("Jog commands enable the selected motor."));
  Serial.println(F("t/T = theta forward/reverse"));
  Serial.println(F("r/R = radial forward/reverse"));
  Serial.println(F("p = pump on for three seconds"));
  Serial.println(F("l = print all limit inputs; changes print automatically"));
  Serial.println(F("NC wiring: released = CLOSED; pressed = OPEN."));
  Serial.println(F("Limit test reports only; it does not stop motors."));
  printAllLimits();
}

void loop() {
  pollLimits();
  if (Serial.available() == 0) {
    return;
  }

  switch (Serial.read()) {
    case 'l':
      printAllLimits();
      break;
    case '1':
      digitalWrite(THETA_ENABLE_PIN, LOW);
      Serial.println(F("Theta enabled."));
      break;
    case '2':
      digitalWrite(THETA_ENABLE_PIN, HIGH);
      Serial.println(F("Theta disabled."));
      break;
    case '3':
      digitalWrite(RADIAL_ENABLE_PIN, LOW);
      Serial.println(F("Radial enabled."));
      break;
    case '4':
      digitalWrite(RADIAL_ENABLE_PIN, HIGH);
      Serial.println(F("Radial disabled."));
      break;
    case 'e':
      digitalWrite(THETA_ENABLE_PIN, LOW);
      digitalWrite(RADIAL_ENABLE_PIN, LOW);
      Serial.println(F("Both drivers enabled."));
      break;
    case 'd':
      digitalWrite(THETA_ENABLE_PIN, HIGH);
      digitalWrite(RADIAL_ENABLE_PIN, HIGH);
      Serial.println(F("Both drivers disabled."));
      break;
    case 't':
      jog(THETA_DIR_PIN, THETA_STEP_PIN, THETA_ENABLE_PIN, HIGH);
      break;
    case 'T':
      jog(THETA_DIR_PIN, THETA_STEP_PIN, THETA_ENABLE_PIN, LOW);
      break;
    case 'r':
      jog(RADIAL_DIR_PIN, RADIAL_STEP_PIN, RADIAL_ENABLE_PIN, HIGH);
      break;
    case 'R':
      jog(RADIAL_DIR_PIN, RADIAL_STEP_PIN, RADIAL_ENABLE_PIN, LOW);
      break;
    case 'p': {
      Serial.println(F("Pump ON"));
      digitalWrite(PUMP_PIN, HIGH);
      const unsigned long pumpStartedAt = millis();
      while (millis() - pumpStartedAt < PUMP_TEST_MS) {
        pollLimits();
      }
      digitalWrite(PUMP_PIN, LOW);
      Serial.println(F("Pump OFF"));
      break;
    }
    case '\r':
    case '\n':
      break;
    default:
      Serial.println(F("Use 1/2 (theta on/off), 3/4 (radial on/off), t/T, r/R, p, e, d, l."));
      break;
  }
}
