/* Step 9: stop on the limit switches, and find a switch on purpose.
   Built on step 8 (same switches and wiring, see there).

   What changed:
   - Every move now watches the switch at the end it is heading for. If that
     switch is pressed the move stops at once, and a move never starts
     toward a switch that is already pressed.
   - If the switch BEHIND the move gets pressed, the move stops too and you
     get "err wrong switch". That means the switch pins are swapped or the
     axis' DIR_INVERT is wrong, and it is caught before a seek drives into a
     hard stop. Moving away from a switch that is already pressed is fine,
     but it has to release within RELEASE_MAX_DEG / RELEASE_MAX_MM, otherwise
     that is "err wrong switch" as well.
   - Positive moves head for the _max switch (theta counterclockwise, r
     outward), negative moves for the _min switch.

   Commands (Serial Monitor at 115200 baud, line ending "Newline"):
     T <deg>          move theta to this angle      e.g. T 45
     R <mm>           move r to this position       e.g. R 12.5
     P                print the position
     S                print every switch and its blip count since the last S
     TOUCH <axis><dir> [n]
                      move slowly toward a switch until it trips, print where
                      it tripped, back off, repeat n times (default 1, max 50)
                      e.g. TOUCH R+  or  TOUCH T- 10
   A stopped T or R move answers "err limit <switch> ..." with the position.
   TOUCH prints one line per touch, then the spread, then "ok".

   Done when:
   1. First, by hand: start a slow move (R or T) toward each switch and
      press that switch with your finger. The move stops. Then press the
      switch behind a move: it stops with "err wrong switch". Fix pins or
      DIR_INVERT until every switch stops the right direction.
   2. TOUCH each switch 10 times (TOUCH T- 10, TOUCH T+ 10, TOUCH R- 10,
      TOUCH R+ 10). The spread is a few steps or less.
   Write the spreads in BUILD_PLAN.md.

   Mounting: leave a few mm (or degrees) of free travel past each switch's
   trip point before anything hits a hard stop. A stop is detected about
   1 ms after the trip, and a wrong-switch mistake can carry the axis up to
   RELEASE_MAX past a switch before it is caught.

   Careful: before the first TOUCH, check step 1 on every switch, and keep a
   hand near the power. Positions still count from the power-up position
   (homing is step 10), and the TEMP limits below still apply to T and R,
   not to TOUCH. A stop on a switch is instant (no ramp down), so keep normal
   speeds modest until step 11. */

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

// Finding a switch (TOUCH)
#define SEEK_THETA_DEG_S   10.0f   // slow, so the stop is gentle and repeatable
#define SEEK_R_MM_S        2.0f
#define SEEK_MAX_THETA_DEG 200.0f  // give up if no switch within this distance
#define SEEK_MAX_R_MM      250.0f
#define SEEK_BACKOFF_DEG   3.0f    // move this far off the switch after each touch
#define SEEK_BACKOFF_MM    3.0f
#define TOUCH_MAX_REPEATS  50
// A switch you move away from must release within this distance. If it
// doesn't, it isn't really behind you (swapped pins or wrong direction).
#define RELEASE_MAX_DEG    4.0f    // keep above SEEK_BACKOFF and a switch's release travel
#define RELEASE_MAX_MM     4.0f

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

