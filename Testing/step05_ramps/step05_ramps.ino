/* Step 5: acceleration ramps (one axis at a time).
   Built on step 4. moveSteps() now speeds up from a slow start speed at a
   steady acceleration, cruises, and slows down the same way before the end
   (a trapezoid). Short moves that never reach full speed become a triangle.
   This replaces the ramp in real_units_speed, which only started at half
   the cruise speed.

   The test:
   1. Put the stall speed from step 4 (or a bit more) in TEST_THETA_DEG_S /
      TEST_R_MM_S and a tape mark on the motor shaft.
   2. It runs TEST_CYCLES ramped out-and-back moves, then prints how long a
      move took against the time the ramp math predicts.
   3. If the mark is back where it started the ramps work: try a higher
      speed or acceleration. Done when it runs faster than step 4's limit
      without stalling. Put the acceleration you trust into
      THETA_ACCEL_DEG_S2 / R_ACCEL_MM_S2 and write it in BUILD_PLAN.md.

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

// The ramp test
#define TEST_AXIS               AXIS_THETA   // AXIS_THETA or AXIS_R
#define TEST_THETA_DEG_S        90.0f        // aim above the step 4 stall speed
#define TEST_R_MM_S             15.0f
#define TEST_THETA_DISTANCE_DEG 90.0f        // long enough to reach full speed
#define TEST_R_DISTANCE_MM      16.0f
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
const float accelUnits[2] = { THETA_ACCEL_DEG_S2, R_ACCEL_MM_S2 };
const float startUnits[2] = { THETA_START_DEG_S, R_START_MM_S };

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

// How long a ramped move of 'steps' should take, in seconds (for the test)
float rampTime(int axis, long steps, float stepsPerSec) {
  float startRate = startUnits[axis] * stepsPerUnit[axis];
  float accel = accelUnits[axis] * stepsPerUnit[axis];
  float n = steps > 0 ? steps : -steps;
  float rampSteps = (stepsPerSec * stepsPerSec - startRate * startRate) / (2.0f * accel);
  if (2.0f * rampSteps > n) {   // triangle: never reaches full speed
    float peak = sqrt(startRate * startRate + accel * n);
    return 2.0f * (peak - startRate) / accel;
  }
  return 2.0f * (stepsPerSec - startRate) / accel + (n - 2.0f * rampSteps) / stepsPerSec;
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

void rampTest() {
  int axis = TEST_AXIS;
  const char *unit = axis == AXIS_THETA ? "deg" : "mm";
  float speed = axis == AXIS_THETA ? TEST_THETA_DEG_S : TEST_R_MM_S;
  float distance = axis == AXIS_THETA ? TEST_THETA_DISTANCE_DEG : TEST_R_DISTANCE_MM;
  float stepsPerSec = speed * stepsPerUnit[axis];
  long steps = lround(distance * stepsPerUnit[axis]);

  Serial.print(axis == AXIS_THETA ? "theta" : "r");
  Serial.print(" ramp test: up to ");
  Serial.print(speed, 2);
  Serial.print(" ");
  Serial.print(unit);
  Serial.print("/s at ");
  Serial.print(accelUnits[axis], 1);
  Serial.print(" ");
  Serial.print(unit);
  Serial.print("/s^2 over ");
  Serial.print(distance, 1);
  Serial.print(" ");
  Serial.print(unit);
  Serial.print(", ");
  Serial.print(TEST_CYCLES);
  Serial.println(" cycles");

  for (int c = 0; c < TEST_CYCLES; c++) {
    unsigned long startUs = micros();
    moveSteps(axis, steps, stepsPerSec);
    float seconds = (micros() - startUs) / 1e6f;
    delay(300);
    moveSteps(axis, -steps, stepsPerSec);
    delay(300);
    Serial.print("move took ");
    Serial.print(seconds, 3);
    Serial.print(" s (ramp math says ");
    Serial.print(rampTime(axis, steps, stepsPerSec), 3);
    Serial.println(" s)");
  }
  Serial.println("Is the tape mark back where it started?");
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

  rampTest();
  Serial.println("done (press reset to run again)");
}

void loop() {
  // nothing, the test runs once in setup()
}
