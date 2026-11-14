# ECE459-Project

The automatic page turner. See [docs/GUIDE.md](docs/GUIDE.md) to install, start, calibrate and run it, and to define a toolpath.

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) shows what runs on which device, the wiring and the pin map.

| Folder | What is in it |
|---|---|
| `firmware/` | The Mega's firmware (`j_mega`) and the shield test sketch |
| `host/arm_host/` | The app on the Jetson: web pages, session supervisor, link to the Mega |
| `Testing/jetson_vision/` | The book camera on the Jetson |
| `Mega Shield/` | The shield's KiCad project and fabrication files |
| `docs/` | The guide and the architecture |
| `archive/breadboard/` | Sketches from the breadboard build, kept for reference |
