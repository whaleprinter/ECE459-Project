/* Mega Shield PCB test: limit switch ports, driver control lines, pump relay.
   Tests the board only. USB power is enough: no 12 V, no motors, and the
   A4988 sockets are best left EMPTY for the driver test.

   Serial Monitor at 115200 baud. Commands (one letter, any case):
     T  limit switch self-test (also runs at power-up)
     S  print every limit port's state
     D  driver line self-test, then start the meter walk
     N  meter walk: next driver line HIGH, all others LOW
     X  end the meter walk (all driver lines released)
     R  relay test: checks D4's transistor network, then clicks 3 times
     P  pump relay on / off (stays until the next P)

   ---- Limit switch ports (pin 1 = signal, pin 2 = GND) ----
     J202  theta MIN  D9    filtered: 10 k pull-up, 1 k series, 100 nF
     J203  theta MAX  D22   filtered
     J302  r MIN      D10   filtered
     J303  r MAX      D48   filtered
     J114  spare      D36   straight to the pin, Mega's internal pull-up
     J115  spare      D38
     J116  spare      D40
     J117  spare      D42
   The self-test needs every port OPEN (nothing plugged in, or a C + NO
   switch that is not pressed):
     1. Rest level: every port must read HIGH.
     2. Pull-up check: pulls the pin low for 100 us, lets go and times how
        long it takes to read HIGH again.
          filtered ports  about 800 us (11 k charging 100 nF). Much faster =
                          capacitor missing or a short to +5V. Never = the
                          pull-up path is open (R 10 k, R 1 k, +5V, a rivet).
          spare ports     must stay low without the internal pull-up and
                          rise at once with it.
     3. Short scan: holds each port low in turn and checks that no other
        digital pin (D2-D53) follows it.
   After that the sketch prints a line whenever a port closes or opens. The
   LED on the Mega (L, D13) is on while any port is closed.

   ---- Driver control lines ----
                 EN    MS1   MS2   MS3   STEP  DIR
     U201 theta  D35   D53   D51   D49   D47   D45
     U301 r      D23   D25   D27   D29   D31   D33
   D checks what the Mega can see by itself: each EN line is pulled up to
   +5V by its 10 k (R201 / R301), no line is stuck at GND, and no line is
   shorted to another pin. It cannot see whether a line reaches the socket,
   so the meter walk follows: each N makes ONE line HIGH (5 V) and the other
   eleven LOW, in socket order, for you to probe at the socket.

   ---- Pump relay ----
   D4 HIGH = relay on (through R101 1 k and Q101). R checks that D4 sees the
   transistor network, then clicks the relay 3 times. P holds it on so you
   can meter the contact: K101 COM (VMOT) to J109 pin 1. */

#define SETTLE_MS        20     // after changing pin modes, > 10 filter time constants
#define DISCHARGE_US     100    // how long the pin is held low before timing the rise
#define RISE_TIMEOUT_US  20000
#define FILTER_RISE_MIN_US 300  // expected about 800 us
#define FILTER_RISE_MAX_US 2500
#define SPARE_RISE_MAX_US  300  // internal pull-up into a bare pin: a few us
#define EN_RISE_MAX_US     300  // 10 k into a bare pin: a few us
#define DEBOUNCE_MS      5
#define RELAY_CLICKS     3
#define RELAY_CLICK_MS   1000   // on time and off time of each click

#define PUMP_PIN 4              // HIGH = relay on
#define LED_PIN  13
#define SCAN_FIRST 2            // short scan covers D2..D53, except the two above
#define SCAN_LAST  53

struct Port {
  uint8_t pin;
  bool filtered;                // true = external pull-up and RC filter on the board
  const char *connector;
  const char *name;
};

const Port ports[] = {
  {  9, true,  "J202", "theta MIN" },
  { 22, true,  "J203", "theta MAX" },
  { 10, true,  "J302", "r MIN" },
  { 48, true,  "J303", "r MAX" },
  { 36, false, "J114", "spare" },
  { 38, false, "J115", "spare" },
  { 40, false, "J116", "spare" },
  { 42, false, "J117", "spare" },
};
const int PORT_COUNT = sizeof(ports) / sizeof(ports[0]);

struct Signal {
  uint8_t pin;
  bool isEnable;                // has a 10 k pull-up to +5V on the board
  const char *driver;
  const char *name;
  uint8_t socketPosition;       // counted from the ENABLE end of the control row
};

