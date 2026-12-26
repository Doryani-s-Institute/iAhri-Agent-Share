import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createRequire } from "node:module";
import { resolveBrowser } from "../../browser.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const WORKSPACE_ROOT = path.resolve(__dirname, "..", "..", "..");
const DEFAULT_SOLVER_DIR = path.join(__dirname, "resources");
const CLI_EXE = path.join(__dirname, "passive-solver-cli.exe");

const require = createRequire(import.meta.url);
const { chromium } = require(path.join(WORKSPACE_ROOT, "tools", "card-renderer", "node_modules", "playwright-core"));

function parseArgs(argv) {
  const opts = {
    code: "",
    out: "",
    ui: "",
    size: 2560,
    lang: "zh-poe2",
    noJewels: false,
    html: "",
    chrome: undefined,
    chromeProvided: false,
    solverDir: process.env.POE2_PASSIVE_SOLVER_DIR || DEFAULT_SOLVER_DIR,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--code") opts.code = argv[++i] || "";
    else if (a === "--out") opts.out = argv[++i] || "";
    else if (a === "--ui") opts.ui = argv[++i] || "";
    else if (a === "--size") opts.size = Number(argv[++i]) || 2560;
    else if (a === "--lang") opts.lang = argv[++i] || "zh-poe2";
    else if (a === "--no-jewels") opts.noJewels = true;
    else if (a === "--html") opts.html = argv[++i] || "";
    else if (a === "--chrome") {
      opts.chromeProvided = true;
      opts.chrome = i + 1 < argv.length ? argv[++i] : "";
    } else if (a.startsWith("--chrome=")) {
      opts.chromeProvided = true;
      opts.chrome = a.slice("--chrome=".length);
    } else if (a === "--solver-dir") opts.solverDir = argv[++i] || opts.solverDir;
  }
  return opts;
}

function findLatestHTML(solverDir) {
  const re = /^poe2-passive-solver_v(\d+)\.html$/i;
  let best = null;
  let bestVer = -1;
  for (const name of fs.readdirSync(solverDir)) {
    const m = re.exec(name);
    if (!m) continue;
    const v = Number(m[1]);
    if (v > bestVer) {
      bestVer = v;
      best = path.join(solverDir, name);
    }
  }
  if (!best) throw new Error(`No poe2-passive-solver_v*.html found in ${solverDir}`);
  return { htmlPath: best, version: bestVer };
}

function normalizeCodeToPOE2J2(rawInput, noJewels, solverDir) {
  let code = (rawInput || "").trim();
  if (code === "-") {
    code = fs.readFileSync(0, "utf-8").trim();
  } else if (code.startsWith("@")) {
    code = fs.readFileSync(code.slice(1), "utf-8").trim();
  }
  const idx = code.indexOf("#share=");
  if (idx !== -1) code = code.slice(idx + 7);
  if (!code) throw new Error("--code is required");

  // Always normalize through CLI if available (supports POE2P2 -> POE2J2 conversion & --no-jewels)
  if (fs.existsSync(CLI_EXE)) {
    const cliArgs = ["--solver-dir", solverDir, "decode", "--code", code];
    if (noJewels) cliArgs.push("--no-jewels");
    const out = execFileSync(CLI_EXE, cliArgs, { encoding: "utf-8" });
    const parsed = JSON.parse(out);
    if (!parsed.ok || !parsed.poe2j2) {
      throw new Error(`CLI decode failed: ${parsed.error || "unknown error"}`);
    }
    return {
      poe2j2: parsed.poe2j2,
      socketCodes: parsed.socket_codes || [],
      allocatedCount: (parsed.plan && parsed.plan.allocated ? parsed.plan.allocated.length : 0),
    };
  }
  if (!code.startsWith("POE2J2:") && !code.startsWith("POE2J1:")) {
    throw new Error("POE2P2 code requires passive-solver-cli.exe to convert to POE2J2");
  }
  return { poe2j2: code, socketCodes: [], allocatedCount: 0 };
}

