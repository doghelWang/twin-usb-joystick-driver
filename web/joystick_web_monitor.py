#!/usr/bin/env python3
"""
Real-time Web Monitor for Twin USB Joystick (0x20BC:0x5500) on macOS.

Zero external dependencies:
- Uses drivers/macos/twin_usb_joystick_driver.py (macOS IOKit IOHIDManager)
- Serves a single-page interactive HTML dashboard over HTTP + Server-Sent Events (SSE)

Usage:
    python3 web/joystick_web_monitor.py --port 8765
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List

# Allow running directly as `python3 web/joystick_web_monitor.py`
_MACOS_DRIVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "drivers", "macos"))
if _MACOS_DRIVER_DIR not in sys.path:
    sys.path.insert(0, _MACOS_DRIVER_DIR)

from twin_usb_joystick_driver import GamepadState, TwinUSBJoystickDriver  # noqa: E402


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Twin USB Joystick 实时按键解析器</title>
  <style>
    :root {
      --bg: #0b0f17;
      --panel: #131a26;
      --panel-2: #192233;
      --border: #263248;
      --text: #e6edf7;
      --muted: #8b9bb4;
      --accent: #38bdf8;
      --accent-glow: rgba(56, 189, 248, 0.35);
      --green: #22c55e;
      --amber: #f59e0b;
      --rose: #f43f5e;
      --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Segoe UI", sans-serif;
      background: radial-gradient(circle at top right, #162238 0%, var(--bg) 55%);
      color: var(--text);
      min-height: 100vh;
      padding: 20px;
    }
    .container {
      max-width: 1240px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 16px;
    }
    header {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 14px 20px;
    }
    .title-group h1 {
      margin: 0;
      font-size: 18px;
      font-weight: 700;
      letter-spacing: 0.2px;
      display: flex;
      align-items: center;
      gap: 10px;
    }
    .title-group .sub {
      margin-top: 4px;
      font-size: 12px;
      color: var(--muted);
      font-family: var(--mono);
    }
    .status-bar {
      display: flex;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
    }
    .pill {
      display: inline-flex;
      align-items: center;
      gap: 7px;
      padding: 6px 12px;
      border-radius: 999px;
      background: var(--panel-2);
      border: 1px solid var(--border);
      font-size: 12px;
      font-family: var(--mono);
    }
    .dot {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: var(--rose);
      box-shadow: 0 0 8px var(--rose);
    }
    .dot.ok {
      background: var(--green);
      box-shadow: 0 0 8px var(--green);
    }
    .pad-tabs {
      display: inline-flex;
      background: var(--panel-2);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 3px;
      gap: 4px;
    }
    .pad-tab {
      border: none;
      background: transparent;
      color: var(--muted);
      padding: 6px 12px;
      border-radius: 7px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s;
    }
    .pad-tab.active {
      background: var(--accent);
      color: #06131f;
    }

    /* Highlight Banner */
    .hero-banner {
      background: linear-gradient(135deg, rgba(56, 189, 248, 0.12), rgba(34, 197, 94, 0.08));
      border: 1px solid rgba(56, 189, 248, 0.35);
      border-radius: 14px;
      padding: 16px 20px;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
    }
    .hero-left .label {
      font-size: 12px;
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.8px;
    }
    .hero-active {
      margin-top: 6px;
      font-size: 26px;
      font-weight: 800;
      font-family: var(--mono);
      color: #fff;
      min-height: 34px;
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
    }
    .active-tag {
      background: var(--accent);
      color: #06131f;
      padding: 4px 12px;
      border-radius: 8px;
      font-size: 18px;
      font-weight: 800;
      box-shadow: 0 0 16px var(--accent-glow);
    }
    .active-tag.hat {
      background: var(--amber);
      color: #1f1302;
      box-shadow: 0 0 16px rgba(245, 158, 11, 0.35);
    }
    .active-tag.idle {
      background: var(--panel-2);
      color: var(--muted);
      font-size: 15px;
      font-weight: 500;
      box-shadow: none;
      border: 1px dashed var(--border);
    }
    .hero-right {
      display: flex;
      gap: 14px;
      font-family: var(--mono);
      font-size: 13px;
    }
    .metric-box {
      background: rgba(11, 15, 23, 0.65);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 8px 14px;
      min-width: 130px;
    }
    .metric-box .k { color: var(--muted); font-size: 11px; }
    .metric-box .v { font-size: 16px; font-weight: 700; margin-top: 2px; color: var(--accent); }

    /* Main Grid */
    .grid {
      display: grid;
      grid-template-columns: 1.15fr 1fr;
      gap: 16px;
    }
    @media (max-width: 960px) {
      .grid { grid-template-columns: 1fr; }
    }
    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 16px 18px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .card-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      font-size: 13px;
      font-weight: 700;
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.6px;
    }

    /* Buttons Grid */
    .btn-grid {
      display: grid;
      grid-template-columns: repeat(5, 1fr);
      gap: 10px;
    }
    .joy-btn {
      background: var(--panel-2);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 12px 8px;
      text-align: center;
      transition: transform 0.06s, background 0.06s, box-shadow 0.06s;
      user-select: none;
    }
    .joy-btn .num {
      font-family: var(--mono);
      font-size: 16px;
      font-weight: 800;
    }
    .joy-btn .bit {
      font-family: var(--mono);
      font-size: 10px;
      color: var(--muted);
      margin-top: 3px;
    }
    .joy-btn.pressed {
      background: var(--accent);
      color: #06131f;
      border-color: #7dd3fc;
      transform: scale(0.95);
      box-shadow: 0 0 18px var(--accent-glow);
    }
    .joy-btn.pressed .bit {
      color: #082f49;
    }

    /* Sticks & Hat */
    .axes-row {
      display: grid;
      grid-template-columns: 1fr 1fr 1fr;
      gap: 14px;
      align-items: center;
    }
    @media (max-width: 640px) {
      .axes-row { grid-template-columns: 1fr; }
    }
    .stick-box {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 8px;
      background: var(--panel-2);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 12px;
    }
    .stick-title {
      font-size: 12px;
      font-weight: 600;
      color: var(--muted);
    }
    .radar {
      position: relative;
      width: 132px;
      height: 132px;
      border-radius: 50%;
      background: radial-gradient(circle, #0e1624 0%, #090d14 100%);
      border: 1px solid #2e3d59;
    }
    .radar::before, .radar::after {
      content: "";
      position: absolute;
      background: rgba(139, 155, 180, 0.18);
    }
    .radar::before { left: 50%; top: 0; width: 1px; height: 100%; }
    .radar::after { top: 50%; left: 0; height: 1px; width: 100%; }
    .radar-dot {
      position: absolute;
      width: 16px;
      height: 16px;
      border-radius: 50%;
      background: var(--accent);
      box-shadow: 0 0 12px var(--accent);
      left: 50%;
      top: 50%;
      transform: translate(-50%, -50%);
      transition: left 0.03s linear, top 0.03s linear;
    }
    .stick-readout {
      font-family: var(--mono);
      font-size: 11px;
      color: var(--text);
      text-align: center;
      line-height: 1.45;
    }

    /* Hat 3x3 compass */
    .hat-grid {
      display: grid;
      grid-template-columns: repeat(3, 38px);
      grid-template-rows: repeat(3, 38px);
      gap: 5px;
    }
    .hat-cell {
      display: flex;
      align-items: center;
      justify-content: center;
      border-radius: 8px;
      background: #0d131f;
      border: 1px solid var(--border);
      font-family: var(--mono);
      font-size: 11px;
      color: var(--muted);
      font-weight: 700;
    }
    .hat-cell.active {
      background: var(--amber);
      color: #1f1302;
      border-color: #fcd34d;
      box-shadow: 0 0 12px rgba(245, 158, 11, 0.45);
    }

    /* Triggers */
    .triggers-row {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 12px;
    }
    .trigger-box {
      background: var(--panel-2);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 10px 12px;
    }
    .trigger-top {
      display: flex;
      justify-content: space-between;
      font-family: var(--mono);
      font-size: 12px;
      margin-bottom: 6px;
    }
    .bar-bg {
      height: 10px;
      border-radius: 999px;
      background: #0b0f17;
      overflow: hidden;
      border: 1px solid var(--border);
    }
    .bar-fill {
      height: 100%;
      width: 0%;
      background: linear-gradient(90deg, var(--accent), var(--green));
      transition: width 0.04s linear;
    }

    /* Raw Bytes */
    .raw-bytes {
      display: grid;
      grid-template-columns: repeat(9, 1fr);
      gap: 6px;
    }
    .byte-cell {
      background: var(--panel-2);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 8px 4px;
      text-align: center;
      font-family: var(--mono);
      transition: border-color 0.15s, background 0.15s;
    }
    .byte-cell.changed {
      border-color: var(--accent);
      background: rgba(56, 189, 248, 0.16);
    }
    .byte-cell .idx { font-size: 10px; color: var(--muted); }
    .byte-cell .hex { font-size: 15px; font-weight: 800; margin: 2px 0; }
    .byte-cell .desc { font-size: 9px; color: var(--muted); }

    /* Event Log */
    .log-controls {
      display: flex;
      gap: 8px;
    }
    .small-btn {
      background: var(--panel-2);
      border: 1px solid var(--border);
      color: var(--text);
      border-radius: 8px;
      padding: 4px 10px;
      font-size: 12px;
      cursor: pointer;
    }
    .small-btn:hover { border-color: var(--accent); }
    .log-list {
      background: #090d14;
      border: 1px solid var(--border);
      border-radius: 10px;
      height: 360px;
      overflow-y: auto;
      padding: 10px;
      font-family: var(--mono);
      font-size: 12px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .log-item {
      display: grid;
      grid-template-columns: 74px 52px 1fr auto;
      gap: 8px;
      padding: 6px 8px;
      border-radius: 6px;
      background: rgba(25, 34, 51, 0.55);
      border-left: 3px solid var(--accent);
      align-items: center;
    }
    .log-item.release { border-left-color: #475569; opacity: 0.78; }
    .log-item.hat { border-left-color: var(--amber); }
    .log-item.axis { border-left-color: var(--green); }
    .log-time { color: var(--muted); }
    .log-pad { color: var(--accent); font-weight: 700; }
    .log-msg { color: var(--text); }
    .log-raw { color: var(--muted); font-size: 11px; }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div class="title-group">
        <h1>Twin USB Joystick 实时按键解析器</h1>
        <div class="sub" id="device-meta">VID 0x20BC · PID 0x5500 · macOS Native IOKit HID</div>
      </div>
      <div class="status-bar">
        <div class="pad-tabs" id="pad-tabs">
          <button class="pad-tab active" data-pad="0">Pad 0</button>
          <button class="pad-tab" data-pad="1">Pad 1</button>
        </div>
        <div class="pill"><span class="dot" id="conn-dot"></span><span id="conn-text">连接中...</span></div>
        <div class="pill">报文: <span id="pkt-count">0</span></div>
      </div>
    </header>

    <section class="hero-banner">
      <div class="hero-left">
        <div class="label">当前按下 / 实时解析</div>
        <div class="hero-active" id="hero-active">
          <span class="active-tag idle">等待按键或摇杆输入...</span>
        </div>
      </div>
      <div class="hero-right">
        <div class="metric-box">
          <div class="k">线速度 (linear_x)</div>
          <div class="v" id="twist-vx">+0.00</div>
        </div>
        <div class="metric-box">
          <div class="k">角速度 (angular_z)</div>
          <div class="v" id="twist-wz">+0.00</div>
        </div>
      </div>
    </section>

    <div class="grid">
      <!-- Left column: Buttons + Axes -->
      <div style="display:flex; flex-direction:column; gap:16px;">
        <section class="card">
          <div class="card-header">
            <span>数字按键 (Buttons 1 – 15)</span>
            <span id="btn-mask" style="font-family:var(--mono);">MASK: 0x0000</span>
          </div>
          <div class="btn-grid" id="btn-grid"></div>
        </section>

        <section class="card">
          <div class="card-header">
            <span>双摇杆 & 十字方向键 (Hat Switch)</span>
            <span style="font-family:var(--mono); font-size:11px;">Deadzone 5%</span>
          </div>
          <div class="axes-row">
            <div class="stick-box">
              <div class="stick-title">左摇杆 (LS)</div>
              <div class="radar"><div class="radar-dot" id="ls-dot"></div></div>
              <div class="stick-readout" id="ls-text">X:+0.00 Y:+0.00<br/>RAW: 128, 128</div>
            </div>
            <div class="stick-box">
              <div class="stick-title">十字键 (HAT)</div>
              <div class="hat-grid" id="hat-grid">
                <div class="hat-cell" data-hat="NW">NW</div>
                <div class="hat-cell" data-hat="N">N</div>
                <div class="hat-cell" data-hat="NE">NE</div>
                <div class="hat-cell" data-hat="W">W</div>
                <div class="hat-cell active" data-hat="CENTER">●</div>
                <div class="hat-cell" data-hat="E">E</div>
                <div class="hat-cell" data-hat="SW">SW</div>
                <div class="hat-cell" data-hat="S">S</div>
                <div class="hat-cell" data-hat="SE">SE</div>
              </div>
              <div class="stick-readout" id="hat-text">CENTER (0x0F)</div>
            </div>
            <div class="stick-box">
              <div class="stick-title">右摇杆 (RS)</div>
              <div class="radar"><div class="radar-dot" id="rs-dot"></div></div>
              <div class="stick-readout" id="rs-text">X:+0.00 Y:+0.00<br/>RAW: 128, 128</div>
            </div>
          </div>

          <div class="triggers-row">
            <div class="trigger-box">
              <div class="trigger-top"><span>左扳机 LT (Brake)</span><span id="lt-val">0.00 (0)</span></div>
              <div class="bar-bg"><div class="bar-fill" id="lt-bar"></div></div>
            </div>
            <div class="trigger-box">
              <div class="trigger-top"><span>右扳机 RT (Accel)</span><span id="rt-val">0.00 (0)</span></div>
              <div class="bar-bg"><div class="bar-fill" id="rt-bar"></div></div>
            </div>
          </div>
        </section>
      </div>

      <!-- Right column: Raw Bytes + Event Stream -->
      <div style="display:flex; flex-direction:column; gap:16px;">
        <section class="card">
          <div class="card-header">
            <span>原始 9 字节 HID 报文解析</span>
            <span style="font-family:var(--mono); font-size:11px;">ReportID=0</span>
          </div>
          <div class="raw-bytes" id="raw-bytes"></div>
        </section>

        <section class="card" style="flex:1;">
          <div class="card-header">
            <span>实时按键 / 摇杆事件流</span>
            <div class="log-controls">
              <button class="small-btn" id="btn-pause">暂停</button>
              <button class="small-btn" id="btn-clear">清空</button>
            </div>
          </div>
          <div class="log-list" id="log-list">
            <div style="color:var(--muted); padding:10px;">按下手柄任意按键或推动摇杆，这里会实时记录解析结果...</div>
          </div>
        </section>
      </div>
    </div>
  </div>

  <script>
    const BYTE_DESCS = ["BTN 1-8", "BTN 9-15", "HAT", "LX", "LY", "RX", "RY", "LT", "RT"];
    let selectedPad = 0;
    let paused = false;
    let padStates = {};
    let prevRawByPad = {};
    let totalPackets = 0;
    let firstLog = true;

    // Build 15 button tiles
    const btnGrid = document.getElementById("btn-grid");
    for (let i = 1; i <= 15; i++) {
      const byteIdx = i <= 8 ? 0 : 1;
      const bitIdx = i <= 8 ? i - 1 : i - 9;
      const el = document.createElement("div");
      el.className = "joy-btn";
      el.id = `joy-btn-${i}`;
      el.innerHTML = `<div class="num">BTN ${i}</div><div class="bit">B${byteIdx}.bit${bitIdx}</div>`;
      btnGrid.appendChild(el);
    }

    // Build 9 raw byte tiles
    const rawBytesEl = document.getElementById("raw-bytes");
    for (let i = 0; i < 9; i++) {
      const el = document.createElement("div");
      el.className = "byte-cell";
      el.id = `byte-cell-${i}`;
      el.innerHTML = `<div class="idx">B${i}</div><div class="hex" id="byte-hex-${i}">--</div><div class="desc">${BYTE_DESCS[i]}</div>`;
      rawBytesEl.appendChild(el);
    }

    // Pad switcher
    document.querySelectorAll(".pad-tab").forEach(btn => {
      btn.addEventListener("click", () => {
        selectedPad = Number(btn.dataset.pad);
        document.querySelectorAll(".pad-tab").forEach(b => b.classList.toggle("active", b === btn));
        if (padStates[selectedPad]) renderState(padStates[selectedPad], null);
      });
    });

    document.getElementById("btn-clear").addEventListener("click", () => {
      document.getElementById("log-list").innerHTML = "";
      firstLog = false;
    });
    document.getElementById("btn-pause").addEventListener("click", (e) => {
      paused = !paused;
      e.target.textContent = paused ? "继续" : "暂停";
    });

    function fmtSign(n) {
      return (n >= 0 ? "+" : "") + n.toFixed(2);
    }

    function fmtTime(ts) {
      const d = new Date(ts * 1000);
      return d.toTimeString().slice(0, 8) + "." + String(d.getMilliseconds()).padStart(3, "0");
    }

    function appendLog(padIdx, type, message, rawHex, ts) {
      if (paused) return;
      const list = document.getElementById("log-list");
      if (firstLog) {
        list.innerHTML = "";
        firstLog = false;
      }
      const row = document.createElement("div");
      row.className = `log-item ${type}`;
      row.innerHTML = `
        <span class="log-time">${fmtTime(ts)}</span>
        <span class="log-pad">Pad ${padIdx}</span>
        <span class="log-msg">${message}</span>
        <span class="log-raw">${rawHex}</span>
      `;
      list.prepend(row);
      while (list.children.length > 120) {
        list.removeChild(list.lastChild);
      }
    }

    function renderState(s, prev) {
      // Hero active tags
      const hero = document.getElementById("hero-active");
      const tags = [];
      for (const b of s.buttons) {
        tags.push(`<span class="active-tag">BTN ${b}</span>`);
      }
      if (s.hat_name !== "CENTER") {
        tags.push(`<span class="active-tag hat">HAT ${s.hat_name}</span>`);
      }
      if (Math.abs(s.lx) > 0 || Math.abs(s.ly) > 0) {
        tags.push(`<span class="active-tag" style="background:#22c55e;">LS (${fmtSign(s.lx)}, ${fmtSign(s.ly)})</span>`);
      }
      if (Math.abs(s.rx) > 0 || Math.abs(s.ry) > 0) {
        tags.push(`<span class="active-tag" style="background:#22c55e;">RS (${fmtSign(s.rx)}, ${fmtSign(s.ry)})</span>`);
      }
      if (s.lt > 0.02) tags.push(`<span class="active-tag" style="background:#a855f7;color:#fff;">LT ${(s.lt*100).toFixed(0)}%</span>`);
      if (s.rt > 0.02) tags.push(`<span class="active-tag" style="background:#a855f7;color:#fff;">RT ${(s.rt*100).toFixed(0)}%</span>`);

      hero.innerHTML = tags.length ? tags.join("") : `<span class="active-tag idle">空闲中（所有按键已释放，摇杆居中）</span>`;

      // Twist
      document.getElementById("twist-vx").textContent = fmtSign(s.twist_vx);
      document.getElementById("twist-wz").textContent = fmtSign(s.twist_wz);

      // Buttons
      document.getElementById("btn-mask").textContent = `MASK: 0x${s.buttons_mask.toString(16).toUpperCase().padStart(4, "0")}`;
      const pressedSet = new Set(s.buttons);
      for (let i = 1; i <= 15; i++) {
        document.getElementById(`joy-btn-${i}`).classList.toggle("pressed", pressedSet.has(i));
      }

      // Sticks (map [-1, 1] to [12%, 88%], note CSS top is inverted vs +Y up)
      const lsDot = document.getElementById("ls-dot");
      lsDot.style.left = `${50 + s.lx * 38}%`;
      lsDot.style.top = `${50 - s.ly * 38}%`;
      document.getElementById("ls-text").innerHTML = `X:${fmtSign(s.lx)} Y:${fmtSign(s.ly)}<br/>RAW: ${s.lx_raw}, ${s.ly_raw}`;

      const rsDot = document.getElementById("rs-dot");
      rsDot.style.left = `${50 + s.rx * 38}%`;
      rsDot.style.top = `${50 - s.ry * 38}%`;
      document.getElementById("rs-text").innerHTML = `X:${fmtSign(s.rx)} Y:${fmtSign(s.ry)}<br/>RAW: ${s.rx_raw}, ${s.ry_raw}`;

      // Hat
      document.querySelectorAll(".hat-cell").forEach(c => {
        c.classList.toggle("active", c.dataset.hat === s.hat_name);
      });
      document.getElementById("hat-text").textContent = `${s.hat_name} (0x${s.hat_raw.toString(16).toUpperCase().padStart(2, "0")})`;

      // Triggers
      document.getElementById("lt-val").textContent = `${s.lt.toFixed(2)} (${s.lt_raw})`;
      document.getElementById("lt-bar").style.width = `${s.lt * 100}%`;
      document.getElementById("rt-val").textContent = `${s.rt.toFixed(2)} (${s.rt_raw})`;
      document.getElementById("rt-bar").style.width = `${s.rt * 100}%`;

      // Raw bytes
      const prevBytes = prev ? prev.raw_bytes : null;
      for (let i = 0; i < 9; i++) {
        const val = s.raw_bytes[i];
        document.getElementById(`byte-hex-${i}`).textContent = val.toString(16).toUpperCase().padStart(2, "0");
        const changed = prevBytes && prevBytes[i] !== val;
        document.getElementById(`byte-cell-${i}`).classList.toggle("changed", Boolean(changed));
      }
    }

    function handleStateEvent(s) {
      totalPackets = s.total_packets || (totalPackets + 1);
      document.getElementById("pkt-count").textContent = totalPackets;

      const prev = padStates[s.pad_index];
      padStates[s.pad_index] = s;

      // Auto-switch view to whichever pad had input if user pressed something on it
      if (prev && prev.raw_hex !== s.raw_hex) {
        const prevBtns = new Set(prev.buttons);
        const curBtns = new Set(s.buttons);
        for (const b of curBtns) {
          if (!prevBtns.has(b)) appendLog(s.pad_index, "press", `按下 BTN ${b}`, s.raw_hex, s.timestamp);
        }
        for (const b of prevBtns) {
          if (!curBtns.has(b)) appendLog(s.pad_index, "release", `释放 BTN ${b}`, s.raw_hex, s.timestamp);
        }
        if (prev.hat_name !== s.hat_name) {
          appendLog(s.pad_index, "hat", `十字键 -> ${s.hat_name}`, s.raw_hex, s.timestamp);
        }
        if (prev.lx !== s.lx || prev.ly !== s.ly) {
          appendLog(s.pad_index, "axis", `左摇杆 LS=(${fmtSign(s.lx)}, ${fmtSign(s.ly)})`, s.raw_hex, s.timestamp);
        }
        if (prev.rx !== s.rx || prev.ry !== s.ry) {
          appendLog(s.pad_index, "axis", `右摇杆 RS=(${fmtSign(s.rx)}, ${fmtSign(s.ry)})`, s.raw_hex, s.timestamp);
        }
        if (Math.abs(prev.lt - s.lt) > 0.03 || Math.abs(prev.rt - s.rt) > 0.03) {
          appendLog(s.pad_index, "axis", `扳机 LT=${s.lt.toFixed(2)} RT=${s.rt.toFixed(2)}`, s.raw_hex, s.timestamp);
        }

        if (s.pad_index !== selectedPad && (s.buttons.length > 0 || s.hat_name !== "CENTER")) {
          selectedPad = s.pad_index;
          document.querySelectorAll(".pad-tab").forEach(b => b.classList.toggle("active", Number(b.dataset.pad) === selectedPad));
        }
      }

      if (s.pad_index === selectedPad) {
        renderState(s, prev);
      }
    }

    function connectSSE() {
      const dot = document.getElementById("conn-dot");
      const text = document.getElementById("conn-text");
      const es = new EventSource("/events");
      es.onopen = () => {
        dot.classList.add("ok");
        text.textContent = "已连接 (实时监听中)";
      };
      es.addEventListener("info", (ev) => {
        const info = JSON.parse(ev.data);
        const count = info.devices.length;
        document.getElementById("device-meta").textContent =
          count > 0
            ? `${info.devices[0].product} · VID 0x${info.devices[0].vendor_id.toString(16).toUpperCase().padStart(4,"0")} · PID 0x${info.devices[0].product_id.toString(16).toUpperCase().padStart(4,"0")} · ${count} 个 GamePad 接口`
            : "未检测到手柄设备";
        if (info.latest) {
          for (const st of Object.values(info.latest)) handleStateEvent(st);
        }
      });
      es.addEventListener("state", (ev) => {
        handleStateEvent(JSON.parse(ev.data));
      });
      es.onerror = () => {
        dot.classList.remove("ok");
        text.textContent = "连接断开，重连中...";
      };
    }

    connectSSE();
  </script>
</body>
</html>
"""