// In socket order. Positions 5 and 6 are RESET and SLEEP, tied together.
const Signal signals[] = {
  { 35, true,  "U201 theta", "ENABLE", 1 },
  { 53, false, "U201 theta", "MS1",    2 },
  { 51, false, "U201 theta", "MS2",    3 },
  { 49, false, "U201 theta", "MS3",    4 },
  { 47, false, "U201 theta", "STEP",   7 },
  { 45, false, "U201 theta", "DIR",    8 },
  { 23, true,  "U301 r",     "ENABLE", 1 },
  { 25, false, "U301 r",     "MS1",    2 },
  { 27, false, "U301 r",     "MS2",    3 },
  { 29, false, "U301 r",     "MS3",    4 },
  { 31, false, "U301 r",     "STEP",   7 },
  { 33, false, "U301 r",     "DIR",    8 },
};
const int SIGNAL_COUNT = sizeof(signals) / sizeof(signals[0]);

bool closedNow[PORT_COUNT];        // debounced state: true = pin LOW = contact closed
bool rawLast[PORT_COUNT];
unsigned long rawSinceMs[PORT_COUNT];
unsigned int closeCount[PORT_COUNT];

int walkIndex = -1;                // which driver line is HIGH in the meter walk, -1 = walk off
bool pumpOn = false;

int portOfPin(int pin) {
  for (int i = 0; i < PORT_COUNT; i++) if (ports[i].pin == pin) return i;
  return -1;
}

int signalOfPin(int pin) {
  for (int i = 0; i < SIGNAL_COUNT; i++) if (signals[i].pin == pin) return i;
  return -1;
}

// The mode a port is read in: filtered ports have their own pull-up
uint8_t restMode(int i) { return ports[i].filtered ? INPUT : INPUT_PULLUP; }

void printPort(int i) {
  Serial.print(ports[i].connector);
  Serial.print(' ');
  Serial.print(ports[i].name);
  Serial.print(" (D");
  Serial.print(ports[i].pin);
  Serial.print(")");
}

void printSignal(int i) {
  Serial.print(signals[i].driver);
  Serial.print(' ');
  Serial.print(signals[i].name);
  Serial.print(" (D");
  Serial.print(signals[i].pin);
  Serial.print(")");
}

// The best name there is for a pin
void printPin(int pin) {
  int i = portOfPin(pin);
  if (i >= 0) { printPort(i); return; }
  i = signalOfPin(pin);
  if (i >= 0) { printSignal(i); return; }
  Serial.print('D');
  Serial.print(pin);
}

// Holds the pin low for DISCHARGE_US, releases it into 'mode' and returns
// the time in us until it reads HIGH, or -1 if it never does.
long riseTimeUs(uint8_t pin, uint8_t mode) {
  digitalWrite(pin, LOW);          // first, so the pin never drives HIGH
  pinMode(pin, OUTPUT);
  delayMicroseconds(DISCHARGE_US);
  unsigned long start = micros();
  pinMode(pin, mode);
  while (digitalRead(pin) == LOW) {
    if (micros() - start > RISE_TIMEOUT_US) return -1;
  }
  return micros() - start;
}

// ---------------- limit switch ports ----------------

