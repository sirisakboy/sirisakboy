const ANSI_SEQUENCE = /\u001b(?:\[[0-?]*[ -/]*[@-~]|\][^\u0007]*(?:\u0007|\u001b\\)|[PX^_][\s\S]*?\u001b\\|[@-_])/g;
const BIDI_CONTROLS = /[\u200b-\u200f\u202a-\u202e\u2066-\u2069]/g;
const CONTROL_CHARS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/g;
const COLOR_ENABLED = Boolean(process.stdout.isTTY && process.env.NO_COLOR === undefined && process.env.TERM !== "dumb");

const paint = (text, code) => COLOR_ENABLED ? `\u001b[${code}m${text}\u001b[0m` : text;
const cyan = (text) => paint(text, "38;5;81");
const violet = (text) => paint(text, "38;5;141");
const green = (text) => paint(text, "38;5;114");
const yellow = (text) => paint(text, "38;5;221");
const red = (text) => paint(text, "38;5;203");
const muted = (text) => paint(text, "38;5;245");
const bold = (text) => paint(text, "1");

export function stripAnsi(value) {
  return String(value ?? "").replace(ANSI_SEQUENCE, "").replace(/\u001b/g, "");
}

export function sanitizeTerminalText(value) {
  return stripAnsi(value)
    .replace(/\r\n?/g, "\n")
    .replace(CONTROL_CHARS, " ")
    .replace(BIDI_CONTROLS, "");
}

export function characterCount(value) {
  return [...String(value ?? "")].length;
}

function codePointWidth(char) {
  if (!char || /\p{Mark}/u.test(char) || char === "\u200d") return 0;
  const point = char.codePointAt(0);
  if (
    point >= 0x1100 && (
      point <= 0x115f || point === 0x2329 || point === 0x232a ||
      (point >= 0x2e80 && point <= 0xa4cf) ||
      (point >= 0xac00 && point <= 0xd7a3) ||
      (point >= 0xf900 && point <= 0xfaff) ||
      (point >= 0xfe10 && point <= 0xfe19) ||
      (point >= 0xfe30 && point <= 0xfe6f) ||
      (point >= 0xff00 && point <= 0xff60) ||
      (point >= 0xffe0 && point <= 0xffe6) ||
      (point >= 0x1f300 && point <= 0x1faff) ||
      (point >= 0x20000 && point <= 0x3fffd)
    )
  ) return 2;
  return 1;
}

export function displayWidth(value) {
  return [...stripAnsi(value)].reduce((total, char) => total + codePointWidth(char), 0);
}

function segmentWords(line) {
  if (typeof Intl.Segmenter === "function") {
    return [...new Intl.Segmenter("th", { granularity: "word" }).segment(line)].map((part) => part.segment);
  }
  return line.match(/\s+|[^\s]+/gu) ?? [];
}

function graphemes(value) {
  if (typeof Intl.Segmenter === "function") {
    return [...new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(value)].map((part) => part.segment);
  }
  return [...value];
}

function truncateText(value, width) {
  const safe = sanitizeTerminalText(value).replace(/\n/g, " ");
  const maxWidth = Math.max(1, Math.floor(width));
  if (displayWidth(safe) <= maxWidth) return safe;
  const available = Math.max(0, maxWidth - 1);
  let result = "";
  let used = 0;
  for (const cluster of graphemes(safe)) {
    const clusterWidth = displayWidth(cluster);
    if (used + clusterWidth > available) break;
    result += cluster;
    used += clusterWidth;
  }
  return `${result}…`;
}

function splitWideToken(token, width) {
  const parts = [];
  let current = "";
  for (const cluster of graphemes(token)) {
    if (current && displayWidth(current + cluster) > width) {
      parts.push(current);
      current = "";
    }
    current += cluster;
  }
  if (current) parts.push(current);
  return parts;
}

function wrapParagraph(line, width) {
  const tokens = segmentWords(line);
  const lines = [];
  let current = "";
  for (const token of tokens) {
    if (displayWidth(current + token) <= width || !current) {
      if (!current && displayWidth(token) > width) {
        const parts = splitWideToken(token, width);
        lines.push(...parts.slice(0, -1));
        current = parts.at(-1) ?? "";
      } else {
        current += token;
      }
      continue;
    }
    lines.push(current.trimEnd());
    const next = token.trimStart();
    if (displayWidth(next) > width) {
      const parts = splitWideToken(next, width);
      lines.push(...parts.slice(0, -1));
      current = parts.at(-1) ?? "";
    } else {
      current = next;
    }
  }
  if (current) lines.push(current.trimEnd());
  return lines.length ? lines : [""];
}