def serialize_state(state: GamepadState, total_packets: int) -> Dict[str, Any]:
    vx, wz = state.to_twist()
    return {
        "pad_index": state.pad_index,
        "timestamp": state.timestamp,
        "raw_hex": state.raw.hex(" ").upper(),
        "raw_bytes": list(state.raw),
        "buttons_mask": state.buttons_mask,
        "buttons": list(state.buttons),
        "hat_raw": state.hat_raw,
        "hat_name": state.hat_name,
        "hat_xy": list(state.hat_xy),
        "lx_raw": state.lx_raw,
        "ly_raw": state.ly_raw,
        "rx_raw": state.rx_raw,
        "ry_raw": state.ry_raw,
        "lt_raw": state.lt_raw,
        "rt_raw": state.rt_raw,
        "lx": round(state.lx, 3),
        "ly": round(state.ly, 3),
        "rx": round(state.rx, 3),
        "ry": round(state.ry, 3),
        "lt": round(state.lt, 3),
        "rt": round(state.rt, 3),
        "twist_vx": vx,
        "twist_wz": wz,
        "total_packets": total_packets,
    }


class JoystickHub:
    """Runs TwinUSBJoystickDriver in a dedicated thread and fans out state changes to SSE clients."""

    def __init__(self, deadzone: float = 0.05) -> None:
        self.deadzone = deadzone
        self._clients_lock = threading.Lock()
        self._clients: List[queue.Queue[str]] = []
        self._latest: Dict[int, Dict[str, Any]] = {}
        self._last_raw: Dict[int, bytes] = {}
        self._devices_info: List[Dict[str, Any]] = []
        self._total_packets = 0
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()
        self._thread = threading.Thread(target=self._run_driver, daemon=True)

    def start(self) -> None:
        self._thread.start()
        self._ready_event.wait(timeout=3.0)

    def stop(self) -> None:
        self._stop_event.set()
        self._thread.join(timeout=2.0)

    def snapshot_info(self) -> Dict[str, Any]:
        with self._clients_lock:
            return {
                "devices": list(self._devices_info),
                "latest": dict(self._latest),
                "total_packets": self._total_packets,
            }

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=128)
        with self._clients_lock:
            self._clients.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._clients_lock:
            if q in self._clients:
                self._clients.remove(q)

    def _broadcast(self, event_name: str, payload: Dict[str, Any]) -> None:
        msg = f"event: {event_name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"
        with self._clients_lock:
            dead: List[queue.Queue[str]] = []
            for q in self._clients:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    try:
                        q.get_nowait()
                        q.put_nowait(msg)
                    except queue.Empty:
                        dead.append(q)
            for q in dead:
                self._clients.remove(q)

    def _run_driver(self) -> None:
        def _serialize_devices(devs) -> List[Dict[str, Any]]:
            return [
                {
                    "pad_index": d.pad_index,
                    "product": d.product,
                    "vendor_id": d.vendor_id,
                    "product_id": d.product_id,
                    "location_id": d.location_id,
                    "max_input_report_size": d.max_input_report_size,
                    "max_output_report_size": d.max_output_report_size,
                }
                for d in devs
            ]

        with TwinUSBJoystickDriver(deadzone=self.deadzone) as drv:
            with self._clients_lock:
                self._devices_info = _serialize_devices(drv.devices)
            self._ready_event.set()

            def on_devices_changed(devs) -> None:
                with self._clients_lock:
                    self._devices_info = _serialize_devices(devs)
                    active_pads = {d.pad_index for d in devs}
                    for k in list(self._latest.keys()):
                        if k not in active_pads:
                            self._latest.pop(k, None)
                    for k in list(self._last_raw.keys()):
                        if k not in active_pads:
                            self._last_raw.pop(k, None)
                print(f"[HOT-PLUG] 当前已连接 {len(devs)} 个 GamePad HID 接口", flush=True)
                self._broadcast("info", self.snapshot_info())

            def on_state(state: GamepadState) -> None:
                self._total_packets += 1
                changed = self._last_raw.get(state.pad_index) != state.raw
                self._last_raw[state.pad_index] = state.raw
                serialized = serialize_state(state, self._total_packets)
                with self._clients_lock:
                    self._latest[state.pad_index] = serialized
                # Push immediately on any change, plus periodic heartbeat every 25 packets
                if changed or (self._total_packets % 25 == 0):
                    self._broadcast("state", serialized)

            drv.register_device_change_callback(on_devices_changed)
            drv.register_callback(on_state)
            while not self._stop_event.is_set():
                drv.poll(timeout=0.02)


def make_handler(hub: JoystickHub):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return  # Keep terminal output clean

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                body = HTML_PAGE.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path == "/api/state":
                body = json.dumps(hub.snapshot_info(), ensure_ascii=False).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path == "/events":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()

                q = hub.subscribe()
                try:
                    info_payload = json.dumps(hub.snapshot_info(), separators=(",", ":"))
                    self.wfile.write(f"event: info\ndata: {info_payload}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    while True:
                        try:
                            msg = q.get(timeout=5.0)
                            self.wfile.write(msg.encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    hub.unsubscribe(q)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="Twin USB Joystick Real-time Web Monitor")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--deadzone", type=float, default=0.05, help="Stick deadzone (default: 0.05)")
    args = parser.parse_args()

    hub = JoystickHub(deadzone=args.deadzone)
    hub.start()
    info = hub.snapshot_info()
    print(f"已绑定 {len(info['devices'])} 个 GamePad HID 接口", flush=True)

    server = ThreadingHTTPServer((args.host, args.port), make_handler(hub))
    url = f"http://{args.host}:{args.port}"
    print(f"手柄实时解析网页已启动: {url}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        hub.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
