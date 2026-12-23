#!/usr/bin/env node

import readline from "node:readline";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { PythonBridge } from "./bridge.mjs";
import { loadCliOptions } from "./cli-options.mjs";
import {
  defaultPythonExecutable,
  expandUserPath,
  normalizeUserConfig,
  saveUserConfig,
  userConfigPath,
} from "./config.mjs";
import {
  characterCount,
  filterSlashCommands,
  moveSlashSelection,
  renderAssistantTurn,
  renderNotice,
  renderPrompt,
  renderSetupWizard,
  renderSlashMenu,
  renderUserTurn,
  renderWelcome,
  sanitizeTerminalText,
  StatusSpinner,
} from "./ui.mjs";

const ROOT_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const MAX_TURN_CHARS = 1_100;

function printHelp() {
  process.stdout.write([
    "RCMB · npm terminal edition",
    "",
    "Usage: npm run ui -- [options]  |  rcmb [options]",
    "",
    "Options:",
    "  --offline          Use RCMB's local-only mode",
    "  --online           Override a saved offline preference for this run",
    "  --setup            Open the terminal setup wizard before starting",
    "  --python <path>    Python executable (default: $AI_AGAIN_PYTHON, $PYTHON, or saved choice)",
    "  --memory <path>    Use a separate local memory directory (supports ~/)",
    "  -h, --help         Show this help",
    "",
  ].join("\n"));
}

function removeLastGrapheme(value) {
  const segments = typeof Intl.Segmenter === "function"
    ? [...new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(value)].map((part) => part.segment)
    : [...value];
  return segments.slice(0, -1).join("");
}

function keyTextIsPrintable(value) {
  return Boolean(value) && !/[\u0000-\u001f\u007f-\u009f]/u.test(value);
}

class RcmbNpmUi {
  constructor(options) {
    this.options = options;
    this.spinner = new StatusSpinner(process.stdout);
    this.bridge = null;
    this.state = "booting";
    this.buffer = "";
    this.history = [];
    this.historyIndex = -1;
    this.requestSequence = 0;
    this.activeRequestId = null;
    this.shutdownRequestId = null;
    this.busyTypedCharacters = 0;
    this.cancelRequested = false;
    this.cancelNoticeTimer = null;
    this.readyOnce = false;
    this.closing = false;
    this.finished = false;
    this.bootError = null;
    this.slashMenuRows = 0;
    this.slashSelection = 0;
    this.slashMenuDismissed = false;
    this.setupWizard = null;
    this.setupRows = 0;
    this.reconfigureAfterExit = false;
    this.nextReadyNotice = "";

    this.onKeypress = this.onKeypress.bind(this);
    this.onResize = this.onResize.bind(this);
    this.onSignal = this.onSignal.bind(this);
  }

  run() {
    if (!process.stdin.isTTY || !process.stdout.isTTY || typeof process.stdin.setRawMode !== "function") {
      process.stderr.write("RCMB npm UI needs an interactive terminal. Use `python main.py --once \"question\"` for non-interactive runs.\n");
      return 2;
    }
    if (Number(process.versions.node.split(".")[0]) < 20) {
      process.stderr.write("RCMB npm UI requires Node.js 20 or newer.\n");
      return 2;
    }

    readline.emitKeypressEvents(process.stdin);
    process.stdin.setRawMode(true);
    process.stdin.resume();
    process.stdin.on("keypress", this.onKeypress);
    process.stdout.on("resize", this.onResize);
    process.on("SIGINT", this.onSignal);
    process.on("SIGTERM", this.onSignal);

    return new Promise((resolve) => {
      this.resolveExit = resolve;
      if (this.options.configWarning) {
        process.stdout.write(`${renderNotice(this.options.configWarning, "warning")}\n`);
      }
      if (this.options.openSetup) {
        this.beginSetupWizard(true);
      } else {
        this.startCore();
      }
    });
  }

  startCore(message = "กำลังเริ่ม Python core…") {
    this.state = "booting";
    this.spinner.start(message);
    this.launchBridge();
  }

