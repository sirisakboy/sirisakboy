import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { tmpdir } from "node:os";
import { PythonBridge } from "./bridge.mjs";
import { loadCliOptions } from "./cli-options.mjs";
import { expandUserPath, loadUserConfig, saveUserConfig, userConfigPath } from "./config.mjs";
import {
  displayWidth,
  filterSlashCommands,
  moveSlashSelection,
  renderAssistantTurn,
  renderPrompt,
  renderSetupWizard,
  renderSlashMenu,
  renderWelcome,
  sanitizeTerminalText,
  stripAnsi,
  StatusSpinner,
  wrapText,
} from "./ui.mjs";

const CLI = path.join(path.dirname(fileURLToPath(import.meta.url)), "rcmb.mjs");
const ROOT_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const PYTHON = process.env.AI_AGAIN_PYTHON || process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
const PYTHON_AVAILABLE = spawnSync(PYTHON, ["--version"], { encoding: "utf8" }).status === 0;

function waitForMessage(bridge, predicate, timeout = 25_000) {
  return new Promise((resolve, reject) => {
    const cleanup = () => {
      clearTimeout(timer);
      bridge.off("message", onMessage);
      bridge.off("exit", onExit);
      bridge.off("spawnError", onError);
    };
    const onMessage = (frame) => {
      if (!predicate(frame)) return;
      cleanup();
      resolve(frame);
    };
    const onExit = (details) => {
      cleanup();
      reject(new Error(`Python core exited before the expected frame: ${JSON.stringify(details)}`));
    };
    const onError = (error) => {
      cleanup();
      reject(error);
    };
    const timer = setTimeout(() => {
      cleanup();
      reject(new Error("Timed out waiting for Python JSONL frame"));
    }, timeout);
    bridge.on("message", onMessage);
    bridge.on("exit", onExit);
    bridge.on("spawnError", onError);
  });
}

function waitForExit(bridge, timeout = 25_000) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      bridge.off("exit", onExit);
      reject(new Error("Timed out waiting for Python core to exit"));
    }, timeout);
    const onExit = (details) => {
      clearTimeout(timer);
      resolve(details);
    };
    bridge.once("exit", onExit);
  });
}

