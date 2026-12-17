#!/usr/bin/env python3
"""
RK3588 (Linux 5.10 aarch64) Native USB HIDRAW Driver for Twin USB Joystick (0x20BC:0x5500).

Zero external dependencies — runs directly on RK3588's built-in Python 3.10.

Why hidraw instead of joydev/evdev on this RK3588 board:
  - Verified on RK3588 Linux 5.10 (/proc/config.gz):
      CONFIG_USB_HID=y, CONFIG_HID_GENERIC=y, CONFIG_HIDRAW=y, CONFIG_INPUT_EVDEV=y
      # CONFIG_INPUT_JOYDEV is not set  (no /dev/input/js*)
  - Direct 9-byte HID report parsing matches the exact protocol verified on macOS,
    avoids multi-interface evdev axis-remapping quirks, and supports 4-byte Output Reports.

Usage on RK3588:
  python3 rk3588_joystick_driver.py --self-test          # Offline unit test (no hardware needed)
  python3 rk3588_joystick_driver.py --list               # Auto-discover matching /dev/hidraw*
  python3 rk3588_joystick_driver.py --raw --twist        # Live monitor + AMR velocity output
  python3 rk3588_joystick_driver.py --device /dev/amr_joystick_0 --deadman 5
"""

from __future__ import annotations

import argparse
import errno
import glob
import os
import select
import sys
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

VENDOR_ID = 0x20BC   # ShenZhen ShanWan Technology
PRODUCT_ID = 0x5500  # Twin USB Joystick
INPUT_REPORT_SIZE = 9
OUTPUT_REPORT_SIZE = 4

HAT_DIRECTIONS = {
    0: ("N", (0, 1)),
    1: ("NE", (1, 1)),
    2: ("E", (1, 0)),
    3: ("SE", (1, -1)),
    4: ("S", (0, -1)),
    5: ("SW", (-1, -1)),
    6: ("W", (-1, 0)),
    7: ("NW", (-1, 1)),
}


@dataclass(frozen=True)
class GamepadState:
    """Parsed 9-byte HID Input Report (identical protocol to macOS driver)."""

    timestamp: float
    raw: bytes
    buttons_mask: int
    buttons: Tuple[int, ...]
    hat_raw: int
    hat_name: str
    hat_xy: Tuple[int, int]
    lx_raw: int
    ly_raw: int
    rx_raw: int
    ry_raw: int
    lt_raw: int
    rt_raw: int
    lx: float
    ly: float
    rx: float
    ry: float
    lt: float
    rt: float

    def format_line(self, show_raw: bool = False) -> str:
        btns = ",".join(str(b) for b in self.buttons) if self.buttons else "-"
        line = (
            f"LS=({self.lx:+.2f}, {self.ly:+.2f}) "
            f"RS=({self.rx:+.2f}, {self.ry:+.2f}) "
            f"LT={self.lt:.2f} RT={self.rt:.2f} "
            f"HAT={self.hat_name:<6} "
            f"BTN=[{btns}]"
        )
        if show_raw:
            line += f"  RAW={self.raw.hex(' ').upper()}"
        return line


@dataclass(frozen=True)
class TwistCommand:
    """Safe AMR velocity command after Deadman, Watchdog, curve, and ramp filtering."""

    linear_x: float
    angular_z: float
    active: bool
    reason: str


@dataclass(frozen=True)
class HidrawDeviceInfo:
    dev_path: str
    hid_id: str
    hid_name: str
    interface_num: str


def _normalize_axis(raw: int, deadzone: float = 0.06, invert: bool = False) -> float:
    val = (raw - 127.5) / 127.5
    if invert:
        val = -val
    if abs(val) < deadzone:
        return 0.0
    sign = 1.0 if val > 0 else -1.0
    scaled = (abs(val) - deadzone) / (1.0 - deadzone)
    return max(-1.0, min(1.0, sign * scaled))


