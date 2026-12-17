# Twin USB Joystick (`0x20BC:0x5500`) 协议与双平台（macOS / Linux）分析说明

## 1. USB 设备标识与接口拓扑

通过 macOS `ioreg -p IOUSB` 及 `AppleUserUSBHostHIDDevice` 实测提取到的硬件信息：

- **产品名称**：`Twin USB Joystick`
- **VID / PID**：`0x20BC`（十进制 `8380`）/ `0x5500`（十进制 `21760`）
- **厂商方案**：ShenZhen ShanWan Technology（山湾科技，常见于通用游戏手柄、北通类手柄及机器人/AGV 2.4G 无线遥控接收器）
- **USB 规格**：USB 1.1 Full Speed（12 Mbps），复合 HID 设备，共暴露 **3 个 HID 接口**：
  - **Interface 00**：GamePad 0（`PrimaryUsagePage=0x01`, `PrimaryUsage=0x05`, `MaxInputReportSize=9`, `MaxOutputReportSize=4`）
  - **Interface 01**：GamePad 1（`PrimaryUsagePage=0x01`, `PrimaryUsage=0x05`, `MaxInputReportSize=9`, `MaxOutputReportSize=4`）
  - **Interface 02**：System Control / Consumer Control（多媒体快捷键，`UsagePage=0x01/0x0C`，驱动中应主动过滤）

---

## 2. HID ReportDescriptor 逐字节解码

Interface 00 与 Interface 01 共享完全一致的原始 USB HID Report Descriptor：

```text
05 01 09 05 a1 01 15 00 25 01 35 00 45 01 75 01 95 0f 05 09 19 01 29 0f 81 02
95 01 81 01 05 01 25 07 46 3b 01 75 04 95 01 65 14 09 39 81 42 65 00 95 01 81
01 26 ff 00 46 ff 00 09 30 09 31 09 32 09 35 75 08 95 04 81 02 05 02 15 00 26
ff 00 09 c5 09 c4 95 02 75 08 81 02 05 08 09 43 15 00 26 ff 00 35 00 46 ff 00
75 08 95 01 91 82 09 44 91 82 09 45 91 82 09 46 91 82 c0
```

### 输入报文结构（Input Report，9 字节，`ReportID = 0`）

| 字节索引 | 位范围 | HID Usage | 语义含义 | 取值范围 / 说明 |
| --- | --- | --- | --- | --- |
| `Byte 0` | `bit 0..7` | `0x09 / 0x01..0x08` | 按键 `BTN 1` – `BTN 8` | `1` = 按下，`0` = 释放 |
| `Byte 1` | `bit 0..6` | `0x09 / 0x09..0x0F` | 按键 `BTN 9` – `BTN 15` | `1` = 按下，`0` = 释放 |
| `Byte 1` | `bit 7` | Padding | 填充位 | 恒为 `0` |
| `Byte 2` | `bit 0..3` | `0x01 / 0x39` (Hat Switch) | 十字方向键（D-Pad） | `0`=N, `1`=NE, `2`=E, `3`=SE, `4`=S, `5`=SW, `6`=W, `7`=NW, `8..15`（空闲为 `0x0F`）= 居中释放 |
| `Byte 2` | `bit 4..7` | Padding | 填充位 | 恒为 `0` |
| `Byte 3` | `8 bit` | `0x01 / 0x30` (X) | 左摇杆 X 轴 (`LX`) | `0..255`，中位 `0x80`（128） |
| `Byte 4` | `8 bit` | `0x01 / 0x31` (Y) | 左摇杆 Y 轴 (`LY`) | `0..255`，中位 `0x80`（向上为 `0x00`） |
| `Byte 5` | `8 bit` | `0x01 / 0x32` (Z) | 右摇杆 X 轴 (`RX`) | `0..255`，中位 `0x80` |
| `Byte 6` | `8 bit` | `0x01 / 0x35` (Rz) | 右摇杆 Y 轴 (`RY`) | `0..255`，中位 `0x80` |
| `Byte 7` | `8 bit` | `0x02 / 0xC5` (Brake) | 左线性扳机 (`LT`) | `0..255`，释放为 `0x00` |
| `Byte 8` | `8 bit` | `0x02 / 0xC4` (Accelerator) | 右线性扳机 (`RT`) | `0..255`，释放为 `0x00` |

**实测抓包样例**：
- 空闲居中：`00 00 0F 80 80 80 80 00 00`
- 按下 `BTN 8`：`80 00 0F 80 80 80 80 00 00`
- 按下 `BTN 9`：`00 01 0F 80 80 80 80 00 00`
- 按下 `BTN 10`：`00 02 0F 80 80 80 80 00 00`

### 输出报文结构（Output Report，4 字节，`ReportID = 0`）
- `UsagePage = 0x08`（LED / Physical Interface），Usages `0x43..0x46`，4 个无符号字节（`0..255`），可用于控制手柄振动或指示灯。

---

## 3. macOS 与 Linux 驱动架构对比

| 维度 | macOS (`drivers/macos/`) | Linux / RK3588 (`drivers/linux_rk3588/`) |
| --- | --- | --- |
| 系统底层 API | `IOKit.framework` (`IOHIDManager`) + `CoreFoundation` | Linux `hidraw` (`/dev/hidraw*`) + `select.poll()` |
| 依赖项 | 零外部依赖（Python 内置 `ctypes`） | 零外部依赖（Python 标准库 `os` / `select`） |
| 设备发现与过滤 | `IOHIDManagerSetDeviceMatching` 按 `VID/PID` + `PrimaryUsagePage=1, PrimaryUsage=5` 过滤 | 遍历 `/sys/class/hidraw/hidraw*/device/uevent` 匹配 `000020BC:00005500` 并跳过 `bInterfaceNumber=02` |
| 报文读取 | `IOHIDDeviceRegisterInputReportCallback` + `CFRunLoopRunInMode` | 非阻塞 `os.open(O_NONBLOCK)` + `poll()` + 循环排空取最新 9 字节帧 |
| 输出报告差异 | `IOHIDDeviceSetReport(..., reportID=0, buf, 4)` | `os.write(fd, b"\x00" + payload)`（Linux `hidraw` 要求首字节带 ReportID `0x00`） |
| 上层协议解析 | **100% 共享同一套 9 字节解析逻辑** | **100% 共享同一套 9 字节解析逻辑** |
| 适用场景 | 开发机调试、按键标定、Web 实时看板 | 嵌入式控制器（RK3588/AGV/AMR）实车运行、支持热插拔与安全急停 |