  launchBridge() {
    this.state = "booting";
    const bridge = new PythonBridge({
      rootDir: ROOT_DIR,
      python: this.options.python,
      offline: this.options.offline,
      memoryDir: this.options.memoryDir,
    });
    this.bridge = bridge;
    bridge.on("message", (frame) => this.onBackendFrame(bridge, frame));
    bridge.on("exit", (details) => this.onBackendExit(bridge, details));
    bridge.on("spawnError", (error) => this.onBackendError(bridge, error));
    bridge.on("interruptError", (error) => {
      if (this.state === "cancelling") {
        this.spinner.update(`ส่งสัญญาณหยุดไม่ได้ (${sanitizeTerminalText(error?.message || error)}) · กำลังรอผล`);
      }
    });
    bridge.on("protocolNoise", (line) => {
      if (this.state === "booting") this.bootError = `Unexpected Python output: ${line.slice(0, 240)}`;
    });
    try {
      bridge.start();
    } catch (error) {
      this.onBackendError(bridge, error);
    }
  }

  onBackendFrame(bridge, frame) {
    if (bridge !== this.bridge || this.finished) return;
    if (frame.type === "ready") {
      this.spinner.stop();
      this.state = "ready";
      if (!this.readyOnce) {
        process.stdout.write(renderWelcome({ width: this.width(), connected: true, offline: this.options.offline }));
        this.readyOnce = true;
      } else {
        const notice = this.nextReadyNotice || "ยกเลิกงานแล้ว · local session พร้อมรับคำถามใหม่";
        this.nextReadyNotice = "";
        process.stdout.write(`\n${renderNotice(notice, "warning")}\n`);
      }
      this.drawPrompt();
      return;
    }

    if (frame.type === "busy") {
      if (frame.id === this.activeRequestId && this.state !== "cancelling") {
        this.state = "busy";
        this.spinner.start("กำลังประมวลผล · ปิดรับข้อความปกติ · q หยุด");
      }
      return;
    }

    if (frame.type === "cancelled") {
      if (frame.id !== this.activeRequestId) return;
      this.clearCancelTimer();
      this.spinner.stop();
      this.activeRequestId = null;
      this.cancelRequested = false;
      this.busyTypedCharacters = 0;
      this.state = "ready";
      const detail = frame.save_error
        ? `งานถูกยกเลิก แต่บันทึกมีปัญหา (${sanitizeTerminalText(frame.save_error)})`
        : "หยุดงานแล้ว · session ในเครื่องยังทำงานต่อ";
      process.stdout.write(`\n${renderNotice(detail, frame.save_error ? "error" : "warning")}\n`);
      this.drawPrompt();
      return;
    }

    if (frame.type === "response") {
      const isShutdownReply = frame.id === this.shutdownRequestId;
      if (!isShutdownReply && frame.id !== this.activeRequestId) return;
      this.clearCancelTimer();
      this.spinner.stop();
      if (isShutdownReply) {
        if (frame.text && !this.reconfigureAfterExit) {
          process.stdout.write(`${renderAssistantTurn(frame.text, this.width())}\n`);
        }
        this.state = "closing";
        this.closing = true;
        return;
      }

      this.activeRequestId = null;
      this.cancelRequested = false;
      this.busyTypedCharacters = 0;
      if (frame.text) process.stdout.write(`${renderAssistantTurn(frame.text, this.width())}\n`);
      if (frame.should_exit) {
        this.state = "closing";
        this.closing = true;
        this.spinner.start("กำลังบันทึก session ในเครื่อง…");
      } else {
        this.state = "ready";
        this.drawPrompt();
      }
      return;
    }

    if (frame.type === "error") {
      this.spinner.stop();
      process.stdout.write(`\n${renderNotice(frame.message || "Python core returned an error", "error")}\n`);
      if (this.state === "busy" || this.state === "awaiting") {
        this.activeRequestId = null;
        this.state = "ready";
        this.drawPrompt();
      }
    }
  }

