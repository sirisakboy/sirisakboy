import {
  chmodSync,
  mkdirSync,
  readFileSync,
  renameSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import os from "node:os";
import path from "node:path";

export function defaultPythonExecutable(env = process.env, platform = process.platform) {
  return env.AI_AGAIN_PYTHON || env.PYTHON || (platform === "win32" ? "python" : "python3");
}

export function expandUserPath(value, { home = os.homedir(), cwd = process.cwd() } = {}) {
  const text = String(value ?? "").trim();
  if (!text) return "";
  if (text === "~") return home;
  if (text.startsWith("~/") || text.startsWith("~\\")) {
    return path.resolve(home, text.slice(2));
  }
  return path.resolve(cwd, text);
}

export function userConfigPath(env = process.env, platform = process.platform, home = os.homedir()) {
  if (env.AI_AGAIN_UI_CONFIG) return path.resolve(env.AI_AGAIN_UI_CONFIG);
  if (platform === "win32") {
    return path.join(env.APPDATA || home, "RCMB", "npm-ui.json");
  }
  return path.join(env.XDG_CONFIG_HOME || path.join(home, ".config"), "rcmb", "npm-ui.json");
}

export function normalizeUserConfig(value, { python = "python3", cwd = process.cwd() } = {}) {
  const source = value && typeof value === "object" && !Array.isArray(value) ? value : {};
  return {
    python: typeof source.python === "string" && source.python.trim() ? source.python.trim() : python,
    offline: typeof source.offline === "boolean" ? source.offline : false,
    memoryDir: typeof source.memoryDir === "string" ? expandUserPath(source.memoryDir, { cwd }) : "",
  };
}

export function loadUserConfig(filePath, defaults = {}) {
  const fallback = normalizeUserConfig({}, defaults);
  try {
    const parsed = JSON.parse(readFileSync(filePath, "utf8"));
    return { config: normalizeUserConfig(parsed, defaults), error: null };
  } catch (error) {
    if (error?.code === "ENOENT") return { config: fallback, error: null };
    return { config: fallback, error };
  }
}

export function saveUserConfig(filePath, config) {
  const normalized = normalizeUserConfig(config);
  const directory = path.dirname(filePath);
  const temporaryPath = `${filePath}.${process.pid}.tmp`;
  mkdirSync(directory, { recursive: true, mode: 0o700 });
  try {
    writeFileSync(temporaryPath, `${JSON.stringify(normalized, null, 2)}\n`, { mode: 0o600 });
    if (process.platform !== "win32") chmodSync(temporaryPath, 0o600);
    try {
      renameSync(temporaryPath, filePath);
    } catch (error) {
      if (process.platform !== "win32" || !["EEXIST", "EPERM"].includes(error?.code)) throw error;
      rmSync(filePath, { force: true });
      renameSync(temporaryPath, filePath);
    }
    if (process.platform !== "win32") chmodSync(filePath, 0o600);
  } finally {
    rmSync(temporaryPath, { force: true });
  }
  return normalized;
}
