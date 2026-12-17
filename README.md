# Twin USB Joystick Driver Suite (`0x20BC:0x5500`)

Zero-dependency **macOS (`IOKit`)** and **RK3588 Linux (`hidraw`)** user-space USB HID drivers, real-time **Web Dashboard**, and hardware/porting analysis for the **Twin USB Joystick** (`VID 0x20BC`, `PID 0x5500`, ShenZhen ShanWan Technology).

## Repository Layout

```text
.
├── README.md
├── drivers/
│   ├── macos/
│   │   └── twin_usb_joystick_driver.py   # macOS native IOKit (IOHIDManager) driver (zero deps)
│   └── linux_rk3588/
│       └── rk3588_joystick_driver.py     # Linux /dev/hidraw* driver + AMR safety state machine
├── web/
│   └── joystick_web_monitor.py           # Real-time SSE web dashboard (buttons, sticks, raw bytes)
├── udev/
│   └── 99-amr-joystick.rules             # Linux udev rules -> /dev/amr_joystick_0 & _1
└── docs/
    ├── protocol_and_hardware_analysis.md # USB HID ReportDescriptor & macOS/Linux comparison
    └── rk3588_porting_guide.md           # RK3588 feasibility, safety design & deployment guide
```

## Hardware Summary

| Field | Value |
| --- | --- |
| Product Name | `Twin USB Joystick` |
| Vendor ID / Product ID | `0x20BC` / `0x5500` (ShenZhen ShanWan Technology) |
| USB Interfaces | `00`: GamePad 0 (`UsagePage=0x01, Usage=0x05`)<br>`01`: GamePad 1 (`UsagePage=0x01, Usage=0x05`)<br>`02`: System/Consumer Control (multimedia keys, ignored by driver) |
| Input Report | **9 bytes** (15 buttons, 1 Hat Switch, 4 stick axes `LX/LY/RX/RY`, 2 analog triggers `LT/RT`) |
| Output Report | **4 bytes** (`UsagePage=0x08`, LED/Rumble feedback) |

## Quick Start

### 1. macOS CLI Driver
Requires Python 3 (built-in standard library only, no `pip install`):
```bash
python3 drivers/macos/twin_usb_joystick_driver.py --list
python3 drivers/macos/twin_usb_joystick_driver.py --raw --twist
```

### 2. macOS Real-Time Web Monitor
```bash
python3 web/joystick_web_monitor.py --port 8788
# Open http://127.0.0.1:8788 in your browser
```
Features:
- Real-time button highlight (`BTN 1`–`BTN 15`), dual-stick 2D radar, 8-way Hat Switch compass, `LT/RT` trigger bars
- Live 9-byte raw HID frame inspector (changed bytes highlighted)
- Timestamped event log for button calibration + AMR `(linear_x, angular_z)` preview

### 3. RK3588 Linux `hidraw` Driver
Runs directly on embedded Linux (tested on RK3588 Linux 5.10 aarch64 with Python 3.10, zero external packages):
```bash
# Offline protocol + safety self-test (no hardware required)
python3 drivers/linux_rk3588/rk3588_joystick_driver.py --self-test

# Discover /dev/hidraw* interfaces
python3 drivers/linux_rk3588/rk3588_joystick_driver.py --list

# Live run with Deadman (BTN 5), E-Stop (BTN 10), and 300ms Watchdog
python3 drivers/linux_rk3588/rk3588_joystick_driver.py --device /dev/amr_joystick_0 --deadman 5 --estop 10 --raw --twist
```

## Documentation
- [Protocol & Hardware Analysis (macOS & Linux)](docs/protocol_and_hardware_analysis.md)
- [RK3588 Linux Porting & Deployment Guide](docs/rk3588_porting_guide.md)
