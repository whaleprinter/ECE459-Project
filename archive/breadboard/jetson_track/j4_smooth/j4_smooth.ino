/* j4_smooth (Jetson track 4 of 4): smooth motion across the queue.
   Built on j3_queue. A planner looks at every move in the queue and only
   slows down where it must: where the direction changes sharply, before a
   slower move, and at the end of the queue. Gentle bends (a circle made of
   short segments) run through at speed. At each corner every axis' speed
   may jump by at most its corner jump (THETA_CORNER_JUMP_DEG_S,
   R_CORNER_JUMP_MM_S).
   F sets the speed as a percent of the tuned maximum.

   Commands (Serial Monitor at 115200 baud, line ending "Newline"):
     T <deg> R <mm> F <pct>   queue a move (any can be left out; F stays
                              until changed, default 100)   e.g. T 45 R 10 F 50
     P                        print the position
     ?                        status line (one character, no Enter needed)
   "ok" = queued, "done" = queue empty and stopped.

   Done when: a circle and a square of short segments run without stopping
   between points (watch speed= in the ? line, or just look), slowing only
   at the square's corners, and P ends exactly on the last point.

   Careful, there are no limit switches yet: place both axes by hand at the
   START pose (0 deg, 0 mm by default) before powering up or connecting, and
   keep a hand near the power. The TEMP limits count from that pose. */

#include <stdlib.h>
#include <math.h>
#include <ctype.h>

// Define stepper motor connections:
// theta motor: same pins as the original sketch
#define THETA_DIR_PIN  2
#define THETA_STEP_PIN 3
// r (lead screw) motor: the second A4988
#define R_DIR_PIN      4
#define R_STEP_PIN     5
#define LED_PIN        13   // blinks while moving

#define AXIS_THETA 0
#define AXIS_R     1

// ======================= TUNE =======================
// Same values as step07_serial.

// Set to 1 if an axis turns the wrong way (instead of swapping motor wires).
// Aim for: +theta turns the arm counterclockwise seen from above,
//          +r moves the carriage away from the pivot.
#define THETA_DIR_INVERT 0
#define R_DIR_INVERT     0

// Design numbers (what the mechanism should be)
#define FULL_STEPS_PER_REV 200
#define THETA_MOTOR_TEETH  13
#define THETA_ARM_TEETH    96
#define LEAD_SCREW_LEAD_MM 8.0f    // carriage travel per screw revolution

// Microstepping per axis: 1 (full), 2 (half), 4, 8 or 16. This must match
// the A4988's MS1/MS2/MS3 pins (table below). If you wire those pins to the
// Mega and fill in the *_MS*_PIN numbers, the sketch sets them for you;
// leave them at -1 if the MS pins are wired by hand on the driver.
//   steps  MS1  MS2  MS3        (unconnected = LOW, the A4988 pulls them down)
//   1      LOW  LOW  LOW
//   2      HIGH LOW  LOW
//   4      LOW  HIGH LOW
//   8      HIGH HIGH LOW
//   16     HIGH HIGH HIGH
#define THETA_MICROSTEPS   16
#define R_MICROSTEPS       8       // 1/8: 200 steps/mm (quieter than half step)
#define THETA_MS1_PIN      -1
#define THETA_MS2_PIN      -1
#define THETA_MS3_PIN      -1
#define R_MS1_PIN          -1
#define R_MS2_PIN          -1
#define R_MS3_PIN          -1

// Calibration factors from step 3, 1.0 = trust the design numbers
#define THETA_CAL_FACTOR 0.9917f   // 2026-10-27: T 90 moved 90.5 to 91 deg, so 90 / 90.75
#define R_CAL_FACTOR     1.0f      // checked 2026-10-27: R 20 moved exactly 20 mm, the design numbers are right

// Measured steps per unit, typed in directly. 0 = not used.
#define THETA_STEPS_PER_DEG_MEASURED 0.0f
#define R_STEPS_PER_MM_MEASURED      0.0f

// Top speeds (100% feed). A move goes as fast as the slower axis allows.
#define THETA_SPEED_DEG_S 40.0f    // 2604 steps/s
#define R_SPEED_MM_S      40.0f    // 8000 steps/s at 1/8 (2026-10-28)

