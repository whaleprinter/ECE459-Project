/* Step 7: serial commands (replaces serial_input_movement).
   Built on step 6. Type commands in the Serial Monitor (115200 baud, line
   ending "Newline"):
     T <deg>   move theta to this angle      e.g. T 45   or  t45
     R <mm>    move r to this position       e.g. R 12.5
     P         print the position
   Positions count from where the arm was at power-up. Every line gets one
   answer: "ok" once the move is finished (or the position for P), or
   "err <reason>" and nothing moves. Moves use the step 5 ramps.

   Done when every command works and garbage never moves anything. Try:
   T 30, t 0, R 5, P, X 5, T, T abc, T 1e9, T 10 20, and a very long line.

   Careful, there are no limit switches yet. The TEMP limits below are
   counted from the power-up position, so power up with the arm and carriage
   at the low end of where they may go. */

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
#define THETA_MOTOR_TEETH  15
#define THETA_ARM_TEETH    90
#define LEAD_SCREW_LEAD_MM 8.0f    // carriage travel per screw revolution

// Calibration factors from step 3, 1.0 = trust the design numbers
#define THETA_CAL_FACTOR 1.0f
#define R_CAL_FACTOR     1.0f

// Measured steps per unit, typed in directly. 0 = not used.
#define THETA_STEPS_PER_DEG_MEASURED 0.0f
#define R_STEPS_PER_MM_MEASURED      0.0f

// Normal speeds (about 70% of what the step 4 stall test found)
#define THETA_SPEED_DEG_S 30.0f    // 1600 steps/s
#define R_SPEED_MM_S      2.5f     // 1000 steps/s
#define MAX_STEP_RATE     20000.0f // steps/s, never asked for more than this

// Ramps: every move starts and ends at the start speed and changes speed by
// at most the acceleration
#define THETA_ACCEL_DEG_S2 120.0f   // 6400 steps/s^2
#define R_ACCEL_MM_S2      20.0f    // 8000 steps/s^2
#define THETA_START_DEG_S  5.0f     // 267 steps/s
#define R_START_MM_S       1.0f     // 400 steps/s

// Temporary software limits, from the power-up position (homing comes in step 10)
#define TEMP_THETA_MIN_DEG 0.0f
#define TEMP_THETA_MAX_DEG 120.0f   // the real sweep is under 180 deg
#define TEMP_R_MIN_MM      0.0f
#define TEMP_R_MAX_MM      20.0f

#define LINE_LEN 32

// ====================================================

#define STEPS_PER_MOTOR_REV (FULL_STEPS_PER_REV * MICROSTEPS)   // 3200

constexpr float THETA_STEPS_PER_DEG_DESIGN =
    (float)STEPS_PER_MOTOR_REV * THETA_ARM_TEETH / THETA_MOTOR_TEETH / 360.0f;   // 53.33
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

// Serial input
char line[LINE_LEN];
int lineLen = 0;
bool lineTooLong = false;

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
    while ((long)(micros() - nextUs) < 0) {}   // wait for this step's time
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
  Serial.println("ready");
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
