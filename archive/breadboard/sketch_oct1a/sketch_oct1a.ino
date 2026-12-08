/* Polar arm controller: theta (rotation) + r (lead screw) with
   two NEMA17 steppers, two DRV8825 drivers and an Arduino Mega 2560.

   The arm sweeps a book from its spine: the pivot is at the spine, theta
   covers the sector between the two covers and r is the tool distance from
   the pivot. The Jetson streams toolpath points over USB serial, one text
   line at a time. The Mega queues them, plans the speed and generates the
   STEP/DIR pulses for both motors so they start and finish each move together.

   ---- Limit switches and homing ----
   Four switches, each wired between its pin and GND (normally closed):
     theta home  at theta = 0, the arm horizontal and pointing right
     theta end   beyond the left end of the sweep       (hard limit only)
     r end       carriage at the inner end of the screw (hard limit only)
     r home      carriage fully extended
   The rest position is on the left (theta = THETA_PARK_DEG) with the
   carriage fully extended (r = R_PARK_MM), out of the way of the left page.
   HOME does: r out to its switch (so the carriage is clear of the book),
   then theta to 0 degrees, then over to the rest position. Each axis goes
   fast to the switch, backs off, touches it again slowly and sets its
   position from that. Nothing moves until HOME has been done.
   A switch hit during a normal move stops everything, prints an ALARM and
   needs a new HOME (it means steps were lost).

   ---- Host -> Mega (one command per line, ending in '\n') ----
   Send the next line only after the Mega answers "ok" or "err ...".
     HOME                      find the switches, then go to the rest position
                               (takes a while, "ok" comes when it is finished)
     G T<deg> R<mm> F<mm/s>    move to polar point (theta, r)
     G X<mm> Y<mm> F<mm/s>     move to Cartesian point (pivot = origin,
                               +X = theta 0, +Y = theta 90)
     PARK                      go to the rest position (carriage extends first)
     HELP                      list the commands
   Any letter in a G line can be left out: it keeps its last value (F stays
   the same until you change it, a missing T/R/X/Y keeps the current position).
   One character commands, handled immediately, no '\n' needed:
     !                         emergency stop: the motors stop at once (no
                               ramp) and the queue is thrown away
     ?                         status

   ---- Mega -> host (one line each) ----
     ready                     after reset
     ok                        line accepted (a move is now in the queue)
     err <reason>              line rejected, nothing was queued
     done                      queue empty and motors stopped
     stopped                   answer to '!'
     ALARM limit <switch>      a limit switch was hit during a move
     S state=... homed=... limits=... theta=... r=... x=... y=... v=... queue=...
                               answer to '?'
     # ...                     comment lines (HELP), ignore them */

#include <math.h>
#include <stdlib.h>
#include <ctype.h>

// Define stepper motor connections:
// theta motor: same pins as the original sketch
#define THETA_DIR_PIN  2
#define THETA_STEP_PIN 3
// r (lead screw) motor: second DRV8825, wire it to these pins
#define R_DIR_PIN      4
#define R_STEP_PIN     5

// Set to 1 if an axis turns the wrong way (positive = DIR pin HIGH,
// positive means theta increasing / the carriage moving outward)
#define THETA_DIR_INVERT 0
#define R_DIR_INVERT     0

// Limit switches (-1 = switch not fitted)
#define LIMIT_THETA_HOME_PIN 22   // theta = 0 (arm horizontal, pointing right)
#define LIMIT_THETA_END_PIN  23   // far end of the sweep, on the left
#define LIMIT_R_END_PIN      24   // carriage at the inner end
#define LIMIT_R_HOME_PIN     25   // carriage fully extended
#define LIMIT_NC 1                // 1 = normally closed switch (recommended), 0 = normally open

#define BAUD 115200

// ---- Mechanics ----
#define FULL_STEPS_PER_REV 200
#define MICROSTEPS         32        // M0/M1/M2 all HIGH on the DRV8825
#define STEPS_PER_MOTOR_REV (FULL_STEPS_PER_REV * MICROSTEPS)  // 6400, was stepsPerRevolution
#define THETA_GEAR_RATIO   (96.0f / 13.0f)   // 96 teeth on the arm, 13 on the motor
#define LEAD_SCREW_LEAD_MM 8.0f              // carriage travel per screw revolution

constexpr float STEPS_PER_DEG = STEPS_PER_MOTOR_REV * THETA_GEAR_RATIO / 360.0f;  // 131.28 at 1/32
constexpr float STEPS_PER_MM  = STEPS_PER_MOTOR_REV / LEAD_SCREW_LEAD_MM;         // 800

// ---- Workspace ----
// Soft limits for every move, kept inside the switches. Measure these on the
// real arm. theta is counterclockwise from the +X axis, r is the tool
// distance from the pivot axis.
#define THETA_MIN_DEG 20.0f    // right cover of the book
#define THETA_MAX_DEG 160.0f   // left cover of the book (an obtuse sweep)
#define R_MIN_MM      30.0f    // carriage as far in as we want it
#define R_MAX_MM      150.0f   // carriage after homing, fully extended
#define POS_TOL       0.01f    // forgiven overshoot of the limits (deg or mm)