// Acceleration per axis
#define THETA_ACCEL_DEG_S2 120.0f   // 7811 steps/s^2
#define R_ACCEL_MM_S2      150.0f   // 30000 steps/s^2 at 1/8; lower it if r loses steps when speeding up

// Start speed per axis: the speed an axis may jump to from standing still.
#define THETA_START_DEG_S  5.0f     // 326 steps/s
#define R_START_MM_S       2.0f     // 400 steps/s at 1/8

// Corner jump per axis: the largest sudden speed change allowed where two
// moves meet (the motor is already turning, so this can be bigger than the
// start speed). It decides how much the planner slows down at each point:
// bigger = smoother and faster through curves made of many short moves,
// too big = lost steps at sharp corners.
#define THETA_CORNER_JUMP_DEG_S 10.0f   // 651 steps/s
#define R_CORNER_JUMP_MM_S      8.0f    // 1600 steps/s at 1/8

// Where the arm is when the Mega powers up (homing replaces this in step 10)
#define START_THETA_DEG    0.0f
#define START_R_MM         0.0f

// Temporary software limits, in the same frame (homing comes in step 10)
#define TEMP_THETA_MIN_DEG 0.0f
#define TEMP_THETA_MAX_DEG 120.0f   // the real sweep is under 180 deg
#define TEMP_R_MIN_MM      0.0f
#define TEMP_R_MAX_MM      144.59f  // furthest r from the center, measured 2026-10-28
#define LIMIT_TOL          0.01f    // deg or mm a target may be outside a limit (rounding), it is clamped
#define THETA_MAX_LIMIT    TEMP_THETA_MAX_DEG

// ---- Step generator and queue ----
#define STEP_TICK_HZ   25000UL      // Timer1 interrupt rate, max step rate per axis = half of this
#define MIN_STEP_RATE  20.0f        // steps/s, slowest the lead axis ever goes
#define QUEUE_SIZE     32           // moves in the queue (one slot always free), power of 2
#define START_FILL     4            // start moving when this many moves are queued...
#define START_DELAY_MS 20           // ...or this long after the last one arrived
#define LINE_LEN       48

// ====================================================

#define THETA_STEPS_PER_MOTOR_REV (FULL_STEPS_PER_REV * THETA_MICROSTEPS)   // 3200 at 1/16
#define R_STEPS_PER_MOTOR_REV     (FULL_STEPS_PER_REV * R_MICROSTEPS)       // 1600 at 1/8

constexpr bool validMicrosteps(int m) { return m == 1 || m == 2 || m == 4 || m == 8 || m == 16; }
static_assert(validMicrosteps(THETA_MICROSTEPS), "THETA_MICROSTEPS must be 1, 2, 4, 8 or 16");
static_assert(validMicrosteps(R_MICROSTEPS), "R_MICROSTEPS must be 1, 2, 4, 8 or 16");

constexpr float THETA_STEPS_PER_DEG_DESIGN =
    (float)THETA_STEPS_PER_MOTOR_REV * THETA_ARM_TEETH / THETA_MOTOR_TEETH / 360.0f;   // 65.64 at 1/16 with 96T/13T
constexpr float R_STEPS_PER_MM_DESIGN = (float)R_STEPS_PER_MOTOR_REV / LEAD_SCREW_LEAD_MM;   // 200 at 1/8

// What the sketch really uses
constexpr float THETA_STEPS_PER_DEG = THETA_STEPS_PER_DEG_MEASURED > 0
    ? THETA_STEPS_PER_DEG_MEASURED : THETA_STEPS_PER_DEG_DESIGN * THETA_CAL_FACTOR;
constexpr float R_STEPS_PER_MM = R_STEPS_PER_MM_MEASURED > 0
    ? R_STEPS_PER_MM_MEASURED : R_STEPS_PER_MM_DESIGN * R_CAL_FACTOR;

