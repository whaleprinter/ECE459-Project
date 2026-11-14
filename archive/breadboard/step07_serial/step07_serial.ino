/* Step 7: serial commands (replaces serial_input_movement).
   Built on step 6. Type commands in the Serial Monitor (115200 baud, line
   ending "Newline"):
     T <deg>           move theta to this angle          e.g. T 45   or  t45
     R <mm>            move r to this position           e.g. R 12.5
     T <deg> R <mm>    move both at the same time        e.g. T 45 R 10
     P                 print the position
   When both axes move, they start together and finish together: the axis
   with more steps sets the pace and the other follows along a straight line
   in (theta, r). Speed, acceleration and start speed are scaled so neither
   axis goes over its own limits, so a combined move takes as long as the
   slower axis needs.

   Positions are in the machine frame: at power-up the sketch assumes the arm
   is at START_THETA_DEG and START_R_MM (both 0 by default, so positions
   count from wherever the arm is when you power up). Every line gets one
   answer: "ok" once the move is finished (or the position for P), or
   "err <reason>" and nothing moves. Moves use the step 5 ramps.

   Done when every command works and garbage never moves anything. Try:
   T 30, t 0, R 5, T 20 R 10, r 2 t 5, P, X 5, T, T abc, T 1e9, T 10 20,
   T 5 T 6, and a very long line.

   Microstepping is set per axis (THETA_MICROSTEPS, R_MICROSTEPS). Changing
   it changes how many steps one mm or degree takes, so the A4988's MS pins
   must match the number here, and the sketch prints both at startup.

   Careful, there are no limit switches yet. The TEMP limits below are in
   the same frame as START_THETA_DEG / START_R_MM, so power up with the arm
   at that pose. */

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
// Microstepping per axis: 1 (full), 2 (half), 4, 8 or 16. This must match
// the A4988's MS1/MS2/MS3 pins (table below). If you wire those pins to the
// Mega and fill in the *_MS*_PIN numbers, the sketch sets them for you;
// leave them at -1 if the MS pins are wired by hand on the driver.
//   steps  MS1  MS2  MS3        (unconnected = LOW, the A4988 pulls them down)
//   1      LOW  LOW  LOW
//   2      HIGH LOW  LOW
//   4      LOW  HIGH LOW
//   8      HIGH HIGH LOW
//   16     HIGH HIGH HIGH
#define THETA_MICROSTEPS   16
#define R_MICROSTEPS       8       // 1/8: 200 steps/mm (quieter than half step)
#define THETA_MS1_PIN      -1
#define THETA_MS2_PIN      -1
#define THETA_MS3_PIN      -1
#define R_MS1_PIN          -1
#define R_MS2_PIN          -1
#define R_MS3_PIN          -1
#define THETA_MOTOR_TEETH  13
#define THETA_ARM_TEETH    96
#define LEAD_SCREW_LEAD_MM 8.0f    // carriage travel per screw revolution

// Calibration factors from step 3, 1.0 = trust the design numbers
#define THETA_CAL_FACTOR 0.9917f   // 2026-10-27: T 90 moved 90.5 to 91 deg, so 90 / 90.75
#define R_CAL_FACTOR     1.0f      // checked 2026-10-27: R 20 moved exactly 20 mm, the design numbers are right

// Measured steps per unit, typed in directly. 0 = not used.
#define THETA_STEPS_PER_DEG_MEASURED 0.0f
#define R_STEPS_PER_MM_MEASURED      0.0f

// Normal speeds (about 70% of what the step 4 stall test found)
#define THETA_SPEED_DEG_S 40.0f    // 2626 steps/s
#define R_SPEED_MM_S      40.0f    // 2000 steps/s at 1/8, tune with step 4
#define MAX_STEP_RATE     20000.0f // steps/s, never asked for more than this

// Ramps: every move starts and ends at the start speed and changes speed by
// at most the acceleration
#define THETA_ACCEL_DEG_S2 120.0f   // 7877 steps/s^2
#define R_ACCEL_MM_S2      50.0f    // 10000 steps/s^2 at 1/8
#define THETA_START_DEG_S  5.0f     // 328 steps/s
#define R_START_MM_S       2.0f     // 400 steps/s at 1/8

// Where the arm is when the Mega powers up (homing replaces this in step 10)
#define START_THETA_DEG    0.0f
#define START_R_MM         0.0f

// Temporary software limits, in the same frame (homing comes in step 10)
#define TEMP_THETA_MIN_DEG 0.0f
#define TEMP_THETA_MAX_DEG 120.0f   // the real sweep is under 180 deg
#define TEMP_R_MIN_MM      0.0f
#define TEMP_R_MAX_MM      190.0f   // the whole safe r travel, measured 2026-10-27

#define LINE_LEN 32

// ====================================================

