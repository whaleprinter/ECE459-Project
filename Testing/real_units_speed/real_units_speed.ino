// Motor 1: Theta
#define dirPin1 2
#define stepPin1 3

// Motor 2: R
#define dirPin2 4
#define stepPin2 5

#define stepsPerRevolution 3200

// STEP 4: Motor speeds
#define thetaSpeed 300
#define rSpeed 500

// STEP 5: Acceleration settings
#define rampSteps 400

// Mechanical specifications
#define gearRatio (96.0 / 13.0)   // 96T arm gear, 13T pinion
#define screwLead 8.0

// Conversions
#define stepsPerDegree (stepsPerRevolution * gearRatio / 360.0)
#define stepsPerMM (stepsPerRevolution / screwLead)

// STEP 6: Current motor positions
long thetaPos = 0;
long rPos = 0;

void setup() {
  Serial.begin(115200);

  pinMode(dirPin1, OUTPUT);
  pinMode(stepPin1, OUTPUT);

  pinMode(dirPin2, OUTPUT);
  pinMode(stepPin2, OUTPUT);

  delay(2000);
}

void loop() {

  // Move to an absolute position
  moveTo(30, 5);
  delay(1000);

  // Return to starting position
  moveTo(0, 0);
  delay(1000);
}


// Convert degrees to steps
long moveDegrees(float degrees) {
  return round(degrees * stepsPerDegree);
}

// Convert millimeters to steps
long moveMM(float mm) {
  return round(mm * stepsPerMM);
}


// STEP 6: Move to absolute position
void moveTo(float degrees, float mm) {

  long target1 = moveDegrees(degrees);
  long target2 = moveMM(mm);

  long steps1 = target1 - thetaPos;
  long steps2 = target2 - rPos;

  moveBoth(steps1, steps2);
}


// STEP 4 + 5: Simultaneous movement with acceleration
void moveBoth(long steps1, long steps2) {

  if (steps1 == 0 && steps2 == 0) return;

  digitalWrite(dirPin1, steps1 >= 0 ? HIGH : LOW);
  digitalWrite(dirPin2, steps2 >= 0 ? HIGH : LOW);

  delayMicroseconds(5);

  unsigned long total1 = labs(steps1);
  unsigned long total2 = labs(steps2);

  unsigned long done1 = 0;
  unsigned long done2 = 0;

  unsigned long last1 = micros();
  unsigned long last2 = micros();

  // TIMING VARIABLES
  unsigned long startTime = micros();

  unsigned long first100Time = 0;
  unsigned long middle100Time = 0;
  unsigned long last100Time = 0;

  unsigned long middleStartTime = 0;
  unsigned long lastStartTime = 0;

  // Middle 100-step window for theta
  unsigned long middleStart = total1 / 2 - 50;
  unsigned long middleEnd = total1 / 2 + 50;

  while (done1 < total1 || done2 < total2) {

    unsigned long now = micros();

    // STEP 5: Acceleration and deceleration
    unsigned long ramp1 = min((unsigned long)rampSteps, total1 / 2);
    unsigned long ramp2 = min((unsigned long)rampSteps, total2 / 2);

    unsigned long delay1 = thetaSpeed;
    unsigned long delay2 = rSpeed;

    // Theta acceleration
    if (ramp1 > 0) {
      unsigned long progress1 = min(done1, total1 - done1);

      if (progress1 < ramp1) {
        delay1 = thetaSpeed +
                 thetaSpeed * (ramp1 - progress1) / ramp1;
      }
    }

    // R acceleration
    if (ramp2 > 0) {
      unsigned long progress2 = min(done2, total2 - done2);

      if (progress2 < ramp2) {
        delay2 = rSpeed +
                 rSpeed * (ramp2 - progress2) / ramp2;
      }
    }

    // THETA MOTOR
    if (done1 < total1 && now - last1 >= 2UL * delay1) {

      digitalWrite(stepPin1, HIGH);
      delayMicroseconds(5);
      digitalWrite(stepPin1, LOW);

      last1 = now;
      done1++;

      thetaPos += (steps1 > 0 ? 1 : -1);

      // First 100 steps
      if (done1 == 100) {
        first100Time = micros() - startTime;
      }

      // Middle 100 steps
      if (done1 == middleStart) {
        middleStartTime = micros();
      }

      if (done1 == middleEnd) {
        middle100Time = micros() - middleStartTime;
      }

      // Last 100 steps
      if (done1 == total1 - 100) {
        lastStartTime = micros();
      }

      if (done1 == total1) {
        last100Time = micros() - lastStartTime;
      }
    }

    // R MOTOR
    if (done2 < total2 && now - last2 >= 2UL * delay2) {

      digitalWrite(stepPin2, HIGH);
      delayMicroseconds(5);
      digitalWrite(stepPin2, LOW);

      last2 = now;
      done2++;

      rPos += (steps2 > 0 ? 1 : -1);
    }
  }

  // PRINT POSITION
  Serial.print("Theta: ");
  Serial.print(thetaPos / stepsPerDegree);

  Serial.print(" degrees | R: ");
  Serial.print(rPos / stepsPerMM);
  Serial.println(" mm");

  // PRINT TIMING
  unsigned long totalTime = micros() - startTime;

  Serial.print("Total move time: ");
  Serial.print(totalTime / 1000.0);
  Serial.println(" ms");

  if (total1 >= 200) {
    Serial.print("Theta first 100 steps: ");
    Serial.print(first100Time / 1000.0);
    Serial.println(" ms");

    Serial.print("Theta middle 100 steps: ");
    Serial.print(middle100Time / 1000.0);
    Serial.println(" ms");

    Serial.print("Theta last 100 steps: ");
    Serial.print(last100Time / 1000.0);
    Serial.println(" ms");
  }

  Serial.println("----------------------");
}