// Returns true if the port is fine. Prints one line either way.
bool testPort(int i) {
  const Port &p = ports[i];
  printPort(i);
  Serial.print(": ");

  if (digitalRead(p.pin) == LOW) {
    Serial.print(F("FAIL reads LOW at rest. "));
    if (!p.filtered) {
      Serial.println(F("Switch closed (NC wiring, or pressed), or shorted to GND."));
      return false;
    }
    // LOW with the Mega's own pull-up as well = really held at GND.
    // HIGH with it = nothing was pulling the pin up: the board's pull-up is missing.
    long us = riseTimeUs(p.pin, INPUT_PULLUP);
    pinMode(p.pin, INPUT);
    if (us < 0) {
      Serial.println(F("Still LOW with the Mega's internal pull-up: switch closed (NC wiring, or pressed), or shorted to GND."));
    } else {
      Serial.print(F("Goes HIGH with the Mega's internal pull-up (rise "));
      Serial.print(us);
      Serial.println(F(" us, about 2500 if the 100 nF is there): the board's pull-up is not reaching the pin. Check the 10 k, its +5V side, the 1 k and their rivets."));
    }
    return false;
  }

  if (p.filtered) {
    long us = riseTimeUs(p.pin, INPUT);
    if (us < 0) {
      Serial.println(F("FAIL stays LOW after being pulled low: pull-up path open (10 k, 1 k, +5V or a rivet)."));
      return false;
    }
    Serial.print(F("rise "));
    Serial.print(us);
    Serial.print(F(" us"));
    if (us < FILTER_RISE_MIN_US) {
      Serial.println(F("  FAIL too fast: 100 nF missing/open, wrong resistor, or shorted to +5V. Meter it before pressing a switch here."));
      return false;
    }
    if (us > FILTER_RISE_MAX_US) {
      Serial.println(F("  FAIL too slow: pull-up or series resistor too large, or a bad joint."));
      return false;
    }
    Serial.println(F("  ok (expected about 800)"));
    return true;
  }

  // Spare port: with no pull-up nothing should bring it back up
  digitalWrite(p.pin, LOW);
  pinMode(p.pin, OUTPUT);
  delayMicroseconds(DISCHARGE_US);
  pinMode(p.pin, INPUT);
  delayMicroseconds(20);
  bool pulledHigh = digitalRead(p.pin) == HIGH;
  long us = riseTimeUs(p.pin, INPUT_PULLUP);
  if (pulledHigh) {
    Serial.println(F("FAIL goes HIGH without the internal pull-up: shorted to +5V or to another line. Meter it before pressing a switch here."));
    return false;
  }
  if (us < 0 || us > SPARE_RISE_MAX_US) {
    Serial.print(F("FAIL slow to rise with the internal pull-up ("));
    Serial.print(us);
    Serial.println(F(" us): something is loading the pin."));
    return false;
  }
  Serial.println(F("ok (floats without pull-up, HIGH with it)"));
  return true;
}

// ---------------- short scan ----------------

bool scanned(int pin) { return pin != PUMP_PIN && pin != LED_PIN; }

// The mode a pin idles in during a short scan: something must pull it HIGH
uint8_t scanMode(int pin) {
  int i = portOfPin(pin);
  return i >= 0 ? restMode(i) : INPUT_PULLUP;
}

// Holds each of 'pins' low in turn (skipping those with ok[k] false, so a
// doubtful pin is never held low) and reports every other pin on D2..D53
// that follows it. Returns true if nothing followed.
bool shortScan(const uint8_t *pins, const bool *ok, int count) {
  bool baseline[SCAN_LAST + 1];
  for (int pin = SCAN_FIRST; pin <= SCAN_LAST; pin++) {
    if (scanned(pin)) pinMode(pin, scanMode(pin));
  }
  delay(SETTLE_MS);
  for (int pin = SCAN_FIRST; pin <= SCAN_LAST; pin++) baseline[pin] = scanned(pin) && digitalRead(pin) == HIGH;

  bool clean = true;
  for (int k = 0; k < count; k++) {
    if (!ok[k]) continue;
    digitalWrite(pins[k], LOW);
    pinMode(pins[k], OUTPUT);
    delay(SETTLE_MS);
    for (int pin = SCAN_FIRST; pin <= SCAN_LAST; pin++) {
      if (pin == pins[k] || !baseline[pin]) continue;
      if (digitalRead(pin) == LOW) {
        clean = false;
        Serial.print(F("FAIL short: "));
        printPin(pins[k]);
        Serial.print(F(" pulls "));
        printPin(pin);
        Serial.println(F(" low too"));
      }
    }
    pinMode(pins[k], scanMode(pins[k]));
    delay(SETTLE_MS);
  }

  // back to plain inputs everywhere except the 8 ports
  for (int pin = SCAN_FIRST; pin <= SCAN_LAST; pin++) {
    if (scanned(pin) && portOfPin(pin) < 0) pinMode(pin, INPUT);
  }
  return clean;
}