  onBackendExit(bridge, details) {
    if (bridge !== this.bridge || this.finished) return;
    this.clearCancelTimer();
    this.spinner.stop();

    if (this.reconfigureAfterExit) {
      this.reconfigureAfterExit = false;
      this.closing = false;
      this.shutdownRequestId = null;
      this.nextReadyNotice = "ตั้งค่า UI ใหม่แล้ว · เปิด Python core ด้วยค่าที่เลือก";
      if (details.code !== 0) {
        process.stdout.write(`\n${renderNotice("core เดิมปิดไม่สมบูรณ์; กำลังเปิดค่าตั้งค่าใหม่", "warning")}\n`);
      }
      this.startCore("กำลังเริ่ม Python core ด้วยค่าตั้งค่าใหม่…");
      return;
    }

    if (this.closing) {
      this.finish(details.code === 0 ? 0 : 1);
      return;
    }

    if (this.cancelRequested || this.state === "cancelling") {
      this.activeRequestId = null;
      this.cancelRequested = false;
      this.busyTypedCharacters = 0;
      this.nextReadyNotice = "ยกเลิกงานแล้ว · local session พร้อมรับคำถามใหม่";
      process.stdout.write(`\n${renderNotice("Python core stopped while cancelling; restoring the local session…", "warning")}\n`);
      this.startCore("กำลังกู้คืน Python core…");
      return;
    }

    if (details.code === 0) {
      process.stdout.write(`\n${renderNotice("Python core ended; local changes were saved.", "warning")}\n`);
      this.finish(0);
      return;
    }
    const reason = this.bootError || details.stderr?.trim() || `Python core exited (${details.signal || details.code || "unknown"})`;
    process.stdout.write(`\n${renderNotice(sanitizeTerminalText(reason).slice(-500), "error")}\n`);
    this.finish(1);
  }

  onBackendError(bridge, error) {
    if (bridge !== this.bridge || this.finished) return;
    this.bootError = error?.message || String(error);
    this.spinner.stop();
    process.stdout.write(`\n${renderNotice(`Cannot start Python: ${sanitizeTerminalText(this.bootError)}`, "error")}\n`);
    this.finish(1);
  }

  onKeypress(value, key = {}) {
    if (this.finished) return;
    const text = typeof value === "string" ? value : "";
    if (this.setupWizard) {
      this.onSetupKeypress(text, key);
      return;
    }

    if (this.state === "busy" || this.state === "awaiting" || this.state === "cancelling") {
      if (this.state === "cancelling") return;
      if (text === "q") {
        this.cancelBusyTurn();
        return;
      }
      if (key.name === "return" || key.name === "enter") {
        if (this.busyTypedCharacters > 0) {
          this.busyTypedCharacters = 0;
          this.spinner.update("กำลังทำงาน · ไม่ส่งข้อความ · q หยุด");
        }
        return;
      }
      if (key.name === "backspace") {
        this.busyTypedCharacters = Math.max(0, this.busyTypedCharacters - 1);
      } else if (!key.ctrl && !key.meta && keyTextIsPrintable(text)) {
        this.busyTypedCharacters += characterCount(text);
      }
      return;
    }

    if (this.state !== "ready") return;
    const menuItems = this.currentSlashMenu();
    if (menuItems && (key.name === "up" || key.name === "down")) {
      this.slashSelection = moveSlashSelection(menuItems, this.slashSelection, key.name === "down" ? 1 : -1);
      this.drawPrompt();
      return;
    }
    if (menuItems && key.name === "tab") {
      this.acceptSlashSelection(menuItems);
      return;
    }
    if (menuItems && key.name === "escape") {
      this.slashMenuDismissed = true;
      this.drawPrompt();
      return;
    }
    if (key.ctrl && key.name === "c") {
      this.requestShutdown();
      return;
    }
    if (key.ctrl && key.name === "d") {
      this.requestShutdown();
      return;
    }
    if (key.ctrl && key.name === "l") {
      process.stdout.write("\u001b[2J\u001b[H");
      this.slashMenuRows = 0;
      this.drawPrompt();
      return;
    }
    if (key.ctrl && key.name === "u") {
      this.buffer = "";
      this.historyIndex = -1;
      this.slashSelection = 0;
      this.slashMenuDismissed = false;
      this.drawPrompt();
      return;
    }
    if (key.name === "return" || key.name === "enter") {
      if (menuItems) this.runSlashSelection(menuItems);
      else this.submitBuffer();
      return;
    }
    if (key.name === "backspace") {
      this.buffer = removeLastGrapheme(this.buffer);
      this.historyIndex = -1;
      this.slashSelection = 0;
      this.slashMenuDismissed = false;
      this.drawPrompt();
      return;
    }
    if (key.name === "up") {
      if (this.history.length) {
        this.historyIndex = Math.min(this.history.length - 1, this.historyIndex + 1);
        this.buffer = this.history[this.historyIndex] || "";
        this.slashMenuDismissed = false;
        this.drawPrompt();
      }
      return;
    }
    if (key.name === "down") {
      if (this.historyIndex > 0) {
        this.historyIndex -= 1;
        this.buffer = this.history[this.historyIndex] || "";
      } else {
        this.historyIndex = -1;
        this.buffer = "";
      }
      this.slashMenuDismissed = false;
      this.drawPrompt();
      return;
    }
    if (!key.ctrl && !key.meta && key.name !== "tab" && keyTextIsPrintable(text)) {
      this.appendText(text);
    }
  }

