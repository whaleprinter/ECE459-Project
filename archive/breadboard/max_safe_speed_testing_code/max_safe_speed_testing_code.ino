// Motor 1: Theta
#define dirPin1 2
#define stepPin1 3

// Motor 2: R
#define dirPin2 4
#define stepPin2 5

#define stepsPerRevolution 3200  // A4988 at 1/16 microstepping

// CHANGE THESE TO TEST SPEEDS
#define thetaSpeed 75
#define rSpeed 100

// CHANGE THIS TO SELECT MOTOR
// 0 = theta, 1 = r
#define testAxis 1

// Number of motor revolutions to test
#define testRevolutions 1

void setup() {
  Serial.begin(115200);

  pinMode(dirPin1, OUTPUT);
  pinMode(stepPin1, OUTPUT);

  pinMode(dirPin2, OUTPUT);
  pinMode(stepPin2, OUTPUT);

  delay(2000);

  Serial.println("Starting speed test");
}

void loop() {

  long steps = (long)stepsPerRevolution * testRevolutions;

  int speed = (testAxis == 0) ? thetaSpeed : rSpeed;

  // Forward
  Serial.println("Forward");
  moveSteps(testAxis, steps, speed);
  delay(2000);

  // Backward
  Serial.println("Backward");
  moveSteps(testAxis, -steps, speed);
  delay(2000);
}

// Reusable function for both motors
void moveSteps(int axis, long steps, int stepDelay) {

  if (steps == 0) return;

  int dirPin = (axis == 0) ? dirPin1 : dirPin2;
  int stepPin = (axis == 0) ? stepPin1 : stepPin2;

  digitalWrite(dirPin, steps > 0 ? HIGH : LOW);
  delayMicroseconds(5);

  long n = abs(steps);

  for (long i = 0; i < n; i++) {
    digitalWrite(stepPin, HIGH);
    delayMicroseconds(stepDelay);

    digitalWrite(stepPin, LOW);
    delayMicroseconds(stepDelay);
  }
}