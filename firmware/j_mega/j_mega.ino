/* j_mega: the firmware for the Arduino Mega under the Mega Shield PCB.
   Flash this one. Timer stepping of both axes together, a queue of 31
   moves planned as a whole, homing, limit switches, stop and config. The
   Jetson host (host/arm_host) speaks this protocol over USB serial.

   Pins (Mega Shield, see docs/ARCHITECTURE.md and the PINS block below):
                 EN    MS1   MS2   MS3   STEP  DIR   MIN        MAX
     theta U201  D35   D53   D51   D49   D47   D45   D9  J202   D22 J203
     r     U301  D23   D25   D27   D29   D31   D33   D10 J302   (none)
     touch switch on the boom: D48 (J303, the board's "r MAX" port)
     pump relay: D4 (PUMP ON / PUMP OFF)

   Host -> Mega, one line each (115200 baud), wait for "ok" or "err":
     HOME                     home both axes on their switches (r first, so
                              the carriage is in before theta sweeps)
     HOME_T, HOME_R           home one axis
     MEASURE_T                find the right theta switch (theta homed first)
                              and use the point 2 deg short of it as the theta
                              maximum; saved in EEPROM, so it survives resets
     TMAX <deg>               set the theta maximum by hand (saved); TMAX
                              alone goes back to TEMP_THETA_MAX_DEG
     T <deg> R <mm> F <pct>   queue a move; any can be left out (a missing
                              axis stays, F stays until changed, default 100)
     P                        position: theta X deg (N steps), r Y mm (N steps)
                              (r is the distance from the center)
     I                        config line (limits, speeds, steps per unit)
     CLEAR                    clear a limit switch alarm
     SET_HOMED T <deg> R <mm> manual override: the arm is placed by hand at
                              this pose, call that axis homed without moving
                              (either part can be left out); no switch used
     TUNE THETA_ACCEL 60      change a speed limit while running (saved in
                              EEPROM): THETA_ or R_ with SPEED (top speed),
                              ACCEL, START (speed from standing) or JUMP
                              (corner jump); TUNE RESET = the code's values
     SWITCHES OFF, SWITCHES ON  ignore the limit switches (when they are
                              unplugged) / use them again; OFF lasts until
                              the next reset. While OFF, HOME and HOME_T are
                              refused for theta: use SET_HOMED
     MOTORS OFF, MOTORS ON    turn both drivers off (the motors go limp and
     MOTORS OFF T, MOTORS ON R  can be turned by hand) or on; with T or R, one
                              axis. An axis that is turned off is no longer
                              homed, and it cannot move, home or be set as
                              homed until it is on again. Careful: with theta
                              off nothing holds the arm up
     PUMP ON, PUMP OFF        the suction pump relay. Works at any time, also
                              while moving. ! and every alarm turn it off
     TOUCH T <deg> R <mm> F <pct>  the touch search: a move that stops the
                              moment the touch switch on the boom closes.
                              Needs the arm idle and the touch switch open.
                              "ok" when queued; when it ends, "touch hit
                              theta=<deg> r=<mm>" (stopped on the switch) or
                              "touch none" (reached the target, no touch),
                              then "done". It runs no faster than
                              THETA_TOUCH_DEG_S / R_TOUCH_MM_S (10 each), so it
                              can stop dead without losing steps. Other moves are refused
                              until it ends
   One character, handled at once, no Enter needed:
     ?                        status: S state=idle|run|homing|alarm theta= r=
                              queue= feed= speed= alarm= limits= homed=
                              motors= (the axes whose drivers are on)
                              pump=on|off
                              inputs= (inputs lists every switch input that
                              reads pressed right now, the touch switch too,
                              even with SWITCHES OFF; "none" if none)
     !                        stop now and empty the queue (also stops homing)
   Mega -> host: "ready", "microstepping: ...", "config ...", "# ..." at
   startup; "ok" (queued, or finished for HOME, P, I, CLEAR), "err <reason>",
   "done" (queue empty and stopped), "stopped" (after !), "ALARM limit
   <switch>", "ALARM wrong_switch <switch>". Lines starting with "#" are
   information only (homing progress, switch states). Every switch input
   reports its changes at any time, for the host's switch test:
   "# switch <name> pressed" and "# switch <name> released".

   Homing. Nothing moves after power-up until its axis is homed; a move of
   an axis that isn't gets "err theta not homed". Positive theta moves the
   arm from the left side to the right side (seen from above, as the reader
   sees the book). Each axis homes to its MIN switch: fast toward it at
   HOME_SEEK_SPEED, back off HOME_BACKOFF, touch it again slowly at
   HOME_TOUCH_SPEED, call that point 0 (THETA_HOME_DEG, R_HOME_MM), and
   pull off HOME_PULLOFF (ending at 2 deg, 4 mm). theta_min is the switch on
   the left; r_min is at the inner end of the slide, so r is the distance
   from where r_min trips. HOME answers "ok" when it is finished, or "err
   home ..." (switch not found, stuck, !, an alarm). A limit switch alarm
   un-homes its axis.
   Starting on the far switch (theta parked on theta_max, with the motors
   off the arm leans on it): homing first moves HOME_UNPARK toward home with
   that switch allowed to stay pressed, then checks it let go. Moves that
   leave a pressed switch on purpose (this one, H_CLEAR, the back-off and
   the pull-off) skip the "switch behind" check; the next stage checks the
   switch let go instead (2026-11-30: r_min took a little over the 4 mm
   LIMIT_RELEASE_MM to let go on the pull-off).

   Limit switches: normally closed, between the port's signal pin and GND.
   The shield has a 10 k pull-up and a 1 k / 100 nF filter on each port, so
   pressed (or unplugged, or a broken wire) reads HIGH. theta has one at
   each end of its sweep; r has one at its inner end only, so only the soft
   limit TEMP_R_MAX_MM stops r at its outer end. The theta maximum is
   TEMP_THETA_MAX_DEG until MEASURE_T has been run once; after that the
   measured value is used (it is in the config line, and MEASURE_T prints
   the middle of the sweep). During a move
   - the switch it is heading for pressed: "ALARM limit <switch>"
   - the switch behind it pressed, or a switch it is moving away from that
     doesn't open within LIMIT_RELEASE_DEG: "ALARM wrong_switch <switch>",
     which means the ports are the other way round (or the motor turns the
     wrong way)
   Either stops everything at once and refuses moves until CLEAR (then HOME
   again). A switch that isn't fitted must be -1: an unconnected normally
   closed input reads as pressed.

   The touch switch (on the boom, pressed when the page grabber touches the
   page) is not a limit: it never raises an alarm. It is a position
   indicator: TOUCH stops on it, and it is reported (inputs= and "# switch
   touch ...") at all times. The page turn itself runs on the Jetson, one
   stage at a time (host/arm_host/page_turn.py).

   Careful: keep a hand near the power the first few times HOME runs, and
   leave at least 5 deg of free travel past each switch.  */

#include <stdlib.h>
#include <math.h>
#include <ctype.h>
#include <EEPROM.h>

// ======================= PINS =======================
// The Mega Shield PCB. Every pin number in this sketch is in this block.
// theta driver (U201)
#define THETA_EN_PIN   35   // ENABLE, LOW = driver on (the shield pulls it HIGH during reset)
#define THETA_MS1_PIN  53
#define THETA_MS2_PIN  51
#define THETA_MS3_PIN  49
#define THETA_STEP_PIN 47
#define THETA_DIR_PIN  45
// r (lead screw) driver (U301)
#define R_EN_PIN       23
#define R_MS1_PIN      25
#define R_MS2_PIN      27
#define R_MS3_PIN      29
#define R_STEP_PIN     31
#define R_DIR_PIN      33
// Switch ports, -1 = not fitted. All four are the shield's filtered ports
// (10 k pull-up, 1 k, 100 nF on the board), read with plain INPUT.
#define LIMIT_THETA_MIN_PIN  9   // J202: left end of the sweep (low angle), the theta home switch
#define LIMIT_THETA_MAX_PIN 22   // J203: right end of the sweep
#define LIMIT_R_MIN_PIN     10   // J302: carriage at the inner end, the r home switch
#define LIMIT_R_MAX_PIN     -1   // no switch at the outer end (its port J303 carries the touch switch)
#define TOUCH_PIN           48   // J303: on the boom, pressed when the page grabber touches the page
#define PUMP_PIN        4   // relay K101, HIGH = pump on (PUMP ON / PUMP OFF)
#define LED_PIN        13   // blinks while moving
// ====================================================

