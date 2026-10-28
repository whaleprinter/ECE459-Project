/* Step 8: read the limit switches (they don't stop anything yet).
   Built on step 7. Four switches, one at each end of each axis:
     theta_min  arm at its low-angle end (0 deg side, horizontal right)
     theta_max  arm at its high-angle end (left)
     r_min      carriage at the inner end (near the pivot)
     r_max      carriage fully extended
   Wire each between its pin and GND. Use the switch's C and NC terminals
   (normally closed): a broken wire then reads as pressed, which is the safe
   way to fail, and the closed contact holds the pin firmly low, which
   resists motor noise. The pins use the Mega's internal pull-ups.

   Commands (Serial Monitor at 115200 baud, line ending "Newline"):
     T <deg>   move theta to this angle      e.g. T 45   or  t45
     R <mm>    move r to this position       e.g. R 12.5
     P         print the position
     S         print every switch and its blip count since the last S
   Whenever a switch is pressed or released the sketch prints a line like
   "switch r_max pressed". Moves still ignore the switches (that is step 9).

   A press only counts once the switch reads pressed for LIMIT_FILTER_US
   without a break. Anything shorter is counted as a "blip": contact bounce
   when you press or release a switch, or electrical noise otherwise.

   Done when, for each switch:
   1. Pressing it by hand prints the right name (if not, fix the pin numbers).
   2. Holding it pressed and wiggling its wire never prints "released".
   3. With nothing touching the switches, run moves (T and R back and forth),
      then type S: no presses were printed and the blip counts are 0 or
      close to it. Blips that grow while a motor runs mean the switch wiring
      picks up motor noise: twist the switch wires together, route them away
      from the motor wires, or add a 100 nF capacitor from the pin to GND.

   Careful, the switches don't protect anything yet. The TEMP limits below
   are counted from the power-up position, so power up with the arm and
   carriage at the low end of where they may go. */

#include <stdlib.h>
#include <math.h>
#include <ctype.h>

// Define stepper motor connections:
// theta motor: same pins as the original sketch
#define THETA_DIR_PIN  2
#define THETA_STEP_PIN 3
// r (lead screw) motor: the second A4988
#define R_DIR_PIN      4
#define R_STEP_PIN     5

#define AXIS_THETA 0
#define AXIS_R     1

// ======================= TUNE =======================

// Set to 1 if an axis turns the wrong way (instead of swapping motor wires).
// Aim for: +theta turns the arm counterclockwise seen from above,
//          +r moves the carriage away from the pivot.
#define THETA_DIR_INVERT 0
#define R_DIR_INVERT     0

// Design numbers (what the mechanism should be)
#define FULL_STEPS_PER_REV 200
#define MICROSTEPS         16      // MS1/MS2/MS3 all HIGH on the A4988
#define THETA_MOTOR_TEETH  13
#define THETA_ARM_TEETH    96
#define LEAD_SCREW_LEAD_MM 8.0f    // carriage travel per screw revolution

// Calibration factors from step 3, 1.0 = trust the design numbers
#define THETA_CAL_FACTOR 1.0f
#define R_CAL_FACTOR     1.0f

// Measured steps per unit, typed in directly. 0 = not used.
#define THETA_STEPS_PER_DEG_MEASURED 0.0f
#define R_STEPS_PER_MM_MEASURED      0.0f

// Normal speeds (about 70% of what the step 4 stall test found)
#define THETA_SPEED_DEG_S 40.0f    // 2626 steps/s
#define R_SPEED_MM_S      2.5f     // 1000 steps/s
#define MAX_STEP_RATE     20000.0f // steps/s, never asked for more than this

// Ramps: every move starts and ends at the start speed and changes speed by
// at most the acceleration
#define THETA_ACCEL_DEG_S2 120.0f   // 7877 steps/s^2
#define R_ACCEL_MM_S2      20.0f    // 8000 steps/s^2
#define THETA_START_DEG_S  5.0f     // 328 steps/s
#define R_START_MM_S       1.0f     // 400 steps/s