// Rest position: pointing left, carriage fully extended
#define THETA_PARK_DEG THETA_MAX_DEG
#define R_PARK_MM      R_MAX_MM
#define PARK_FEED_MM_S 50.0f

// ---- Homing ----
#define REQUIRE_HOMING 1          // 0 = skip homing, assume the arm starts at the rest position
#define THETA_HOME_DEG 0.0f       // theta where the theta home switch trips
// The r home switch trips HOME_PULLOFF[1] beyond R_MAX_MM, so after the
// final pull-off the carriage sits exactly at R_MAX_MM.
//                                   theta (deg)  r (mm)
const float HOME_SEEK_SPEED[2]  = {  30.0f,      10.0f };   // fast search, per second
const float HOME_TOUCH_SPEED[2] = {   4.0f,       2.0f };   // slow second touch
const float HOME_BACKOFF[2]     = {   3.0f,       3.0f };   // move off the switch after the fast hit
const float HOME_PULLOFF[2]     = {   2.0f,       2.0f };   // final distance off the switch
const float HOME_CLEAR[2]       = {  10.0f,      10.0f };   // how far to move off a switch that is already pressed
const float HOME_SEARCH[2]      = { 200.0f, (R_MAX_MM - R_MIN_MM) * 1.25f + 20.0f };  // give up after this
const uint8_t HOME_ORDER[2] = { 1, 0 };   // r first (carriage clears the book), then theta
const int8_t HOME_SIGN[2]   = { -1, 1 };  // theta homes toward 0 degrees, r toward full extension

// ---- Speed limits ----
// Per axis. Check these against your motors, DRV8825 at 12 V loses torque fast.
#define THETA_MAX_SPEED_DEG_S  45.0f
#define THETA_MAX_ACCEL_DEG_S2 120.0f
#define R_MAX_SPEED_MM_S       12.0f
#define R_MAX_ACCEL_MM_S2      50.0f
// Tool tip (the F value in a G line, in mm/s)
#define DEFAULT_FEED_MM_S 10.0f
#define MAX_FEED_MM_S     50.0f
#define PATH_ACCEL_MM_S2  100.0f
#define MIN_SPEED_MM_S    1.0f      // start/stop speed and slowest creep
#define JUNCTION_DEV_MM   0.05f     // bigger = faster through corners
#define MIN_TIP_RADIUS_MM 10.0f     // radius used for tip speed when r is smaller

// ---- Step generator ----
#define STEP_TICK_HZ   25000UL      // Timer1 interrupt rate, max step rate = half of this
#define MIN_STEP_RATE  20.0f        // steps/s
#define QUEUE_SIZE     32           // must be a power of 2
#define START_FILL     8            // start moving when this many points are queued...
#define START_DELAY_MS 10           // ...or this long after the last one arrived
#define LINE_LEN       64
#define LIMIT_SAMPLE_DIV 8          // switches are read every 8th tick (3 kHz), power of 2
#define LIMIT_FILTER     3          // this many readings in a row = hit (about 1 ms)

constexpr float TICK_TO_INC = 4294967296.0f / STEP_TICK_HZ;  // phase accumulator scale
constexpr float INC_MAX = 2147483648.0f;                     // 1 step every 2 ticks
constexpr float INC_MIN = MIN_STEP_RATE * TICK_TO_INC;

constexpr float THETA_MAX_RATE = THETA_MAX_SPEED_DEG_S * STEPS_PER_DEG;   // steps/s
constexpr float THETA_MAX_ACC  = THETA_MAX_ACCEL_DEG_S2 * STEPS_PER_DEG;  // steps/s^2
constexpr float R_MAX_RATE     = R_MAX_SPEED_MM_S * STEPS_PER_MM;
constexpr float R_MAX_ACC      = R_MAX_ACCEL_MM_S2 * STEPS_PER_MM;
static_assert(THETA_MAX_RATE < STEP_TICK_HZ / 2, "theta max speed is above the step generator limit");
static_assert(R_MAX_RATE < STEP_TICK_HZ / 2, "r max speed is above the step generator limit");
static_assert(THETA_HOME_DEG < THETA_MIN_DEG && THETA_MIN_DEG < THETA_MAX_DEG && THETA_MAX_DEG <= 180.0f,
              "theta limits must satisfy THETA_HOME_DEG < THETA_MIN_DEG < THETA_MAX_DEG <= 180");
static_assert(THETA_PARK_DEG >= THETA_MIN_DEG && THETA_PARK_DEG <= THETA_MAX_DEG, "THETA_PARK_DEG is outside the sweep");
static_assert(R_MIN_MM < R_MAX_MM && R_PARK_MM >= R_MIN_MM && R_PARK_MM <= R_MAX_MM, "check R_MIN_MM / R_MAX_MM / R_PARK_MM");