constexpr float TICK_TO_INC = 4294967296.0f / STEP_TICK_HZ;  // phase accumulator scale
constexpr float INC_MAX = 2147483648.0f;                     // 1 step every 2 ticks
constexpr float INC_MIN = MIN_STEP_RATE * TICK_TO_INC;
static_assert(THETA_SPEED_DEG_S * THETA_STEPS_PER_DEG < STEP_TICK_HZ / 2, "theta speed is above the step generator limit");
static_assert(R_SPEED_MM_S * R_STEPS_PER_MM < STEP_TICK_HZ / 2, "r speed is above the step generator limit");

const int dirPin[2]  = { THETA_DIR_PIN, R_DIR_PIN };
const int stepPin[2] = { THETA_STEP_PIN, R_STEP_PIN };
const bool dirInvert[2] = { THETA_DIR_INVERT, R_DIR_INVERT };
const float stepsPerUnit[2] = { THETA_STEPS_PER_DEG, R_STEPS_PER_MM };
const float speedUnits[2] = { THETA_SPEED_DEG_S, R_SPEED_MM_S };
const float accelUnits[2] = { THETA_ACCEL_DEG_S2, R_ACCEL_MM_S2 };
const float startUnits[2] = { THETA_START_DEG_S, R_START_MM_S };
const float cornerJumpUnits[2] = { THETA_CORNER_JUMP_DEG_S, R_CORNER_JUMP_MM_S };
const int microsteps[2] = { THETA_MICROSTEPS, R_MICROSTEPS };
const int msPin[2][3] = { { THETA_MS1_PIN, THETA_MS2_PIN, THETA_MS3_PIN },
                          { R_MS1_PIN, R_MS2_PIN, R_MS3_PIN } };

// One straight move in (theta, r). Speeds are fractions of full speed: 1.0
// means the slower axis of this move runs at its top speed.
struct Segment {
  long steps[2];      // number of steps, theta then r
  int8_t sign[2];     // +1 or -1
  uint8_t lead;       // axis with the most steps, it sets the pace
  float len;          // seconds the move takes at full speed
  float vNom;         // planned top speed (the move's F / 100)
  float vStart;       // fastest it may start or stop from standing still
  float accel;        // allowed speed change per second
  float vExit2;       // (speed allowed at the end)^2, 0 = stop there
  float k;            // phase increment per unit of speed
  float c[2];         // deg or mm per full-speed second (signed), for corners
};

Segment moveQueue[QUEUE_SIZE];
volatile uint8_t qHead = 0;    // move being run (the ISR advances it)
volatile uint8_t qTail = 0;    // next free slot (loop writes it)

// ---- Shared with the ISR ----
volatile uint8_t *stepPort[2], *dirPort[2];
uint8_t stepMask[2], dirMask[2];
volatile long axisPos[2] = { 0, 0 };   // where each axis is, in steps from the START pose
volatile bool segActive = false;       // ISR is stepping a move
volatile bool runEnable = false;       // ISR may take moves from the queue
volatile long leadDone = 0;            // lead-axis steps done in the running move
volatile uint32_t phaseInc = 0;        // lead step rate, in phase accumulator units
volatile float vPub = 0;               // speed handed to the ISR
uint32_t phaseAcc = 0;

// ISR copy of the running move
uint8_t curLead;
long curTotal, curOtherSteps, otherError;
int8_t curSign[2];

// ---- loop() only ----
long qPos[2] = { 0, 0 };       // where the last queued move ends, in steps
float vNow = 0;                // planned speed of the running move
float feed = 100.0f;           // F, percent of full speed, kept until changed
unsigned long lastUpdateUs = 0;
unsigned long lastQueueMs = 0;
unsigned long lastBlinkMs = 0;
bool moving = false;
char line[LINE_LEN];
int lineLen = 0;
bool lineReady = false;
bool lineTooLong = false;

static inline uint8_t nextIdx(uint8_t i) { return (i + 1) & (QUEUE_SIZE - 1); }
static inline uint8_t queueCount() { return (qTail - qHead) & (QUEUE_SIZE - 1); }
static inline bool queueFull() { return nextIdx(qTail) == qHead; }
static inline bool motionIdle() { return !segActive && !runEnable && qHead == qTail; }

