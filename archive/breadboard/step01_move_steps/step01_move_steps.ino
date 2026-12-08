/* Step 1: move one stepper a number of steps.
   One NEMA17 on one A4988, driven by an Arduino Mega 2560 with the same
   pins as the original sketch.

   moveSteps(steps, stepDelayUs) turns the motor by 'steps' microsteps,
   positive = DIR pin HIGH, negative = DIR pin LOW. It waits until the move
   is finished. Nothing else (no ramps, no limits, no units) yet.

   What you should see after reset (the Serial Monitor at 115200 shows
   each stage): a 2 s pause, a small nudge (200 steps = 22.5 degrees of the
   motor shaft), one full turn forward, one full turn back. The shaft ends
   where it started, so put a piece of tape on it to check. */

// Define stepper motor connections:
#define DIR_PIN  2
#define STEP_PIN 3

#define STEPS_PER_REV 3200      // 200 full steps x 16 microsteps (MS1/MS2/MS3 all HIGH)
#define STEP_DELAY_US 250       // STEP stays HIGH this long, then LOW this long: 2000 steps/s
#define MIN_STEP_DELAY_US 100   // never faster than this, there are no ramps yet

// Moves the motor 'steps' microsteps (negative = other direction).
// stepDelayUs is half of one step period; keep it between 100 and 16000
// (delayMicroseconds is not accurate above that).
void moveSteps(long steps, unsigned int stepDelayUs) {
  if (steps == 0) return;
  if (stepDelayUs < MIN_STEP_DELAY_US) stepDelayUs = MIN_STEP_DELAY_US;

  digitalWrite(DIR_PIN, steps > 0 ? HIGH : LOW);
  delayMicroseconds(5);   // the A4988 needs DIR to settle before the first step

  unsigned long count = steps > 0 ? steps : -steps;
  for (unsigned long i = 0; i < count; i++) {
    digitalWrite(STEP_PIN, HIGH);
    delayMicroseconds(stepDelayUs);
    digitalWrite(STEP_PIN, LOW);
    delayMicroseconds(stepDelayUs);
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(STEP_PIN, OUTPUT);
  pinMode(DIR_PIN, OUTPUT);
  digitalWrite(STEP_PIN, LOW);
  digitalWrite(DIR_PIN, LOW);

  delay(2000);   // time to take your hands off the motor

  Serial.println("200 steps forward");
  moveSteps(200, STEP_DELAY_US);
  delay(1000);

  Serial.println("1 revolution forward");
  moveSteps(STEPS_PER_REV, STEP_DELAY_US);
  delay(1000);

  Serial.println("1 revolution backward");
  moveSteps(-STEPS_PER_REV, STEP_DELAY_US);

  Serial.println("done (press reset to run again)");
}

void loop() {
  // nothing, the demo runs once in setup()
}