// One straight (in theta/r) move between two queued points
struct Segment {
  int32_t steps[2];   // number of steps, theta then r
  int8_t sign[2];     // +1 or -1
  uint8_t master;     // axis with the most steps (0 = theta, 1 = r)
  uint8_t stopOnHit;  // homing move: stop at the limit switch instead of raising an alarm
  float len;          // path length at the tool tip, mm (deg or mm for homing moves)
  float vNom;         // fastest allowed path speed, mm/s
  float accel;        // allowed path acceleration, mm/s^2
  float vExit2;       // (speed limit at the end of this segment)^2, 0 = stop there
  float k;            // phase increment per mm/s of path speed
  float ux, uy;       // unit direction (radial, tangential), for corner detection
};

Segment segQ[QUEUE_SIZE];
volatile uint8_t qHead = 0;    // segment being run (written by the ISR)
volatile uint8_t qTail = 0;    // next free slot (written by loop)

// ---- Shared with the ISR ----
volatile uint8_t *stepPort[2], *dirPort[2];
uint8_t stepMask[2], dirMask[2];
const bool dirInvert[2] = { THETA_DIR_INVERT, R_DIR_INVERT };

// Limit switch k belongs to axis k / 2, at its low end (k even) or high end (k odd)
#define NO_SW 0xFF
const int8_t limitPin[4] = { LIMIT_THETA_HOME_PIN, LIMIT_THETA_END_PIN, LIMIT_R_END_PIN, LIMIT_R_HOME_PIN };
const char *const limitName[4] = { "theta_home", "theta_end", "r_end", "r_home" };
volatile uint8_t *limitReg[4];
uint8_t limitMask[4];       // 0 = not fitted

volatile int32_t axisPos[2] = { 0, 0 };   // position in steps (theta from 0 deg, r from R_MIN_MM)
volatile bool segActive = false;          // ISR is stepping a segment
volatile bool runEnable = false;          // ISR may take segments from the queue
volatile int32_t masterDone = 0;          // master steps done in the running segment
volatile uint32_t phaseInc = 0;           // master step rate, in phase accumulator units
volatile float vPub = 0;                  // path speed handed to the ISR, mm/s
volatile bool homeHit = false;            // a homing move ended on its switch
volatile uint8_t alarmSw = 0;             // 0 = fine, else the switch that stopped a move, plus 1
uint32_t phaseAcc = 0;

// ISR copy of the running segment
uint8_t curMaster;
int32_t curTotal, curSlaveSteps, slaveErr;
int8_t curSign[2];
uint8_t curSw[2];           // limit switch watched for each axis, NO_SW if none
uint8_t curStopOnHit;
uint8_t limitCnt[2];
uint8_t limitDiv = 0;

// ---- loop() only ----
int32_t qPos[2] = { 0, 0 };     // position after the last queued point, steps
float lastUx = 0, lastUy = 0;
float feedMode = DEFAULT_FEED_MM_S;
float vNow = 0;                 // planned path speed, mm/s
uint32_t lastUpdateUs = 0;
uint32_t lastQueueMs = 0;
bool moving = false;
bool homed = false;
char lineBuf[LINE_LEN];
uint8_t lineLen = 0;
bool lineReady = false;
bool lineTooLong = false;

enum { H_IDLE, H_START, H_CLEAR, H_SEEK, H_BACKOFF, H_TOUCH, H_PULLOFF, H_PARK };
uint8_t homeState = H_IDLE;
uint8_t homeIdx = 0;            // which entry of HOME_ORDER is being homed
const char DEFERRED[] = "";     // "reply later", see handleHome

static inline uint8_t nextIdx(uint8_t i) { return (i + 1) & (QUEUE_SIZE - 1); }
static inline uint8_t queueCount() { return (qTail - qHead) & (QUEUE_SIZE - 1); }
static inline uint8_t queueFree() { return QUEUE_SIZE - 1 - queueCount(); }
static inline bool motionIdle() { return !segActive && !runEnable && qHead == qTail; }

static inline int32_t thetaToSteps(float deg) { return lround(deg * STEPS_PER_DEG); }
static inline float stepsToTheta(int32_t s) { return s / STEPS_PER_DEG; }
static inline int32_t rToSteps(float mm) { return lround((mm - R_MIN_MM) * STEPS_PER_MM); }
static inline float stepsToR(int32_t s) { return R_MIN_MM + s / STEPS_PER_MM; }

static inline uint32_t incFromFloat(float f) {
  if (f < INC_MIN) f = INC_MIN;
  if (f > INC_MAX) f = INC_MAX;
  return (uint32_t)f;
}