def parse_input_report(
    report: bytes,
    deadzone: float = 0.06,
    invert_y: bool = True,
    timestamp: Optional[float] = None,
) -> GamepadState:
    """Decode a 9-byte Twin USB Joystick HID report (100% shared with macOS driver)."""
    if len(report) < INPUT_REPORT_SIZE:
        raise ValueError(f"Expected >= {INPUT_REPORT_SIZE} bytes, got {len(report)}")

    b0, b1, b2, lx_raw, ly_raw, rx_raw, ry_raw, lt_raw, rt_raw = report[:9]
    buttons_mask = b0 | ((b1 & 0x7F) << 8)
    buttons = tuple(i + 1 for i in range(15) if (buttons_mask & (1 << i)))
    hat_raw = b2 & 0x0F
    hat_name, hat_xy = HAT_DIRECTIONS.get(hat_raw, ("CENTER", (0, 0)))

    return GamepadState(
        timestamp=time.monotonic() if timestamp is None else timestamp,
        raw=bytes(report[:9]),
        buttons_mask=buttons_mask,
        buttons=buttons,
        hat_raw=hat_raw,
        hat_name=hat_name,
        hat_xy=hat_xy,
        lx_raw=lx_raw,
        ly_raw=ly_raw,
        rx_raw=rx_raw,
        ry_raw=ry_raw,
        lt_raw=lt_raw,
        rt_raw=rt_raw,
        lx=_normalize_axis(lx_raw, deadzone=deadzone, invert=False),
        ly=_normalize_axis(ly_raw, deadzone=deadzone, invert=invert_y),
        rx=_normalize_axis(rx_raw, deadzone=deadzone, invert=False),
        ry=_normalize_axis(ry_raw, deadzone=deadzone, invert=invert_y),
        lt=round(lt_raw / 255.0, 4),
        rt=round(rt_raw / 255.0, 4),
    )