export function wrapText(value, width = 72) {
  const safe = sanitizeTerminalText(value);
  const safeWidth = Math.max(12, Math.floor(width));
  return safe.split("\n").flatMap((line) => line.trim() ? wrapParagraph(line, safeWidth) : [""]);
}

function padDisplay(value, width) {
  return value + " ".repeat(Math.max(0, width - displayWidth(value)));
}

export function renderWelcome({ width = 80, connected = false, offline = false } = {}) {
  const inner = Math.max(36, Math.min(78, Math.floor(width) - 4));
  const border = `─`.repeat(inner);
  const line = (content) => `│${padDisplay(` ${content}`, inner)}│`;
  const title = `${violet("✦")} ${cyan(bold("RCMB"))} ${muted("· NPM TERMINAL EDITION")}`;
  const subtitle = wrapText("Local-first AI workshop · Motorboy Studio", inner - 2)
    .map((part) => line(muted(part)));
  const state = connected ? green("● CORE READY") : yellow("◌ CONNECTING CORE");
  const mode = offline ? violet("OFFLINE MODE") : muted("OPT-IN SOURCES ONLY");
  return [
    "",
    `╭${border}╮`,
    line(title),
    ...subtitle,
    `├${border}┤`,
    line(`${state}   ${mode}`),
    `╰${border}╯`,
    "",
    `  ${bold("Ask a question")}`,
    `  ${violet("/help")}  ${violet("/status")}  ${violet("/ออก")}`,
    `  ${muted("Private memory stays local")}`,
    `  ${muted("Public sources stay opt-in")}`,
    "",
  ].join("\n");
}

export function renderUserTurn(text, width = 80) {
  const body = wrapText(text, Math.max(24, width - 6));
  const lines = body.map((line) => line ? `  ${line}` : "");
  return ["", `  ${violet("❯ YOU")}`, ...lines].join("\n");
}

export function renderAssistantTurn(text, width = 80) {
  const safe = sanitizeTerminalText(text).trim();
  if (!safe) return "";
  const body = wrapText(safe, Math.max(24, width - 6)).map((line) => {
    if (!line) return "";
    return line.trimStart().startsWith("⚠") ? `  ${yellow(line)}` : `  ${line}`;
  });
  return ["", `  ${cyan("✦ RCMB")}`, ...body].join("\n");
}

export function renderNotice(text, tone = "muted") {
  const safe = sanitizeTerminalText(text);
  const color = { success: green, warning: yellow, error: red, muted }[tone] ?? muted;
  return `  ${color(safe)}`;
}

export function renderPrompt(buffer = "", width = 80) {
  const safe = sanitizeTerminalText(buffer).replace(/\n/g, " ");
  const available = Math.max(1, Math.floor(width) - 4);
  let visible = safe;
  if (displayWidth(safe) > available) {
    if (available === 1) {
      visible = graphemes(safe).at(-1) ?? "";
    } else {
      const clusters = graphemes(safe);
      const suffix = [];
      let suffixWidth = 0;
      for (let index = clusters.length - 1; index >= 0; index -= 1) {
        const clusterWidth = displayWidth(clusters[index]);
        if (suffixWidth + clusterWidth + 1 > available) break;
        suffix.unshift(clusters[index]);
        suffixWidth += clusterWidth;
      }
      visible = `…${suffix.join("")}`;
    }
  }
  return `\r\u001b[2K  ${cyan("❯")} ${visible}`;
}