static inline bool limitPressed(uint8_t sw) {
  if (limitMask[sw] == 0) return false;
  bool high = (*limitReg[sw] & limitMask[sw]) != 0;
  return high == (LIMIT_NC != 0);   // normally closed: the pull-up wins when the contact opens
}

static void initAxis(uint8_t axis, uint8_t stepPin, uint8_t dirPin) {
  pinMode(stepPin, OUTPUT);
  pinMode(dirPin, OUTPUT);
  digitalWrite(stepPin, LOW);
  digitalWrite(dirPin, LOW);
  stepPort[axis] = portOutputRegister(digitalPinToPort(stepPin));
  stepMask[axis] = digitalPinToBitMask(stepPin);
  dirPort[axis] = portOutputRegister(digitalPinToPort(dirPin));
  dirMask[axis] = digitalPinToBitMask(dirPin);
}

static void initLimit(uint8_t sw) {
  limitMask[sw] = 0;
  if (limitPin[sw] < 0) return;
  pinMode(limitPin[sw], INPUT_PULLUP);
  limitReg[sw] = portInputRegister(digitalPinToPort(limitPin[sw]));
  limitMask[sw] = digitalPinToBitMask(limitPin[sw]);
}

// Takes the next segment from the queue (called by the ISR). Kept out of line
// so the float math in here does not slow down every tick.
static void __attribute__((noinline)) loadSegment() {
  const Segment &sg = segQ[qHead];
  curMaster = sg.master;
  curTotal = sg.steps[sg.master];
  curSlaveSteps = sg.steps[sg.master ^ 1];
  slaveErr = curTotal >> 1;
  curStopOnHit = sg.stopOnHit;
  for (uint8_t a = 0; a < 2; a++) {
    curSign[a] = sg.sign[a];
    if ((sg.sign[a] > 0) != dirInvert[a]) *dirPort[a] |= dirMask[a];
    else *dirPort[a] &= ~dirMask[a];
    // watch the switch at the end we are heading for
    uint8_t sw = a * 2 + (sg.sign[a] > 0);
    curSw[a] = (sg.steps[a] > 0 && limitMask[sw]) ? sw : NO_SW;
    limitCnt[a] = 0;
  }
  masterDone = 0;
  phaseInc = incFromFloat(vPub * sg.k);
  segActive = true;
}

// Looks at the limit switches in the direction of travel (called by the ISR,
// every LIMIT_SAMPLE_DIV ticks). A hit stops everything at once. Returns true
// if it did.
static bool __attribute__((noinline)) limitsTripped() {
  for (uint8_t a = 0; a < 2; a++) {
    uint8_t sw = curSw[a];
    if (sw == NO_SW) continue;
    if (!limitPressed(sw)) {
      limitCnt[a] = 0;
    } else if (++limitCnt[a] >= LIMIT_FILTER) {
      segActive = false;
      runEnable = false;
      qHead = qTail;
      phaseInc = 0;
      if (curStopOnHit) homeHit = true;   // the expected end of a homing move
      else alarmSw = sw + 1;
      return true;
    }
  }
  return false;
}

// Runs at STEP_TICK_HZ. The master axis steps whenever the phase accumulator
// wraps, the other axis follows with a Bresenham line so both finish together.
ISR(TIMER1_COMPA_vect) {
  // end the STEP pulses from the previous tick
  *stepPort[0] &= ~stepMask[0];
  *stepPort[1] &= ~stepMask[1];

  if (!segActive) {
    if (!runEnable) return;
    if (qHead == qTail) {        // out of points, stop and wait for more
      runEnable = false;
      return;
    }
    loadSegment();               // DIR changes now, first step on a later tick
    return;
  }

  if ((++limitDiv & (LIMIT_SAMPLE_DIV - 1)) == 0 && limitsTripped()) return;

  uint32_t before = phaseAcc;
  phaseAcc += phaseInc;
  if (phaseAcc >= before) return;   // no wrap, no step this tick

  uint8_t m = curMaster, s = m ^ 1;
  *stepPort[m] |= stepMask[m];
  axisPos[m] = axisPos[m] + curSign[m];
  slaveErr += curSlaveSteps;
  if (slaveErr >= curTotal) {
    slaveErr -= curTotal;
    *stepPort[s] |= stepMask[s];
    axisPos[s] = axisPos[s] + curSign[s];
  }
  int32_t done = masterDone + 1;
  masterDone = done;
  if (done >= curTotal) {
    segActive = false;
    qHead = nextIdx(qHead);
  }
}

