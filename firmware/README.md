# Firmware (Arduino Mega 2560 under the Mega Shield)

| Sketch | Use |
|---|---|
| `j_mega` | The firmware. Flash this one. Its protocol and pin block are at the top of the file. |
| `pcb_test_limit_switches` | Tests a bare shield: switch ports, driver control lines, pump relay. Run it with the driver sockets empty. |

Build on the Mac and flash from the Jetson: see "Flashing the Mega" in [docs/GUIDE.md](../docs/GUIDE.md). What runs where, and the pin map: [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md).