#define AXIS_THETA 0
#define AXIS_R     1

// ======================= TUNE =======================
// Same values as step07_serial.

// Set to 1 if an axis turns the wrong way (instead of swapping motor wires).
// Aim for: +theta turns the arm counterclockwise seen from above,
//          +r moves the carriage away from the pivot.
#define THETA_DIR_INVERT 1   // 2026-11-14: reversed on the shield (flipping it on 2026-11-30 changed nothing: the DIR signal was not reaching the driver)
#define R_DIR_INVERT     1   // 2026-11-14: on the shield the r motor ran outward for -r

// Design numbers (what the mechanism should be)
#define FULL_STEPS_PER_REV 200
#define THETA_MOTOR_TEETH  13
#define THETA_ARM_TEETH    96
#define LEAD_SCREW_LEAD_MM 8.0f    // carriage travel per screw revolution

// Microstepping per axis: 1 (full), 2 (half), 4, 8 or 16. The shield wires
// each driver's MS1/MS2/MS3 to the Mega and the sketch sets them at
// startup (table below), so there are no jumpers to match.
//   steps  MS1  MS2  MS3        (unconnected = LOW, the A4988 pulls them down)
//   1      LOW  LOW  LOW
//   2      HIGH LOW  LOW
//   4      LOW  HIGH LOW
//   8      HIGH HIGH LOW
//   16     HIGH HIGH HIGH
#define THETA_MICROSTEPS   16
#define R_MICROSTEPS       8       // 1/8: 200 steps/mm (quieter than half step)

// Which driver board sits in each socket: they read MS1/MS2/MS3 (M0/M1/M2 on
// the DRV8825) differently, so the pins are set to match.
//   DRV8825: 1 LLL, 2 HLL, 4 LHL, 8 HHL, 16 LLH (HHH would be 1/32)
// The shield's socket needs no change for a DRV8825: it makes its own logic
// supply from VMOT, the A4988's VDD pin is its FAULT output (behind a 1.5 k
// resistor on the carrier, so the shield's +5 V there is harmless), and RESET
// tied to SLEEP works as on the A4988. Current limit = 2 x Vref (R100).
#define DRIVER_A4988   0
#define DRIVER_DRV8825 1
#define THETA_DRIVER   DRIVER_A4988
#define R_DRIVER       DRIVER_A4988

// Calibration factors from step 3, 1.0 = trust the design numbers
#define THETA_CAL_FACTOR 0.9917f   // 2026-10-27: T 90 moved 90.5 to 91 deg, so 90 / 90.75
#define R_CAL_FACTOR     1.0f      // checked 2026-10-27: R 20 moved exactly 20 mm, the design numbers are right

// Measured steps per unit, typed in directly. 0 = not used.
#define THETA_STEPS_PER_DEG_MEASURED 0.0f
#define R_STEPS_PER_MM_MEASURED      0.0f

// Speeds and accelerations below are the code's defaults: TUNE changes them
// while the Mega runs (saved in EEPROM), TUNE RESET goes back to these.
// theta was lowered 2026-11-04 (from 40, 120, 5, 10): it stalled and dropped
// the arm on quick back-and-forth moves between close points.

// Top speeds (100% feed). A move goes as fast as the slower axis allows.
#define THETA_SPEED_DEG_S 30.0f    // 1953 steps/s
#define R_SPEED_MM_S      40.0f    // 8000 steps/s at 1/8 (2026-10-28)

// Acceleration per axis
#define THETA_ACCEL_DEG_S2 60.0f    // 3906 steps/s^2
#define R_ACCEL_MM_S2      150.0f   // 30000 steps/s^2 at 1/8; lower it if r loses steps when speeding up

// Start speed per axis: the speed an axis may jump to from standing still.
#define THETA_START_DEG_S  3.0f     // 195 steps/s
#define R_START_MM_S       2.0f     // 400 steps/s at 1/8

// Fastest a TOUCH search goes, per axis. It stops dead the moment the touch
// switch closes, so it must be slow enough to stop from. It was the start
// speed (3 deg/s) until 2026-12-04, which made the page search take ~10 s;
// 10 deg/s is still only ~40 full steps/s at the motor.
#define THETA_TOUCH_DEG_S  10.0f    // 651 steps/s
#define R_TOUCH_MM_S       10.0f    // 2000 steps/s at 1/8

// Corner jump per axis: the largest sudden speed change allowed where two
// moves meet (the motor is already turning, so this can be bigger than the
// start speed). It decides how much the planner slows down at each point:
// bigger = smoother and faster through curves made of many short moves,
// too big = lost steps at sharp corners.
#define THETA_CORNER_JUMP_DEG_S 4.0f    // 260 steps/s
#define R_CORNER_JUMP_MM_S      8.0f    // 1600 steps/s at 1/8

// Step counts start at 0 here at power-up; nothing moves until the axis is
// homed, which sets its real position.
#define START_THETA_DEG    0.0f
#define START_R_MM         0.0f

// Soft limits for every move, in the homed frame: theta 0 is where the
// theta_min switch trips (on the left; positive theta moves left to right),
// r 0 is where the r_min switch trips (at the inner end of the slide).
#define TEMP_THETA_MIN_DEG 2.0f     // the pull-off point after homing, just off the switch
#define TEMP_THETA_MAX_DEG 140.0f   // past 140 the theta gears skip when lifting the arm (2026-10-28; the switch was at 153.880). Used until MEASURE_T or TMAX saves one (TMAX alone goes back to this)
#define TEMP_R_MIN_MM      4.0f     // the pull-off point after homing, just off the switch
#define TEMP_R_MAX_MM      193.5f   // 2026-12-04: the arm was extended about 50 mm; jogged out from a homed r (SET_HOMED offset of 50) to a safe stop at 193.97 mm, less 0.5 mm. Was 144.59. Nothing else stops r at its outer end
#define LIMIT_TOL          0.01f    // deg or mm a target may be outside a limit (rounding), it is clamped
#define THETA_MAX_LIMIT    thetaMaxLimit        // MEASURE_T and TMAX can change it

// Switches (pin numbers are in the PINS block at the top)
#define LIMIT_NC            1    // 1 = normally closed (C + NC terminals), 0 = normally open (C + NO)
#define SWITCH_DEBOUNCE_MS  5    // a change must hold this long before "# switch ..." reports it
// A switch the arm is moving away from must open within this distance;
// if it doesn't, it isn't really behind the arm (pins swapped), so stop.
#define LIMIT_RELEASE_DEG   4.0f
#define LIMIT_RELEASE_MM    4.0f

// Homing: each axis goes fast toward its home switch, backs off when it
// hits it, touches it again slowly, takes its position from that touch and
// pulls off. An axis whose home switch is not fitted, or with SWITCHES OFF,
// is homed where it stands instead: place it by hand first.
#define THETA_HOME_DIR     -1      // toward theta_min, the left switch
#define R_HOME_DIR         -1      // toward r_min, the inner end of the slide
#define THETA_HOME_DEG     0.0f    // theta where the home switch trips
#define R_HOME_MM          0.0f    // r where the home switch trips
//                                   theta (deg)  r (mm)
const float HOME_SEEK_SPEED[2]  = {   6.0f,      10.0f };   // search, per second (theta was 15: it slammed into the switch, 2026-12-03)
const float HOME_BACKOFF_SPEED[2] = { 3.0f,       10.0f };   // back off after the first hit, per second (theta was 15)
const float HOME_TOUCH_SPEED[2] = {   2.0f,       1.0f };   // slow second touch, per second
const float HOME_BACKOFF[2]     = {   3.0f,       3.0f };   // back off after the fast hit
const float HOME_PULLOFF[2]     = {   2.0f,       4.0f };   // final distance off the switch
const float HOME_CLEAR[2]       = {   8.0f,       8.0f };   // already on the switch: move off it this far first
const float HOME_SEARCH[2]      = { 200.0f,     220.0f };   // give up if no switch within this
const float HOME_UNPARK[2]      = {  15.0f,       8.0f };   // starting on the far switch (parked): move off it this far first