// Temporary software limits, from the power-up position (homing comes in step 10)
#define TEMP_THETA_MIN_DEG 0.0f
#define TEMP_THETA_MAX_DEG 120.0f   // the real sweep is under 180 deg
#define TEMP_R_MIN_MM      0.0f
#define TEMP_R_MAX_MM      190.0f   // the whole safe r travel, measured 2026-10-27

// Limit switches: pin numbers, -1 = not fitted
#define LIMIT_THETA_MIN_PIN 8    // arm at its low-angle end (0 deg side)
#define LIMIT_THETA_MAX_PIN -1   // right end: set to 9 once the second switch is installed
#define LIMIT_R_MIN_PIN     -1   // carriage at the inner end (not fitted yet)
#define LIMIT_R_MAX_PIN     -1   // carriage fully extended (not fitted yet)
#define LIMIT_NC            1    // 1 = normally closed (C + NC terminals), 0 = normally open (C + NO)
#define LIMIT_FILTER_US     1000 // must read pressed this long, without a break, to count

#define LINE_LEN 32

// ====================================================

#define STEPS_PER_MOTOR_REV (FULL_STEPS_PER_REV * MICROSTEPS)   // 3200

constexpr float THETA_STEPS_PER_DEG_DESIGN =
    (float)STEPS_PER_MOTOR_REV * THETA_ARM_TEETH / THETA_MOTOR_TEETH / 360.0f;   // 65.64 with 96T/13T
constexpr float R_STEPS_PER_MM_DESIGN = (float)STEPS_PER_MOTOR_REV / LEAD_SCREW_LEAD_MM;   // 400

// What the sketch really uses
constexpr float THETA_STEPS_PER_DEG = THETA_STEPS_PER_DEG_MEASURED > 0
    ? THETA_STEPS_PER_DEG_MEASURED : THETA_STEPS_PER_DEG_DESIGN * THETA_CAL_FACTOR;
constexpr float R_STEPS_PER_MM = R_STEPS_PER_MM_MEASURED > 0
    ? R_STEPS_PER_MM_MEASURED : R_STEPS_PER_MM_DESIGN * R_CAL_FACTOR;

const int dirPin[2]  = { THETA_DIR_PIN, R_DIR_PIN };
const int stepPin[2] = { THETA_STEP_PIN, R_STEP_PIN };
const bool dirInvert[2] = { THETA_DIR_INVERT, R_DIR_INVERT };
const float stepsPerUnit[2] = { THETA_STEPS_PER_DEG, R_STEPS_PER_MM };
const float accelUnits[2] = { THETA_ACCEL_DEG_S2, R_ACCEL_MM_S2 };
const float startUnits[2] = { THETA_START_DEG_S, R_START_MM_S };

long position[2] = { 0, 0 };   // where each axis is, in steps from the power-up position

// Limit switch k belongs to axis k / 2: k even = its low end, k odd = its high end
const int limitPin[4] = { LIMIT_THETA_MIN_PIN, LIMIT_THETA_MAX_PIN, LIMIT_R_MIN_PIN, LIMIT_R_MAX_PIN };
const char *const limitName[4] = { "theta_min", "theta_max", "r_min", "r_max" };
bool limitPressed[4];          // the filtered state, what the rest of the sketch believes
bool limitRaw[4];              // the last raw reading
unsigned long limitRawSinceUs[4];
unsigned int limitBlips[4];    // raw changes that went back before they counted
bool limitChanged[4];          // pressed/released not printed yet

// Serial input
char line[LINE_LEN];
int lineLen = 0;
bool lineTooLong = false;

// Raw reading: true if the switch is pressed right now
bool readLimitRaw(int sw) {
  bool high = digitalRead(limitPin[sw]) == HIGH;
  return LIMIT_NC ? high : !high;   // NC: pressing opens the contact and the pull-up wins
}

