#include <stdlib.h>
#include <math.h>

// Motor 1: Theta
#define dirPin1 2
#define stepPin1 3

// Motor 2: R
#define dirPin2 4
#define stepPin2 5

#define stepsPerRevolution 3200

// Motor speeds
#define thetaSpeed 300
#define rSpeed 500

// Acceleration settings (saved for later)
#define rampSteps 400

// Mechanical specifications
#define gearRatio (96.0 / 13.0)   // 96T arm gear, 13T pinion
#define screwLead 8.0

// Conversions
#define stepsPerDegree (stepsPerRevolution * gearRatio / 360.0)
#define stepsPerMM (stepsPerRevolution / screwLead)

// Temporary software limits
#define MAX_THETA 360.0
#define MAX_R 20.0

// Current positions in steps
long thetaPos = 0;
long rPos = 0;

// Serial input
char input[32];
int inputIndex = 0;
bool overflow = false;


// SETUP
void setup() {
  Serial.begin(115200);

  pinMode(dirPin1, OUTPUT);
  pinMode(stepPin1, OUTPUT);

  pinMode(dirPin2, OUTPUT);
  pinMode(stepPin2, OUTPUT);

  digitalWrite(stepPin1, LOW);
  digitalWrite(stepPin2, LOW);

  Serial.println("Ready");
}


// MAIN LOOP
void loop() {

  while (Serial.available()) {

    char c = Serial.read();

    // Process command when Enter is pressed
    if (c == '\n' || c == '\r') {

      if (overflow) {
        Serial.println("err line too long");
      }
      else if (inputIndex > 0) {
        input[inputIndex] = '\0';
        processCommand(input);
      }

      inputIndex = 0;
      overflow = false;
    }
    else if (!overflow) {

      if (inputIndex < sizeof(input) - 1) {
        input[inputIndex++] = c;
      }
      else {
        overflow = true;
      }
    }
  }
}


// PROCESS SERIAL COMMAND
void processCommand(char *command) {

  char axis = command[0];

  // Check motor selection
  if (axis != 'T' && axis != 'R') {
    Serial.println("err invalid motor");
    return;
  }

  // Check command format
  if (command[1] != ' ' && command[1] != '\t') {
    Serial.println("err invalid format");
    return;
  }

  // Convert input text to a number
  // strtod works on Arduino Mega, unlike sscanf("%f")
  char *end;
  double parsed = strtod(command + 2, &end);

  // Reject missing, invalid, NaN, or infinite values
  if (end == command + 2 || !isfinite(parsed)) {
    Serial.println("err invalid number");
    return;
  }

  // Allow trailing spaces or tabs
  while (*end == ' ' || *end == '\t') {
    end++;
  }

  // Reject extra characters
  if (*end != '\0') {
    Serial.println("err invalid command");
    return;
  }

  float value = (float)parsed;

  if (axis == 'T') {

    // Check theta limits
    if (value < 0 || value > MAX_THETA) {
      Serial.println("err theta out of range");
      return;
    }

    long target = round(value * stepsPerDegree);

    // Normal movement
    moveSteps(0, target - thetaPos, thetaSpeed);

    // Acceleration version (not used yet)
    // moveStepsWithAcceleration(0, target - thetaPos, thetaSpeed);

    thetaPos = target;

  }
  else {

    // Check R limits
    if (value < 0 || value > MAX_R) {
      Serial.println("err r out of range");
      return;
    }

    long target = round(value * stepsPerMM);

    // Normal movement
    moveSteps(1, target - rPos, rSpeed);

    // Acceleration version (not used yet)
    // moveStepsWithAcceleration(1, target - rPos, rSpeed);

    rPos = target;
  }

  // Sent after movement finishes
  Serial.println("ok");
}


// NORMAL MOVEMENT
void moveSteps(int axis, long steps, unsigned int stepDelay) {

  if (steps == 0) return;

  int dirPin = (axis == 0) ? dirPin1 : dirPin2;
  int stepPin = (axis == 0) ? stepPin1 : stepPin2;

  digitalWrite(dirPin, steps > 0 ? HIGH : LOW);
  delayMicroseconds(5);

  unsigned long n = labs(steps);

  for (unsigned long i = 0; i < n; i++) {

    digitalWrite(stepPin, HIGH);
    delayMicroseconds(stepDelay);

    digitalWrite(stepPin, LOW);
    delayMicroseconds(stepDelay);
  }
}


// ACCELERATION MOVEMENT
// Saved for later; currently not called
void moveStepsWithAcceleration(int axis, long steps, unsigned int stepDelay) {

  if (steps == 0) return;

  int dirPin = (axis == 0) ? dirPin1 : dirPin2;
  int stepPin = (axis == 0) ? stepPin1 : stepPin2;

  digitalWrite(dirPin, steps > 0 ? HIGH : LOW);
  delayMicroseconds(5);

  unsigned long total = labs(steps);
  unsigned long ramp = min((unsigned long)rampSteps, total / 2);

  for (unsigned long i = 0; i < total; i++) {

    unsigned long delayTime = stepDelay;

    if (ramp > 0) {
      unsigned long progress = min(i, total - 1 - i);

      if (progress < ramp) {
        delayTime = stepDelay +
                    (unsigned long)stepDelay * (ramp - progress) / ramp;
      }
    }

    digitalWrite(stepPin, HIGH);
    delayMicroseconds(delayTime);

    digitalWrite(stepPin, LOW);
    delayMicroseconds(delayTime);
  }
}