int stoppedBy = -1;            // switch that stopped the last move, -1 = none
int headedFor = -1;            // switch the last move was heading for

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
// acceleration. Stops at once if the switch it is heading for is pressed,
// or if the switch behind it gets pressed (wrong wiring or direction).
// Returns the steps really moved; stoppedBy says which switch stopped it.
long moveSteps(int axis, long steps, float stepsPerSec) {
  stoppedBy = -1;
  headedFor = -1;
  if (steps == 0) return 0;
  int ahead = axis * 2 + (steps > 0 ? 1 : 0);    // positive heads for the _max switch
  int behind = axis * 2 + (steps > 0 ? 0 : 1);
  headedFor = ahead;
  pollLimits();
  bool behindWasPressed = limitPressed[behind];   // moving away from a pressed switch is fine...
  unsigned long releaseSteps = lround((axis == AXIS_THETA ? RELEASE_MAX_DEG : RELEASE_MAX_MM) * stepsPerUnit[axis]);
  if (limitPressed[ahead]) {
    stoppedBy = ahead;
    return 0;
  }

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
  unsigned long done = 0;
  unsigned long nextUs = micros();
  for (unsigned long i = 0; i < count; i++) {
    while ((long)(micros() - nextUs) < 0) pollLimits();   // wait for this step's time
    pollLimits();
    if (limitPressed[ahead]) {
      stoppedBy = ahead;
      break;
    }
    if (behindWasPressed) {
      if (!limitPressed[behind]) {
        behindWasPressed = false;               // ...once it releases, a new press is wrong
      } else if (done >= releaseSteps) {
        stoppedBy = behind;                     // ...but it must release within a short distance
        break;
      }
    } else if (limitPressed[behind]) {
      stoppedBy = behind;
      break;
    }
    digitalWrite(stepPin[axis], HIGH);
    delayMicroseconds(2);                       // A4988 needs at least 1 us
    digitalWrite(stepPin[axis], LOW);
    done++;

    // speed for the next step: v^2 = start^2 + 2*a*distance, counted from
    // the start of the move and from its end, whichever is lower
    unsigned long fromEnd = count - 1 - i;
    unsigned long fromStart = i + 1;
    float v2 = start2 + 2.0f * accel * (fromStart < fromEnd ? fromStart : fromEnd);
    if (v2 >= max2) nextUs += cruisePeriodUs;   // cruising, no float math needed
    else nextUs += (unsigned long)(1000000.0f / sqrt(v2));
  }
  return steps > 0 ? (long)done : -(long)done;
}

long degreesToSteps(float deg) { return lround(deg * THETA_STEPS_PER_DEG); }
long mmToSteps(float mm) { return lround(mm * R_STEPS_PER_MM); }

// Moves an axis by 'steps' and keeps the position up to date.
// Returns true if it got all the way (false = a switch stopped it).
bool moveBySteps(int axis, long steps, float stepsPerSec) {
  position[axis] += moveSteps(axis, steps, stepsPerSec);
  return stoppedBy < 0;
}

// Moves an axis to an absolute position in steps
bool moveToSteps(int axis, long target, float stepsPerSec) {
  return moveBySteps(axis, target - position[axis], stepsPerSec);
}

// Turns the arm to 'deg' degrees from the power-up position
bool moveToDegrees(float deg) {
  return moveToSteps(AXIS_THETA, degreesToSteps(deg), THETA_SPEED_DEG_S * THETA_STEPS_PER_DEG);
}