  appendText(text) {
    const safe = sanitizeTerminalText(text).replace(/\n/g, " ");
    if (!safe) return;
    const next = this.buffer + safe;
    if (characterCount(next) > MAX_TURN_CHARS) {
      process.stdout.write("\u0007");
      return;
    }
    this.buffer = next;
    this.historyIndex = -1;
    this.slashSelection = 0;
    this.slashMenuDismissed = false;
    this.drawPrompt();
  }

  currentSlashMenu() {
    if (this.slashMenuDismissed || !this.buffer.startsWith("/") || /\s/u.test(this.buffer)) return null;
    const query = this.buffer.slice(1);
    const items = filterSlashCommands(query);
    this.slashSelection = Math.min(this.slashSelection, Math.max(0, items.length - 1));
    return items;
  }

  clearSlashMenuDisplay() {
    if (!this.slashMenuRows) return;
    process.stdout.write(`\r\u001b[${this.slashMenuRows}A\u001b[J`);
    this.slashMenuRows = 0;
  }

  drawPrompt() {
    if (this.state !== "ready" || this.finished) return;
    this.clearSlashMenuDisplay();
    process.stdout.write(renderPrompt(this.buffer, this.width()));
    const items = this.currentSlashMenu();
    if (!items) return;
    const menu = renderSlashMenu(items, this.slashSelection, this.width());
    this.slashMenuRows = menu.split("\n").length;
    process.stdout.write(`\r\n${menu.replace(/\n/gu, "\r\n")}`);
  }

  acceptSlashSelection(items) {
    const selected = items[this.slashSelection];
    if (!selected) return;
    this.buffer = `${selected.command}${selected.args ? " " : ""}`;
    this.historyIndex = -1;
    this.slashMenuDismissed = true;
    this.drawPrompt();
  }

  runSlashSelection(items) {
    if (!items.length) {
      this.slashMenuDismissed = true;
      this.submitBuffer();
      return;
    }
    const exact = items.find((item) => item.command.toLowerCase() === this.buffer.toLowerCase());
    const selected = exact || items[this.slashSelection];
    if (selected) this.buffer = selected.command;
    this.slashMenuDismissed = true;
    this.submitBuffer();
  }

  onResize() {
    if (this.state === "ready") this.drawPrompt();
    else if (this.setupWizard) this.drawSetupWizard();
  }

  width() {
    return Math.max(40, Math.min(100, process.stdout.columns || 80));
  }

  submitBuffer() {
    const text = sanitizeTerminalText(this.buffer).replace(/\n/g, " ").trim();
    this.clearSlashMenuDisplay();
    this.buffer = "";
    this.historyIndex = -1;
    this.slashSelection = 0;
    this.slashMenuDismissed = false;
    process.stdout.write("\r\u001b[2K");
    if (!text) {
      this.drawPrompt();
      return;
    }
    if (characterCount(text) > MAX_TURN_CHARS) {
      process.stdout.write(`${renderNotice("ข้อความยาวเกิน 1,100 ตัวอักษร · กรุณาย่อแล้วส่งใหม่", "error")}\n`);
      this.drawPrompt();
      return;
    }

    this.history.unshift(text);
    process.stdout.write(`${renderUserTurn(text, this.width())}\n`);
    if (text.toLowerCase() === "/setup") {
      this.beginSetupWizard(false);
      return;
    }
    const backendText = /^(?:\/?exit|\/?quit)$/i.test(text) ? "/ออก" : text;
    this.activeRequestId = ++this.requestSequence;
    this.busyTypedCharacters = 0;
    this.state = "awaiting";
    this.spinner.start("กำลังประมวลผล · ปิดรับข้อความปกติ · q หยุด");
    try {
      this.bridge.request(backendText, this.activeRequestId);
    } catch (error) {
      this.spinner.stop();
      this.activeRequestId = null;
      this.state = "ready";
      process.stdout.write(`\n${renderNotice(sanitizeTerminalText(error?.message || error), "error")}\n`);
      this.drawPrompt();
    }
  }