// ---- Step generator and queue ----
#define STEP_TICK_HZ   25000UL      // Timer1 interrupt rate, max step rate per axis = half of this
#define MIN_STEP_RATE  20.0f        // steps/s, slowest the lead axis ever goes
#define QUEUE_SIZE     32           // moves in the queue (one slot always free), power of 2
#define START_FILL     4            // start moving when this many moves are queued...
#define START_DELAY_MS 20           // ...or this long after the last one arrived
#define LINE_LEN       48
#define LIMIT_SAMPLE_DIV 8          // one axis' switches are read every 8th tick, power of 2 (each axis 1.5 kHz)
#define LIMIT_FILTER     3          // this many readings in a row = hit (about 2 ms)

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
const int enablePin[2] = { THETA_EN_PIN, R_EN_PIN };
const bool dirInvert[2] = { THETA_DIR_INVERT, R_DIR_INVERT };
const float stepsPerUnit[2] = { THETA_STEPS_PER_DEG, R_STEPS_PER_MM };
// The tuning in use, per axis (TUNE changes it, see setTune)
float speedUnits[2] = { THETA_SPEED_DEG_S, R_SPEED_MM_S };
float accelUnits[2] = { THETA_ACCEL_DEG_S2, R_ACCEL_MM_S2 };
float startUnits[2] = { THETA_START_DEG_S, R_START_MM_S };
const float touchUnits[2] = { THETA_TOUCH_DEG_S, R_TOUCH_MM_S };
// theta's acceleration far out on r: full up to THETA_FAR_ACCEL_FROM_MM, then
// falling in a straight line to THETA_FAR_ACCEL_PCT percent at TEMP_R_MAX_MM.
// Far out the arm's inertia (and the pull of gravity on the left) is larger,
// and theta stalled there speeding up or slowing down (2026-12-07, r 160).
#define THETA_FAR_ACCEL_FROM_MM 100.0f
#define THETA_FAR_ACCEL_PCT     40.0f
float thetaAccelShare(float rMm) {
  if (rMm <= THETA_FAR_ACCEL_FROM_MM) return 1.0f;
  float share = (rMm - THETA_FAR_ACCEL_FROM_MM) / (TEMP_R_MAX_MM - THETA_FAR_ACCEL_FROM_MM);
  if (share > 1.0f) share = 1.0f;
  return 1.0f - share * (1.0f - THETA_FAR_ACCEL_PCT / 100.0f);
}
float cornerJumpUnits[2] = { THETA_CORNER_JUMP_DEG_S, R_CORNER_JUMP_MM_S };
float *const tuneValue[4] = { speedUnits, accelUnits, startUnits, cornerJumpUnits };
const char *const tuneName[4] = { "speed", "accel", "start", "jump" };
const float tuneDefault[4][2] = { { THETA_SPEED_DEG_S, R_SPEED_MM_S }, { THETA_ACCEL_DEG_S2, R_ACCEL_MM_S2 },
                                  { THETA_START_DEG_S, R_START_MM_S }, { THETA_CORNER_JUMP_DEG_S, R_CORNER_JUMP_MM_S } };
const int microsteps[2] = { THETA_MICROSTEPS, R_MICROSTEPS };
const int driverType[2] = { THETA_DRIVER, R_DRIVER };
const char *const driverName[2] = { "A4988", "DRV8825" };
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
  uint8_t stopOnHit;  // homing move: end quietly at the switch instead of an alarm
  uint8_t guard;      // TOUCH: stop the moment the touch switch closes
  uint8_t leaving;    // homing move off a pressed switch: no "switch behind" check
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

// Limit switch k belongs to axis k / 2: k even = its low end, k odd = its high end
#define NO_SWITCH 0xFF
// Input 4 is the touch switch: reported, never a limit.
#define INPUT_COUNT 5
#define TOUCH_INPUT 4
const int limitPin[INPUT_COUNT] = { LIMIT_THETA_MIN_PIN, LIMIT_THETA_MAX_PIN, LIMIT_R_MIN_PIN, LIMIT_R_MAX_PIN, TOUCH_PIN };
const char *const limitName[INPUT_COUNT] = { "theta_min", "theta_max", "r_min", "r_max", "touch" };
bool inputState[INPUT_COUNT];              // debounced, for the "# switch ..." reports
bool inputRaw[INPUT_COUNT];
unsigned long inputChangeMs[INPUT_COUNT];
volatile uint8_t *limitReg[4];
uint8_t limitMask[4];          // 0 = not fitted, or SWITCHES OFF
bool switchesOff = false;      // SWITCHES OFF: every switch ignored until SWITCHES ON or a reset
uint8_t curSwitch[2];          // switch ahead of each axis in the running move
uint8_t curBehind[2];          // switch behind it (catches swapped pins)
bool behindHeld[2];            // the switch behind was pressed when the move started
long behindStart[2];           // where the axis was then, in steps
uint8_t limitCount[2], behindCount[2];
const long releaseSteps[2] = { (long)(LIMIT_RELEASE_DEG * THETA_STEPS_PER_DEG), (long)(LIMIT_RELEASE_MM * R_STEPS_PER_MM) };
uint8_t limitDiv = 0;
volatile uint8_t alarmSwitch = 0;   // 0 = fine, else the switch that stopped a move, plus 1
volatile bool alarmWrongSwitch = false;   // it was the switch behind the move: pins swapped?
uint8_t curStopOnHit;          // the running move is a homing move
volatile bool homeHit = false; // a homing move reached its switch
volatile uint8_t *touchReg;    // the touch switch, read by the ISR during TOUCH
uint8_t touchMask = 0;         // 0 = no touch switch fitted
uint8_t curGuard = 0;          // the running move is a TOUCH search
uint8_t touchCount = 0;
volatile bool touchHit = false;   // a TOUCH search stopped on the switch

// ---- loop() only ----
long qPos[2] = { 0, 0 };       // where the last queued move ends, in steps
float vNow = 0;                // planned speed of the running move
float feed = 100.0f;           // F, percent of full speed, kept until changed
unsigned long lastUpdateUs = 0;
unsigned long lastQueueMs = 0;
unsigned long lastBlinkMs = 0;
bool moving = false;
bool alarmOn = false;
bool homed[2] = { false, false };   // nothing moves until its axis is homed
bool motorOn[2] = { true, true };   // MOTORS OFF turns a driver off (ENABLE high)
bool pumpOn = false;                // the suction pump relay
bool guardActive = false;           // a TOUCH search is queued or running
enum { H_IDLE, H_START, H_UNPARK, H_CLEAR, H_SEEK, H_BACKOFF, H_TOUCH, H_PULLOFF };
uint8_t homeState = H_IDLE;
uint8_t homeAxes[2], homeAxisCount = 0, homeIdx = 0;   // the axes being homed, in order
const char *const axisName[2] = { "theta", "r" };
const char *const axisUnit[2] = { "deg", "mm" };
const int8_t homeDir[2] = { THETA_HOME_DIR, R_HOME_DIR };
bool measuring = false;               // MEASURE_T: homing's moves, toward theta_max, nothing re-set
float measuredTrip = 0;               // theta where theta_max tripped
float thetaMaxLimit = TEMP_THETA_MAX_DEG;   // the theta soft maximum in use (MEASURE_T sets it)
const int EEPROM_THETA_MAX = 0;       // where MEASURE_T saves it
const uint16_t EEPROM_MAGIC = 0x5A31;
const int EEPROM_TUNE = 8;            // where TUNE saves the 8 tuning values
const uint16_t EEPROM_TUNE_MAGIC = 0x5A32;
const float homePos[2] = { THETA_HOME_DEG, R_HOME_MM };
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
  if (driverType[axis] == DRIVER_DRV8825) {          // M0, M1, M2
    level[0] = m == 2 || m == 8;
    level[1] = m == 4 || m == 8;
    level[2] = m == 16;
  }
  for (int i = 0; i < 3; i++) {
    if (msPin[axis][i] < 0) continue;
    pinMode(msPin[axis][i], OUTPUT);
    digitalWrite(msPin[axis][i], level[i] ? HIGH : LOW);
  }
}