// Moves the carriage to 'mm' millimetres from the power-up position
bool moveToMM(float mm) {
  return moveToSteps(AXIS_R, mmToSteps(mm), R_SPEED_MM_S * R_STEPS_PER_MM);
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

// Position of one axis in its own units (deg or mm)
float axisUnits(int axis) { return position[axis] / stepsPerUnit[axis]; }

// Answers a move that a switch stopped
void printStopError() {
  if (stoppedBy == headedFor) {
    Serial.print("err limit ");
    Serial.print(limitName[stoppedBy]);
    Serial.print(" pressed, stopped at ");
  } else {
    Serial.print("err wrong switch ");
    Serial.print(limitName[stoppedBy]);
    Serial.print(" pressed while heading for ");
    Serial.print(limitName[headedFor]);
    Serial.print(" (check the switch pins or DIR_INVERT), stopped at ");
  }
  int axis = stoppedBy / 2;
  Serial.print(axisUnits(axis), 3);
  Serial.println(axis == AXIS_THETA ? " deg" : " mm");
}

// TOUCH: find a switch n times and report how repeatable the trip point is
void touchSwitch(int axis, int dir, int repeats) {
  int sw = axis * 2 + (dir > 0 ? 1 : 0);
  const char *unit = axis == AXIS_THETA ? " deg" : " mm";
  float rate = (axis == AXIS_THETA ? SEEK_THETA_DEG_S : SEEK_R_MM_S) * stepsPerUnit[axis];
  long maxSteps = lround((axis == AXIS_THETA ? SEEK_MAX_THETA_DEG : SEEK_MAX_R_MM) * stepsPerUnit[axis]);
  long backoff = lround((axis == AXIS_THETA ? SEEK_BACKOFF_DEG : SEEK_BACKOFF_MM) * stepsPerUnit[axis]);

  if (limitPin[sw] < 0) {
    Serial.println("err that switch is not fitted");
    return;
  }

  long lowest = 0, highest = 0;
  for (int i = 1; i <= repeats; i++) {
    // already on the switch (start, or a back-off that was too short): get off first
    if (limitPressed[sw]) {
      if (!moveBySteps(axis, -dir * backoff, rate)) { printStopError(); return; }
      delay(5);
      pollLimits();
      if (limitPressed[sw]) {
        Serial.println("err switch still pressed after backing off, make SEEK_BACKOFF bigger");
        return;
      }
    }

    // slowly toward the switch until it trips
    moveBySteps(axis, dir * maxSteps, rate);
    if (stoppedBy < 0) {
      Serial.print("err no switch found within ");
      Serial.print(maxSteps / stepsPerUnit[axis], 1);
      Serial.println(unit);
      return;
    }
    if (stoppedBy != sw) { printStopError(); return; }

    long hit = position[axis];
    if (i == 1 || hit < lowest) lowest = hit;
    if (i == 1 || hit > highest) highest = hit;
    Serial.print("touch ");
    Serial.print(i);
    Serial.print(": ");
    Serial.print(limitName[sw]);
    Serial.print(" at ");
    Serial.print(axisUnits(axis), 3);
    Serial.print(unit);
    Serial.print(" (");
    Serial.print(hit);
    Serial.println(" steps)");

    // back off so the next touch starts clear of the switch
    if (!moveBySteps(axis, -dir * backoff, rate)) { printStopError(); return; }
  }

  Serial.print("spread ");
  Serial.print(highest - lowest);
  Serial.print(" steps (");
  Serial.print((highest - lowest) / stepsPerUnit[axis], 4);
  Serial.print(unit);
  Serial.print(") over ");
  Serial.print(repeats);
  Serial.println(" touches");
  Serial.println("ok");
}

// "TOUCH R+", "TOUCH T- 10"
void processTouch(char *args) {
  while (*args == ' ' || *args == '\t') args++;
  int axis;
  if (args[0] == 'T') axis = AXIS_THETA;
  else if (args[0] == 'R') axis = AXIS_R;
  else { Serial.println("err use TOUCH T+, T-, R+ or R-"); return; }
  int dir;
  if (args[1] == '+') dir = 1;
  else if (args[1] == '-') dir = -1;
  else { Serial.println("err use TOUCH T+, T-, R+ or R-"); return; }

  long repeats = 1;
  char *p = args + 2;
  while (*p == ' ' || *p == '\t') p++;
  if (*p != '\0') {
    char *end;
    repeats = strtol(p, &end, 10);
    while (*end == ' ' || *end == '\t') end++;
    if (end == p || *end != '\0' || repeats < 1 || repeats > TOUCH_MAX_REPEATS) {
      Serial.println("err repeat count must be 1 to 50");
      return;
    }
  }
  touchSwitch(axis, dir, (int)repeats);
}

// Runs one command line. Every line gets exactly one answer.
void processCommand(char *command) {
  if (strncmp(command, "TOUCH", 5) == 0) {
    processTouch(command + 5);
    return;
  }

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
    if (!moveToDegrees(value)) { printStopError(); return; }
  } else {
    if (value < TEMP_R_MIN_MM || value > TEMP_R_MAX_MM) {
      Serial.println("err r out of range");
      return;
    }
    if (!moveToMM(value)) { printStopError(); return; }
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