// Reads all switches and applies the filter. Called all the time, also
// inside moves, so a short press during a move is not missed.
void pollLimits() {
  unsigned long now = micros();
  for (int sw = 0; sw < 4; sw++) {
    if (limitPin[sw] < 0) continue;
    bool raw = readLimitRaw(sw);
    if (raw != limitRaw[sw]) {                  // the raw reading changed
      if (raw == limitPressed[sw]) limitBlips[sw]++;   // went back before it counted
      limitRaw[sw] = raw;
      limitRawSinceUs[sw] = now;
    } else if (raw != limitPressed[sw] && now - limitRawSinceUs[sw] >= LIMIT_FILTER_US) {
      limitPressed[sw] = raw;                   // steady long enough: accept it
      limitChanged[sw] = true;
    }
  }
}

// Prints "switch <name> pressed/released" for every change since the last call
void reportLimitChanges() {
  for (int sw = 0; sw < 4; sw++) {
    if (!limitChanged[sw]) continue;
    limitChanged[sw] = false;
    Serial.print("switch ");
    Serial.print(limitName[sw]);
    Serial.println(limitPressed[sw] ? " pressed" : " released");
  }
}

void printLimits() {
  for (int sw = 0; sw < 4; sw++) {
    Serial.print(limitName[sw]);
    if (limitPin[sw] < 0) {
      Serial.print(" not fitted");
    } else {
      Serial.print(limitPressed[sw] ? " pressed" : " released");
      Serial.print(" (blips ");
      Serial.print(limitBlips[sw]);
      Serial.print(")");
      limitBlips[sw] = 0;
    }
    Serial.print(sw < 3 ? ", " : "\n");
  }
}

// Moves one motor 'steps' microsteps (negative = other direction), ramping
// from that axis' start speed up to stepsPerSec and back down at its
// acceleration. Waits until the move is finished.
void moveSteps(int axis, long steps, float stepsPerSec) {
  if (steps == 0) return;
  if (stepsPerSec > MAX_STEP_RATE) stepsPerSec = MAX_STEP_RATE;
  float startRate = startUnits[axis] * stepsPerUnit[axis];   // steps/s
  float accel = accelUnits[axis] * stepsPerUnit[axis];       // steps/s^2
  if (stepsPerSec < startRate) stepsPerSec = startRate;
  float start2 = startRate * startRate;
  float max2 = stepsPerSec * stepsPerSec;
  unsigned long cruisePeriodUs = (unsigned long)(1000000.0f / stepsPerSec);

  digitalWrite(dirPin[axis], (steps > 0) != dirInvert[axis] ? HIGH : LOW);
  delayMicroseconds(5);   // the A4988 needs DIR to settle before the first step

  unsigned long count = steps > 0 ? steps : -steps;
  unsigned long nextUs = micros();
  for (unsigned long i = 0; i < count; i++) {
    while ((long)(micros() - nextUs) < 0) pollLimits();   // wait for this step's time
    digitalWrite(stepPin[axis], HIGH);
    delayMicroseconds(2);                       // A4988 needs at least 1 us
    digitalWrite(stepPin[axis], LOW);

    // speed for the next step: v^2 = start^2 + 2*a*distance, counted from
    // the start of the move and from its end, whichever is lower
    unsigned long fromEnd = count - 1 - i;
    unsigned long fromStart = i + 1;
    float v2 = start2 + 2.0f * accel * (fromStart < fromEnd ? fromStart : fromEnd);
    if (v2 >= max2) nextUs += cruisePeriodUs;   // cruising, no float math needed
    else nextUs += (unsigned long)(1000000.0f / sqrt(v2));
  }
}

long degreesToSteps(float deg) { return lround(deg * THETA_STEPS_PER_DEG); }
long mmToSteps(float mm) { return lround(mm * R_STEPS_PER_MM); }

// Moves an axis to an absolute position in steps and remembers it
void moveToSteps(int axis, long target, float stepsPerSec) {
  moveSteps(axis, target - position[axis], stepsPerSec);
  position[axis] = target;
}

// Turns the arm to 'deg' degrees from the power-up position
void moveToDegrees(float deg) {
  moveToSteps(AXIS_THETA, degreesToSteps(deg), THETA_SPEED_DEG_S * THETA_STEPS_PER_DEG);
}

// Moves the carriage to 'mm' millimetres from the power-up position
void moveToMM(float mm) {
  moveToSteps(AXIS_R, mmToSteps(mm), R_SPEED_MM_S * R_STEPS_PER_MM);
}