void limitSelfTest() {
  Serial.println();
  Serial.println(F("--- limit switch self-test (all 8 ports must be open) ---"));
  for (int i = 0; i < PORT_COUNT; i++) pinMode(ports[i].pin, restMode(i));
  delay(SETTLE_MS);

  uint8_t pins[PORT_COUNT];
  bool portOk[PORT_COUNT];
  int failed = 0;
  for (int i = 0; i < PORT_COUNT; i++) {
    pins[i] = ports[i].pin;
    portOk[i] = testPort(i);
    if (!portOk[i]) failed++;
    pinMode(ports[i].pin, restMode(i));
  }

  bool clean = shortScan(pins, portOk, PORT_COUNT);
  if (clean) Serial.println(F("short scan: no port is shorted to another pin (D2-D53)"));

  if (failed == 0 && clean) {
    Serial.println(F("--- PASS: all 8 ports ---"));
  } else {
    Serial.print(F("--- FAIL: "));
    Serial.print(failed);
    Serial.print(F(" port(s)"));
    Serial.println(clean ? F(" ---") : F(", plus shorts ---"));
  }

  delay(SETTLE_MS);
  for (int i = 0; i < PORT_COUNT; i++) {   // start the monitor from the real state, no message
    closedNow[i] = rawLast[i] = digitalRead(ports[i].pin) == LOW;
    rawSinceMs[i] = millis();
  }
}

void printStates() {
  for (int i = 0; i < PORT_COUNT; i++) {
    printPort(i);
    Serial.print(closedNow[i] ? F(": CLOSED") : F(": open"));
    Serial.print(F(", closed "));
    Serial.print(closeCount[i]);
    Serial.println(F(" time(s) so far"));
  }
}

// ---------------- driver control lines ----------------

void endWalk() {
  for (int i = 0; i < SIGNAL_COUNT; i++) pinMode(signals[i].pin, INPUT);   // EN goes HIGH through its 10 k
  walkIndex = -1;
}

// Drives line walkIndex HIGH and the other eleven LOW
void applyWalk() {
  for (int i = 0; i < SIGNAL_COUNT; i++) {
    digitalWrite(signals[i].pin, i == walkIndex ? HIGH : LOW);
    pinMode(signals[i].pin, OUTPUT);
  }
  Serial.print(F("walk "));
  Serial.print(walkIndex + 1);
  Serial.print('/');
  Serial.print(SIGNAL_COUNT);
  Serial.print(F(": "));
  printSignal(walkIndex);
  Serial.print(F(" is HIGH. Expect 5 V on "));
  Serial.print(signals[walkIndex].driver);
  Serial.print(F(" socket position "));
  Serial.print(signals[walkIndex].socketPosition);
  Serial.println(F(", 0 V on every other control position of both sockets (5 and 6 float)."));
}

void driverSelfTest() {
  endWalk();
  Serial.println();
  Serial.println(F("--- driver line self-test (sockets empty is best) ---"));

  uint8_t pins[SIGNAL_COUNT];
  bool ok[SIGNAL_COUNT];
  int failed = 0;
  for (int i = 0; i < SIGNAL_COUNT; i++) {
    const Signal &s = signals[i];
    pins[i] = s.pin;
    ok[i] = true;
    printSignal(i);
    Serial.print(F(": "));
    if (s.isEnable) {
      // the board's 10 k must pull it HIGH without the Mega's help
      long us = riseTimeUs(s.pin, INPUT);
      if (us < 0) {
        ok[i] = false;
        Serial.println(F("FAIL stays LOW: the 10 k pull-up (R201 / R301) is not reaching the pin, or the line is shorted to GND. The driver would be ENABLED during reset."));
      } else if (us > EN_RISE_MAX_US) {
        ok[i] = false;
        Serial.print(F("FAIL slow to rise ("));
        Serial.print(us);
        Serial.println(F(" us): something is loading the line."));
      } else {
        Serial.println(F("ok (pulled HIGH by its 10 k)"));
      }
    } else {
      pinMode(s.pin, INPUT_PULLUP);
      delay(2);
      if (digitalRead(s.pin) == LOW) {
        ok[i] = false;
        Serial.println(F("FAIL reads LOW with the Mega's pull-up: shorted to GND (with a driver plugged in, MS2 can read LOW from the driver's own pull-down)."));
      } else {
        Serial.println(F("ok (not stuck LOW)"));
      }
      pinMode(s.pin, INPUT);
    }
    if (!ok[i]) failed++;
  }

  bool clean = shortScan(pins, ok, SIGNAL_COUNT);
  if (clean) Serial.println(F("short scan: no driver line is shorted to another pin (D2-D53)"));

  if (failed == 0 && clean) {
    Serial.println(F("--- PASS: 12 driver lines, as far as the Mega can see ---"));
  } else {
    Serial.print(F("--- FAIL: "));
    Serial.print(failed);
    Serial.print(F(" line(s)"));
    Serial.println(clean ? F(" ---") : F(", plus shorts ---"));
  }
  Serial.println(F("Meter walk: black probe on GND, send N for each line, X to stop."));
  Serial.println(F("Socket positions count from the ENABLE end: 1 EN, 2 MS1, 3 MS2, 4 MS3, 5 RESET, 6 SLEEP, 7 STEP, 8 DIR."));
}