static inline uint32_t incFromFloat(float f) {
  if (f < INC_MIN) f = INC_MIN;
  if (f > INC_MAX) f = INC_MAX;
  return (uint32_t)f;
}

// Absolute positions to step counts (step counts are 0 at the START_* pose)
long thetaToSteps(float deg) { return lround((deg - START_THETA_DEG) * THETA_STEPS_PER_DEG); }
long rToSteps(float mm) { return lround((mm - START_R_MM) * R_STEPS_PER_MM); }
float stepsToTheta(long s) { return START_THETA_DEG + s / THETA_STEPS_PER_DEG; }
float stepsToR(long s) { return START_R_MM + s / R_STEPS_PER_MM; }

// Drives MS1/MS2/MS3 for one axis, if those pins are wired to the Mega
void setMicrostepPins(int axis) {
  int m = microsteps[axis];
  bool level[3] = { m == 2 || m == 8 || m == 16,    // MS1
                    m == 4 || m == 8 || m == 16,    // MS2
                    m == 16 };                       // MS3
  for (int i = 0; i < 3; i++) {
    if (msPin[axis][i] < 0) continue;
    pinMode(msPin[axis][i], OUTPUT);
    digitalWrite(msPin[axis][i], level[i] ? HIGH : LOW);
  }
}

void initAxis(int axis) {
  setMicrostepPins(axis);
  pinMode(stepPin[axis], OUTPUT);
  pinMode(dirPin[axis], OUTPUT);
  digitalWrite(stepPin[axis], LOW);
  digitalWrite(dirPin[axis], LOW);
  // the ISR writes the port registers directly, digitalWrite is too slow there
  stepPort[axis] = portOutputRegister(digitalPinToPort(stepPin[axis]));
  stepMask[axis] = digitalPinToBitMask(stepPin[axis]);
  dirPort[axis] = portOutputRegister(digitalPinToPort(dirPin[axis]));
  dirMask[axis] = digitalPinToBitMask(dirPin[axis]);
}

// Takes the next move from the queue (called by the ISR). Kept out of line
// so its float math doesn't slow down every tick.
static void __attribute__((noinline)) loadSegment() {
  const Segment &sg = moveQueue[qHead];
  curLead = sg.lead;
  curTotal = sg.steps[sg.lead];
  curOtherSteps = sg.steps[sg.lead ^ 1];
  otherError = curTotal >> 1;   // Bresenham: spreads the other axis' steps evenly
  for (uint8_t a = 0; a < 2; a++) {
    curSign[a] = sg.sign[a];
    if ((sg.sign[a] > 0) != dirInvert[a]) *dirPort[a] |= dirMask[a];
    else *dirPort[a] &= ~dirMask[a];
  }
  leadDone = 0;
  phaseInc = incFromFloat(vPub * sg.k);
  segActive = true;
}

// Runs STEP_TICK_HZ times a second. The lead axis steps whenever the phase
// accumulator wraps around, the other axis follows with a Bresenham line so
// both finish together. loop() only sets the speed (phaseInc).
ISR(TIMER1_COMPA_vect) {
  // end the STEP pulses from the previous tick (40 us high, the A4988 needs 1)
  *stepPort[0] &= ~stepMask[0];
  *stepPort[1] &= ~stepMask[1];

  if (!segActive) {
    if (!runEnable) return;
    if (qHead == qTail) {        // out of moves: stop and wait for more
      runEnable = false;
      return;
    }
    loadSegment();               // DIR changes now, the first step comes on a later tick
    return;
  }

  uint32_t before = phaseAcc;
  phaseAcc += phaseInc;
  if (phaseAcc >= before) return;   // no wrap, no step this tick

  uint8_t m = curLead;
  *stepPort[m] |= stepMask[m];
  axisPos[m] = axisPos[m] + curSign[m];
  uint8_t o = m ^ 1;
  otherError += curOtherSteps;
  if (otherError >= curTotal) {
    otherError -= curTotal;
    *stepPort[o] |= stepMask[o];
    axisPos[o] = axisPos[o] + curSign[o];
  }
  long done = leadDone + 1;
  leadDone = done;
  if (done >= curTotal) {
    segActive = false;
    qHead = nextIdx(qHead);
  }
}