void initAxis(int axis) {
  setMicrostepPins(axis);
  pinMode(enablePin[axis], OUTPUT);
  digitalWrite(enablePin[axis], LOW);   // driver on: the motors hold from here on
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

void initLimit(int sw) {
  limitMask[sw] = 0;
  if (limitPin[sw] < 0) return;
  pinMode(limitPin[sw], INPUT);   // the shield has the pull-up
  limitReg[sw] = portInputRegister(digitalPinToPort(limitPin[sw]));
  limitMask[sw] = digitalPinToBitMask(limitPin[sw]);
}

static inline bool limitPressed(int sw) {
  if (limitMask[sw] == 0) return false;
  bool high = (*limitReg[sw] & limitMask[sw]) != 0;
  return high == (LIMIT_NC != 0);   // NC: pressing opens the contact and the pull-up wins
}

// What a switch input reads right now, whether or not it is in use as a
// limit (SWITCHES OFF only stops the limits acting, not this). loop() only.
static bool inputPressed(int i) {
  if (limitPin[i] < 0) return false;
  return (digitalRead(limitPin[i]) == HIGH) == (LIMIT_NC != 0);
}

void initInputs() {
  if (TOUCH_PIN >= 0) {
    pinMode(TOUCH_PIN, INPUT);
    touchReg = portInputRegister(digitalPinToPort(TOUCH_PIN));
    touchMask = digitalPinToBitMask(TOUCH_PIN);
  }
  for (int i = 0; i < INPUT_COUNT; i++) {
    inputState[i] = inputRaw[i] = inputPressed(i);
    inputChangeMs[i] = millis();
  }
}

// Reports every change of a switch input once it has held SWITCH_DEBOUNCE_MS:
// "# switch theta_min pressed". The host's switch test counts these.
void serviceInputs() {
  unsigned long now = millis();
  for (int i = 0; i < INPUT_COUNT; i++) {
    if (limitPin[i] < 0) continue;
    bool raw = inputPressed(i);
    if (raw != inputRaw[i]) {
      inputRaw[i] = raw;
      inputChangeMs[i] = now;
    } else if (raw != inputState[i] && now - inputChangeMs[i] >= SWITCH_DEBOUNCE_MS) {
      inputState[i] = raw;
      Serial.print("# switch ");
      Serial.print(limitName[i]);
      Serial.println(raw ? " pressed" : " released");
    }
  }
}

// The switch an axis homes to (fitted or not)
uint8_t homeSwitch(int a) { return a * 2 + (homeDir[a] > 0); }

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
    uint8_t ahead = a * 2 + (sg.sign[a] > 0);    // the switch at the end we're heading for
    uint8_t behind = ahead ^ 1;                  // and the one at the other end
    curSwitch[a] = (sg.steps[a] > 0 && limitMask[ahead]) ? ahead : NO_SWITCH;
    curBehind[a] = (sg.steps[a] > 0 && limitMask[behind] && !sg.leaving) ? behind : NO_SWITCH;
    behindHeld[a] = curBehind[a] != NO_SWITCH && limitPressed(behind);
    behindStart[a] = axisPos[a];
    limitCount[a] = 0;
    behindCount[a] = 0;
  }
  curStopOnHit = sg.stopOnHit;
  curGuard = sg.guard;
  touchCount = 0;
  leadDone = 0;
  phaseInc = incFromFloat(vPub * sg.k);
  segActive = true;
}

// Stops everything at once (called by the ISR)
static void tripLimit(uint8_t sw, bool wrong) {
  segActive = false;
  runEnable = false;
  qHead = qTail;
  phaseInc = 0;
  if (curStopOnHit && !wrong) {   // a homing move found its switch: that's the plan, no alarm
    homeHit = true;
    return;
  }
  alarmSwitch = sw + 1;
  alarmWrongSwitch = wrong;
}

// Checks the switches of axis a if it is moving (called by the ISR every
// LIMIT_SAMPLE_DIV ticks, taking the two axes in turns):
// - the switch ahead pressed: the normal limit stop
// - the switch behind pressed, or one the axis is moving away from that
//   doesn't open within LIMIT_RELEASE_DEG / _MM: the pins are swapped
static bool __attribute__((noinline)) limitsTripped(uint8_t a) {
  uint8_t sw = curSwitch[a];
  if (sw != NO_SWITCH) {
    if (!limitPressed(sw)) {
      limitCount[a] = 0;
    } else if (++limitCount[a] >= LIMIT_FILTER) {
      tripLimit(sw, false);
      return true;
    }
  }
  uint8_t b = curBehind[a];
  if (b == NO_SWITCH) return false;
  if (behindHeld[a]) {
    if (!limitPressed(b)) {
      behindHeld[a] = false;            // released: from now on a press means trouble
    } else if (labs(axisPos[a] - behindStart[a]) > releaseSteps[a]) {
      tripLimit(b, true);
      return true;
    }
  } else if (!limitPressed(b)) {
    behindCount[a] = 0;
  } else if (++behindCount[a] >= LIMIT_FILTER) {
    tripLimit(b, true);
    return true;
  }
  return false;
}

// TOUCH: stops everything once the touch switch reads closed LIMIT_FILTER
// times in a row (called by the ISR with the limit checks)
static bool __attribute__((noinline)) touchTripped() {
  bool high = (*touchReg & touchMask) != 0;
  if (high != (LIMIT_NC != 0)) {
    touchCount = 0;
    return false;
  }
  if (++touchCount < LIMIT_FILTER) return false;
  segActive = false;
  runEnable = false;
  qHead = qTail;
  phaseInc = 0;
  touchHit = true;
  return true;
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

  if ((++limitDiv & (LIMIT_SAMPLE_DIV - 1)) == 0) {
    if (limitsTripped((limitDiv / LIMIT_SAMPLE_DIV) & 1)) return;
    if (curGuard && touchTripped()) return;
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

uint8_t queueStopOnHit = 0;    // set while homing queues its moves
uint8_t queueGuard = 0;        // set while TOUCH queues its move
uint8_t queueLeaving = 0;      // set while homing queues a move off a pressed switch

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
  float rFar = stepsToR(qPos[AXIS_R] > target[AXIS_R] ? qPos[AXIS_R] : target[AXIS_R]);
  for (int a = 0; a < 2; a++) {
    if (d[a] == 0) continue;
    float perSecond = fabs(units[a]) / len;   // how fast this axis goes at full speed, deg/s or mm/s
    float acc = accelUnits[a] * (a == AXIS_THETA ? thetaAccelShare(rFar) : 1.0f);
    if (acc / perSecond < sg.accel) sg.accel = acc / perSecond;
    if (startUnits[a] / perSecond < sg.vStart) sg.vStart = startUnits[a] / perSecond;
    sg.c[a] = units[a] / len;
  }
  for (int a = 0; a < 2; a++) if (d[a] == 0) sg.c[a] = 0;
  sg.vExit2 = 0;   // the last move so far, so it ends standing still
  sg.k = sg.steps[sg.lead] / len * TICK_TO_INC;
  sg.stopOnHit = queueStopOnHit;
  sg.guard = queueGuard;
  sg.leaving = queueLeaving;
  if (sg.guard) {   // no faster than it can stop dead from (it speeds up to that as usual)
    for (int a = 0; a < 2; a++) {
      if (d[a] == 0) continue;
      float cap = touchUnits[a] / (fabs(units[a]) / len);
      if (cap < sg.vNom) sg.vNom = cap;
    }
    if (sg.vStart > sg.vNom) sg.vStart = sg.vNom;
  }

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
    if (guardActive) finishTouch();
    if (homeState == H_IDLE) Serial.println("done");   // homing answers with its own "ok"
  }
  if (moving && millis() - lastBlinkMs >= 100) {   // blink while moving: loop() is free
    lastBlinkMs = millis();
    digitalWrite(LED_PIN, !digitalRead(LED_PIN));
  }
}

