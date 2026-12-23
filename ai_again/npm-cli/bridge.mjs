import { spawn } from "node:child_process";
import { EventEmitter } from "node:events";
import path from "node:path";

export class PythonBridge extends EventEmitter {
  constructor({ rootDir, python, offline = false, memoryDir = "", env = process.env }) {
    super();
    this.rootDir = rootDir;
    this.python = python;
    this.offline = offline;
    this.memoryDir = memoryDir;
    this.env = env;
    this.child = null;
    this.stdoutBuffer = "";
    this.stderrTail = "";
    this.isAlive = false;
  }

  start() {
    if (this.child) throw new Error("Python bridge was already started");
    const script = path.join(this.rootDir, "main.py");
    const args = ["-u", script, "--stdio-jsonl"];
    if (this.offline) args.push("--offline");
    if (this.memoryDir) args.push("--memory", this.memoryDir);

    const env = {
      ...this.env,
      PYTHONUNBUFFERED: "1",
      PYTHONUTF8: "1",
    };
    this.child = spawn(this.python, args, {
      cwd: this.rootDir,
      env,
      stdio: ["pipe", "pipe", "pipe"],
    });
    this.isAlive = true;
    this.child.stdout.setEncoding("utf8");
    this.child.stderr.setEncoding("utf8");
    this.child.stdin.on("error", (error) => this.emit("stdinError", error));
    this.child.stdout.on("error", (error) => this.emit("streamError", error));
    this.child.stderr.on("error", (error) => this.emit("streamError", error));
    this.child.stdout.on("data", (chunk) => this.#consumeStdout(chunk));
    this.child.stderr.on("data", (chunk) => {
      this.stderrTail = (this.stderrTail + chunk).slice(-8_000);
      this.emit("stderr", chunk);
    });
    this.child.on("error", (error) => {
      this.isAlive = false;
      this.emit("spawnError", error);
    });
    this.child.on("exit", (code, signal) => {
      this.isAlive = false;
      this.emit("exit", { code, signal, stderr: this.stderrTail });
    });
  }

  request(text, id) {
    this.#writeFrame({ type: "request", id, text });
  }

  shutdown(id) {
    this.#writeFrame({ type: "shutdown", id });
  }

  interrupt() {
    if (!this.isAlive || !this.child) return false;
    try {
      return this.child.kill("SIGINT");
    } catch (error) {
      this.emit("interruptError", error);
      return false;
    }
  }

  #writeFrame(frame) {
    if (!this.isAlive || !this.child?.stdin?.writable) {
      throw new Error("Python core is not available");
    }
    this.child.stdin.write(`${JSON.stringify(frame)}\n`);
  }

  #consumeStdout(chunk) {
    this.stdoutBuffer += chunk;
    if (this.stdoutBuffer.length > 1_048_576 && !this.stdoutBuffer.includes("\n")) {
      this.emit("protocolNoise", this.stdoutBuffer.slice(0, 240));
      this.stdoutBuffer = "";
    }
    let newline = this.stdoutBuffer.indexOf("\n");
    while (newline !== -1) {
      const line = this.stdoutBuffer.slice(0, newline).trim();
      this.stdoutBuffer = this.stdoutBuffer.slice(newline + 1);
      if (line) {
        try {
          const frame = JSON.parse(line);
          if (frame && typeof frame === "object" && !Array.isArray(frame)) {
            this.emit("message", frame);
          } else {
            this.emit("protocolNoise", line);
          }
        } catch {
          this.emit("protocolNoise", line);
        }
      }
      newline = this.stdoutBuffer.indexOf("\n");
    }
  }
}
