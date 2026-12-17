#!/usr/bin/env python3
"""
macOS Native USB HID Driver for Twin USB Joystick (VID 0x20BC, PID 0x5500).

Zero external dependencies: talks directly to macOS IOKit (IOHIDManager) via ctypes.

Hardware HID Report Descriptor (Interfaces 0 & 1, UsagePage=0x01, Usage=0x05 GamePad):
  Input Report (9 bytes, ReportID=0):
    Byte 0: Buttons 1..8   (bits 0..7)
    Byte 1: Buttons 9..15  (bits 0..6), bit 7 = padding
    Byte 2: Hat Switch     (bits 0..3: 0=N, 1=NE, 2=E, 3=SE, 4=S, 5=SW, 6=W, 7=NW, 8..15=Center)
                           (bits 4..7: padding)
    Byte 3: Left Stick X   (uint8, 0..255, Usage 0x30)
    Byte 4: Left Stick Y   (uint8, 0..255, Usage 0x31)
    Byte 5: Right Stick X  (uint8, 0..255, Usage 0x32 Z)
    Byte 6: Right Stick Y  (uint8, 0..255, Usage 0x35 Rz)
    Byte 7: Left Trigger   (uint8, 0..255, UsagePage 0x02 Usage 0xC5 Brake)
    Byte 8: Right Trigger  (uint8, 0..255, UsagePage 0x02 Usage 0xC4 Accelerator)

  Output Report (4 bytes, ReportID=0, UsagePage=0x08 LED/Rumble Usages 0x43..0x46):
    Byte 0..3: 4 x uint8 (0..255)
"""

from __future__ import annotations

import argparse
import ctypes
import sys
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

VENDOR_ID = 0x20BC   # 8380 - ShenZhen ShanWan Technology
PRODUCT_ID = 0x5500  # 21760 - Twin USB Joystick
USAGE_PAGE_GENERIC_DESKTOP = 0x01
USAGE_GAMEPAD = 0x05
INPUT_REPORT_SIZE = 9
OUTPUT_REPORT_SIZE = 4

# CoreFoundation & IOKit constants
kCFStringEncodingUTF8 = 0x08000100
kCFNumberSInt32Type = 3
kCFNumberSInt64Type = 4
kIOHIDOptionsTypeNone = 0
kIOHIDReportTypeInput = 0
kIOHIDReportTypeOutput = 1
kIOReturnSuccess = 0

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
    """Parsed state from a 9-byte Twin USB Joystick HID Input Report."""

    pad_index: int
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

    def to_twist(
        self, max_linear: float = 1.0, max_angular: float = 1.0
    ) -> Tuple[float, float]:
        """Convert left-stick Y (forward) and right-stick X (turn) to (linear_x, angular_z)."""
        linear_x = round(self.ly * max_linear, 4)
        angular_z = round(-self.rx * max_angular, 4)
        return linear_x, angular_z

    def format_line(self, show_raw: bool = False) -> str:
        btns = ",".join(str(b) for b in self.buttons) if self.buttons else "-"
        line = (
            f"[Pad {self.pad_index}] "
            f"LS=({self.lx:+.2f}, {self.ly:+.2f}) "
            f"RS=({self.rx:+.2f}, {self.ry:+.2f}) "
            f"LT={self.lt:.2f} RT={self.rt:.2f} "
            f"HAT={self.hat_name:<6} "
            f"BTN=[{btns}]"
        )
        if show_raw:
            line += f"  RAW={self.raw.hex(' ')}"
        return line


def _normalize_axis(raw: int, deadzone: float = 0.05, invert: bool = False) -> float:
    """Normalize an 8-bit unsigned stick axis (0..255, center ~128) to [-1.0, 1.0]."""
    val = (raw - 127.5) / 127.5
    if invert:
        val = -val
    if abs(val) < deadzone:
        return 0.0
    # Rescale outside deadzone smoothly to full [-1.0, 1.0]
    sign = 1.0 if val > 0 else -1.0
    scaled = (abs(val) - deadzone) / (1.0 - deadzone)
    return max(-1.0, min(1.0, sign * scaled))