#define THETA_STEPS_PER_MOTOR_REV (FULL_STEPS_PER_REV * THETA_MICROSTEPS)   // 3200 at 1/16
#define R_STEPS_PER_MOTOR_REV     (FULL_STEPS_PER_REV * R_MICROSTEPS)       // 1600 at 1/8

constexpr bool validMicrosteps(int m) { return m == 1 || m == 2 || m == 4 || m == 8 || m == 16; }
static_assert(validMicrosteps(THETA_MICROSTEPS), "THETA_MICROSTEPS must be 1, 2, 4, 8 or 16");
static_assert(validMicrosteps(R_MICROSTEPS), "R_MICROSTEPS must be 1, 2, 4, 8 or 16");

constexpr float THETA_STEPS_PER_DEG_DESIGN =
    (float)THETA_STEPS_PER_MOTOR_REV * THETA_ARM_TEETH / THETA_MOTOR_TEETH / 360.0f;   // 65.64 at 1/16 with 96T/13T
constexpr float R_STEPS_PER_MM_DESIGN = (float)R_STEPS_PER_MOTOR_REV / LEAD_SCREW_LEAD_MM;   // 200 at 1/8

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
const float speedUnits[2] = { THETA_SPEED_DEG_S, R_SPEED_MM_S };
const int microsteps[2] = { THETA_MICROSTEPS, R_MICROSTEPS };
const int msPin[2][3] = { { THETA_MS1_PIN, THETA_MS2_PIN, THETA_MS3_PIN },
                          { R_MS1_PIN, R_MS2_PIN, R_MS3_PIN } };

// Drives MS1/MS2/MS3 for one axis, if those pins are wired to the Mega
void setMicrostepPins(int axis) {
  int m = microsteps[axis];
  bool level[3] = { m == 2 || m == 8 || m == 16,    // MS1
                    m == 4 || m == 8 || m == 16,    // MS2
                    m == 16 };                       // MS3
  for (int i = 0; i < 3; i++) {
    if (msPin[axis][i] < 0) continue;
    pinMode(msPin[axis][i], OUTPUT);
    digitalWrite(msPin[axis][i], level[i] ? HIGH : LOW);
  }
}

long position[2] = { 0, 0 };   // where each axis is, in steps (set from START_* in setup)

// Serial input
char line[LINE_LEN];
int lineLen = 0;
bool lineTooLong = false;

// Moves both motors at once, theta by dTheta steps and r by dR steps
// (either can be 0, negative = other direction). The axis with more steps is
// the "lead": it ramps from its start speed up to its cruise speed and back
// down, and the other axis steps along with it in proportion (Bresenham), so
// both start and finish together. All lead-axis limits are scaled down when
// needed so the other axis stays within its own speed, acceleration and
// start speed. Waits until the move is finished.
void moveSteps(long dTheta, long dR) {
  long delta[2] = { dTheta, dR };
  unsigned long count[2] = { (unsigned long)labs(dTheta), (unsigned long)labs(dR) };
  int lead = count[AXIS_R] > count[AXIS_THETA] ? AXIS_R : AXIS_THETA;
  int other = 1 - lead;
  if (count[lead] == 0) return;

  // per-axis limits in steps/s and steps/s^2
  float maxRate[2], accel[2], startRate[2];
  for (int a = 0; a < 2; a++) {
    maxRate[a] = speedUnits[a] * stepsPerUnit[a];
    accel[a] = accelUnits[a] * stepsPerUnit[a];
    startRate[a] = startUnits[a] * stepsPerUnit[a];
  }

  // the lead axis' limits, scaled so the other axis stays within its own
  float leadMax = maxRate[lead], leadAccel = accel[lead], leadStart = startRate[lead];
  if (count[other] > 0) {
    float ratio = (float)count[lead] / count[other];   // lead steps per other-axis step, >= 1
    if (maxRate[other] * ratio < leadMax) leadMax = maxRate[other] * ratio;
    if (accel[other] * ratio < leadAccel) leadAccel = accel[other] * ratio;
    if (startRate[other] * ratio < leadStart) leadStart = startRate[other] * ratio;
  }
  if (leadMax > MAX_STEP_RATE) leadMax = MAX_STEP_RATE;
  if (leadMax < leadStart) leadMax = leadStart;
  float start2 = leadStart * leadStart;
  float max2 = leadMax * leadMax;
  unsigned long cruisePeriodUs = (unsigned long)(1000000.0f / leadMax);

  for (int a = 0; a < 2; a++) {
    if (count[a] > 0) digitalWrite(dirPin[a], (delta[a] > 0) != dirInvert[a] ? HIGH : LOW);
  }
  delayMicroseconds(5);   // the A4988 needs DIR to settle before the first step

  unsigned long n = count[lead];
  unsigned long otherError = n / 2;   // Bresenham: spreads the other axis' steps evenly
  unsigned long nextUs = micros();
  for (unsigned long i = 0; i < n; i++) {
    while ((long)(micros() - nextUs) < 0) {}   // wait for this step's time
    otherError += count[other];
    bool stepOther = otherError >= n;
    if (stepOther) otherError -= n;
    digitalWrite(stepPin[lead], HIGH);
    if (stepOther) digitalWrite(stepPin[other], HIGH);
    delayMicroseconds(2);                       // A4988 needs at least 1 us
    digitalWrite(stepPin[lead], LOW);
    if (stepOther) digitalWrite(stepPin[other], LOW);

    // speed for the next step: v^2 = start^2 + 2*a*distance, counted from
    // the start of the move and from its end, whichever is lower
    unsigned long fromEnd = n - 1 - i;
    unsigned long fromStart = i + 1;
    float v2 = start2 + 2.0f * leadAccel * (fromStart < fromEnd ? fromStart : fromEnd);
    if (v2 >= max2) nextUs += cruisePeriodUs;   // cruising, no float math needed
    else nextUs += (unsigned long)(1000000.0f / sqrt(v2));
  }
}