  beginSetupWizard(launchAfterSetup) {
    this.clearSlashMenuDisplay();
    this.setupWizard = {
      values: {
        python: this.options.python,
        offline: this.options.offline,
        memoryDir: this.options.memoryDir,
      },
      selectedIndex: 0,
      inputTarget: "",
      inputValue: "",
      error: "",
      launchAfterSetup,
    };
    this.setupRows = 0;
    this.state = "setup";
    this.drawSetupWizard();
  }

  drawSetupWizard() {
    if (!this.setupWizard || this.finished) return;
    if (this.setupRows) {
      process.stdout.write(`\r\u001b[${this.setupRows - 1}A\u001b[J`);
    }
    const output = renderSetupWizard({
      values: this.setupWizard.values,
      selectedIndex: this.setupWizard.selectedIndex,
      inputTarget: this.setupWizard.inputTarget,
      inputValue: this.setupWizard.inputValue,
      error: this.setupWizard.error,
      width: this.width(),
    });
    this.setupRows = output.split("\n").length;
    process.stdout.write(output.replace(/\n/gu, "\r\n"));
  }

  clearSetupWizardDisplay() {
    if (!this.setupRows) return;
    process.stdout.write(`\r\u001b[${this.setupRows - 1}A\u001b[J`);
    this.setupRows = 0;
  }

  onSetupKeypress(text, key = {}) {
    const wizard = this.setupWizard;
    if (!wizard) return;
    if (key.ctrl && key.name === "c") {
      this.cancelSetupWizard();
      return;
    }

    if (wizard.inputTarget) {
      if (key.name === "escape") {
        wizard.inputTarget = "";
        wizard.inputValue = "";
        wizard.error = "";
        this.drawSetupWizard();
        return;
      }
      if (key.ctrl && key.name === "u") {
        wizard.inputValue = "";
        this.drawSetupWizard();
        return;
      }
      if (key.name === "backspace") {
        wizard.inputValue = removeLastGrapheme(wizard.inputValue);
        this.drawSetupWizard();
        return;
      }
      if (key.name === "return" || key.name === "enter") {
        const value = wizard.inputValue.trim();
        if (wizard.inputTarget === "python" && value) wizard.values.python = value;
        if (wizard.inputTarget === "memoryDir") wizard.values.memoryDir = value ? expandUserPath(value) : "";
        wizard.inputTarget = "";
        wizard.inputValue = "";
        wizard.error = "";
        this.drawSetupWizard();
        return;
      }
      if (!key.ctrl && !key.meta && keyTextIsPrintable(text)) {
        const safe = sanitizeTerminalText(text).replace(/\n/g, " ");
        if (characterCount(wizard.inputValue + safe) <= 512) wizard.inputValue += safe;
        this.drawSetupWizard();
      }
      return;
    }

    if (key.name === "escape") {
      this.cancelSetupWizard();
      return;
    }
    if (key.name === "up" || key.name === "down") {
      const direction = key.name === "down" ? 1 : -1;
      wizard.selectedIndex = (wizard.selectedIndex + direction + 6) % 6;
      this.drawSetupWizard();
      return;
    }
    if ((key.name === "left" || key.name === "right") && wizard.selectedIndex === 1) {
      wizard.values.offline = !wizard.values.offline;
      this.drawSetupWizard();
      return;
    }
    if (key.name !== "return" && key.name !== "enter") return;

    if (wizard.selectedIndex === 0) {
      wizard.inputTarget = "python";
      wizard.inputValue = wizard.values.python;
    } else if (wizard.selectedIndex === 1) {
      wizard.values.offline = !wizard.values.offline;
    } else if (wizard.selectedIndex === 2) {
      wizard.inputTarget = "memoryDir";
      wizard.inputValue = wizard.values.memoryDir;
    } else if (wizard.selectedIndex === 3) {
      this.applySetupWizard();
      return;
    } else if (wizard.selectedIndex === 4) {
      wizard.values = {
        python: defaultPythonExecutable(),
        offline: false,
        memoryDir: process.env.AI_AGAIN_MEMORY ? expandUserPath(process.env.AI_AGAIN_MEMORY) : "",
      };
      wizard.error = "";
    } else {
      this.cancelSetupWizard();
      return;
    }
    this.drawSetupWizard();
  }