// Adds a move to the step counts (thetaTarget, rTarget) to the queue, at
// feedPct percent of full speed. Limits are checked by the caller. Returns
// false if there was nothing to do (already there).
bool queueSteps(long thetaTarget, long rTarget, float feedPct) {
  long target[2] = { thetaTarget, rTarget };
  long d[2] = { target[0] - qPos[0], target[1] - qPos[1] };
  if (d[0] == 0 && d[1] == 0) return false;

  Segment sg;
  float units[2], len = 0;
  for (int a = 0; a < 2; a++) {
    units[a] = d[a] / stepsPerUnit[a];                 // deg or mm
    float seconds = fabs(units[a]) / speedUnits[a];    // time this axis needs at top speed
    if (seconds > len) len = seconds;
    sg.steps[a] = labs(d[a]);
    sg.sign[a] = d[a] < 0 ? -1 : 1;
  }
  sg.lead = sg.steps[AXIS_R] > sg.steps[AXIS_THETA] ? AXIS_R : AXIS_THETA;
  sg.len = len;
  sg.vNom = feedPct / 100.0f;
  sg.vStart = sg.vNom;
  sg.accel = 1e9f;
  for (int a = 0; a < 2; a++) {
    if (d[a] == 0) continue;
    float perSecond = fabs(units[a]) / len;   // how fast this axis goes at full speed, deg/s or mm/s
    if (accelUnits[a] / perSecond < sg.accel) sg.accel = accelUnits[a] / perSecond;
    if (startUnits[a] / perSecond < sg.vStart) sg.vStart = startUnits[a] / perSecond;
    sg.c[a] = units[a] / len;
  }
  for (int a = 0; a < 2; a++) if (d[a] == 0) sg.c[a] = 0;
  sg.vExit2 = 0;   // the last move so far, so it ends standing still
  sg.k = sg.steps[sg.lead] / len * TICK_TO_INC;

  // Where this move meets the one before it, how fast may the arm go through?
  // Each axis' speed jumps by v x (change in its direction) at the corner;
  // keep every jump within that axis' corner jump.
  if (queueCount() > 0) {
    Segment &p = moveQueue[(qTail - 1) & (QUEUE_SIZE - 1)];
    float v2 = sg.vNom < p.vNom ? sg.vNom * sg.vNom : p.vNom * p.vNom;
    for (int a = 0; a < 2; a++) {
      float jump = fabs(sg.c[a] - p.c[a]);
      if (jump > 1e-6f) {
        float v = cornerJumpUnits[a] / jump;
        if (v * v < v2) v2 = v * v;
      }
    }
    p.vExit2 = v2;
  }

  moveQueue[qTail] = sg;
  qPos[0] = target[0];
  qPos[1] = target[1];
  lastQueueMs = millis();
  qTail = nextIdx(qTail);   // last, the ISR may take it from here
  return true;
}

// Adds a move to (thetaDeg, rMm), see queueSteps
bool queueMove(float thetaDeg, float rMm, float feedPct) {
  return queueSteps(thetaToSteps(thetaDeg), rToSteps(rMm), feedPct);
}