// Absolute positions to step counts (step counts are 0 at the START_* pose)
long thetaToSteps(float deg) { return lround((deg - START_THETA_DEG) * THETA_STEPS_PER_DEG); }
long rToSteps(float mm) { return lround((mm - START_R_MM) * R_STEPS_PER_MM); }

// Moves both axes to absolute positions in steps and remembers them
void moveToSteps(long thetaTarget, long rTarget) {
  moveSteps(thetaTarget - position[AXIS_THETA], rTarget - position[AXIS_R]);
  position[AXIS_THETA] = thetaTarget;
  position[AXIS_R] = rTarget;
}

// Moves theta to 'deg' degrees and r to 'mm' millimetres, at the same time
void moveTo(float deg, float mm) {
  moveToSteps(thetaToSteps(deg), rToSteps(mm));
}

float thetaDegrees() { return START_THETA_DEG + position[AXIS_THETA] / THETA_STEPS_PER_DEG; }
float rMM() { return START_R_MM + position[AXIS_R] / R_STEPS_PER_MM; }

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
// A move line is one or two "letter number" pairs: T for theta, R for r.
void processCommand(char *command) {
  if (command[0] == 'P' && command[1] == '\0') {
    printPosition();
    return;
  }

  bool hasTheta = false, hasR = false;
  float theta = thetaDegrees(), r = rMM();   // an axis you don't mention stays where it is
  char *p = command;
  while (*p != '\0') {
    char axis = *p++;
    if (axis != 'T' && axis != 'R') {
      Serial.println("err unknown command");
      return;
    }
    if ((axis == 'T' && hasTheta) || (axis == 'R' && hasR)) {
      Serial.println("err axis given twice");
      return;
    }
    char *end;
    double parsed = strtod(p, &end);   // strtod works on the Mega, sscanf("%f") does not
    if (end == p || !isfinite(parsed)) {
      Serial.println("err invalid number");
      return;
    }
    p = end;
    while (*p == ' ' || *p == '\t') p++;
    if (axis == 'T') { theta = (float)parsed; hasTheta = true; }
    else { r = (float)parsed; hasR = true; }
    if (*p != '\0' && *p != 'T' && *p != 'R') {
      Serial.println("err extra characters");
      return;
    }
  }

  if (hasTheta && (theta < TEMP_THETA_MIN_DEG || theta > TEMP_THETA_MAX_DEG)) {
    Serial.println("err theta out of range");
    return;
  }
  if (hasR && (r < TEMP_R_MIN_MM || r > TEMP_R_MAX_MM)) {
    Serial.println("err r out of range");
    return;
  }
  moveTo(theta, r);
  Serial.println("ok");   // sent after the move is finished
}

void setup() {
  Serial.begin(115200);
  for (int axis = 0; axis < 2; axis++) {
    setMicrostepPins(axis);
    pinMode(stepPin[axis], OUTPUT);
    pinMode(dirPin[axis], OUTPUT);
    digitalWrite(stepPin[axis], LOW);
    digitalWrite(dirPin[axis], LOW);
  }
  position[AXIS_THETA] = 0;   // the arm is at START_THETA_DEG / START_R_MM
  position[AXIS_R] = 0;
  Serial.println("ready");
  Serial.print("microstepping: theta 1/");
  Serial.print(THETA_MICROSTEPS);
  Serial.print(" (");
  Serial.print(THETA_STEPS_PER_DEG, 2);
  Serial.print(" steps/deg), r 1/");
  Serial.print(R_MICROSTEPS);
  Serial.print(" (");
  Serial.print(R_STEPS_PER_MM, 2);
  Serial.println(" steps/mm)");
}

void loop() {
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