export const SLASH_COMMANDS = [
  { command: "/help", description: "คู่มือและคำสั่งทั้งหมด" },
  { command: "/status", description: "สถานะและสถิติ RCMB" },
  { command: "/setup", description: "ตั้งค่า Python · offline · memory" },
  { command: "/settings", description: "แหล่งข้อมูลและ API settings" },
  { command: "/สอน", description: "สอนความรู้ให้ RCMB", args: true },
  { command: "/จำไว้ว่า", description: "บันทึกความจำสั้น ๆ", args: true },
  { command: "/ถาม", description: "ค้นความรู้ที่สอนไว้", args: true },
  { command: "/wiki", description: "ค้น Wikipedia", args: true },
  { command: "/news", description: "ค้นข่าว RSS", args: true },
  { command: "/osiris", description: "ดู/รีเฟรชสถานการณ์" },
  { command: "/channels", description: "ตรวจแหล่งข้อมูลที่พร้อมใช้" },
  { command: "/offline", description: "เครื่องมือ local-only", args: true },
  { command: "/shell", description: "Safe Shell", args: true },
  { command: "/cleanup", description: "ตรวจไฟล์ชั่วคราว", args: true },
  { command: "/think", description: "ดู trace การค้นคำตอบ", args: true },
  { command: "/translate", description: "แปลไทย ↔ อังกฤษ", args: true },
  { command: "/t2t", description: "Gemini T2T → AI Horde", args: true },
  { command: "/cloud", description: "สถานะ/ซิงค์ Supabase", args: true },
  { command: "/voice", description: "ถอดเสียงในเครื่อง", args: true },
  { command: "/tts", description: "อ่านข้อความเป็น MP3 (ต้อง opt-in)", args: true },
  { command: "/พูด", description: "สร้างเสียงพูดเป็น MP3", args: true },
  { command: "/draw", description: "วาดภาพ (ต้อง opt-in)", args: true },
  { command: "/music", description: "ร่างเนื้อเพลง", args: true },
  { command: "/list", description: "ดูหัวข้อความรู้ที่จำไว้" },
  { command: "/profile", description: "ดูโปรไฟล์ local" },
  { command: "/summary", description: "สรุปสิ่งที่เรียนรู้" },
  { command: "/export", description: "สำรองความรู้ local" },
  { command: "/world", description: "OSIRIS brief" },
  { command: "/fix", description: "ขอแก้ความรู้", args: true },
  { command: "/forget", description: "ลบความรู้ที่ระบุ", args: true },
  { command: "/confirm", description: "ยืนยันงานที่ค้าง" },
  { command: "/cancel", description: "ยกเลิกงานที่ค้าง" },
  { command: "/policy", description: "นโยบาย Safe Shell" },
  { command: "/run", description: "แผนงาน Safe Shell", args: true },
  { command: "/ai-tools", description: "ดู model catalog", args: true },
  { command: "/translate-fix", description: "สอน/แก้คำแปล", args: true },
  { command: "/translate-logs", description: "ดู translation log", args: true },
  { command: "/translate-filter", description: "คัดกรอง translation log", args: true },
  { command: "/translate-stats", description: "สถิติ translation cache" },
  { command: "/session-start", description: "ตรวจ translation logs" },
  { command: "/model-assets", description: "สแกน assets ในเครื่อง", args: true },
  { command: "/vault", description: "สร้าง/ตรวจ corpus", args: true },
  { command: "/code", description: "อ่านและตรวจโค้ด", args: true },
  { command: "/log", description: "บันทึก/ค้นเคสซ่อม", args: true },
  { command: "/ecu", description: "วิเคราะห์ไฟล์ ECU", args: true },
  { command: "/isan", description: "คลังคำอีสาน", args: true },
  { command: "/exit", description: "บันทึกและออก" },
];

export function filterSlashCommands(query = "", limit = 7) {
  const queryText = String(query);
  const normalized = (queryText.startsWith("/") ? queryText.slice(1) : queryText).trim().toLowerCase();
  const matches = SLASH_COMMANDS.filter((item) => item.command.slice(1).toLowerCase().startsWith(normalized));
  return matches.slice(0, Math.max(1, limit));
}

export function moveSlashSelection(items, selectedIndex = 0, direction = 1) {
  if (!items.length) return 0;
  const length = items.length;
  const current = ((Math.trunc(selectedIndex) % length) + length) % length;
  const step = direction === 0 ? 0 : (direction < 0 ? -1 : 1);
  return (current + step + length) % length;
}

