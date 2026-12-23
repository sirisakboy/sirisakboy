import { defaultPythonExecutable, expandUserPath, loadUserConfig, userConfigPath } from "./config.mjs";

function parseArgs(args, { savedConfig = {}, env = process.env, platform = process.platform, configPath, home, cwd } = {}) {
  const envPython = defaultPythonExecutable(env, platform);
  const expandPath = (value) => expandUserPath(value, { home, cwd });
  const options = {
    offline: env.AI_AGAIN_OFFLINE !== undefined
      ? env.AI_AGAIN_OFFLINE === "1"
      : Boolean(savedConfig.offline),
    python: env.AI_AGAIN_PYTHON || env.PYTHON || savedConfig.python || envPython,
    memoryDir: env.AI_AGAIN_MEMORY
      ? expandPath(env.AI_AGAIN_MEMORY)
      : (savedConfig.memoryDir || ""),
    openSetup: false,
    configPath: configPath || userConfigPath(env, platform, home),
    help: false,
    version: false,
  };
  for (let index = 0; index < args.length; index += 1) {
    const value = args[index];
    if (value === "--offline") options.offline = true;
    else if (value === "--online") options.offline = false;
    else if (value === "--setup") options.openSetup = true;
    else if (value === "--help" || value === "-h") options.help = true;
    else if (value === "--version" || value === "-v") options.version = true;
    else if (value === "--python") {
      if (!args[index + 1]) throw new Error("--python requires an executable path");
      options.python = args[++index];
    } else if (value === "--memory") {
      if (!args[index + 1]) throw new Error("--memory requires a directory path");
      options.memoryDir = expandPath(args[++index]);
    } else {
      throw new Error(`Unknown option: ${value}`);
    }
  }
  return options;
}

export function loadCliOptions(args, {
  env = process.env,
  platform = process.platform,
  home,
  cwd,
} = {}) {
  const configPath = userConfigPath(env, platform, home);
  const loaded = loadUserConfig(configPath, {
    python: defaultPythonExecutable(env, platform),
    cwd,
  });
  const options = parseArgs(args, {
    savedConfig: loaded.config,
    env,
    platform,
    configPath,
    home,
    cwd,
  });
  if (loaded.error) {
    options.configWarning = `Could not load local UI setup (${loaded.error.message}); using defaults. Run --setup to replace it.`;
  }
  return options;
}