void readPosition(long &t, long &r);

// A TOUCH search ended: say where, or that nothing was touched
void finishTouch() {
  guardActive = false;
  noInterrupts();
  bool hit = touchHit;
  touchHit = false;
  qPos[0] = axisPos[0];   // the ISR dropped the rest of the move
  qPos[1] = axisPos[1];
  interrupts();
  if (!hit) {
    Serial.println("touch none");
    return;
  }
  long t, r;
  readPosition(t, r);
  Serial.print("touch hit theta=");
  Serial.print(stepsToTheta(t), 3);
  Serial.print(" r=");
  Serial.println(stepsToR(r), 3);
}

void setPump(bool on) {
  pumpOn = on;
  digitalWrite(PUMP_PIN, on ? HIGH : LOW);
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
  if (alarmOn) Serial.print("alarm");
  else if (homeState != H_IDLE) Serial.print("homing");
  else Serial.print(moving || queueCount() > 0 ? "run" : "idle");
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
  Serial.print(" alarm=");
  Serial.print(alarmOn ? limitName[alarmSwitch - 1] : "none");
  Serial.print(" limits=");
  bool any = false;
  for (int sw = 0; sw < 4; sw++) {
    if (!limitPressed(sw)) continue;
    if (any) Serial.print(",");
    Serial.print(limitName[sw]);
    any = true;
  }
  if (!any) Serial.print(limitMask[0] || limitMask[1] || limitMask[2] || limitMask[3] ? "none" : "off");
  Serial.print(" homed=");
  if (homed[AXIS_THETA] && homed[AXIS_R]) Serial.print("theta,r");
  else if (homed[AXIS_THETA]) Serial.print("theta");
  else if (homed[AXIS_R]) Serial.print("r");
  else Serial.print("none");
  Serial.print(" motors=");
  Serial.print(motorOn[AXIS_THETA] ? (motorOn[AXIS_R] ? "theta,r" : "theta") : motorOn[AXIS_R] ? "r" : "none");
  Serial.print(" pump=");
  Serial.print(pumpOn ? "on" : "off");
  Serial.print(" inputs=");
  any = false;
  for (int i = 0; i < INPUT_COUNT; i++) {
    if (!inputPressed(i)) continue;
    if (any) Serial.print(",");
    Serial.print(limitName[i]);
    any = true;
  }
  if (!any) Serial.print("none");
  Serial.println();
}

// Answer to 'I' and the third startup line: what the host needs to know
void printConfig() {
  Serial.print("config theta_min=");
  Serial.print(TEMP_THETA_MIN_DEG, 3);
  Serial.print(" theta_max=");
  Serial.print(thetaMaxLimit, 3);
  Serial.print(" r_min=");
  Serial.print(TEMP_R_MIN_MM, 3);
  Serial.print(" r_max=");
  Serial.print(TEMP_R_MAX_MM, 3);
  Serial.print(" theta_touch=");
  Serial.print(THETA_TOUCH_DEG_S, 3);
  Serial.print(" r_touch=");
  Serial.print(R_TOUCH_MM_S, 3);
  Serial.print(" theta_far_accel_from=");
  Serial.print(THETA_FAR_ACCEL_FROM_MM, 3);
  Serial.print(" theta_far_accel_pct=");
  Serial.print(THETA_FAR_ACCEL_PCT, 3);
  for (int k = 0; k < 4; k++) {
    for (int a = 0; a < 2; a++) {
      Serial.print(" ");
      Serial.print(axisName[a]);
      Serial.print("_");
      Serial.print(tuneName[k]);
      Serial.print("=");
      Serial.print(tuneValue[k][a], 3);
    }
  }
  Serial.print(" theta_steps_per_deg=");
  Serial.print(THETA_STEPS_PER_DEG, 3);
  Serial.print(" r_steps_per_mm=");
  Serial.print(R_STEPS_PER_MM, 3);
  Serial.print(" queue=");
  Serial.print(QUEUE_SIZE - 1);
  Serial.print(" switches=");
  if (switchesOff) Serial.print("off");
  else Serial.print((limitMask[0] != 0) + (limitMask[1] != 0) + (limitMask[2] != 0) + (limitMask[3] != 0));
  Serial.print(" theta_home=");
  Serial.print(limitMask[homeSwitch(AXIS_THETA)] ? "switch" : "manual");
  Serial.print(" r_home=");
  Serial.print(limitMask[homeSwitch(AXIS_R)] ? "switch" : "manual");
  Serial.print(" pin_pump=");
  Serial.print(PUMP_PIN);
  Serial.print(" features=pump,touch");
  for (int i = 0; i < INPUT_COUNT; i++) {   // the Mega pin of each switch input, -1 = not fitted
    Serial.print(" pin_");
    Serial.print(limitName[i]);
    Serial.print("=");
    Serial.print(limitPin[i]);
  }
  Serial.println();
}

// "# switches: theta_min released, theta_max not fitted, ..." (startup)
void printSwitches() {
  if (switchesOff) {
    Serial.println("# switches: OFF (SWITCHES OFF), nothing stops theta or r at their ends");
    return;
  }
  Serial.print("# switches:");
  for (int sw = 0; sw < INPUT_COUNT; sw++) {
    Serial.print(sw ? ", " : " ");
    Serial.print(limitName[sw]);
    Serial.print(limitPin[sw] < 0 ? " not fitted" : inputPressed(sw) ? " PRESSED" : " released");
  }
  Serial.println();
}

// Stops the motors at once and forgets everything queued
void haltMotion() {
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
  guardActive = false;
  touchHit = false;
  if (pumpOn) {
    setPump(false);
    Serial.println("# pump off (stopped)");
  }
  digitalWrite(LED_PIN, LOW);
  lineLen = 0;
  lineTooLong = false;
  if (lineReady) {   // the held line never got queued
    lineReady = false;
    Serial.println("err stopped");
  }
}

// A limit switch stopped a move: report it once
void serviceAlarm() {
  noInterrupts();
  uint8_t sw = alarmSwitch;
  interrupts();
  if (sw == 0 || alarmOn) return;
  haltMotion();
  alarmOn = true;
  // the switch name is always the last word, the host reads it from there
  Serial.print(alarmWrongSwitch ? "ALARM wrong_switch " : "ALARM limit ");
  Serial.println(limitName[sw - 1]);
  homed[(sw - 1) / 2] = false;   // a switch hit means its axis lost track: home it again
  if (homeState != H_IDLE) {
    homeState = H_IDLE;
    measuring = false;
    Serial.println("err home stopped by a limit switch alarm");
  }
}

// ---- Homing ----

long unitsToSteps(int a, float v) { return a == AXIS_THETA ? thetaToSteps(v) : rToSteps(v); }

// Queues a homing move of 'units' (deg or mm, negative = toward lower values)
// on one axis at 'speed' units per second, from where the axis really is.
// leaving: the move starts on a pressed switch and leaves it on purpose
void homeMove(int a, float units, float speed, bool stopOnHit, bool leaving = false) {
  noInterrupts();
  qPos[0] = axisPos[0];
  qPos[1] = axisPos[1];
  homeHit = false;
  interrupts();
  long target[2] = { qPos[0], qPos[1] };
  target[a] += lround(units * stepsPerUnit[a]);
  float pct = 100.0f * speed / speedUnits[a];
  if (pct > 100.0f) pct = 100.0f;
  if (pct < 1.0f) pct = 1.0f;
  queueStopOnHit = stopOnHit;
  queueLeaving = leaving;
  queueSteps(target[0], target[1], pct);
  queueStopOnHit = 0;
  queueLeaving = 0;
}

// Sets an axis' position to 'v' (deg or mm) where it is now
void setAxisPosition(int a, float v) {
  noInterrupts();
  axisPos[a] = unitsToSteps(a, v);
  qPos[a] = axisPos[a];
  interrupts();
}

