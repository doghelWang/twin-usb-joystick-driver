# RK3588 Linux 控制器移植方案与部署指南

## 1. 移植可行性实测评估

基于 RK3588 NVR DEMO 板（`Linux 5.10.110 aarch64`）实测结果，**软件层面 100% 具备移植条件，无需重新编译内核**：

| 检查项 | 实测结论 | 说明 |
| --- | --- | --- |
| USB Host 控制器 | 3 路 USB3 DWC3（`fc000000`/`fc400000`/`fcd00000`）均为 `host` 模式，另有 2 路 USB2 EHCI/OHCI | 总线已就绪，接对 USB Host 接口即可正常枚举 |
| 内核 HID 支持 | `CONFIG_USB_HID=y`、`CONFIG_HID_GENERIC=y`、`CONFIG_HIDRAW=y`、`CONFIG_INPUT_EVDEV=y` | 插入即自动生成 `/dev/hidraw*` 设备节点 |
| `joydev` 支持 | `# CONFIG_INPUT_JOYDEV is not set` | 系统无 `/dev/input/js*`，采用 `hidraw` 直读方案恰好避开该限制 |
| 运行时环境 | 预装 `/usr/bin/python3`（Python 3.10.0），无板载 `gcc`/`g++` | 零依赖 Python 驱动可直接拷贝运行；若需 C++ 版本可用 `aarch64-linux-gnu-g++` 交叉编译 |
| 设备与初始化管理 | 支持 `/sbin/udevadm` + `/etc/udev/rules.d/`；`PID 1` 为 SysV/BusyBox `init`（无 `systemd`） | 使用 `udev` 固定设备路径，使用 `/etc/init.d/` 或守护脚本开机自启 |

---

## 2. 硬件接线注意事项（常见问题排查）

实测中若插入 USB Hub 后 `lsusb` 与 `dmesg` 均无任何新设备日志，重点检查以下三点：

1. **避免误插调试串口（Debug UART）Type-C 口**：
   - 开发板/控制器上平时用于连接 PC 查看串口日志的 Type-C 口，硬件上通常直连板载 USB 转串口芯片（CH340/CP2102），属于 **USB Device 口**，物理上**未连接到 RK3588 USB Host 控制器**，无论是否外接供电都不会枚举外设。
   - 请务必接入明确标有 **USB / USB2.0 / USB3.0 / HOST / OTG** 的接口（优先直插 USB-A 母口）。
2. **无源 Type-C Hub 供电**：
   - 部分板载 Type-C 口未开启 5V VBUS 对外供电或限流较低，优先将 2.4G 接收器直接插到 USB-A 口，或为 Hub 接入外部 5V 电源。
3. **验证枚举成功**：
   ```bash
   lsusb | grep 20bc:5500
   ls -la /dev/hidraw*
   grep -H . /sys/class/hidraw/hidraw*/device/uevent
   ```

---

## 3. 软件分层架构与实车安全机制

`drivers/linux_rk3588/rk3588_joystick_driver.py` 采用 4 层解耦设计：

```text
/dev/amr_joystick_0 (udev 固定软链)
        │
        ▼
[1. LinuxHidrawJoystickDriver]   非阻塞 poll() + 排空取最新帧 + 热插拔 500ms 自动重连
        │
        ▼
[2. parse_input_report()]        9 字节协议解码（与 macOS 驱动 100% 同源）
        │
        ▼
[3. SafetyTeleopMapper]          Deadman 使能 + 300ms Watchdog + E-Stop + 曲线 + 加速度斜坡
        │
        ▼
[4. 输出适配层]                   控制台 / UDP / TCP / Unix Socket / ROS 2 /cmd_vel
```

### 工业 AMR 必备安全设计
- **Watchdog 超时保护（默认 `300 ms`）**：2.4G 无线手柄关机或超出通信距离时，USB 接收器仍在总线上，`/dev/hidraw*` 不会消失，但报文停止更新。驱动通过 `now - state.timestamp > watchdog_s` 判定失联，强制输出 `(0.0, 0.0)`。
- **Deadman 使能键**：配置 `--deadman <BTN>` 后，必须长按该键才允许下发非零速度；松手瞬间速度归零。
- **软件急停键**：配置 `--estop <BTN>` 后，触发即强制停机。
- **平滑曲线与加速度斜坡**：摇杆输出经 $0.3|x| + 0.7x^2$ 整形提升低速微调精度，并限制每周期速度变化率防止底盘猛冲。

---

## 4. 部署与验证步骤

### Step 1：安装 `udev` 规则
```bash
scp udev/99-amr-joystick.rules root@<RK3588_IP>:/etc/udev/rules.d/
ssh root@<RK3588_IP> "udevadm control --reload-rules && udevadm trigger"
```
插上手柄接收器后确认生成：
```bash
ls -la /dev/amr_joystick_0
```

### Step 2：部署驱动并运行自测
```bash
scp drivers/linux_rk3588/rk3588_joystick_driver.py root@<RK3588_IP>:/opt/amr_joystick_driver.py
```
在 RK3588 上执行：
```bash
# 1. 离线自测（无需插硬件，验证协议解码与安全状态机）
python3 /opt/amr_joystick_driver.py --self-test

# 2. 查看自动发现的 hidraw 设备
python3 /opt/amr_joystick_driver.py --list

# 3. 实机联调（示例：BTN 5 为 Deadman 使能键，BTN 10 为急停键）
python3 /opt/amr_joystick_driver.py --device /dev/amr_joystick_0 --deadman 5 --estop 10 --raw --twist
```

### Step 3：安全测试（架空车轮）
1. 不按 Deadman 推摇杆 → 确认输出恒为 `vx=+0.00, wz=+0.00 (WAIT_DEADMAN)`；
2. 按住 Deadman 推摇杆后直接拔掉接收器或关闭手柄电源 → 确认 `300 ms` 内进入 `WATCHDOG_TIMEOUT` / `DISCONNECTED` 并归零。

### Step 4：SysV `init` 守护启动（适用于无 `systemd` 的嵌入式固件）
可在启动脚本中拉起轻量守护循环：
```sh
#!/bin/sh
while true; do
    /usr/bin/python3 /opt/amr_joystick_driver.py --device /dev/amr_joystick_0 --deadman 5 --estop 10 --twist >> /var/log/amr_joystick.log 2>&1
    sleep 1
done
```
