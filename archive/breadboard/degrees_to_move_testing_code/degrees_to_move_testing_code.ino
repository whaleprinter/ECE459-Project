#define dirPin 2
#define stepPin 3

#define testSteps 1600
#define motorSpeed 500

void setup() {
  Serial.begin(115200);

  pinMode(dirPin, OUTPUT);
  pinMode(stepPin, OUTPUT);

  digitalWrite(stepPin, LOW);

  delay(2000);
}

void loop() {

  Serial.println("Forward 200 steps");

  digitalWrite(dirPin, HIGH);
  delayMicroseconds(5);

  for (int i = 0; i < testSteps; i++) {
    digitalWrite(stepPin, HIGH);
    delayMicroseconds(motorSpeed);
    digitalWrite(stepPin, LOW);
    delayMicroseconds(motorSpeed);
  }

  delay(3000);

  Serial.println("Backward 200 steps");

  digitalWrite(dirPin, LOW);
  delayMicroseconds(5);

  for (int i = 0; i < testSteps; i++) {
    digitalWrite(stepPin, HIGH);
    delayMicroseconds(motorSpeed);
    digitalWrite(stepPin, LOW);
    delayMicroseconds(motorSpeed);
  }

  delay(3000);
}