  applySetupWizard() {
    const wizard = this.setupWizard;
    if (!wizard) return;
    const launchAfterSetup = wizard.launchAfterSetup;
    const values = normalizeUserConfig(wizard.values, { python: defaultPythonExecutable() });
    try {
      saveUserConfig(this.options.configPath || userConfigPath(), values);
    } catch (error) {
      wizard.error = `Could not save local settings: ${sanitizeTerminalText(error?.message || error)}`;
      this.drawSetupWizard();
      return;
    }

    this.options.python = values.python;
    this.options.offline = values.offline;
    this.options.memoryDir = values.memoryDir;
    this.options.openSetup = false;
    this.setupWizard = null;
    this.clearSetupWizardDisplay();

    if (launchAfterSetup) {
      this.startCore();
      return;
    }
    if (!this.bridge || !this.bridge.isAlive) {
      this.startCore("กำลังเปิด Python core ด้วยค่าตั้งค่าใหม่…");
      return;
    }

    this.reconfigureAfterExit = true;
    this.closing = true;
    this.state = "closing";
    this.shutdownRequestId = ++this.requestSequence;
    this.spinner.start("กำลังบันทึก session ก่อนใช้ค่าตั้งค่าใหม่…");
    try {
      this.bridge.shutdown(this.shutdownRequestId);
    } catch (error) {
      process.stdout.write(`\n${renderNotice(sanitizeTerminalText(error?.message || error), "error")}\n`);
      this.finish(1);
    }
  }

  cancelSetupWizard() {
    if (!this.setupWizard) return;
    const launchAfterSetup = this.setupWizard.launchAfterSetup;
    this.setupWizard = null;
    this.clearSetupWizardDisplay();
    if (launchAfterSetup) {
      process.stdout.write(`${renderNotice("ยกเลิก setup · ใช้ค่าปัจจุบัน", "muted")}\n`);
      this.startCore();
    } else {
      this.state = "ready";
      this.drawPrompt();
    }
  }

  cancelBusyTurn() {
    if (!this.bridge || this.cancelRequested || !this.activeRequestId) return;
    this.cancelRequested = true;
    this.state = "cancelling";
    this.spinner.update("กำลังหยุดงาน · บันทึกสถานะในเครื่อง…");
    this.bridge.interrupt();
    this.cancelNoticeTimer = setTimeout(() => {
      if (this.state === "cancelling") this.spinner.update("กำลังรอ Python core ให้หยุดอย่างปลอดภัย…");
    }, 3_000);
    this.cancelNoticeTimer.unref?.();
  }

  requestShutdown() {
    if (this.closing || this.finished) return;
    if (this.state !== "ready" || !this.bridge) return;
    this.closing = true;
    this.state = "closing";
    this.shutdownRequestId = ++this.requestSequence;
    this.spinner.start("กำลังบันทึก session ในเครื่อง…");
    try {
      this.bridge.shutdown(this.shutdownRequestId);
    } catch (error) {
      process.stdout.write(`\n${renderNotice(sanitizeTerminalText(error?.message || error), "error")}\n`);
      this.finish(1);
    }
  }

  onSignal() {
    if (this.state === "ready") this.requestShutdown();
    // While busy, only the lowercase q key is an emergency stop.
  }

  clearCancelTimer() {
    if (this.cancelNoticeTimer) clearTimeout(this.cancelNoticeTimer);
    this.cancelNoticeTimer = null;
  }

  finish(code) {
    if (this.finished) return;
    this.finished = true;
    this.clearCancelTimer();
    this.spinner.stop();
    process.stdin.off("keypress", this.onKeypress);
    process.stdout.off("resize", this.onResize);
    process.off("SIGINT", this.onSignal);
    process.off("SIGTERM", this.onSignal);
    if (process.stdin.isTTY && process.stdin.isRaw) process.stdin.setRawMode(false);
    process.stdout.write("\u001b[?25h\n");
    process.stdin.pause();
    process.exitCode = code;
    this.resolveExit?.(code);
  }
}

async function main() {
  let options;
  try {
    options = loadCliOptions(process.argv.slice(2));
  } catch (error) {
    process.stderr.write(`${error.message}\nUse --help to see options.\n`);
    return 2;
  }
  if (options.help) {
    printHelp();
    return 0;
  }
  if (options.version) {
    process.stdout.write("RCMB npm terminal edition 0.1.0\n");
    return 0;
  }

  const ui = new RcmbNpmUi(options);
  return await ui.run();
}

main().then((code) => {
  process.exitCode = code;
}).catch((error) => {
  process.stderr.write(`RCMB npm UI failed: ${sanitizeTerminalText(error?.stack || error)}\n`);
  process.exitCode = 1;
});
