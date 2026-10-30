/* Step 4: speeds in real units, plus a stall test to find each axis' limit.
   Built on step 3 (same pins, same TUNE block). Two changes:
   - moveSteps() now takes a speed in steps per second and times every step
     from micros(), so the real speed is what you asked for (the old
     delayMicroseconds() version ran slower because digitalWrite() takes time too)
   - moveDegrees() / moveMM() move at THETA_SPEED_DEG_S / R_SPEED_MM_S

   The stall test (replaces max_safe_speed_testing_code):
   1. Pick TEST_AXIS and a TEST speed. Put a tape mark on the motor shaft.
   2. It runs TEST_CYCLES out-and-back moves with no ramps, then prints the
      speed it really ran at.
   3. If the tape mark is back where it started and the motor never buzzed,
      that speed is fine: raise TEST_THETA_DEG_S / TEST_R_MM_S and run again.
      If it buzzes, stalls or the mark has moved, that is the stall speed.
   4. Put about 70% of the stall speed into THETA_SPEED_DEG_S / R_SPEED_MM_S
      and write both in the table in BUILD_PLAN.md.

   Careful, there are no limit switches yet. Start with the carriage away from
   both ends and the arm clear for TEST_THETA_DISTANCE_DEG. */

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

// Normal speeds (about 70% of what the stall test finds)
#define THETA_SPEED_DEG_S 30.0f    // 1969 steps/s, about your old thetaSpeed 300
#define R_SPEED_MM_S      2.5f     // 1000 steps/s, about your old rSpeed 500
#define MAX_STEP_RATE     20000.0f // steps/s, never asked for more than this

// The stall test
#define TEST_AXIS               AXIS_THETA   // AXIS_THETA or AXIS_R
#define TEST_THETA_DEG_S        60.0f        // try this speed...
#define TEST_R_MM_S             8.0f
#define TEST_THETA_DISTANCE_DEG 60.0f        // ...over this distance (48.75 deg = one motor turn)
#define TEST_R_DISTANCE_MM      16.0f        // two screw turns
#define TEST_CYCLES             5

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

// Moves one motor 'steps' microsteps (negative = other direction) at a
// steady stepsPerSec, no ramps. Waits until the move is finished.
void moveSteps(int axis, long steps, float stepsPerSec) {
  if (steps == 0) return;
  if (stepsPerSec > MAX_STEP_RATE) stepsPerSec = MAX_STEP_RATE;
  if (stepsPerSec < 1.0f) stepsPerSec = 1.0f;
  unsigned long periodUs = (unsigned long)(1000000.0f / stepsPerSec);

  digitalWrite(dirPin[axis], (steps > 0) != dirInvert[axis] ? HIGH : LOW);
  delayMicroseconds(5);   // the A4988 needs DIR to settle before the first step

  unsigned long count = steps > 0 ? steps : -steps;
  unsigned long nextUs = micros();
  for (unsigned long i = 0; i < count; i++) {
    while ((long)(micros() - nextUs) < 0) {}   // wait for this step's time
    digitalWrite(stepPin[axis], HIGH);
    delayMicroseconds(2);                       // A4988 needs at least 1 us
    digitalWrite(stepPin[axis], LOW);
    nextUs += periodUs;                         // from the schedule, so delays don't add up
  }
}

long degreesToSteps(float deg) { return lround(deg * THETA_STEPS_PER_DEG); }
long mmToSteps(float mm) { return lround(mm * R_STEPS_PER_MM); }

// Turns the arm by 'deg' degrees (negative = other way). Returns the steps used.
long moveDegrees(float deg) {
  long steps = degreesToSteps(deg);
  moveSteps(AXIS_THETA, steps, THETA_SPEED_DEG_S * THETA_STEPS_PER_DEG);
  return steps;
}

// Moves the carriage by 'mm' millimetres (negative = toward the pivot). Returns the steps used.
long moveMM(float mm) {
  long steps = mmToSteps(mm);
  moveSteps(AXIS_R, steps, R_SPEED_MM_S * R_STEPS_PER_MM);
  return steps;
}

void stallTest() {
  int axis = TEST_AXIS;
  const char *unit = axis == AXIS_THETA ? "deg" : "mm";
  float speed = axis == AXIS_THETA ? TEST_THETA_DEG_S : TEST_R_MM_S;
  float distance = axis == AXIS_THETA ? TEST_THETA_DISTANCE_DEG : TEST_R_DISTANCE_MM;
  float stepsPerSec = speed * stepsPerUnit[axis];
  long steps = lround(distance * stepsPerUnit[axis]);

  Serial.print(axis == AXIS_THETA ? "theta" : "r");
  Serial.print(" stall test: ");
  Serial.print(speed, 2);
  Serial.print(" ");
  Serial.print(unit);
  Serial.print("/s = ");
  Serial.print(stepsPerSec, 0);
  Serial.print(" steps/s, ");
  Serial.print(TEST_CYCLES);
  Serial.println(" cycles");

  unsigned long startUs = micros();
  for (int c = 0; c < TEST_CYCLES; c++) {
    moveSteps(axis, steps, stepsPerSec);
    delay(300);
    moveSteps(axis, -steps, stepsPerSec);
    delay(300);
  }
  // time spent stepping only (the 300 ms pauses taken out)
  float seconds = (micros() - startUs) / 1e6f - TEST_CYCLES * 0.6f;
  float measured = 2.0f * TEST_CYCLES * steps / seconds;

  Serial.print("ran at ");
  Serial.print(measured, 0);
  Serial.print(" steps/s = ");
  Serial.print(measured / stepsPerUnit[axis], 2);
  Serial.print(" ");
  Serial.print(unit);
  Serial.println("/s. Is the tape mark back where it started?");
}

void setup() {
  Serial.begin(115200);
  for (int axis = 0; axis < 2; axis++) {
    pinMode(stepPin[axis], OUTPUT);
    pinMode(dirPin[axis], OUTPUT);
    digitalWrite(stepPin[axis], LOW);
    digitalWrite(dirPin[axis], LOW);
  }

  delay(2000);   // time to take your hands off the machine

  stallTest();
  Serial.println("done (press reset to run again)");
}

void loop() {
  // nothing, the test runs once in setup()
}