// SWITCHES OFF / ON
void setSwitches(bool on) {
  noInterrupts();
  switchesOff = !on;
  for (int sw = 0; sw < 4; sw++) {
    if (on) initLimit(sw);
    else limitMask[sw] = 0;
  }
  interrupts();
  printSwitches();
  if (on && limitPressed(0) && limitPressed(1))
    Serial.println("# theta_min and theta_max both read pressed: are the switches plugged in?");
  Serial.println("ok");
}

// MOTORS ON|OFF [T|R]: the driver's ENABLE pin. A motor that is off can be
// turned by hand, so its axis is no longer homed.
void setMotors(const char *p) {
  while (*p == ' ') p++;
  bool on;
  if (strncmp(p, "ON", 2) == 0) { on = true; p += 2; }
  else if (strncmp(p, "OFF", 3) == 0) { on = false; p += 3; }
  else { Serial.println("err MOTORS ON|OFF, then T or R for one axis"); return; }
  while (*p == ' ') p++;
  bool pick[2] = { *p == '\0' || *p == 'T', *p == '\0' || *p == 'R' };
  if ((!pick[0] && !pick[1]) || (*p != '\0' && p[1] != '\0')) { Serial.println("err MOTORS ON|OFF, then T or R for one axis"); return; }
  for (int a = 0; a < 2; a++) {
    if (!pick[a] || motorOn[a] == on) continue;
    motorOn[a] = on;
    digitalWrite(enablePin[a], on ? LOW : HIGH);
    if (!on) homed[a] = false;
    Serial.print("# ");
    Serial.print(axisName[a]);
    Serial.println(on ? " motor on (not homed: home it before moving)" : " motor OFF: it turns freely and is no longer homed");
  }
  Serial.println("ok");
}

// SET_HOMED T <deg> R <mm>: the manual override. The axes named are homed
// where they stand, at the values given; nothing moves.
void setHomed(char *p) {
  bool has[2] = { false, false };
  float v[2] = { 0, 0 };
  const float lo[2] = { TEMP_THETA_MIN_DEG, TEMP_R_MIN_MM }, hi[2] = { THETA_MAX_LIMIT, TEMP_R_MAX_MM };
  while (*p == ' ') p++;
  while (*p != '\0') {
    char letter = *p++;
    int a = letter == 'T' ? AXIS_THETA : letter == 'R' ? AXIS_R : -1;
    if (a < 0) { Serial.println("err SET_HOMED takes T <deg> and/or R <mm>"); return; }
    char *end;
    v[a] = strtod(p, &end);
    if (end == p) { Serial.println("err bad number"); return; }
    if (v[a] < lo[a] - LIMIT_TOL || v[a] > hi[a] + LIMIT_TOL) {
      Serial.print("err ");
      Serial.print(axisName[a]);
      Serial.println(" out of range");
      return;
    }
    has[a] = true;
    p = end;
    while (*p == ' ') p++;
  }
  if (!has[0] && !has[1]) { Serial.println("err SET_HOMED takes T <deg> and/or R <mm>"); return; }
  for (int a = 0; a < 2; a++) {
    if (has[a] && !motorOn[a]) { motorOffError(a); return; }
  }
  for (int a = 0; a < 2; a++) {
    if (!has[a]) continue;
    setAxisPosition(a, constrain(v[a], lo[a], hi[a]));
    homed[a] = true;
    Serial.print("# ");
    Serial.print(axisName[a]);
    Serial.print(" set as homed by hand (no switch used), now at ");
    printAxisAt(a);
    Serial.println();
  }
  Serial.println("ok");
}

void motorOffError(int a) {
  Serial.print("err ");
  Serial.print(axisName[a]);
  Serial.println(" motor is off, send MOTORS ON");
}

void startHoming(bool theta, bool r) {
  homeAxisCount = 0;
  if (r) homeAxes[homeAxisCount++] = AXIS_R;           // r first, so the carriage is set before theta sweeps
  if (theta) homeAxes[homeAxisCount++] = AXIS_THETA;
  for (int i = 0; i < homeAxisCount; i++) homed[homeAxes[i]] = false;
  homeIdx = 0;
  homeState = H_START;
}

void failHome(const char *why) {
  int a = homeAxes[homeIdx];
  haltMotion();
  homeState = H_IDLE;
  if (measuring) measuring = false;   // a failed measurement leaves theta homed
  else homed[a] = false;
  Serial.print(homed[a] ? "err measure " : "err home ");
  Serial.print(axisName[a]);
  Serial.print(": ");
  Serial.println(why);
}

void nextHomeAxis() {
  if (++homeIdx < homeAxisCount) {
    homeState = H_START;
  } else {
    homeState = H_IDLE;
    Serial.println("ok");   // the answer to HOME / HOME_T / HOME_R
  }
}

void printAxisAt(int a) {
  long t, r;
  readPosition(t, r);
  Serial.print(a == AXIS_THETA ? stepsToTheta(t) : stepsToR(r), 3);
  Serial.print(" ");
  Serial.print(axisUnit[a]);
}

// MEASURE_T found the max switch: use the point HOME_PULLOFF short of it as
// the theta maximum, and save it so it survives a reset
void finishMeasure() {
  measuring = false;
  homeState = H_IDLE;
  thetaMaxLimit = measuredTrip - HOME_PULLOFF[AXIS_THETA];
  EEPROM.put(EEPROM_THETA_MAX, EEPROM_MAGIC);
  EEPROM.put(EEPROM_THETA_MAX + 2, thetaMaxLimit);
  Serial.print("# measured: theta_max trips at ");
  Serial.print(measuredTrip, 3);
  Serial.print(" deg, so the switches are ");
  Serial.print(measuredTrip - THETA_HOME_DEG, 3);
  Serial.print(" deg apart and the middle of the sweep is at ");
  Serial.print((measuredTrip + THETA_HOME_DEG) / 2, 3);
  Serial.println(" deg");
  Serial.print("# theta is now limited to ");
  Serial.print(TEMP_THETA_MIN_DEG, 3);
  Serial.print(" .. ");
  Serial.print(thetaMaxLimit, 3);
  Serial.println(" deg (saved, kept after a reset; send I for the new config line)");
  Serial.print("# to make it the default in the code: #define TEMP_THETA_MAX_DEG ");
  Serial.print(thetaMaxLimit, 3);
  Serial.println("f");
  Serial.println("ok");   // the answer to MEASURE_T
}

// TMAX <deg>: set the theta maximum by hand and save it. TMAX alone forgets
// the saved one and goes back to TEMP_THETA_MAX_DEG.
void setThetaMax(const char *arg) {
  while (*arg == ' ') arg++;
  if (*arg == '\0') {
    thetaMaxLimit = TEMP_THETA_MAX_DEG;
    EEPROM.put(EEPROM_THETA_MAX, (uint16_t)0);
  } else {
    char *end;
    float v = strtod(arg, &end);
    if (end == arg || *end != '\0') { Serial.println("err bad number"); return; }
    if (!(v > TEMP_THETA_MIN_DEG + 5) || v >= 360) { Serial.println("err theta max out of range"); return; }
    if (measuredTrip > 0 && v > measuredTrip - 0.5f) { Serial.println("err theta max at or past the theta_max switch"); return; }
    thetaMaxLimit = v;
    EEPROM.put(EEPROM_THETA_MAX, EEPROM_MAGIC);
    EEPROM.put(EEPROM_THETA_MAX + 2, thetaMaxLimit);
  }
  Serial.print("# theta is now limited to ");
  Serial.print(TEMP_THETA_MIN_DEG, 3);
  Serial.print(" .. ");
  Serial.print(thetaMaxLimit, 3);
  Serial.println(*arg ? " deg (saved)" : " deg (TEMP_THETA_MAX_DEG, nothing saved)");
  Serial.println("ok");
}

// The theta maximum saved by the last MEASURE_T, if there is one
// The speed limit of an axis from the step generator (half the tick rate)
float maxSpeedUnits(int a) { return 0.45f * STEP_TICK_HZ / stepsPerUnit[a]; }

