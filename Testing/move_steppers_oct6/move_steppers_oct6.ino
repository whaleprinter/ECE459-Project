// Motor 1
#define dirPin1 2
#define stepPin1 3

// Motor 2
#define dirPin2 4
#define stepPin2 5

#define stepsPerRevolution 3200
#define motorSpeed 300

void setup() {
  Serial.begin(9600);

  pinMode(stepPin1, OUTPUT);
  pinMode(dirPin1, OUTPUT);

  pinMode(stepPin2, OUTPUT);
  pinMode(dirPin2, OUTPUT);
}

void loop() {
  // Both motors rotate forward simultaneously
  moveBothSteppers(stepsPerRevolution);
  delay(1000);

  // Uncomment to rotate both motors backward
  // moveBothSteppers(-stepsPerRevolution);
  // delay(1000);
}

void moveBothSteppers(long n) {
  if (n == 0) return;

  // Set direction for both motors
  digitalWrite(dirPin1, n > 0 ? HIGH : LOW);
  digitalWrite(dirPin2, n > 0 ? HIGH : LOW);

  long steps = abs(n);

  // Move both motors simultaneously
  for (long i = 0; i < steps; i++) {

    digitalWrite(stepPin1, HIGH);
    digitalWrite(stepPin2, HIGH);

    delayMicroseconds(motorSpeed);

    digitalWrite(stepPin1, LOW);
    digitalWrite(stepPin2, LOW);

    delayMicroseconds(motorSpeed);
  }
}