def discover_hidraw_devices(
    vendor_id: int = VENDOR_ID,
    product_id: int = PRODUCT_ID,
    gamepad_interfaces_only: bool = True,
) -> List[HidrawDeviceInfo]:
    """
    Scan /sys/class/hidraw/hidraw* on Linux to locate Twin USB Joystick interfaces.
    Filters out Interface 02 (Consumer Control multimedia keys) by default.
    """
    vid_hex = f"{vendor_id:08X}"
    pid_hex = f"{product_id:08X}"
    results: List[HidrawDeviceInfo] = []

    for sys_dir in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        uevent_path = os.path.join(sys_dir, "device", "uevent")
        if not os.path.isfile(uevent_path):
            continue
        props = {}
        try:
            with open(uevent_path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if "=" in line:
                        k, v = line.strip().split("=", 1)
                        props[k] = v
        except OSError:
            continue

        hid_id = props.get("HID_ID", "").upper()  # Format: 0003:000020BC:00005500
        if f":{vid_hex}:{pid_hex}" not in hid_id:
            continue

        # Resolve USB bInterfaceNumber (00 = Pad 0, 01 = Pad 1, 02 = Consumer Control)
        iface_num = ""
        iface_file = os.path.realpath(os.path.join(sys_dir, "device", "..", "bInterfaceNumber"))
        if os.path.isfile(iface_file):
            try:
                with open(iface_file, "r", encoding="utf-8") as f:
                    iface_num = f.read().strip()
            except OSError:
                pass

        if gamepad_interfaces_only and iface_num == "02":
            continue

        dev_name = os.path.basename(sys_dir)
        results.append(
            HidrawDeviceInfo(
                dev_path=f"/dev/{dev_name}",
                hid_id=hid_id,
                hid_name=props.get("HID_NAME", "Twin USB Joystick"),
                interface_num=iface_num or "unknown",
            )
        )

    results.sort(key=lambda d: (d.interface_num, d.dev_path))
    return results


class SafetyTeleopMapper:
    """
    AMR industrial safety layer:
      - Optional Deadman switch (hold button to enable motion)
      - Watchdog timeout (force zero velocity if no packet arrives within watchdog_s)
      - Non-linear stick curve (fine low-speed control)
      - Acceleration / deceleration ramp limiter
    """

    def __init__(
        self,
        max_linear: float = 0.8,
        max_angular: float = 1.0,
        max_linear_accel: float = 1.2,
        max_angular_accel: float = 2.0,
        deadman_button: Optional[int] = None,
        estop_button: Optional[int] = None,
        watchdog_s: float = 0.30,
    ) -> None:
        self.max_linear = max_linear
        self.max_angular = max_angular
        self.max_linear_accel = max_linear_accel
        self.max_angular_accel = max_angular_accel
        self.deadman_button = deadman_button
        self.estop_button = estop_button
        self.watchdog_s = watchdog_s

        self._cur_vx = 0.0
        self._cur_wz = 0.0
        self._last_update = time.monotonic()

    @staticmethod
    def _shape_curve(x: float) -> float:
        sign = 1.0 if x >= 0 else -1.0
        mag = abs(x)
        return sign * (0.3 * mag + 0.7 * mag * mag)

    @staticmethod
    def _ramp(current: float, target: float, max_delta: float) -> float:
        if target > current + max_delta:
            return current + max_delta
        if target < current - max_delta:
            return current - max_delta
        return target

    def compute(
        self, state: Optional[GamepadState], now: Optional[float] = None
    ) -> TwistCommand:
        now = time.monotonic() if now is None else now
        dt = max(0.001, min(0.2, now - self._last_update))
        self._last_update = now

        if state is None:
            self._cur_vx = 0.0
            self._cur_wz = 0.0
            return TwistCommand(0.0, 0.0, False, "DISCONNECTED")

        if (now - state.timestamp) > self.watchdog_s:
            self._cur_vx = 0.0
            self._cur_wz = 0.0
            return TwistCommand(0.0, 0.0, False, "WATCHDOG_TIMEOUT")

        if self.estop_button is not None and self.estop_button in state.buttons:
            self._cur_vx = 0.0
            self._cur_wz = 0.0
            return TwistCommand(0.0, 0.0, False, f"ESTOP(BTN {self.estop_button})")

        if self.deadman_button is not None and self.deadman_button not in state.buttons:
            # Immediate zero when deadman released
            self._cur_vx = 0.0
            self._cur_wz = 0.0
            return TwistCommand(0.0, 0.0, False, f"WAIT_DEADMAN(BTN {self.deadman_button})")

        target_vx = self._shape_curve(state.ly) * self.max_linear
        target_wz = -self._shape_curve(state.rx) * self.max_angular

        self._cur_vx = self._ramp(self._cur_vx, target_vx, self.max_linear_accel * dt)
        self._cur_wz = self._ramp(self._cur_wz, target_wz, self.max_angular_accel * dt)

        return TwistCommand(
            linear_x=round(self._cur_vx, 4),
            angular_z=round(self._cur_wz, 4),
            active=True,
            reason="OK",
        )


class LinuxHidrawJoystickDriver:
    """Non-blocking Linux /dev/hidraw* driver with automatic hot-plug reconnection."""

    def __init__(
        self,
        device_path: Optional[str] = None,
        deadzone: float = 0.06,
        invert_y: bool = True,
    ) -> None:
        self.device_path = device_path
        self.deadzone = deadzone
        self.invert_y = invert_y

        self._fd: Optional[int] = None
        self._active_path: Optional[str] = None
        self._latest_state: Optional[GamepadState] = None
        self._packet_count = 0

    @property
    def is_connected(self) -> bool:
        return self._fd is not None

    @property
    def active_path(self) -> Optional[str]:
        return self._active_path

    @property
    def latest_state(self) -> Optional[GamepadState]:
        return self._latest_state

    def try_open(self) -> bool:
        if self._fd is not None:
            return True

        target = self.device_path
        if not target:
            found = discover_hidraw_devices()
            if not found:
                return False
            target = found[0].dev_path

        if not os.path.exists(target):
            return False

        try:
            # Prefer O_RDWR so Output Reports (rumble/LED) also work; fallback to O_RDONLY
            try:
                fd = os.open(target, os.O_RDWR | os.O_NONBLOCK)
            except PermissionError:
                fd = os.open(target, os.O_RDONLY | os.O_NONBLOCK)
            self._fd = fd
            self._active_path = target
            return True
        except OSError:
            return False

    def close(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
            self._active_path = None
            self._latest_state = None

    def poll_once(self, timeout_ms: int = 50) -> Optional[GamepadState]:
        """Wait up to timeout_ms for a 9-byte HID report; returns None on timeout/disconnect."""
        if self._fd is None:
            return None

        poller = select.poll()
        poller.register(self._fd, select.POLLIN | select.POLLERR | select.POLLHUP)
        events = poller.poll(timeout_ms)
        if not events:
            return None

        _, flag = events[0]
        if flag & (select.POLLERR | select.POLLHUP | select.POLLNVAL):
            self.close()
            return None

        try:
            # Drain queued packets to keep latency minimal and return latest frame
            last_data: Optional[bytes] = None
            while True:
                try:
                    chunk = os.read(self._fd, 64)
                    if not chunk:
                        break
                    if len(chunk) >= INPUT_REPORT_SIZE:
                        last_data = chunk[:INPUT_REPORT_SIZE]
                except BlockingIOError:
                    break
                except OSError as exc:
                    if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                        break
                    self.close()
                    return None

            if last_data is None:
                return None

            self._packet_count += 1
            self._latest_state = parse_input_report(
                last_data, deadzone=self.deadzone, invert_y=self.invert_y
            )
            return self._latest_state
        except OSError:
            self.close()
            return None

    def send_output_report(self, payload: bytes) -> None:
        """Write a 4-byte Output Report (prepend ReportID=0x00 for Linux hidraw)."""
        if self._fd is None:
            raise RuntimeError("Device not connected")
        if len(payload) != OUTPUT_REPORT_SIZE:
            raise ValueError(f"Output report must be {OUTPUT_REPORT_SIZE} bytes")
        # Linux hidraw write() always expects the first byte to be ReportID (0x00 if unnumbered)
        os.write(self._fd, b"\x00" + payload)


def run_self_test() -> int:
    """Offline verification of 9-byte protocol decoding and safety state machine."""
    # 1. Idle packet captured from real Twin USB Joystick
    idle = parse_input_report(bytes.fromhex("00 00 0f 80 80 80 80 00 00"), timestamp=10.0)
    assert idle.buttons == ()
    assert idle.hat_name == "CENTER"
    assert idle.lx == 0.0 and idle.ly == 0.0 and idle.rx == 0.0 and idle.ry == 0.0

    # 2. Button 8 + Button 9 + Hat NE + Left Stick forward + Right Trigger half
    pkt = parse_input_report(bytes.fromhex("80 01 01 80 00 ff 80 00 80"), timestamp=10.05)
    assert pkt.buttons == (8, 9), f"got {pkt.buttons}"
    assert pkt.hat_name == "NE"
    assert pkt.ly == 1.0 and pkt.rx == 1.0
    assert 0.49 < pkt.rt < 0.51

    # 3. SafetyTeleopMapper: Deadman + Watchdog + E-Stop
    safety = SafetyTeleopMapper(max_linear=0.8, max_angular=1.0, deadman_button=8, estop_button=10, watchdog_s=0.3)
    cmd_ok = safety.compute(pkt, now=10.10)
    assert cmd_ok.active and cmd_ok.linear_x > 0.0 and cmd_ok.angular_z < 0.0

    # Watchdog timeout (> 0.3s)
    cmd_wd = safety.compute(pkt, now=10.50)
    assert not cmd_wd.active and cmd_wd.linear_x == 0.0 and cmd_wd.reason == "WATCHDOG_TIMEOUT"

    # E-Stop pressed (BTN 10)
    estop_pkt = parse_input_report(bytes.fromhex("80 02 0f 80 00 80 80 00 00"), timestamp=11.0)
    cmd_es = safety.compute(estop_pkt, now=11.05)
    assert not cmd_es.active and cmd_es.linear_x == 0.0 and "ESTOP" in cmd_es.reason

    print("[SELF-TEST PASS] 9-byte HID protocol + Deadman + Watchdog + E-Stop verified.")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="RK3588 Linux HIDRAW Twin USB Joystick Driver")
    parser.add_argument("--self-test", action="store_true", help="Run offline protocol & safety self-test")
    parser.add_argument("--list", action="store_true", help="List detected /dev/hidraw* interfaces")
    parser.add_argument("--device", default=None, help="Explicit hidraw path (e.g. /dev/amr_joystick_0)")
    parser.add_argument("--deadzone", type=float, default=0.06, help="Stick deadzone (default: 0.06)")
    parser.add_argument("--deadman", type=int, default=None, help="Deadman button number (1..15)")
    parser.add_argument("--estop", type=int, default=None, help="E-Stop button number (1..15)")
    parser.add_argument("--raw", action="store_true", help="Show raw 9-byte hex report")
    parser.add_argument("--twist", action="store_true", help="Show safe (linear_x, angular_z) output")
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    if args.list:
        devs = discover_hidraw_devices()
        if not devs:
            print("未检测到 Twin USB Joystick (20bc:5500) 对应的 /dev/hidraw* 设备。")
            return 1
        for d in devs:
            print(f"{d.dev_path}  iface={d.interface_num}  id={d.hid_id}  name={d.hid_name}")
        return 0

    drv = LinuxHidrawJoystickDriver(device_path=args.device, deadzone=args.deadzone)
    safety = SafetyTeleopMapper(deadman_button=args.deadman, estop_button=args.estop)
    last_raw: Optional[bytes] = None

    print("RK3588 手柄驱动已启动，等待设备接入（支持热插拔，Ctrl+C 退出）...", flush=True)
    try:
        while True:
            if not drv.is_connected:
                if drv.try_open():
                    print(f"[CONNECTED] 已打开 {drv.active_path}", flush=True)
                else:
                    time.sleep(0.5)
                    continue

            state = drv.poll_once(timeout_ms=50)
            cmd = safety.compute(drv.latest_state)
            if state is not None and state.raw != last_raw:
                last_raw = state.raw
                line = state.format_line(show_raw=args.raw)
                if args.twist:
                    line += f"  TWIST=(vx={cmd.linear_x:+.2f}, wz={cmd.angular_z:+.2f}, {cmd.reason})"
                print(line, flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        drv.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