// Queues a move to absolute (theta, r), no limit checks.
static const char *queueTarget(float thetaDeg, float rMm, float feed) {
  int32_t target[2];
  target[0] = thetaToSteps(thetaDeg);
  target[1] = rToSteps(rMm);
  int32_t d0 = target[0] - qPos[0];
  int32_t d1 = target[1] - qPos[1];
  if (d0 == 0 && d1 == 0) return NULL;   // already there

  // Length of the move at the tool tip (arc at the average radius + radial change)
  float dr = d1 / STEPS_PER_MM;
  float rMid = stepsToR((qPos[1] + target[1]) / 2);
  if (rMid < MIN_TIP_RADIUS_MM) rMid = MIN_TIP_RADIUS_MM;
  float arc = d0 * (DEG_TO_RAD / STEPS_PER_DEG) * rMid;
  float len = sqrt(dr * dr + arc * arc);

  // Fastest speed and acceleration, limited by the tool tip and by each motor
  float vNom = min(feed, MAX_FEED_MM_S);
  float aNom = PATH_ACCEL_MM_S2;
  if (d0 != 0) {
    float mmPerStep = len / labs(d0);
    vNom = min(vNom, THETA_MAX_RATE * mmPerStep);
    aNom = min(aNom, THETA_MAX_ACC * mmPerStep);
  }
  if (d1 != 0) {
    float mmPerStep = len / labs(d1);
    vNom = min(vNom, R_MAX_RATE * mmPerStep);
    aNom = min(aNom, R_MAX_ACC * mmPerStep);
  }
  if (vNom < MIN_SPEED_MM_S) vNom = MIN_SPEED_MM_S;

  Segment sg;
  sg.steps[0] = labs(d0);
  sg.steps[1] = labs(d1);
  sg.sign[0] = d0 < 0 ? -1 : 1;
  sg.sign[1] = d1 < 0 ? -1 : 1;
  sg.master = sg.steps[1] > sg.steps[0] ? 1 : 0;
  sg.stopOnHit = 0;
  sg.len = len;
  sg.vNom = vNom;
  sg.accel = aNom;
  sg.vExit2 = 0;   // this is the last point so far, stop at its end
  sg.k = sg.steps[sg.master] / len * TICK_TO_INC;
  sg.ux = dr / len;
  sg.uy = arc / len;

  // Corner with the previous point: how fast may we cross it?
  if (queueCount() > 0) {
    Segment &p = segQ[(qTail - 1) & (QUEUE_SIZE - 1)];
    float cosTurn = p.ux * sg.ux + p.uy * sg.uy;   // 1 = straight on, -1 = U-turn
    float vJunction2;
    if (cosTurn > 0.9999f) {
      vJunction2 = 1e12f;
    } else if (cosTurn < -0.9999f) {
      vJunction2 = 0;
    } else {
      float sn = sqrt(0.5f * (1.0f + cosTurn));
      vJunction2 = min(p.accel, sg.accel) * JUNCTION_DEV_MM * sn / (1.0f - sn);
    }
    p.vExit2 = min(vJunction2, min(sg.vNom * sg.vNom, p.vNom * p.vNom));
  }

  segQ[qTail] = sg;
  qPos[0] = target[0];
  qPos[1] = target[1];
  lastUx = sg.ux;
  lastUy = sg.uy;
  lastQueueMs = millis();
  qTail = nextIdx(qTail);   // last, the ISR may take it from here
  return NULL;
}

// Adds a move to absolute (theta, r) to the queue. Returns an error text or NULL.
static const char *queueMove(float thetaDeg, float rMm, float feed) {
  if (thetaDeg < THETA_MIN_DEG - POS_TOL || thetaDeg > THETA_MAX_DEG + POS_TOL) return "theta out of range";
  if (rMm < R_MIN_MM - POS_TOL || rMm > R_MAX_MM + POS_TOL) return "r out of range";
  thetaDeg = constrain(thetaDeg, THETA_MIN_DEG, THETA_MAX_DEG);
  rMm = constrain(rMm, R_MIN_MM, R_MAX_MM);
  return queueTarget(thetaDeg, rMm, feed);
}

// A single axis move of 'units' (deg for theta, mm for r, negative = toward
// lower values) used for homing. Speeds are in units/s.
static void queueAxisMove(uint8_t axis, float units, float speed, bool stopOnHit) {
  float perUnit = axis == 0 ? STEPS_PER_DEG : STEPS_PER_MM;
  float maxSpeed = axis == 0 ? THETA_MAX_SPEED_DEG_S : R_MAX_SPEED_MM_S;
  float accel = axis == 0 ? THETA_MAX_ACCEL_DEG_S2 : R_MAX_ACCEL_MM_S2;
  int32_t n = lround(fabs(units) * perUnit);

  Segment sg;
  sg.steps[axis] = n;
  sg.steps[axis ^ 1] = 0;
  sg.sign[axis] = units < 0 ? -1 : 1;
  sg.sign[axis ^ 1] = 1;
  sg.master = axis;
  sg.stopOnHit = stopOnHit;
  sg.len = n / perUnit;
  sg.vNom = max(MIN_SPEED_MM_S, min(speed, maxSpeed));
  sg.accel = accel;
  sg.vExit2 = 0;
  sg.k = perUnit * TICK_TO_INC;
  sg.ux = 0;
  sg.uy = 0;
  segQ[qTail] = sg;
  lastQueueMs = millis();
  qTail = nextIdx(qTail);
}