void walkNext() {
  if (walkIndex + 1 >= SIGNAL_COUNT) {
    endWalk();
    Serial.println(F("walk finished, all driver lines released"));
    return;
  }
  walkIndex++;
  applyWalk();
}

// ---------------- pump relay ----------------

void setPump(bool on) {
  pumpOn = on;
  digitalWrite(PUMP_PIN, on ? HIGH : LOW);
}

void relayTest() {
  Serial.println();
  Serial.println(F("--- relay test ---"));
  setPump(false);

  // D4 goes to GND through R101 1 k and then Q101's base and R102 10 k, so
  // the Mega's weak pull-up cannot lift it. (About 0.1 mA: far too little
  // to pull the relay in.) If the pin reads HIGH the network is not there.
  pinMode(PUMP_PIN, INPUT_PULLUP);
  delay(2);
  bool loaded = digitalRead(PUMP_PIN) == LOW;
  pinMode(PUMP_PIN, INPUT);        // pull-up off before the pin drives again
  digitalWrite(PUMP_PIN, LOW);
  pinMode(PUMP_PIN, OUTPUT);
  if (loaded) {
    Serial.println(F("D4: ok (sees R101 and the transistor network)"));
  } else {
    Serial.println(F("D4: FAIL floats HIGH with the Mega's pull-up: R101, Q101's base or R102 is not connected to D4."));
  }

  Serial.println(F("Clicking the relay: listen for a click on and a click off each time."));
  for (int i = 0; i < RELAY_CLICKS; i++) {
    setPump(true);
    Serial.print(F("  on  "));
    delay(RELAY_CLICK_MS);
    setPump(false);
    Serial.println(F("off"));
    delay(RELAY_CLICK_MS);
  }
  Serial.println(F("--- relay left OFF. P holds it on for metering. ---"));
}

void togglePump() {
  setPump(!pumpOn);
  if (pumpOn) {
    Serial.println(F("pump relay ON (D4 HIGH): J109 pin 1 now connects to VMOT. With 12 V plugged in, J109 carries 12 V and a connected pump runs."));
  } else {
    Serial.println(F("pump relay OFF (D4 LOW): J109 pin 1 is disconnected from VMOT."));
  }
}

// ---------------- main ----------------

void printMenu() {
  Serial.println(F("Commands: T limit self-test, S limit states, D driver self-test + walk, N next line, X end walk, R relay test, P pump on/off"));
}

void setup() {
  Serial.begin(115200);
  digitalWrite(PUMP_PIN, LOW);
  pinMode(PUMP_PIN, OUTPUT);
  pinMode(LED_PIN, OUTPUT);
  Serial.println(F("Mega Shield PCB test"));
  limitSelfTest();
  printMenu();
}

void loop() {
  unsigned long now = millis();
  bool anyClosed = false;
  for (int i = 0; i < PORT_COUNT; i++) {
    bool raw = digitalRead(ports[i].pin) == LOW;
    if (raw != rawLast[i]) {
      rawLast[i] = raw;
      rawSinceMs[i] = now;
    } else if (raw != closedNow[i] && now - rawSinceMs[i] >= DEBOUNCE_MS) {
      closedNow[i] = raw;
      if (raw) closeCount[i]++;
      printPort(i);
      Serial.println(raw ? F(": CLOSED") : F(": open"));
    }
    if (closedNow[i]) anyClosed = true;
  }
  digitalWrite(LED_PIN, anyClosed ? HIGH : LOW);

  while (Serial.available()) {
    char c = toupper(Serial.read());
    if (c == 'T') {
      if (walkIndex >= 0) {            // the short scan would undo the walk
        endWalk();
        Serial.println(F("walk ended"));
      }
      limitSelfTest();
    } else if (c == 'S') {
      printStates();
    } else if (c == 'D') {
      driverSelfTest();
    } else if (c == 'N') {
      walkNext();
    } else if (c == 'X') {
      endWalk();
      Serial.println(F("all driver lines released"));
    } else if (c == 'R') {
      relayTest();
    } else if (c == 'P') {
      togglePump();
    } else if (c == '?' || c == 'H') {
      printMenu();
    }
  }
}