export function renderSlashMenu(items, selectedIndex = 0, width = 80) {
  const lineWidth = Math.max(16, Math.floor(width) - 3);
  const rows = [muted(truncateText("  ── Slash commands ─────────────────────────", lineWidth))];
  if (!items.length) {
    rows.push(muted("    No matching command · try /help"));
  } else {
    const commandWidth = Math.max(...items.map((item) => displayWidth(item.command)), 0);
    items.forEach((item, index) => {
      const marker = index === selectedIndex ? "  › " : "    ";
      const command = `${item.command}${" ".repeat(Math.max(1, commandWidth - displayWidth(item.command) + 2))}`;
      const line = truncateText(`${marker}${command}${sanitizeTerminalText(item.description)}`, lineWidth);
      rows.push(index === selectedIndex ? cyan(line) : muted(line));
    });
  }
  rows.push(muted(truncateText("  ↑/↓ select · Tab complete · Enter run · Esc close", lineWidth)));
  return rows.join("\n");
}

export function renderSetupWizard({ values, selectedIndex = 0, inputTarget = "", inputValue = "", error = "", width = 80 } = {}) {
  const maxWidth = Math.max(24, Math.floor(width) - 4);
  const rows = [
    bold(truncateText("  ┌─ RCMB TERMINAL SETUP ─────────────────────────────", maxWidth)),
    muted(truncateText("  Configure launch defaults · saved in your local user config", maxWidth)),
    "",
  ];
  if (inputTarget) {
    const label = inputTarget === "python" ? "Python executable" : "Memory directory";
    rows.push(cyan(`  ${label}`));
    rows.push(`  > ${truncateText(inputValue, maxWidth - 4)}`);
    rows.push(muted("  Enter save · Esc back · Ctrl+U clear"));
  } else {
    const entries = [
      { label: "Python executable", value: values.python },
      { label: "Offline mode", value: values.offline ? "ON" : "OFF" },
      { label: "Memory directory", value: values.memoryDir || "(RCMB default)" },
      { label: "Save & apply / restart", value: "" },
      { label: "Reset to detected defaults", value: "" },
      { label: "Cancel", value: "" },
    ];
    entries.forEach((entry, index) => {
      const marker = index === selectedIndex ? "  › " : "    ";
      const content = entry.value ? `${entry.label}: ${sanitizeTerminalText(entry.value)}` : entry.label;
      const line = truncateText(`${marker}${content}`, maxWidth);
      rows.push(index === selectedIndex ? cyan(line) : line);
    });
    rows.push("");
    rows.push(muted(truncateText("  ↑/↓ select · Enter edit/toggle/apply · Esc cancel", maxWidth)));
    rows.push(muted(truncateText("  Changing memory directory does not move or copy existing data.", maxWidth)));
    rows.push(muted(truncateText("  AI_AGAIN_PYTHON / AI_AGAIN_OFFLINE / AI_AGAIN_MEMORY override next launch.", maxWidth)));
  }
  if (error) rows.push(red(`  ${truncateText(error, maxWidth - 2)}`));
  rows.push(muted(truncateText("  └──────────────────────────────────────────────────", maxWidth)));
  return rows.join("\n");
}

export class StatusSpinner {
  constructor(stream = process.stdout, { interval = 90 } = {}) {
    this.stream = stream;
    this.interval = interval;
    this.frames = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"];
    this.frameIndex = 0;
    this.message = "กำลังประมวลผล";
    this.timer = null;
  }

  start(message = "กำลังประมวลผล") {
    this.message = sanitizeTerminalText(message).replace(/\n/g, " ");
    this.frameIndex = 0;
    if (this.stream.isTTY && COLOR_ENABLED) this.stream.write("\u001b[?25l");
    this.draw();
    if (!this.timer) this.timer = setInterval(() => this.draw(), this.interval);
    this.timer.unref?.();
  }

  update(message) {
    this.message = sanitizeTerminalText(message).replace(/\n/g, " ");
    this.draw();
  }

  draw() {
    if (!this.stream.isTTY) return;
    const frame = this.frames[this.frameIndex++ % this.frames.length];
    const columns = Number(this.stream.columns) || 80;
    const message = truncateText(this.message, Math.max(1, columns - 4));
    const label = `  ${cyan(frame)} ${message}`;
    this.stream.write(`\r\u001b[2K${label}`);
  }

  stop() {
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    if (this.stream.isTTY) this.stream.write("\r\u001b[2K\u001b[?25h");
  }
}
