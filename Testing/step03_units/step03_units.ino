/* Step 3: real units, degrees for theta and millimetres for r.
   Same two motors as step 2, now moveDegrees(deg) turns the arm and
   moveMM(mm) moves the carriage. Both return the number of steps they used.

   Every number you will measure or tweak is in the "TUNE" block below.

   How to calibrate:
   1. Upload with the factors at 1.0. Mark the arm start position with a
      protractor (or a printed angle sheet) and the carriage start with a
      ruler or calipers.
   2. The sketch moves theta +TEST_DEG, waits MEASURE_PAUSE_MS so you can
      measure how far the arm really went, comes back, then does the same
      for r with TEST_MM.
   3. New factor = old factor x commanded / measured. Example: asked for 90
      degrees, measured 88.7, so THETA_CAL_FACTOR = 1.0 x 90 / 88.7 = 1.0147.
      Put it in, upload, and measure again.
   4. If a factor ends up far from 1.0 (more than a few percent) a design
      number is wrong. Fix the design number instead (is the screw lead 8 mm
      or 2 mm? how many teeth are the gears?). If you would rather enter a
      final measured steps per degree / per mm directly, use the _MEASURED
      values, they override the design numbers and the factors.

   Careful, there are no limit switches yet. Start with the carriage away
   from both ends and the arm clear of everything for TEST_DEG either side.
   Each call rounds to the nearest whole step (0.009 degree, 0.00125 mm), so
   many tiny relative moves can drift. Step 6 fixes that with absolute
   positions. */

// Define stepper motor connections:
// theta motor: same pins as the original sketch
#define THETA_DIR_PIN  2
#define THETA_STEP_PIN 3
// r (lead screw) motor: the second DRV8825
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
#define MICROSTEPS         32      // M0/M1/M2 all HIGH on the DRV8825
#define THETA_MOTOR_TEETH  15
#define THETA_ARM_TEETH    90
#define LEAD_SCREW_LEAD_MM 8.0f    // carriage travel per screw revolution

// Calibration factors, 1.0 = trust the design numbers, see the steps above
#define THETA_CAL_FACTOR 1.0f
#define R_CAL_FACTOR     1.0f

// Measured steps per unit, typed in directly. 0 = not used.
#define THETA_STEPS_PER_DEG_MEASURED 0.0f
#define R_STEPS_PER_MM_MEASURED      0.0f

// Speeds, half a step period in microseconds (smaller = faster).
// 250 us = 2000 steps/s. Step 4 finds the real limits.
#define THETA_STEP_DELAY_US 250
#define R_STEP_DELAY_US     200
#define MIN_STEP_DELAY_US   100   // never faster than this, there are no ramps yet

// The calibration test
#define TEST_DEG         90.0f    // theta test move
#define TEST_MM          30.0f    // r test move, longer is more accurate if you have room
#define MEASURE_PAUSE_MS 8000     // time to read the protractor / ruler

// ====================================================

#define STEPS_PER_MOTOR_REV (FULL_STEPS_PER_REV * MICROSTEPS)   // 6400, was stepsPerRevolution

constexpr float THETA_STEPS_PER_DEG_DESIGN =
    (float)STEPS_PER_MOTOR_REV * THETA_ARM_TEETH / THETA_MOTOR_TEETH / 360.0f;   // 106.67
constexpr float R_STEPS_PER_MM_DESIGN = (float)STEPS_PER_MOTOR_REV / LEAD_SCREW_LEAD_MM;   // 800

// What the sketch really uses
constexpr float THETA_STEPS_PER_DEG = THETA_STEPS_PER_DEG_MEASURED > 0
    ? THETA_STEPS_PER_DEG_MEASURED : THETA_STEPS_PER_DEG_DESIGN * THETA_CAL_FACTOR;
constexpr float R_STEPS_PER_MM = R_STEPS_PER_MM_MEASURED > 0
    ? R_STEPS_PER_MM_MEASURED : R_STEPS_PER_MM_DESIGN * R_CAL_FACTOR;

const int dirPin[2]  = { THETA_DIR_PIN, R_DIR_PIN };
const int stepPin[2] = { THETA_STEP_PIN, R_STEP_PIN };
const bool dirInvert[2] = { THETA_DIR_INVERT, R_DIR_INVERT };