def parse_input_report(
    report: bytes,
    pad_index: int = 0,
    deadzone: float = 0.05,
    invert_y: bool = True,
    timestamp: Optional[float] = None,
) -> GamepadState:
    """Parse a raw 9-byte HID Input Report according to the device's ReportDescriptor."""
    if len(report) < INPUT_REPORT_SIZE:
        raise ValueError(
            f"Expected at least {INPUT_REPORT_SIZE} bytes, got {len(report)}: {report.hex()}"
        )

    b0, b1, b2, lx_raw, ly_raw, rx_raw, ry_raw, lt_raw, rt_raw = report[:9]
    buttons_mask = b0 | ((b1 & 0x7F) << 8)
    buttons = tuple(i + 1 for i in range(15) if (buttons_mask & (1 << i)))

    hat_raw = b2 & 0x0F
    hat_name, hat_xy = HAT_DIRECTIONS.get(hat_raw, ("CENTER", (0, 0)))

    return GamepadState(
        pad_index=pad_index,
        timestamp=time.time() if timestamp is None else timestamp,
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


# --- macOS CoreFoundation / IOKit ctypes bindings ---

_CF_LIB = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
_IOKIT_LIB = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")

CFTypeRef = ctypes.c_void_p
CFAllocatorRef = ctypes.c_void_p
CFStringRef = ctypes.c_void_p
CFNumberRef = ctypes.c_void_p
CFDictionaryRef = ctypes.c_void_p
CFMutableDictionaryRef = ctypes.c_void_p
CFSetRef = ctypes.c_void_p
CFRunLoopRef = ctypes.c_void_p
IOHIDManagerRef = ctypes.c_void_p
IOHIDDeviceRef = ctypes.c_void_p
IOReturn = ctypes.c_int32
CFIndex = ctypes.c_long

# CoreFoundation signatures
_CF_LIB.CFAllocatorGetDefault.argtypes = []
_CF_LIB.CFAllocatorGetDefault.restype = CFAllocatorRef

_CF_LIB.CFStringCreateWithCString.argtypes = [CFAllocatorRef, ctypes.c_char_p, ctypes.c_uint32]
_CF_LIB.CFStringCreateWithCString.restype = CFStringRef

_CF_LIB.CFStringGetCString.argtypes = [CFStringRef, ctypes.c_char_p, CFIndex, ctypes.c_uint32]
_CF_LIB.CFStringGetCString.restype = ctypes.c_bool

_CF_LIB.CFNumberCreate.argtypes = [CFAllocatorRef, CFIndex, ctypes.c_void_p]
_CF_LIB.CFNumberCreate.restype = CFNumberRef

_CF_LIB.CFNumberGetValue.argtypes = [CFNumberRef, CFIndex, ctypes.c_void_p]
_CF_LIB.CFNumberGetValue.restype = ctypes.c_bool

_CF_LIB.CFDictionaryCreateMutable.argtypes = [CFAllocatorRef, CFIndex, ctypes.c_void_p, ctypes.c_void_p]
_CF_LIB.CFDictionaryCreateMutable.restype = CFMutableDictionaryRef

_CF_LIB.CFDictionarySetValue.argtypes = [CFMutableDictionaryRef, ctypes.c_void_p, ctypes.c_void_p]
_CF_LIB.CFDictionarySetValue.restype = None

_CF_LIB.CFSetGetCount.argtypes = [CFSetRef]
_CF_LIB.CFSetGetCount.restype = CFIndex

_CF_LIB.CFSetGetValues.argtypes = [CFSetRef, ctypes.POINTER(ctypes.c_void_p)]
_CF_LIB.CFSetGetValues.restype = None

_CF_LIB.CFRelease.argtypes = [CFTypeRef]
_CF_LIB.CFRelease.restype = None

_CF_LIB.CFRunLoopGetCurrent.argtypes = []
_CF_LIB.CFRunLoopGetCurrent.restype = CFRunLoopRef

_CF_LIB.CFRunLoopRunInMode.argtypes = [CFStringRef, ctypes.c_double, ctypes.c_bool]
_CF_LIB.CFRunLoopRunInMode.restype = ctypes.c_int32

_kCFTypeDictionaryKeyCallBacks = ctypes.c_void_p.in_dll(_CF_LIB, "kCFTypeDictionaryKeyCallBacks")
_kCFTypeDictionaryValueCallBacks = ctypes.c_void_p.in_dll(_CF_LIB, "kCFTypeDictionaryValueCallBacks")
_kCFRunLoopDefaultMode = CFStringRef.in_dll(_CF_LIB, "kCFRunLoopDefaultMode")

# IOKit HID signatures
IOHIDReportCallback = ctypes.CFUNCTYPE(
    None,
    ctypes.c_void_p,                 # context
    IOReturn,                        # result
    ctypes.c_void_p,                 # sender (IOHIDDeviceRef)
    ctypes.c_uint32,                 # reportType
    ctypes.c_uint32,                 # reportID
    ctypes.POINTER(ctypes.c_uint8),  # report
    CFIndex,                         # reportLength
)

IOHIDDeviceCallback = ctypes.CFUNCTYPE(
    None,
    ctypes.c_void_p,                 # context
    IOReturn,                        # result
    ctypes.c_void_p,                 # sender (IOHIDManagerRef)
    IOHIDDeviceRef,                  # device
)

_IOKIT_LIB.IOHIDManagerCreate.argtypes = [CFAllocatorRef, ctypes.c_uint32]
_IOKIT_LIB.IOHIDManagerCreate.restype = IOHIDManagerRef

_IOKIT_LIB.IOHIDManagerSetDeviceMatching.argtypes = [IOHIDManagerRef, CFDictionaryRef]
_IOKIT_LIB.IOHIDManagerSetDeviceMatching.restype = None

_IOKIT_LIB.IOHIDManagerOpen.argtypes = [IOHIDManagerRef, ctypes.c_uint32]
_IOKIT_LIB.IOHIDManagerOpen.restype = IOReturn

_IOKIT_LIB.IOHIDManagerClose.argtypes = [IOHIDManagerRef, ctypes.c_uint32]
_IOKIT_LIB.IOHIDManagerClose.restype = IOReturn

_IOKIT_LIB.IOHIDManagerCopyDevices.argtypes = [IOHIDManagerRef]
_IOKIT_LIB.IOHIDManagerCopyDevices.restype = CFSetRef

_IOKIT_LIB.IOHIDManagerScheduleWithRunLoop.argtypes = [IOHIDManagerRef, CFRunLoopRef, CFStringRef]
_IOKIT_LIB.IOHIDManagerScheduleWithRunLoop.restype = None

_IOKIT_LIB.IOHIDManagerUnscheduleFromRunLoop.argtypes = [IOHIDManagerRef, CFRunLoopRef, CFStringRef]
_IOKIT_LIB.IOHIDManagerUnscheduleFromRunLoop.restype = None

_IOKIT_LIB.IOHIDManagerRegisterDeviceMatchingCallback.argtypes = [
    IOHIDManagerRef,
    IOHIDDeviceCallback,
    ctypes.c_void_p,
]
_IOKIT_LIB.IOHIDManagerRegisterDeviceMatchingCallback.restype = None

_IOKIT_LIB.IOHIDManagerRegisterDeviceRemovalCallback.argtypes = [
    IOHIDManagerRef,
    IOHIDDeviceCallback,
    ctypes.c_void_p,
]
_IOKIT_LIB.IOHIDManagerRegisterDeviceRemovalCallback.restype = None

_IOKIT_LIB.IOHIDDeviceGetProperty.argtypes = [IOHIDDeviceRef, CFStringRef]
_IOKIT_LIB.IOHIDDeviceGetProperty.restype = CFTypeRef

_IOKIT_LIB.IOHIDDeviceRegisterInputReportCallback.argtypes = [
    IOHIDDeviceRef,
    ctypes.POINTER(ctypes.c_uint8),
    CFIndex,
    IOHIDReportCallback,
    ctypes.c_void_p,
]
_IOKIT_LIB.IOHIDDeviceRegisterInputReportCallback.restype = None

_IOKIT_LIB.IOHIDDeviceSetReport.argtypes = [
    IOHIDDeviceRef,
    ctypes.c_uint32,
    CFIndex,
    ctypes.POINTER(ctypes.c_uint8),
    CFIndex,
]
_IOKIT_LIB.IOHIDDeviceSetReport.restype = IOReturn


def _cf_str(s: str) -> CFStringRef:
    return _CF_LIB.CFStringCreateWithCString(
        _CF_LIB.CFAllocatorGetDefault(), s.encode("utf-8"), kCFStringEncodingUTF8
    )


def _cf_int(val: int) -> CFNumberRef:
    c_val = ctypes.c_int32(val)
    return _CF_LIB.CFNumberCreate(
        _CF_LIB.CFAllocatorGetDefault(), kCFNumberSInt32Type, ctypes.byref(c_val)
    )


def _get_device_str_prop(device: IOHIDDeviceRef, key: str) -> Optional[str]:
    cf_key = _cf_str(key)
    try:
        ref = _IOKIT_LIB.IOHIDDeviceGetProperty(device, cf_key)
        if not ref:
            return None
        buf = ctypes.create_string_buffer(256)
        if _CF_LIB.CFStringGetCString(ref, buf, len(buf), kCFStringEncodingUTF8):
            return buf.value.decode("utf-8", errors="replace")
        return None
    finally:
        _CF_LIB.CFRelease(cf_key)


def _get_device_int_prop(device: IOHIDDeviceRef, key: str) -> Optional[int]:
    cf_key = _cf_str(key)
    try:
        ref = _IOKIT_LIB.IOHIDDeviceGetProperty(device, cf_key)
        if not ref:
            return None
        out = ctypes.c_int64(0)
        if _CF_LIB.CFNumberGetValue(ref, kCFNumberSInt64Type, ctypes.byref(out)):
            return int(out.value)
        return None
    finally:
        _CF_LIB.CFRelease(cf_key)


@dataclass(frozen=True)
class GamepadDeviceInfo:
    pad_index: int
    product: str
    vendor_id: int
    product_id: int
    location_id: int
    max_input_report_size: int
    max_output_report_size: int


class TwinUSBJoystickDriver:
    """User-space macOS IOKit HID driver for Twin USB Joystick (0x20BC:0x5500)."""

    def __init__(
        self,
        vendor_id: int = VENDOR_ID,
        product_id: int = PRODUCT_ID,
        deadzone: float = 0.05,
        invert_y: bool = True,
    ) -> None:
        self.vendor_id = vendor_id
        self.product_id = product_id
        self.deadzone = deadzone
        self.invert_y = invert_y

        self._manager: Optional[IOHIDManagerRef] = None
        self._devices: List[IOHIDDeviceRef] = []
        self._device_infos: List[GamepadDeviceInfo] = []
        self._device_by_ptr: dict[int, int] = {}
        self._buffers: dict[int, ctypes.Array] = {}
        self._c_callbacks: dict[int, IOHIDReportCallback] = {}
        self._match_cb: Optional[IOHIDDeviceCallback] = None
        self._remove_cb: Optional[IOHIDDeviceCallback] = None
        self._user_callbacks: List[Callable[[GamepadState], None]] = []
        self._device_change_callbacks: List[Callable[[List[GamepadDeviceInfo]], None]] = []
        self._latest_states: dict[int, GamepadState] = {}
        self._report_counts: dict[int, int] = {}
        self._is_open = False

    def __enter__(self) -> "TwinUSBJoystickDriver":
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    @property
    def devices(self) -> List[GamepadDeviceInfo]:
        return list(self._device_infos)

    @property
    def latest_states(self) -> dict[int, GamepadState]:
        return dict(self._latest_states)

    @property
    def report_counts(self) -> dict[int, int]:
        return dict(self._report_counts)

    def register_callback(self, callback: Callable[[GamepadState], None]) -> None:
        """Register a listener invoked whenever an input report arrives."""
        self._user_callbacks.append(callback)

    def register_device_change_callback(
        self, callback: Callable[[List[GamepadDeviceInfo]], None]
    ) -> None:
        """Register a listener invoked when a gamepad is plugged in or unplugged."""
        self._device_change_callbacks.append(callback)

    def open(self) -> List[GamepadDeviceInfo]:
        if self._is_open:
            return self.devices

        alloc = _CF_LIB.CFAllocatorGetDefault()
        manager = _IOKIT_LIB.IOHIDManagerCreate(alloc, kIOHIDOptionsTypeNone)
        if not manager:
            raise RuntimeError("Failed to create IOHIDManager")

        # Match VID, PID, and GamePad UsagePage/Usage (ignores Interface 2 consumer control)
        matching = _CF_LIB.CFDictionaryCreateMutable(
            alloc,
            0,
            ctypes.byref(_kCFTypeDictionaryKeyCallBacks),
            ctypes.byref(_kCFTypeDictionaryValueCallBacks),
        )
        pairs = [
            ("VendorID", self.vendor_id),
            ("ProductID", self.product_id),
            ("PrimaryUsagePage", USAGE_PAGE_GENERIC_DESKTOP),
            ("PrimaryUsage", USAGE_GAMEPAD),
        ]
        cf_refs = []
        try:
            for k, v in pairs:
                ck, cv = _cf_str(k), _cf_int(v)
                cf_refs.extend((ck, cv))
                _CF_LIB.CFDictionarySetValue(matching, ck, cv)
            _IOKIT_LIB.IOHIDManagerSetDeviceMatching(manager, matching)
        finally:
            _CF_LIB.CFRelease(matching)
            for r in cf_refs:
                _CF_LIB.CFRelease(r)

        ret = _IOKIT_LIB.IOHIDManagerOpen(manager, kIOHIDOptionsTypeNone)
        if ret != kIOReturnSuccess:
            _CF_LIB.CFRelease(manager)
            raise RuntimeError(
                f"IOHIDManagerOpen failed with IOReturn=0x{ret & 0xFFFFFFFF:08X}. "
                "On macOS, ensure Terminal/IDE has Input Monitoring permission if required."
            )

        # Register hot-plug matching & removal callbacks BEFORE scheduling with RunLoop
        self._match_cb = IOHIDDeviceCallback(self._on_device_matched)
        self._remove_cb = IOHIDDeviceCallback(self._on_device_removed)
        _IOKIT_LIB.IOHIDManagerRegisterDeviceMatchingCallback(manager, self._match_cb, None)
        _IOKIT_LIB.IOHIDManagerRegisterDeviceRemovalCallback(manager, self._remove_cb, None)

        _IOKIT_LIB.IOHIDManagerScheduleWithRunLoop(
            manager, _CF_LIB.CFRunLoopGetCurrent(), _kCFRunLoopDefaultMode
        )

        self._manager = manager
        self._is_open = True
        self._bind_devices()
        return self.devices

    def _attach_device(self, dev: IOHIDDeviceRef) -> bool:
        dev_ptr = int(dev)
        if dev_ptr in self._device_by_ptr:
            return False

        # Assign the lowest available pad_index (0, 1, ...)
        used_indices = set(self._device_by_ptr.values())
        pad_idx = 0
        while pad_idx in used_indices:
            pad_idx += 1

        info = GamepadDeviceInfo(
            pad_index=pad_idx,
            product=_get_device_str_prop(dev, "Product") or "Twin USB Joystick",
            vendor_id=_get_device_int_prop(dev, "VendorID") or self.vendor_id,
            product_id=_get_device_int_prop(dev, "ProductID") or self.product_id,
            location_id=_get_device_int_prop(dev, "LocationID") or 0,
            max_input_report_size=_get_device_int_prop(dev, "MaxInputReportSize")
            or INPUT_REPORT_SIZE,
            max_output_report_size=_get_device_int_prop(dev, "MaxOutputReportSize")
            or OUTPUT_REPORT_SIZE,
        )
        self._device_by_ptr[dev_ptr] = pad_idx
        self._devices.append(dev)
        self._device_infos.append(info)
        self._device_infos.sort(key=lambda d: d.pad_index)
        self._report_counts.setdefault(pad_idx, 0)

        buf_size = max(info.max_input_report_size, INPUT_REPORT_SIZE)
        buf = (ctypes.c_uint8 * buf_size)()
        cb = self._make_report_callback(pad_idx)
        self._buffers[dev_ptr] = buf
        self._c_callbacks[dev_ptr] = cb

        _IOKIT_LIB.IOHIDDeviceRegisterInputReportCallback(dev, buf, buf_size, cb, None)
        return True

    def _detach_device(self, dev: IOHIDDeviceRef) -> bool:
        dev_ptr = int(dev)
        pad_idx = self._device_by_ptr.pop(dev_ptr, None)
        if pad_idx is None:
            return False
        self._buffers.pop(dev_ptr, None)
        self._c_callbacks.pop(dev_ptr, None)
        self._devices = [d for d in self._devices if int(d) != dev_ptr]
        self._device_infos = [i for i in self._device_infos if i.pad_index != pad_idx]
        self._latest_states.pop(pad_idx, None)
        return True

    def _on_device_matched(self, context, result, sender, device) -> None:
        if result != kIOReturnSuccess or not device:
            return
        if self._attach_device(device):
            for fn in self._device_change_callbacks:
                fn(self.devices)

    def _on_device_removed(self, context, result, sender, device) -> None:
        if not device:
            return
        if self._detach_device(device):
            for fn in self._device_change_callbacks:
                fn(self.devices)

    def _bind_devices(self) -> None:
        assert self._manager is not None
        device_set = _IOKIT_LIB.IOHIDManagerCopyDevices(self._manager)
        if not device_set:
            return

        try:
            count = _CF_LIB.CFSetGetCount(device_set)
            if count <= 0:
                return
            arr = (ctypes.c_void_p * count)()
            _CF_LIB.CFSetGetValues(device_set, arr)
            raw_devices = [arr[i] for i in range(count)]
        finally:
            _CF_LIB.CFRelease(device_set)

        # Deterministic ordering by pointer address / location
        raw_devices.sort(key=lambda d: (_get_device_int_prop(d, "LocationID") or 0, int(d)))
        for dev in raw_devices:
            self._attach_device(dev)

    def _make_report_callback(self, pad_idx: int) -> IOHIDReportCallback:
        def _on_report(context, result, sender, report_type, report_id, report_ptr, report_len):
            if result != kIOReturnSuccess or report_len < INPUT_REPORT_SIZE:
                return
            raw = bytes(report_ptr[:report_len])
            self._report_counts[pad_idx] = self._report_counts.get(pad_idx, 0) + 1
            state = parse_input_report(
                raw,
                pad_index=pad_idx,
                deadzone=self.deadzone,
                invert_y=self.invert_y,
            )
            self._latest_states[pad_idx] = state
            for fn in self._user_callbacks:
                fn(state)

        return IOHIDReportCallback(_on_report)

    def poll(self, timeout: float = 0.05) -> None:
        """Pump the CoreFoundation RunLoop to dispatch incoming HID reports."""
        if not self._is_open:
            raise RuntimeError("Driver is not open")
        _CF_LIB.CFRunLoopRunInMode(_kCFRunLoopDefaultMode, float(timeout), False)

    def send_output_report(
        self, pad_index: int, payload: bytes
    ) -> int:
        """Send a 4-byte HID Output Report (e.g., vibration/LED) to the specified pad."""
        if not self._is_open:
            raise RuntimeError("Driver is not open")
        if pad_index < 0 or pad_index >= len(self._devices):
            raise IndexError(f"pad_index {pad_index} out of range (found {len(self._devices)} pads)")
        if len(payload) != OUTPUT_REPORT_SIZE:
            raise ValueError(f"Output report must be {OUTPUT_REPORT_SIZE} bytes, got {len(payload)}")

        buf = (ctypes.c_uint8 * OUTPUT_REPORT_SIZE)(*payload)
        ret = _IOKIT_LIB.IOHIDDeviceSetReport(
            self._devices[pad_index],
            kIOHIDReportTypeOutput,
            0,  # ReportID = 0
            buf,
            OUTPUT_REPORT_SIZE,
        )
        return int(ret)

    def close(self) -> None:
        if not self._is_open:
            return
        if self._manager:
            _IOKIT_LIB.IOHIDManagerUnscheduleFromRunLoop(
                self._manager, _CF_LIB.CFRunLoopGetCurrent(), _kCFRunLoopDefaultMode
            )
            _IOKIT_LIB.IOHIDManagerClose(self._manager, kIOHIDOptionsTypeNone)
            _CF_LIB.CFRelease(self._manager)
            self._manager = None
        self._devices.clear()
        self._device_infos.clear()
        self._device_by_ptr.clear()
        self._buffers.clear()
        self._c_callbacks.clear()
        self._match_cb = None
        self._remove_cb = None
        self._is_open = False


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="macOS USB HID Driver & Monitor for Twin USB Joystick (0x20BC:0x5500)"
    )
    parser.add_argument("--list", action="store_true", help="List detected gamepad interfaces and exit")
    parser.add_argument("--duration", type=float, default=0.0, help="Run for N seconds (0 = until Ctrl+C)")
    parser.add_argument("--raw", action="store_true", help="Display raw 9-byte hex report")
    parser.add_argument("--all", action="store_true", help="Print every HID report, not only changes")
    parser.add_argument("--twist", action="store_true", help="Also print robotics (linear_x, angular_z) mapping")
    parser.add_argument("--deadzone", type=float, default=0.05, help="Stick deadzone [0.0..0.5] (default: 0.05)")
    parser.add_argument(
        "--rumble",
        type=str,
        default=None,
        help="Send a 4-byte hex/comma output report to Pad 0, e.g. '01,ff,ff,00'",
    )
    args = parser.parse_args(argv)

    with TwinUSBJoystickDriver(deadzone=args.deadzone) as drv:
        if not drv.devices:
            print(
                f"未检测到 Twin USB Joystick (VID=0x{VENDOR_ID:04X}, PID=0x{PRODUCT_ID:04X})。",
                file=sys.stderr,
            )
            return 1

        print(f"已连接 {len(drv.devices)} 个 GamePad HID 接口:")
        for d in drv.devices:
            print(
                f"  - Pad {d.pad_index}: {d.product} "
                f"(VID=0x{d.vendor_id:04X}, PID=0x{d.product_id:04X}, "
                f"Location=0x{d.location_id:08X}, "
                f"In={d.max_input_report_size}B, Out={d.max_output_report_size}B)"
            )

        if args.list:
            return 0

        if args.rumble:
            parts = [int(p.strip(), 16) for p in args.rumble.split(",")]
            ret = drv.send_output_report(0, bytes(parts))
            print(f"已发送 Output Report {[hex(x) for x in parts]} -> IOReturn=0x{ret & 0xFFFFFFFF:08X}")

        last_raw: dict[int, bytes] = {}

        def on_state(state: GamepadState) -> None:
            if not args.all and last_raw.get(state.pad_index) == state.raw:
                return
            last_raw[state.pad_index] = state.raw
            line = state.format_line(show_raw=args.raw)
            if args.twist:
                vx, wz = state.to_twist()
                line += f"  TWIST=(vx={vx:+.2f}, wz={wz:+.2f})"
            print(line, flush=True)

        drv.register_callback(on_state)
        print("开始监听手柄输入（按 Ctrl+C 退出）...", flush=True)

        start = time.monotonic()
        try:
            while True:
                drv.poll(timeout=0.05)
                if args.duration > 0 and (time.monotonic() - start) >= args.duration:
                    break
        except KeyboardInterrupt:
            pass

        print(f"\n统计：收到 HID 报文数 = {drv.report_counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