static bool tuneValid(int k, int a, float v) {
  if (!isfinite(v) || v <= 0) return false;
  if (k == 0) return v <= maxSpeedUnits(a);
  if (k == 1) return v <= 10000;
  return v <= speedUnits[a];   // start and corner jump: no more than the top speed
}

void saveTune() {
  EEPROM.put(EEPROM_TUNE, EEPROM_TUNE_MAGIC);
  for (int k = 0; k < 4; k++)
    for (int a = 0; a < 2; a++) EEPROM.put(EEPROM_TUNE + 2 + 4 * (k * 2 + a), tuneValue[k][a]);
}

// The tuning saved by TUNE, if there is one and all of it makes sense
void loadTune() {
  uint16_t magic;
  EEPROM.get(EEPROM_TUNE, magic);
  if (magic != EEPROM_TUNE_MAGIC) return;
  float v[4][2];
  for (int k = 0; k < 4; k++)
    for (int a = 0; a < 2; a++) EEPROM.get(EEPROM_TUNE + 2 + 4 * (k * 2 + a), v[k][a]);
  for (int a = 0; a < 2; a++) {
    if (!(isfinite(v[0][a]) && v[0][a] > 0 && v[0][a] <= maxSpeedUnits(a))) return;
    for (int k = 1; k < 4; k++)
      if (!(isfinite(v[k][a]) && v[k][a] > 0 && v[k][a] <= (k == 1 ? 10000 : v[0][a]))) return;
  }
  for (int k = 0; k < 4; k++)
    for (int a = 0; a < 2; a++) tuneValue[k][a] = v[k][a];
}

// TUNE <axis>_<name> <value>, e.g. TUNE THETA_ACCEL 60 (saved). TUNE RESET
// goes back to the code's values.
void setTune(char *p) {
  while (*p == ' ') p++;
  if (strcmp(p, "RESET") == 0) {
    for (int k = 0; k < 4; k++)
      for (int a = 0; a < 2; a++) tuneValue[k][a] = tuneDefault[k][a];
    EEPROM.put(EEPROM_TUNE, (uint16_t)0);
    Serial.println("# tuning back to the code's values");
    Serial.println("ok");
    return;
  }
  int a = strncmp(p, "THETA_", 6) == 0 ? AXIS_THETA : strncmp(p, "R_", 2) == 0 ? AXIS_R : -1;
  if (a < 0) { Serial.println("err TUNE THETA_|R_ SPEED|ACCEL|START|JUMP <value>, or TUNE RESET"); return; }
  p += a == AXIS_THETA ? 6 : 2;
  int k = -1;
  const char *const upper[4] = { "SPEED", "ACCEL", "START", "JUMP" };
  for (int i = 0; i < 4; i++) {
    size_t n = strlen(upper[i]);
    if (strncmp(p, upper[i], n) == 0 && p[n] == ' ') { k = i; p += n; break; }
  }
  if (k < 0) { Serial.println("err TUNE THETA_|R_ SPEED|ACCEL|START|JUMP <value>, or TUNE RESET"); return; }
  char *end;
  float v = strtod(p, &end);
  if (end == p || *end != '\0') { Serial.println("err bad number"); return; }
  if (!tuneValid(k, a, v)) {
    Serial.print("err ");
    Serial.print(axisName[a]);
    Serial.print("_");
    Serial.print(tuneName[k]);
    Serial.print(k == 0 ? " must be above 0 and at most " : k == 1 ? " must be above 0 and at most 10000" : " must be above 0 and at most the top speed");
    if (k == 0) Serial.print(maxSpeedUnits(a), 1);
    Serial.println();
    return;
  }
  tuneValue[k][a] = v;
  if (k == 0) {   // a lower top speed pulls start and jump down with it
    if (startUnits[a] > v) startUnits[a] = v;
    if (cornerJumpUnits[a] > v) cornerJumpUnits[a] = v;
  }
  saveTune();
  Serial.print("# ");
  Serial.print(axisName[a]);
  Serial.print("_");
  Serial.print(tuneName[k]);
  Serial.print(" is now ");
  Serial.print(v, 3);
  Serial.println(" (saved; send I for the config line)");
  Serial.println("ok");
}

void loadThetaMax() {
  uint16_t magic;
  float v;
  EEPROM.get(EEPROM_THETA_MAX, magic);
  EEPROM.get(EEPROM_THETA_MAX + 2, v);
  if (magic == EEPROM_MAGIC && isfinite(v) && v > TEMP_THETA_MIN_DEG + 5 && v < 360) thetaMaxLimit = v;
}

// Homing, one stage each time the motors are idle (called from loop):
// fast to the switch, back off, slowly touch it again, set the position,
// pull off. Every line printed on the way starts with "#".
void serviceHoming() {
  if (homeState == H_IDLE || !motionIdle()) return;
  int a = homeAxes[homeIdx];
  int8_t s = measuring ? 1 : homeDir[a];                  // MEASURE_T goes the other way...
  uint8_t sw = measuring ? a * 2 + 1 : homeSwitch(a);     // ...to the max switch
  noInterrupts();
  bool hit = homeHit;
  homeHit = false;
  interrupts();

  switch (homeState) {
    case H_START:
      if (limitMask[sw] == 0) {
        // no home switch on this axis: it is homed where it stands
        setAxisPosition(a, homePos[a]);
        homed[a] = true;
        Serial.print("# ");
        Serial.print(axisName[a]);
        Serial.print(" has no home switch: homed where it stands, now ");
        printAxisAt(a);
        Serial.println();
        nextHomeAxis();
        return;
      }
      if (!limitPressed(sw) && limitMask[sw ^ 1] && limitPressed(sw ^ 1)) {
        // on the far switch (parked there): move toward home off it first
        Serial.print("# ");
        Serial.print(axisName[a]);
        Serial.print(" starts on ");
        Serial.print(limitName[sw ^ 1]);
        Serial.println(" (parked?): moving off it first");
        homeMove(a, s * HOME_UNPARK[a], HOME_SEEK_SPEED[a], true, true);
        homeState = H_UNPARK;
        return;
      }
      Serial.print(measuring ? "# measuring " : "# homing ");
      Serial.print(axisName[a]);
      Serial.print(" toward ");
      Serial.println(limitName[sw]);
      if (limitPressed(sw)) {            // already on the switch: get off it first
        homeMove(a, -s * HOME_CLEAR[a], HOME_SEEK_SPEED[a], false, true);
        homeState = H_CLEAR;
      } else {
        homeMove(a, s * HOME_SEARCH[a], HOME_SEEK_SPEED[a], true);
        homeState = H_SEEK;
      }
      break;
    case H_UNPARK:                       // off the far switch: now home as usual
      if (limitPressed(sw ^ 1)) { failHome("still on the far switch after moving off it, make HOME_UNPARK bigger"); return; }
      homeState = H_START;
      break;
    case H_CLEAR:
      if (limitPressed(sw)) { failHome("switch still pressed after moving off it"); return; }
      homeMove(a, s * HOME_SEARCH[a], HOME_SEEK_SPEED[a], true);
      homeState = H_SEEK;
      break;
    case H_SEEK:                         // fast hit: back off
      if (!hit) { failHome("switch not found within HOME_SEARCH"); return; }
      homeMove(a, -s * HOME_BACKOFF[a], HOME_BACKOFF_SPEED[a], false, true);
      homeState = H_BACKOFF;
      break;
    case H_BACKOFF:                      // then touch it again slowly
      if (limitPressed(sw)) { failHome("switch still pressed after backing off, make HOME_BACKOFF bigger"); return; }
      homeMove(a, s * HOME_BACKOFF[a] * 2, HOME_TOUCH_SPEED[a], true);
      homeState = H_TOUCH;
      break;
    case H_TOUCH:                        // this touch is the reference
      if (!hit) { failHome("switch not found on the slow touch"); return; }
      if (measuring) {
        long t, r;
        readPosition(t, r);
        measuredTrip = stepsToTheta(t);
      } else {
        setAxisPosition(a, homePos[a]);
      }
      homeMove(a, -s * HOME_PULLOFF[a], HOME_TOUCH_SPEED[a], false, true);
      homeState = H_PULLOFF;
      break;
    case H_PULLOFF:
      if (limitPressed(sw)) { failHome("switch still pressed after pulling off, make HOME_PULLOFF bigger"); return; }
      if (measuring) {
        finishMeasure();
        return;
      }
      homed[a] = true;
      Serial.print("# homed ");
      Serial.print(axisName[a]);
      Serial.print(": ");
      Serial.print(limitName[sw]);
      Serial.print(" trips at ");
      Serial.print(homePos[a], 3);
      Serial.print(" ");
      Serial.print(axisUnit[a]);
      Serial.print(", now at ");
      printAxisAt(a);
      Serial.println();
      nextHomeAxis();
      break;
  }
}