test("terminal rendering strips control sequences and wraps Thai and wide glyphs", () => {
  const hostile = "\u001b[31mhello\u001b[0m\u001b]52;c;clipboard\u0007\u202e\u0007";
  assert.equal(sanitizeTerminalText(hostile), "hello ");
  assert.equal(stripAnsi("\u001b[2Jscreen"), "screen");
  assert.equal(displayWidth("ไทย"), 3);
  assert.equal(displayWidth("🙂"), 2);

  const thai = "ภาษาไทย".repeat(12);
  const lines = wrapText(thai, 12);
  assert.ok(lines.length > 1);
  assert.ok(lines.every((line) => displayWidth(line) <= 12));
  assert.equal(lines.join(""), thai);

  const assistant = renderAssistantTurn("hello\u001b[2J\nsecond line", 60);
  assert.doesNotMatch(assistant, /\u001b\[/u);
  assert.match(assistant, /second line/u);
  assert.match(renderWelcome({ width: 80, connected: true }), /RCMB/u);
});

test("the input prompt stays on one terminal row and scrolls to the caret", () => {
  const prompt = stripAnsi(renderPrompt("abcdefghij", 10));
  assert.ok(prompt.endsWith("…fghij"), prompt);
  assert.ok(!prompt.includes("\n"));
});

test("spinner status stays within a narrow terminal width", () => {
  const chunks = [];
  const stream = { isTTY: true, columns: 20, write: (chunk) => chunks.push(chunk) };
  const spinner = new StatusSpinner(stream, { interval: 60_000 });
  spinner.start("a long status message that should not wrap");
  const firstFrame = stripAnsi(chunks[0]).replace(/^\r/u, "");
  assert.ok(displayWidth(firstFrame) <= stream.columns, firstFrame);
  spinner.stop();
});

test("slash picker filters commands and wraps keyboard selection", () => {
  assert.deepEqual(filterSlashCommands("sta").map((item) => item.command), ["/status"]);
  assert.ok(filterSlashCommands("setup").some((item) => item.command === "/setup"));
  assert.ok(filterSlashCommands("tts").some((item) => item.command === "/tts"));
  assert.ok(filterSlashCommands("พูด").some((item) => item.command === "/พูด"));
  const items = filterSlashCommands("");
  assert.equal(moveSlashSelection(items, 0, -1), items.length - 1);
  assert.equal(moveSlashSelection(items, items.length - 1, 1), 0);
  assert.equal(moveSlashSelection([], 0, 1), 0);
  const menu = stripAnsi(renderSlashMenu(items, 2, 40));
  assert.match(menu, /Slash commands/u);
  assert.ok(menu.split("\n").every((line) => displayWidth(line) <= 37));
  const setup = stripAnsi(renderSetupWizard({
    values: { python: "python3", offline: true, memoryDir: "/tmp/rcmb" },
    selectedIndex: 0,
    width: 40,
  }));
  assert.match(setup, /Python executable/u);
  assert.match(setup, /Offline mode/u);
});

test("setup defaults persist locally and feed the next launch unless explicitly overridden", () => {
  const home = mkdtempSync(path.join(tmpdir(), "rcmb-config-test-"));
  try {
    const env = { AI_AGAIN_UI_CONFIG: path.join(home, "ui-config.json") };
    const filePath = userConfigPath(env, "linux", home);
    const memoryDir = path.join(home, "memory data");
    saveUserConfig(filePath, { python: "/usr/bin/python3", offline: true, memoryDir });
    const loaded = loadUserConfig(filePath, { python: "python3", cwd: home });
    assert.equal(loaded.error, null);
    assert.deepEqual(loaded.config, { python: "/usr/bin/python3", offline: true, memoryDir });
    assert.equal(expandUserPath("~/data", { home, cwd: home }), path.join(home, "data"));
    if (process.platform !== "win32") assert.equal(statSync(filePath).mode & 0o777, 0o600);

    const savedLaunch = loadCliOptions([], { env, platform: "linux", home, cwd: home });
    assert.equal(savedLaunch.python, "/usr/bin/python3");
    assert.equal(savedLaunch.offline, true);
    assert.equal(savedLaunch.memoryDir, memoryDir);

    const overridden = loadCliOptions(["--online", "--python", "custom-python", "--memory", "~/session"], {
      env: { ...env, AI_AGAIN_PYTHON: "environment-python", AI_AGAIN_MEMORY: path.join(home, "env-memory") },
      platform: "linux",
      home,
      cwd: home,
    });
    assert.equal(overridden.python, "custom-python");
    assert.equal(overridden.offline, false);
    assert.equal(overridden.memoryDir, path.join(home, "session"));

    const updated = { python: "python-from-setup", offline: false, memoryDir: path.join(home, "updated memory") };
    saveUserConfig(filePath, updated);
    const reconfiguredLaunch = loadCliOptions([], { env, platform: "linux", home, cwd: home });
    assert.deepEqual(
      { python: reconfiguredLaunch.python, offline: reconfiguredLaunch.offline, memoryDir: reconfiguredLaunch.memoryDir },
      updated,
    );

    const environmentWins = loadCliOptions([], {
      env: { ...env, AI_AGAIN_PYTHON: "environment-python", AI_AGAIN_OFFLINE: "0", AI_AGAIN_MEMORY: path.join(home, "env-memory") },
      platform: "linux",
      home,
      cwd: home,
    });
    assert.equal(environmentWins.python, "environment-python");
    assert.equal(environmentWins.offline, false);
    assert.equal(environmentWins.memoryDir, path.join(home, "env-memory"));
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
});

test("invalid local setup falls back to defaults and exposes a repair warning", () => {
  const home = mkdtempSync(path.join(tmpdir(), "rcmb-config-invalid-"));
  try {
    const configPath = path.join(home, "invalid.json");
    writeFileSync(configPath, "not valid JSON");
    const options = loadCliOptions([], {
      env: { AI_AGAIN_UI_CONFIG: configPath },
      platform: "linux",
      home,
      cwd: home,
    });
    assert.equal(options.python, "python3");
    assert.equal(options.offline, false);
    assert.match(options.configWarning, /using defaults/u);
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
});

test("CLI help/version work without a TTY; interactive mode refuses redirected input", () => {
  const help = spawnSync(process.execPath, [CLI, "--help"], { encoding: "utf8" });
  assert.equal(help.status, 0, help.stderr);
  assert.match(help.stdout, /RCMB · npm terminal edition/u);
  assert.match(help.stdout, /--offline/u);

  const version = spawnSync(process.execPath, [CLI, "--version"], { encoding: "utf8" });
  assert.equal(version.status, 0, version.stderr);
  assert.match(version.stdout, /0\.1\.0/u);

  const redirected = spawnSync(process.execPath, [CLI], { encoding: "utf8" });
  assert.equal(redirected.status, 2);
  assert.match(redirected.stderr, /interactive terminal/u);
});

test("Node bridge exchanges JSONL with the Python core and shuts down cleanly", {
  skip: !PYTHON_AVAILABLE && `Python executable not found: ${PYTHON}`,
  timeout: 35_000,
}, async () => {
  const memoryDir = mkdtempSync(path.join(tmpdir(), "rcmb-npm-ui-test-"));
  const bridge = new PythonBridge({
    rootDir: ROOT_DIR,
    python: PYTHON,
    offline: true,
    memoryDir,
    env: { ...process.env, AI_AGAIN_MOTOZMO: "0" },
  });
  try {
    const readyPromise = waitForMessage(bridge, (frame) => frame.type === "ready");
    bridge.start();
    const ready = await readyPromise;
    assert.equal(ready.max_chars, 1_100);

    const responsePromise = waitForMessage(bridge, (frame) => frame.type === "response" && frame.id === 1);
    bridge.request("/status", 1);
    const response = await responsePromise;
    assert.equal(response.should_exit, false);
    assert.ok(response.text.length > 0);

    const shutdownPromise = waitForMessage(bridge, (frame) => frame.type === "response" && frame.id === 2);
    const exitPromise = waitForExit(bridge);
    bridge.shutdown(2);
    const shutdown = await shutdownPromise;
    assert.equal(shutdown.should_exit, true);
    const exit = await exitPromise;
    assert.equal(exit.code, 0, exit.stderr);
  } finally {
    if (bridge.isAlive) bridge.child?.kill("SIGKILL");
    rmSync(memoryDir, { recursive: true, force: true });
  }
});

test("Python bridge interruption returns to the same JSONL session", {
  skip: process.platform === "win32"
    ? "SIGINT child-process semantics vary on Windows"
    : (!PYTHON_AVAILABLE && `Python executable not found: ${PYTHON}`),
  timeout: 35_000,
}, async () => {
  const testDir = mkdtempSync(path.join(tmpdir(), "rcmb-npm-cancel-test-"));
  writeFileSync(path.join(testDir, "main.py"), [
    "import json, sys, time",
    "def emit(frame):",
    "    print(json.dumps(frame), flush=True)",
    "emit({'type': 'ready', 'max_chars': 1100})",
    "for line in sys.stdin:",
    "    request = json.loads(line)",
    "    if request.get('type') == 'shutdown':",
    "        emit({'type': 'response', 'id': request.get('id'), 'text': 'saved', 'should_exit': True})",
    "        break",
    "    try:",
    "        emit({'type': 'busy', 'id': request.get('id')})",
    "        time.sleep(30)",
    "    except KeyboardInterrupt:",
    "        emit({'type': 'cancelled', 'id': request.get('id'), 'save_error': ''})",
  ].join("\n"));
  const bridge = new PythonBridge({ rootDir: testDir, python: PYTHON, env: process.env });
  try {
    const readyPromise = waitForMessage(bridge, (frame) => frame.type === "ready");
    bridge.start();
    await readyPromise;

    const busyPromise = waitForMessage(bridge, (frame) => frame.type === "busy" && frame.id === 7);
    bridge.request("wait", 7);
    await busyPromise;
    const cancelledPromise = waitForMessage(bridge, (frame) => frame.type === "cancelled" && frame.id === 7);
    bridge.interrupt();
    const cancelled = await cancelledPromise;
    assert.equal(cancelled.save_error, "");

    const shutdownPromise = waitForMessage(bridge, (frame) => frame.type === "response" && frame.id === 8);
    const exitPromise = waitForExit(bridge);
    bridge.shutdown(8);
    assert.equal((await shutdownPromise).should_exit, true);
    assert.equal((await exitPromise).code, 0);
  } finally {
    if (bridge.isAlive) bridge.child?.kill("SIGKILL");
    rmSync(testDir, { recursive: true, force: true });
  }
});