// Picks the path speed for the running segment (called from loop).
// Never faster than we can still stop at the end of the queue or slow down
// for a corner, never above the segment's own limit, and the speed changes
// by at most the allowed acceleration.
static void updateSpeed() {
  uint32_t now = micros();
  float dt = (now - lastUpdateUs) * 1e-6f;
  lastUpdateUs = now;
  if (dt > 0.02f) dt = 0.02f;

  noInterrupts();
  uint8_t head = qHead;
  uint8_t tail = qTail;
  int32_t done = masterDone;
  bool active = segActive;
  interrupts();
  if (!active) return;   // between two segments, try again on the next pass

  const Segment &cur = segQ[head];
  int32_t total = cur.steps[cur.master];
  float dist = cur.len * (float)(total - done) / (float)total;   // distance left in this segment
  if (dist < 0) dist = 0;

  float best2 = cur.vNom * cur.vNom;
  float aRun = cur.accel;
  uint8_t i = head;
  while (true) {
    float cap2 = segQ[i].vExit2 + 1.8f * aRun * dist;   // v^2 = vEnd^2 + 2*a*d, with 10% margin
    if (cap2 < best2) best2 = cap2;
    i = nextIdx(i);
    if (i == tail) break;
    dist += segQ[i].len;
    if (segQ[i].accel < aRun) aRun = segQ[i].accel;
  }

  float vMax = sqrt(best2);
  if (vMax < MIN_SPEED_MM_S) vMax = MIN_SPEED_MM_S;
  if (vNow < vMax) {
    vNow += cur.accel * dt;
    if (vNow > vMax) vNow = vMax;
  } else if (vNow > vMax) {
    vNow -= cur.accel * dt;
    if (vNow < vMax) vNow = vMax;
  }

  uint32_t inc = incFromFloat(vNow * cur.k);
  noInterrupts();
  if (qHead == head && segActive) {   // still the same segment
    vPub = vNow;
    phaseInc = inc;
  }
  interrupts();
}

// Starts a move once enough points are queued, tells the host when it is over
static void serviceMotion() {
  if (!runEnable && !segActive && qHead != qTail) {
    if (queueCount() >= START_FILL || millis() - lastQueueMs >= START_DELAY_MS) {
      vNow = min(MIN_SPEED_MM_S, segQ[qHead].vNom);
      noInterrupts();
      vPub = vNow;
      runEnable = true;
      interrupts();
      lastUpdateUs = micros();
      moving = true;
    }
  } else if (segActive) {
    updateSpeed();
  } else if (moving && !runEnable && qHead == qTail) {
    moving = false;
    vNow = 0;
    if (homeState == H_IDLE) Serial.println(F("done"));   // homing reports with its own "ok"
  }
}

// Stops the motors at once and forgets everything that was queued
static void haltMotion(bool alarm) {
  noInterrupts();
  runEnable = false;
  segActive = false;
  qHead = qTail;
  phaseInc = 0;
  phaseAcc = 0;
  qPos[0] = axisPos[0];
  qPos[1] = axisPos[1];
  interrupts();
  vNow = 0;
  moving = false;
  lineLen = 0;
  lineTooLong = false;
  if (lineReady) {   // the held line never got queued
    lineReady = false;
    Serial.println(alarm ? F("err alarm") : F("err stopped"));
  }
}

static void emergencyStop() {
  haltMotion(false);
  if (homeState != H_IDLE) {   // homing is cut short, so the position is not known
    homeState = H_IDLE;
    homed = false;
    Serial.println(F("err home aborted"));
  }
  noInterrupts();
  homeHit = false;
  interrupts();
  Serial.println(F("stopped"));
}

// A limit switch stopped a normal move: the position cannot be trusted any more
static void serviceAlarm() {
  noInterrupts();
  uint8_t sw = alarmSw;
  interrupts();
  if (sw == 0) return;
  haltMotion(true);
  noInterrupts();
  alarmSw = 0;
  interrupts();
  homed = false;
  Serial.print(F("ALARM limit "));
  Serial.println(limitName[sw - 1]);
  if (homeState != H_IDLE) {
    homeState = H_IDLE;
    Serial.println(F("err home limit hit"));
  }
}

static void failHome(const char *why) {
  haltMotion(false);
  homeState = H_IDLE;
  homed = false;
  Serial.print(F("err home "));
  Serial.println(why);
}