// Picks the speed of the running move (called from loop). Never faster than
// the arm can still slow down from in time for the end of the queue
// or for a corner, never above the move's own F, and never changing faster
// than the acceleration allows.
void updateSpeed() {
  unsigned long now = micros();
  float dt = (now - lastUpdateUs) * 1e-6f;
  lastUpdateUs = now;
  if (dt > 0.02f) dt = 0.02f;

  noInterrupts();
  uint8_t head = qHead;
  uint8_t tail = qTail;
  long done = leadDone;
  bool active = segActive;
  interrupts();
  if (!active) return;   // between two moves, try again on the next pass

  const Segment &cur = moveQueue[head];
  long total = cur.steps[cur.lead];
  float dist = cur.len * (float)(total - done) / (float)total;   // full-speed seconds left in this move
  if (dist < 0) dist = 0;

  // Fastest speed from which every later speed limit can still be met:
  // v^2 = vEnd^2 + 2*a*d, with 10% margin
  float best2 = cur.vNom * cur.vNom;
  float aRun = cur.accel;
  uint8_t i = head;
  while (true) {
    float cap2 = moveQueue[i].vExit2 + 1.8f * aRun * dist;
    if (cap2 < best2) best2 = cap2;
    i = nextIdx(i);
    if (i == tail) break;
    dist += moveQueue[i].len;
    if (moveQueue[i].accel < aRun) aRun = moveQueue[i].accel;
  }

  float vMax = sqrt(best2);
  float vFloor = cur.vStart * 0.5f;   // creep at the end instead of stopping short
  if (vMax < vFloor) vMax = vFloor;
  if (vNow < vMax) {
    vNow += cur.accel * dt;
    if (vNow > vMax) vNow = vMax;
  } else if (vNow > vMax) {
    vNow -= cur.accel * dt;
    if (vNow < vMax) vNow = vMax;
  }

  uint32_t inc = incFromFloat(vNow * cur.k);
  noInterrupts();
  if (qHead == head && segActive) {   // still the same move
    vPub = vNow;
    phaseInc = inc;
  }
  interrupts();
}

// Starts moving once enough is queued, keeps the speed up to date, and says
// when it is over
void serviceMotion() {
  if (!runEnable && !segActive && qHead != qTail) {
    if (queueCount() >= START_FILL || millis() - lastQueueMs >= START_DELAY_MS) {
      vNow = moveQueue[qHead].vStart;
      noInterrupts();
      vPub = vNow;
      runEnable = true;
      interrupts();
      lastUpdateUs = micros();
      moving = true;
    }
  } else if (segActive) {
    updateSpeed();
  } else if (moving && motionIdle()) {
    moving = false;
    vNow = 0;
    digitalWrite(LED_PIN, LOW);
    Serial.println("done");
  }
  if (moving && millis() - lastBlinkMs >= 100) {   // blink while moving: loop() is free
    lastBlinkMs = millis();
    digitalWrite(LED_PIN, !digitalRead(LED_PIN));
  }
}

void readPosition(long &t, long &r) {
  noInterrupts();
  t = axisPos[AXIS_THETA];
  r = axisPos[AXIS_R];
  interrupts();
}

void printPosition() {
  long t, r;
  readPosition(t, r);
  Serial.print("theta ");
  Serial.print(stepsToTheta(t), 3);
  Serial.print(" deg (");
  Serial.print(t);
  Serial.print(" steps), r ");
  Serial.print(stepsToR(r), 3);
  Serial.print(" mm (");
  Serial.print(r);
  Serial.println(" steps)");
}

// Answer to '?': one line with everything the host needs
void printStatus() {
  long t, r;
  readPosition(t, r);
  Serial.print("S state=");
  Serial.print(moving || queueCount() > 0 ? "run" : "idle");
  Serial.print(" theta=");
  Serial.print(stepsToTheta(t), 3);
  Serial.print(" r=");
  Serial.print(stepsToR(r), 3);
  Serial.print(" queue=");
  Serial.print(queueCount());
  Serial.print(" feed=");
  Serial.print(feed, 0);
  Serial.print(" speed=");
  Serial.print(vNow * 100.0f, 0);
  Serial.println();
}