// Runs one command line. Every line gets exactly one answer.
// A move line is one or more "letter number" pairs: T for theta, R for r
// and F for the speed in percent.
void processCommand(char *command) {
  if (command[0] == 'P' && command[1] == '\0') {
    printPosition();
    return;
  }
  if (command[0] == 'I' && command[1] == '\0') {
    printConfig();
    return;
  }
  if (strcmp(command, "PUMP ON") == 0 || strcmp(command, "PUMP OFF") == 0) {
    bool on = command[6] == 'N';
    if (on && alarmOn) { Serial.println("err alarm, send CLEAR first"); return; }
    setPump(on);
    Serial.println("ok");
    return;
  }
  if (homeState != H_IDLE) {
    Serial.println("err busy homing (! stops it)");
    return;
  }
  bool homeT = strcmp(command, "HOME_T") == 0, homeR = strcmp(command, "HOME_R") == 0;
  if (strcmp(command, "HOME") == 0 || homeT || homeR) {
    if (alarmOn) { Serial.println("err alarm, send CLEAR first"); return; }
    if (!motionIdle()) { Serial.println("err busy, wait for done"); return; }
    if (switchesOff && !homeR) { Serial.println("err switches are off: SWITCHES ON, or set theta by hand with SET_HOMED"); return; }
    if (!homeT && !motorOn[AXIS_R]) { motorOffError(AXIS_R); return; }
    if (!homeR && !motorOn[AXIS_THETA]) { motorOffError(AXIS_THETA); return; }
    startHoming(!homeR, !homeT);   // "ok" when it is finished
    return;
  }
  if (strncmp(command, "SET_HOMED", 9) == 0 && (command[9] == ' ' || command[9] == '\0')) {
    if (alarmOn) { Serial.println("err alarm, send CLEAR first"); return; }
    if (!motionIdle()) { Serial.println("err busy, wait for done"); return; }
    setHomed(command + 9);
    return;
  }
  if (strncmp(command, "MOTORS", 6) == 0 && (command[6] == ' ' || command[6] == '\0')) {
    if (!motionIdle()) { Serial.println("err busy, wait for done"); return; }
    setMotors(command + 6);
    return;
  }
  if (strcmp(command, "SWITCHES OFF") == 0 || strcmp(command, "SWITCHES ON") == 0) {
    if (!motionIdle()) { Serial.println("err busy, wait for done"); return; }
    setSwitches(command[10] == 'N');
    return;
  }
  if (strcmp(command, "MEASURE_T") == 0) {
    if (alarmOn) { Serial.println("err alarm, send CLEAR first"); return; }
    if (!homed[AXIS_THETA]) { Serial.println("err theta not homed, send HOME or HOME_T"); return; }
    if (limitMask[AXIS_THETA * 2 + 1] == 0) { Serial.println(switchesOff ? "err switches are off: SWITCHES ON first" : "err theta_max switch not fitted (LIMIT_THETA_MAX_PIN)"); return; }
    if (!motionIdle()) { Serial.println("err busy, wait for done"); return; }
    homeAxes[0] = AXIS_THETA;
    homeAxisCount = 1;
    homeIdx = 0;
    measuring = true;
    homeState = H_START;   // "ok" when it is finished
    return;
  }
  if (strncmp(command, "TMAX", 4) == 0 && (command[4] == ' ' || command[4] == '\0')) {
    if (!motionIdle()) { Serial.println("err busy, wait for done"); return; }
    setThetaMax(command + 4);
    return;
  }
  if (strncmp(command, "TUNE", 4) == 0 && (command[4] == ' ' || command[4] == '\0')) {
    if (!motionIdle()) { Serial.println("err busy, wait for done"); return; }
    setTune(command + 4);
    return;
  }
  if (strcmp(command, "CLEAR") == 0) {
    alarmOn = false;
    noInterrupts();
    alarmSwitch = 0;
    interrupts();
    Serial.println("ok");
    return;
  }
  if (alarmOn) {
    Serial.println("err alarm, send CLEAR first");
    return;
  }
  if (guardActive) {
    Serial.println("err busy, the touch search is running");
    return;
  }

  // TOUCH T <deg> R <mm> F <pct>: the same as a move, but it stops on the
  // touch switch (finishTouch says where)
  bool guard = strncmp(command, "TOUCH ", 6) == 0;
  char *p = command;
  if (guard) {
    if (touchMask == 0) { Serial.println("err no touch switch (TOUCH_PIN)"); return; }
    if (!motionIdle()) { Serial.println("err busy, wait for done"); return; }
    if (inputPressed(TOUCH_INPUT)) { Serial.println("err touch switch already pressed"); return; }
    p += 6;
    while (*p == ' ') p++;
  }

  bool hasTheta = false, hasR = false;
  bool hasF = false;
  float f = feed;
  float theta = stepsToTheta(qPos[AXIS_THETA]), r = stepsToR(qPos[AXIS_R]);   // an axis you don't mention stays where it is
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

  if (hasTheta && !motorOn[AXIS_THETA]) { motorOffError(AXIS_THETA); return; }
  if (hasR && !motorOn[AXIS_R]) { motorOffError(AXIS_R); return; }
  if (hasTheta && !homed[AXIS_THETA]) {
    Serial.println("err theta not homed, send HOME or HOME_T");
    return;
  }
  if (hasR && !homed[AXIS_R]) {
    Serial.println("err r not homed, send HOME or HOME_R");
    return;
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
  if (guard && !hasTheta && !hasR) { Serial.println("err TOUCH needs T and/or R"); return; }
  if (!guard) feed = f;   // a search's F is for that move only
  if (hasTheta || hasR) {
    queueGuard = guard;
    bool queued = queueMove(theta, r, guard ? f : feed);
    queueGuard = 0;
    if (guard && !queued) { Serial.println("err TOUCH target is where the arm is"); return; }
    if (guard) guardActive = true;
  }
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
    if (c == '!') {
      Serial.read();
      haltMotion();
      if (homeState != H_IDLE) {   // homing cut short: that axis is not homed
        if (!measuring) homed[homeAxes[homeIdx]] = false;   // a measurement keeps it
        Serial.println(measuring ? "err measure stopped" : "err home stopped");
        homeState = H_IDLE;
        measuring = false;
      }
      Serial.println("stopped");
      continue;
    }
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
  digitalWrite(PUMP_PIN, LOW);
  pinMode(PUMP_PIN, OUTPUT);     // pump off
  for (int axis = 0; axis < 2; axis++) initAxis(axis);
  for (int sw = 0; sw < 4; sw++) initLimit(sw);
  initInputs();
  loadThetaMax();
  loadTune();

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
  printConfig();
  Serial.print("# drivers: theta ");
  Serial.print(driverName[THETA_DRIVER]);
  Serial.print(", r ");
  Serial.println(driverName[R_DRIVER]);
  printSwitches();
  if (limitPressed(0) && limitPressed(1))
    Serial.println("# theta_min and theta_max both read pressed: switches unplugged? SWITCHES OFF ignores them");
  Serial.println("# not homed: HOME (r to its switch, then theta), or HOME_T / HOME_R (or SET_HOMED by hand)");
}

void loop() {
  serviceAlarm();
  pollSerial();
  serviceMotion();
  serviceHoming();
  serviceInputs();
}
