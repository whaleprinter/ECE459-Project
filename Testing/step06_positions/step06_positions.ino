/* Step 6: position tracking and absolute moves.
   Built on step 5. The sketch now remembers where each axis is (in steps,
   counted from where it was at power-up) and adds moveToDegrees(deg) and
   moveToMM(mm), which go to a position instead of moving by an amount.
   Rounding happens on the target, so going back and forth never drifts.
   Axes still move one at a time (moving both together is step 13).

   The drift test (replaces the loop in real_units_speed):
   1. Put tape marks on the arm and the carriage at the start position.
   2. It goes back and forth between TEST_THETA_A/B and TEST_R_A/B for
      TEST_CYCLES cycles, printing the position after each one, then
      returns to 0 deg / 0 mm.
   3. Done when both marks are back exactly where they started.

   Careful, there are no limit switches yet. Positions count from wherever the
   arm is at power-up, so start with the carriage away from both ends and the
   arm clear between the TEST positions. */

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
#define THETA_SPEED_DEG_S 30.0f    // 1969 steps/s
#define R_SPEED_MM_S      2.5f     // 1000 steps/s
#define MAX_STEP_RATE     20000.0f // steps/s, never asked for more than this

// Ramps: every move starts and ends at the start speed and changes speed by
// at most the acceleration
#define THETA_ACCEL_DEG_S2 120.0f   // 7877 steps/s^2
#define R_ACCEL_MM_S2      20.0f    // 8000 steps/s^2
#define THETA_START_DEG_S  5.0f     // 328 steps/s
#define R_START_MM_S       1.0f     // 400 steps/s

// The drift test: positions from where the arm is at power-up
#define TEST_THETA_A  0.0f   // deg
#define TEST_THETA_B 45.0f
#define TEST_R_A      0.0f   // mm
#define TEST_R_B     10.0f
#define TEST_CYCLES  20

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

void driftTest() {
  for (int c = 1; c <= TEST_CYCLES; c++) {
    moveToDegrees(TEST_THETA_B);
    moveToMM(TEST_R_B);
    moveToDegrees(TEST_THETA_A);
    moveToMM(TEST_R_A);
    Serial.print("cycle ");
    Serial.print(c);
    Serial.print(": ");
    printPosition();
  }
  moveToDegrees(0);
  moveToMM(0);
  Serial.print("back at the start: ");
  printPosition();
  Serial.println("Are both tape marks back where they started?");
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

  driftTest();
  Serial.println("done (press reset to run again)");
}

void loop() {
  // nothing, the test runs once in setup()
}