// Homing, one step each time the motors are idle (called from loop)
static void serviceHoming() {
  if (homeState == H_IDLE || !motionIdle()) return;
  uint8_t a = HOME_ORDER[homeIdx];
  int8_t s = HOME_SIGN[a];
  uint8_t sw = a * 2 + (s > 0);          // the home switch of this axis
  noInterrupts();
  bool hit = homeHit;
  homeHit = false;
  interrupts();

  switch (homeState) {
    case H_START:
      if (limitPressed(sw)) {            // already on the switch: get off first
        queueAxisMove(a, -s * HOME_CLEAR[a], HOME_SEEK_SPEED[a], false);
        homeState = H_CLEAR;
      } else {
        queueAxisMove(a, s * HOME_SEARCH[a], HOME_SEEK_SPEED[a], true);
        homeState = H_SEEK;
      }
      break;
    case H_CLEAR:
      if (limitPressed(sw)) { failHome("switch stuck"); return; }
      queueAxisMove(a, s * HOME_SEARCH[a], HOME_SEEK_SPEED[a], true);
      homeState = H_SEEK;
      break;
    case H_SEEK:                         // fast hit, back off
      if (!hit) { failHome(a == 0 ? "theta switch not found" : "r switch not found"); return; }
      queueAxisMove(a, -s * HOME_BACKOFF[a], HOME_SEEK_SPEED[a], false);
      homeState = H_BACKOFF;
      break;
    case H_BACKOFF:                      // touch it again slowly
      if (limitPressed(sw)) { failHome("switch still pressed after back-off"); return; }
      queueAxisMove(a, s * HOME_BACKOFF[a] * 2, HOME_TOUCH_SPEED[a], true);
      homeState = H_TOUCH;
      break;
    case H_TOUCH:                        // this is the known position
      if (!hit) { failHome(a == 0 ? "theta switch lost" : "r switch lost"); return; }
      noInterrupts();
      axisPos[a] = a == 0 ? thetaToSteps(THETA_HOME_DEG) : rToSteps(R_MAX_MM + HOME_PULLOFF[1]);
      interrupts();
      queueAxisMove(a, -s * HOME_PULLOFF[a], HOME_TOUCH_SPEED[a], false);
      homeState = H_PULLOFF;
      break;
    case H_PULLOFF:
      if (limitPressed(sw)) { failHome("switch still pressed after pull-off"); return; }
      if (++homeIdx < 2) {
        homeState = H_START;
        break;
      }
      noInterrupts();
      qPos[0] = axisPos[0];
      qPos[1] = axisPos[1];
      interrupts();
      homed = true;
      {
        const char *err = queueMove(THETA_PARK_DEG, R_PARK_MM, PARK_FEED_MM_S);   // over to the rest position
        if (err) { failHome(err); return; }
      }
      homeState = H_PARK;
      break;
    case H_PARK:
      homeState = H_IDLE;
      Serial.println(F("ok"));
      break;
  }
}

static void printStatus() {
  noInterrupts();
  int32_t t = axisPos[0];
  int32_t r = axisPos[1];
  interrupts();
  float theta = stepsToTheta(t);
  float rad = stepsToR(r);
  Serial.print(F("S state="));
  if (homeState != H_IDLE) Serial.print(F("homing"));
  else if (moving || queueCount() > 0) Serial.print(F("moving"));
  else Serial.print(F("idle"));
  Serial.print(F(" homed="));
  Serial.print(homed ? 1 : 0);
  Serial.print(F(" limits="));
  bool any = false;
  for (uint8_t sw = 0; sw < 4; sw++) {
    if (!limitPressed(sw)) continue;
    if (any) Serial.print(',');
    Serial.print(limitName[sw]);
    any = true;
  }
  if (!any) Serial.print(F("none"));
  Serial.print(F(" theta="));
  Serial.print(theta, 3);
  Serial.print(F(" r="));
  Serial.print(rad, 3);
  Serial.print(F(" x="));
  Serial.print(rad * cos(theta * DEG_TO_RAD), 3);
  Serial.print(F(" y="));
  Serial.print(rad * sin(theta * DEG_TO_RAD), 3);
  Serial.print(F(" v="));
  Serial.print(vNow, 2);
  Serial.print(F(" queue="));
  Serial.println(queueCount());
}

// "G[0|1] T.. R.. F.." or "G[0|1] X.. Y.. F.."
static const char *handleMove(char *p) {
  if (!homed) return "not homed";
  p++;                          // skip the G
  while (isdigit(*p)) p++;      // and an optional 0 / 1
  bool hasT = false, hasR = false, hasX = false, hasY = false;
  float T = 0, R = 0, X = 0, Y = 0, F = feedMode;
  while (*p) {
    if (*p == ' ' || *p == '\t') { p++; continue; }
    char c = *p++;
    char *end;
    float v = strtod(p, &end);
    if (end == p || !isfinite(v)) return "bad number";
    p = end;
    switch (c) {
      case 'T': T = v; hasT = true; break;
      case 'R': R = v; hasR = true; break;
      case 'X': X = v; hasX = true; break;
      case 'Y': Y = v; hasY = true; break;
      case 'F': F = v; break;
      default: return "unknown letter";
    }
  }
  if ((hasT || hasR) && (hasX || hasY)) return "mixed polar and cartesian";
  if (!(hasT || hasR || hasX || hasY)) return "no target";
  if (F <= 0) return "bad feed";

  // where we will be after the points already queued
  float theta = stepsToTheta(qPos[0]);
  float rad = stepsToR(qPos[1]);
  if (hasX || hasY) {
    float x = hasX ? X : rad * cos(theta * DEG_TO_RAD);
    float y = hasY ? Y : rad * sin(theta * DEG_TO_RAD);
    rad = sqrt(x * x + y * y);
    theta = atan2(y, x) * RAD_TO_DEG;
    if (theta < THETA_MIN_DEG - POS_TOL) theta += 360.0f;   // e.g. -180 is the same as 180
  } else {
    if (hasT) theta = T;
    if (hasR) rad = R;
  }
  const char *err = queueMove(theta, rad, F);
  if (!err) feedMode = F;
  return err;
}

