/* Step 2: two motors, one reusable function.
   Two NEMA17 on two A4988, driven by an Arduino Mega 2560.
     axis 0 = theta (the rotating arm), pins from the original sketch
     axis 1 = r (the lead screw carriage), the second driver

   moveSteps(axis, steps, stepDelayUs) turns the chosen motor by 'steps'
   microsteps, positive = DIR pin HIGH (unless that axis is inverted below),
   negative = DIR pin LOW. It waits until the move is finished. Only one
   motor moves at a time.

   What you should see after reset (the Serial Monitor at 115200 shows each
   stage): theta motor nudges, turns one full turn forward and one back, then
   the r motor does the same. Each shaft ends where it started, so put a
   piece of tape on both to check.

   Careful, there are no limit switches yet:
   - with the arm attached one motor turn is 48.75 degrees of arm (96:13 gear),
     so clear the area first
   - with the carriage attached one motor turn moves it one screw lead
     (8 mm), so start with the carriage away from both ends */

// Define stepper motor connections:
// theta motor: same pins as the original sketch
#define THETA_DIR_PIN  2
#define THETA_STEP_PIN 3
// r (lead screw) motor: the second A4988
#define R_DIR_PIN      4
#define R_STEP_PIN     5

#define AXIS_THETA 0
#define AXIS_R     1

// Set to 1 if an axis turns the wrong way (instead of swapping motor wires)
#define THETA_DIR_INVERT 0
#define R_DIR_INVERT     0

#define STEPS_PER_REV 3200      // 200 full steps x 16 microsteps (MS1/MS2/MS3 all HIGH)
#define STEP_DELAY_US 250       // STEP stays HIGH this long, then LOW this long: 2000 steps/s
#define MIN_STEP_DELAY_US 100   // never faster than this, there are no ramps yet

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
  delayMicroseconds(5);   // the A4988 needs DIR to settle before the first step

  unsigned long count = steps > 0 ? steps : -steps;
  for (unsigned long i = 0; i < count; i++) {
    digitalWrite(stepPin[axis], HIGH);
    delayMicroseconds(stepDelayUs);
    digitalWrite(stepPin[axis], LOW);
    delayMicroseconds(stepDelayUs);
  }
}

// The same little test for either motor
void demoAxis(int axis, const char *name) {
  Serial.print(name);
  Serial.println(": 200 steps forward");
  moveSteps(axis, 200, STEP_DELAY_US);
  delay(1000);

  Serial.print(name);
  Serial.println(": 1 revolution forward");
  moveSteps(axis, STEPS_PER_REV, STEP_DELAY_US);
  delay(1000);

  Serial.print(name);
  Serial.println(": 1 revolution backward");
  moveSteps(axis, -STEPS_PER_REV, STEP_DELAY_US);
  delay(1000);
}

void setup() {
  Serial.begin(115200);
  for (int axis = 0; axis < 2; axis++) {
    pinMode(stepPin[axis], OUTPUT);
    pinMode(dirPin[axis], OUTPUT);
    digitalWrite(stepPin[axis], LOW);
    digitalWrite(dirPin[axis], LOW);
  }

  delay(2000);   // time to take your hands off the motors

  demoAxis(AXIS_THETA, "theta");
  demoAxis(AXIS_R, "r");

  Serial.println("done (press reset to run again)");
}

void loop() {
  // nothing, the demo runs once in setup()
}
