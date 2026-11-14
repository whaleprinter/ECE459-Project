// Motor 1: Theta
#define dirPin1 2
#define stepPin1 3

// Motor 2: R
#define dirPin2 4
#define stepPin2 5

#define stepsPerRevolution 3200

// Different speeds
#define thetaSpeed 300
#define rSpeed 500

void setup() {
  pinMode(dirPin1, OUTPUT);
  pinMode(stepPin1, OUTPUT);

  pinMode(dirPin2, OUTPUT);
  pinMode(stepPin2, OUTPUT);
}

void loop() {
  // Both motors forward simultaneously
  moveBoth(stepsPerRevolution, stepsPerRevolution);
  delay(1000);

  // Both motors backward simultaneously
  moveBoth(-stepsPerRevolution, -stepsPerRevolution);
  delay(1000);
}

void moveBoth(long steps1, long steps2) {

  digitalWrite(dirPin1, steps1 > 0 ? HIGH : LOW);
  digitalWrite(dirPin2, steps2 > 0 ? HIGH : LOW);

  delayMicroseconds(5);

  unsigned long total1 = abs(steps1);
  unsigned long total2 = abs(steps2);

  unsigned long done1 = 0;
  unsigned long done2 = 0;

  unsigned long last1 = micros();
  unsigned long last2 = micros();

  while (done1 < total1 || done2 < total2) {

    unsigned long now = micros();

    // Motor 1
    if (done1 < total1 &&
        now - last1 >= 2UL * thetaSpeed) {

      digitalWrite(stepPin1, HIGH);
      delayMicroseconds(5);
      digitalWrite(stepPin1, LOW);

      last1 = now;
      done1++;
    }

    // Motor 2
    if (done2 < total2 &&
        now - last2 >= 2UL * rSpeed) {

      digitalWrite(stepPin2, HIGH);
      delayMicroseconds(5);
      digitalWrite(stepPin2, LOW);

      last2 = now;
      done2++;
    }
  }
}