function verifyPng(filePath) {
  if (!fs.existsSync(filePath)) throw new Error(`PNG not created: ${filePath}`);
  const buf = fs.readFileSync(filePath);
  if (buf.length < 16384) throw new Error(`PNG suspiciously small (${buf.length} bytes): ${filePath}`);
  const sig = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
  for (let i = 0; i < sig.length; i++) {
    if (buf[i] !== sig[i]) throw new Error(`Invalid PNG header: ${filePath}`);
  }
  const width = buf.readUInt32BE(16);
  const height = buf.readUInt32BE(20);
  return { bytes: buf.length, width, height };
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (!opts.out && !opts.ui) {
    throw new Error("At least one of --out <hd.png> or --ui <ui.png> is required");
  }

  const { htmlPath, version } = opts.html
    ? { htmlPath: path.resolve(opts.html), version: 0 }
    : findLatestHTML(opts.solverDir);
  const { poe2j2, socketCodes, allocatedCount } = normalizeCodeToPOE2J2(opts.code, opts.noJewels, opts.solverDir);

  if (opts.chromeProvided && !String(opts.chrome).trim()) {
    throw new Error("Invalid --chrome browser path: value cannot be empty.");
  }
  const executablePath = resolveBrowser(opts.chrome);

  const browser = await chromium.launch({
    executablePath,
    headless: true,
    args: ["--no-sandbox", "--disable-gpu-sandbox", "--allow-file-access-from-files"],
  });

  try {
    const context = await browser.newContext({
      viewport: { width: 1920, height: 1080 },
      deviceScaleFactor: 2,
      acceptDownloads: true,
    });
    const page = await context.newPage();
    await page.addInitScript(({ lang, size }) => {
      try {
        localStorage.setItem("poe2_ps_prefs_v2", JSON.stringify({ language: lang, exportSize: size }));
      } catch (_) {}
    }, { lang: opts.lang, size: opts.size });

    const url = `${pathToFileURL(htmlPath).href}#share=${poe2j2}`;
    await page.goto(url, { waitUntil: "load", timeout: 30000 });
    await page.waitForTimeout(1400);

    const report = {
      ok: true,
      html_path: htmlPath,
      html_version: version,
      allocated_count: allocatedCount,
      socket_codes: socketCodes,
    };

    if (opts.out) {
      const outPath = path.resolve(opts.out);
      fs.mkdirSync(path.dirname(outPath), { recursive: true });
      const otherBtn = page.locator("button:has-text('其它')").first();
      if (await otherBtn.count()) {
        await otherBtn.click();
        await page.waitForTimeout(200);
      }
      const pngBtn = page.locator("#menuExportPNG, button:has-text('导出高清图片'), button:has-text('匯出高清圖片')").first();
      if (!(await pngBtn.count())) {
        throw new Error("Export PNG menu button (#menuExportPNG) not found in planner HTML");
      }
      const [dl] = await Promise.all([
        page.waitForEvent("download", { timeout: 20000 }),
        pngBtn.click(),
      ]);
      await dl.saveAs(outPath);
      report.hd_png = { path: outPath, ...verifyPng(outPath) };
      await page.keyboard.press("Escape");
      await page.waitForTimeout(150);
    }

    if (opts.ui) {
      const uiPath = path.resolve(opts.ui);
      fs.mkdirSync(path.dirname(uiPath), { recursive: true });
      await page.mouse.move(960, 560);
      for (let i = 0; i < 3; i++) {
        await page.mouse.wheel(0, 180);
        await page.waitForTimeout(70);
      }
      await page.waitForTimeout(300);
      await page.screenshot({ path: uiPath, fullPage: false });
      report.ui_png = { path: uiPath, ...verifyPng(uiPath) };
    }

    console.log(JSON.stringify(report, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch((err) => {
  console.log(JSON.stringify({ ok: false, error: String(err && err.message ? err.message : err) }, null, 2));
  process.exit(1);
});