// Moves one motor 'steps' microsteps (negative = other direction).
// stepDelayUs is half of one step period; keep it between 100 and 16000
// (delayMicroseconds is not accurate above that).
void moveSteps(int axis, long steps, unsigned int stepDelayUs) {
  if (steps == 0) return;
  if (stepDelayUs < MIN_STEP_DELAY_US) stepDelayUs = MIN_STEP_DELAY_US;

  digitalWrite(dirPin[axis], (steps > 0) != dirInvert[axis] ? HIGH : LOW);
  delayMicroseconds(5);   // the DRV8825 needs DIR to settle before the first step

  unsigned long count = steps > 0 ? steps : -steps;
  for (unsigned long i = 0; i < count; i++) {
    digitalWrite(stepPin[axis], HIGH);
    delayMicroseconds(stepDelayUs);
    digitalWrite(stepPin[axis], LOW);
    delayMicroseconds(stepDelayUs);
  }
}

long degreesToSteps(float deg) { return lround(deg * THETA_STEPS_PER_DEG); }
long mmToSteps(float mm) { return lround(mm * R_STEPS_PER_MM); }

// Turns the arm by 'deg' degrees (negative = other way). Returns the steps used.
long moveDegrees(float deg) {
  long steps = degreesToSteps(deg);
  moveSteps(AXIS_THETA, steps, THETA_STEP_DELAY_US);
  return steps;
}

// Moves the carriage by 'mm' millimetres (negative = toward the pivot). Returns the steps used.
long moveMM(float mm) {
  long steps = mmToSteps(mm);
  moveSteps(AXIS_R, steps, R_STEP_DELAY_US);
  return steps;
}

void printSettings() {
  Serial.print("theta: ");
  Serial.print(THETA_STEPS_PER_DEG, 4);
  Serial.print(" steps/deg (");
  Serial.print(THETA_STEPS_PER_DEG_MEASURED > 0 ? "measured value" : "design value x cal factor");
  Serial.print(", design ");
  Serial.print(THETA_STEPS_PER_DEG_DESIGN, 4);
  Serial.print(", factor ");
  Serial.print(THETA_CAL_FACTOR, 4);
  Serial.println(")");

  Serial.print("r: ");
  Serial.print(R_STEPS_PER_MM, 4);
  Serial.print(" steps/mm (");
  Serial.print(R_STEPS_PER_MM_MEASURED > 0 ? "measured value" : "design value x cal factor");
  Serial.print(", design ");
  Serial.print(R_STEPS_PER_MM_DESIGN, 4);
  Serial.print(", factor ");
  Serial.print(R_CAL_FACTOR, 4);
  Serial.println(")");
}

void setup() {
  Serial.begin(115200);
  for (int axis = 0; axis < 2; axis++) {
    pinMode(stepPin[axis], OUTPUT);
    pinMode(dirPin[axis], OUTPUT);
    digitalWrite(stepPin[axis], LOW);
    digitalWrite(dirPin[axis], LOW);
  }
  printSettings();

  delay(2000);   // time to take your hands off the machine

  Serial.print("theta: asked for ");
  Serial.print(TEST_DEG, 2);
  Serial.println(" deg");
  long steps = moveDegrees(TEST_DEG);
  Serial.print("theta: moved ");
  Serial.print(steps);
  Serial.println(" steps, measure the arm angle now");
  delay(MEASURE_PAUSE_MS);
  Serial.println("theta: back to the start");
  moveDegrees(-TEST_DEG);
  delay(1000);

  Serial.print("r: asked for ");
  Serial.print(TEST_MM, 2);
  Serial.println(" mm");
  steps = moveMM(TEST_MM);
  Serial.print("r: moved ");
  Serial.print(steps);
  Serial.println(" steps, measure the carriage travel now");
  delay(MEASURE_PAUSE_MS);
  Serial.println("r: back to the start");
  moveMM(-TEST_MM);

  Serial.println("done (new factor = old factor x commanded / measured, then press reset)");
}

void loop() {
  // nothing, the test runs once in setup()
}