// Relative moves, as in step 3, now keeping the position up to date
void moveDegrees(float deg) {
  moveToSteps(AXIS_THETA, position[AXIS_THETA] + degreesToSteps(deg), THETA_SPEED_DEG_S * THETA_STEPS_PER_DEG);
}

void moveMM(float mm) {
  moveToSteps(AXIS_R, position[AXIS_R] + mmToSteps(mm), R_SPEED_MM_S * R_STEPS_PER_MM);
}

float thetaDegrees() { return position[AXIS_THETA] / THETA_STEPS_PER_DEG; }
float rMM() { return position[AXIS_R] / R_STEPS_PER_MM; }

void printPosition() {
  Serial.print("theta ");
  Serial.print(thetaDegrees(), 3);
  Serial.print(" deg (");
  Serial.print(position[AXIS_THETA]);
  Serial.print(" steps), r ");
  Serial.print(rMM(), 3);
  Serial.print(" mm (");
  Serial.print(position[AXIS_R]);
  Serial.println(" steps)");
}

// Runs one command line. Every line gets exactly one answer.
void processCommand(char *command) {
  char axis = command[0];

  if (axis == 'P' && command[1] == '\0') {
    printPosition();
    return;
  }
  if (axis == 'S' && command[1] == '\0') {
    printLimits();
    return;
  }
  if (axis != 'T' && axis != 'R') {
    Serial.println("err unknown command");
    return;
  }

  // the number, with or without a space in front
  char *end;
  double parsed = strtod(command + 1, &end);   // strtod works on the Mega, sscanf("%f") does not
  if (end == command + 1 || !isfinite(parsed)) {
    Serial.println("err invalid number");
    return;
  }
  while (*end == ' ' || *end == '\t') end++;
  if (*end != '\0') {
    Serial.println("err extra characters");
    return;
  }
  float value = (float)parsed;

  if (axis == 'T') {
    if (value < TEMP_THETA_MIN_DEG || value > TEMP_THETA_MAX_DEG) {
      Serial.println("err theta out of range");
      return;
    }
    moveToDegrees(value);
  } else {
    if (value < TEMP_R_MIN_MM || value > TEMP_R_MAX_MM) {
      Serial.println("err r out of range");
      return;
    }
    moveToMM(value);
  }
  Serial.println("ok");   // sent after the move is finished
}

void setup() {
  Serial.begin(115200);
  for (int axis = 0; axis < 2; axis++) {
    pinMode(stepPin[axis], OUTPUT);
    pinMode(dirPin[axis], OUTPUT);
    digitalWrite(stepPin[axis], LOW);
    digitalWrite(dirPin[axis], LOW);
  }
  for (int sw = 0; sw < 4; sw++) {
    if (limitPin[sw] < 0) continue;
    pinMode(limitPin[sw], INPUT_PULLUP);
  }
  delay(5);   // let the pull-ups settle
  for (int sw = 0; sw < 4; sw++) {
    if (limitPin[sw] < 0) continue;
    limitPressed[sw] = limitRaw[sw] = readLimitRaw(sw);   // start from the real state, no message
    limitRawSinceUs[sw] = micros();
  }
  Serial.println("ready");
  printLimits();
}

void loop() {
  pollLimits();
  reportLimitChanges();

  while (Serial.available()) {
    char c = Serial.read();

    // Enter finishes a line ("\r\n" gives one line, the empty one is skipped)
    if (c == '\n' || c == '\r') {
      if (lineTooLong) {
        Serial.println("err line too long");
      } else if (lineLen > 0) {
        while (lineLen > 0 && (line[lineLen - 1] == ' ' || line[lineLen - 1] == '\t')) lineLen--;
        line[lineLen] = '\0';
        processCommand(line);
        reportLimitChanges();   // anything that happened during the move
      }
      lineLen = 0;
      lineTooLong = false;
    } else if (lineLen == 0 && (c == ' ' || c == '\t')) {
      // skip leading spaces
    } else if (lineLen < LINE_LEN - 1) {
      line[lineLen++] = toupper(c);
    } else {
      lineTooLong = true;
    }
  }
}