// Rest position: carriage out first, then over to the left
static const char *handlePark() {
  if (!homed) return "not homed";
  const char *err = queueTarget(stepsToTheta(qPos[0]), R_PARK_MM, PARK_FEED_MM_S);
  if (err) return err;
  return queueTarget(THETA_PARK_DEG, R_PARK_MM, PARK_FEED_MM_S);
}

static const char *handleHome() {
  if (homeState != H_IDLE || !motionIdle()) return "busy";
  noInterrupts();
  homeHit = false;
  interrupts();
  homed = false;
  homeIdx = 0;
  homeState = H_START;
  return DEFERRED;   // "ok" is sent by serviceHoming when it is finished
}

static void printHelp() {
  Serial.println(F("# HOME   find the limit switches, then go to the rest position"));
  Serial.println(F("# G T<deg> R<mm> F<mm/s>  polar move"));
  Serial.println(F("# G X<mm> Y<mm> F<mm/s>   cartesian move"));
  Serial.println(F("# PARK   rest position   ! stop   ? status"));
}

static void handleLine(char *line) {
  const char *err = NULL;
  if (homeState != H_IDLE && strcmp(line, "HELP") != 0) err = "busy homing";
  else if (line[0] == 'G') err = handleMove(line);
  else if (strcmp(line, "HOME") == 0) err = handleHome();
  else if (strcmp(line, "PARK") == 0) err = handlePark();
  else if (strcmp(line, "HELP") == 0) printHelp();
  else err = "unknown command";
  if (err == DEFERRED) return;
  if (err) {
    Serial.print(F("err "));
    Serial.println(err);
  } else {
    Serial.println(F("ok"));
  }
}

// Collects a line from the serial port. While a move waits for room in the
// queue only '!' and '?' are listened to, so send one line at a time.
static void pollSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '!') { emergencyStop(); continue; }
    if (c == '?') { printStatus(); continue; }
    if (lineReady) continue;
    if (c == '\n' || c == '\r') {
      if (lineTooLong) {
        lineTooLong = false;
        lineLen = 0;
        Serial.println(F("err line too long"));
      } else {
        while (lineLen > 0 && (lineBuf[lineLen - 1] == ' ' || lineBuf[lineLen - 1] == '\t')) lineLen--;
        if (lineLen > 0) {
          lineBuf[lineLen] = 0;
          lineReady = true;
        }
      }
    } else if (lineLen == 0 && (c == ' ' || c == '\t')) {
      // skip leading spaces
    } else if (lineLen < LINE_LEN - 1) {
      lineBuf[lineLen++] = toupper(c);
    } else {
      lineTooLong = true;
    }
  }
  // G and PARK need room in the queue (PARK queues two moves)
  bool queuesMoves = lineBuf[0] == 'G' || lineBuf[0] == 'P';
  if (lineReady && !(queuesMoves && queueFree() < 2)) {
    handleLine(lineBuf);
    lineReady = false;
    lineLen = 0;
  }
}

void setup() {
  Serial.begin(BAUD);
  initAxis(0, THETA_STEP_PIN, THETA_DIR_PIN);
  initAxis(1, R_STEP_PIN, R_DIR_PIN);
  for (uint8_t sw = 0; sw < 4; sw++) initLimit(sw);

  if (!REQUIRE_HOMING) {   // no homing: the arm is assumed to be at the rest position
    axisPos[0] = qPos[0] = thetaToSteps(THETA_PARK_DEG);
    axisPos[1] = qPos[1] = rToSteps(R_PARK_MM);
    homed = true;
  }

  // Timer1 in CTC mode, no prescaler, interrupt every 1/STEP_TICK_HZ seconds
  noInterrupts();
  TCCR1A = 0;
  TCCR1B = (1 << WGM12) | (1 << CS10);
  TCNT1 = 0;
  OCR1A = F_CPU / STEP_TICK_HZ - 1;
  TIMSK1 = (1 << OCIE1A);
  interrupts();

  Serial.println(F("ready"));
}

void loop() {
  serviceAlarm();
  pollSerial();
  serviceMotion();
  serviceHoming();
}