// Runs one command line. Every line gets exactly one answer.
// A move line is one or more "letter number" pairs: T for theta, R for r
// and F for the speed in percent.
void processCommand(char *command) {
  if (command[0] == 'P' && command[1] == '\0') {
    printPosition();
    return;
  }

  bool hasTheta = false, hasR = false;
  bool hasF = false;
  float f = feed;
  float theta = stepsToTheta(qPos[AXIS_THETA]), r = stepsToR(qPos[AXIS_R]);   // an axis you don't mention stays where it is
  char *p = command;
  while (*p != '\0') {
    char letter = *p++;
    if (letter != 'T' && letter != 'R' && letter != 'F') {
      Serial.println("err unknown command");
      return;
    }
    if ((letter == 'T' && hasTheta) || (letter == 'R' && hasR) || (letter == 'F' && hasF)) {
      Serial.println("err axis given twice");
      return;
    }
    char *end;
    double parsed = strtod(p, &end);   // strtod works on the Mega, sscanf("%f") does not
    if (end == p || !isfinite(parsed)) {
      Serial.println("err invalid number");
      return;
    }
    p = end;
    while (*p == ' ' || *p == '\t') p++;
    if (letter == 'T') { theta = (float)parsed; hasTheta = true; }
    else if (letter == 'R') { r = (float)parsed; hasR = true; }
    else { f = (float)parsed; hasF = true; }
    if (*p != '\0' && *p != 'T' && *p != 'R' && *p != 'F') {
      Serial.println("err extra characters");
      return;
    }
  }

  // a hair outside a limit (rounding to whole steps) is clamped, not refused
  if (hasTheta && (theta < TEMP_THETA_MIN_DEG - LIMIT_TOL || theta > THETA_MAX_LIMIT + LIMIT_TOL)) {
    Serial.println("err theta out of range");
    return;
  }
  if (hasR && (r < TEMP_R_MIN_MM - LIMIT_TOL || r > TEMP_R_MAX_MM + LIMIT_TOL)) {
    Serial.println("err r out of range");
    return;
  }
  theta = constrain(theta, TEMP_THETA_MIN_DEG, THETA_MAX_LIMIT);
  r = constrain(r, TEMP_R_MIN_MM, TEMP_R_MAX_MM);
  if (hasF && (f < 1.0f || f > 100.0f)) {
    Serial.println("err feed must be 1 to 100");
    return;
  }
  feed = f;
  if (hasTheta || hasR) queueMove(theta, r, feed);
  Serial.println("ok");   // queued (or F changed), not finished: "done" says when the arm stops
}

// Collects a line from the serial port. Lines that arrive while one is being
// handled wait in the Mega's 64-byte receive buffer, so a couple of pasted
// lines are fine, but a long paste can overflow it: stream from the host,
// one line at a time, waiting for each answer.
// The one-character commands are handled as soon as they are next in line.
void pollSerial() {
  while (Serial.available()) {
    char c = Serial.peek();
    if (c == '?') { Serial.read(); printStatus(); continue; }
    if (lineReady) break;   // leave the next line in the receive buffer until this one is handled
    Serial.read();
    if (c == '\n' || c == '\r') {
      if (lineTooLong) {
        lineTooLong = false;
        lineLen = 0;
        Serial.println("err line too long");
      } else {
        while (lineLen > 0 && (line[lineLen - 1] == ' ' || line[lineLen - 1] == '\t')) lineLen--;
        if (lineLen > 0) {
          line[lineLen] = '\0';
          lineReady = true;
        }
      }
    } else if (lineLen == 0 && (c == ' ' || c == '\t')) {
      // skip leading spaces
    } else if (lineLen < LINE_LEN - 1) {
      line[lineLen++] = toupper(c);
    } else {
      lineTooLong = true;
    }
  }
  if (lineReady && !(queueFull() && (line[0] == 'T' || line[0] == 'R' || line[0] == 'F'))) {
    processCommand(line);
    lineReady = false;
    lineLen = 0;
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  for (int axis = 0; axis < 2; axis++) initAxis(axis);

  // Timer1 in CTC mode, no prescaler, interrupt every 1/STEP_TICK_HZ seconds
  noInterrupts();
  TCCR1A = 0;
  TCCR1B = (1 << WGM12) | (1 << CS10);
  TCNT1 = 0;
  OCR1A = F_CPU / STEP_TICK_HZ - 1;
  TIMSK1 = (1 << OCIE1A);
  interrupts();

  Serial.println("ready");
  Serial.print("microstepping: theta 1/");
  Serial.print(THETA_MICROSTEPS);
  Serial.print(" (");
  Serial.print(THETA_STEPS_PER_DEG, 2);
  Serial.print(" steps/deg), r 1/");
  Serial.print(R_MICROSTEPS);
  Serial.print(" (");
  Serial.print(R_STEPS_PER_MM, 2);
  Serial.println(" steps/mm)");
}

void loop() {
  pollSerial();
  serviceMotion();
}
