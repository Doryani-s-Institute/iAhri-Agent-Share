import fs from "node:fs";
import path from "node:path";
import { parseArgs } from "node:util";
import { chromium } from "playwright-core";
import { buildDocument, TEMPLATES } from "./templates/index.mjs";

const { values: opts } = parseArgs({
  options: {
    template: { type: "string", short: "t" },
    data: { type: "string", short: "d" },
    out: { type: "string", short: "o" },
    scale: { type: "string" },
    width: { type: "string" },
    "tier-style": { type: "string" },
    game: { type: "string", default: "poe2" },
    transparent: { type: "boolean", default: false },
    "html-out": { type: "string" },
    help: { type: "boolean", short: "h", default: false },
  },
});

if (opts.help || !opts.data || !opts.out) {
  console.log(`Usage:
  node render-card.mjs --data <input.json> --out <output.png|dir> [options]

Options:
  -t, --template <name>   Template: ${Object.keys(TEMPLATES).join(" | ")} (can also be set in JSON)
  -d, --data <file>       JSON file (single object or array of objects for batch rendering)
  -o, --out <path>        Output PNG file (single) or directory (batch)
  --scale <number>        Device scale factor (default: 2)
  --width <number>        Override card width in px
  --game <poe2|poe1>      Icon lookup game preference (default: poe2)
  --transparent           Export with transparent background
  --html-out <file>       Optional path to save generated HTML (single mode)
`);
  process.exit(opts.help ? 0 : 1);
}

function findBrowserExecutable() {
  const envPath = process.env.CARD_BROWSER_PATH;
  if (envPath && fs.existsSync(envPath)) return envPath;
  const candidates = [
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
    "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }
  return undefined;
}

const dataPath = path.resolve(opts.data);
const baseDir = path.dirname(dataPath);
const raw = JSON.parse(fs.readFileSync(dataPath, "utf8").replace(/^\uFEFF/, ""));
const jobs = Array.isArray(raw) ? raw : [raw];
const isBatch = Array.isArray(raw);
const defaultScale = opts.template === "gear-small" || (!isBatch && jobs[0]?.template === "gear-small") ? 1.25 : 2;
const scale = Math.max(1, Math.min(4, Number(opts.scale) || defaultScale));

const executablePath = findBrowserExecutable();
const browser = await chromium.launch({
  headless: true,
  ...(executablePath ? { executablePath } : {}),
});

try {
  const context = await browser.newContext({
    viewport: { width: 1600, height: 1200 },
    deviceScaleFactor: scale,
  });
  const page = await context.newPage();

  for (let i = 0; i < jobs.length; i++) {
    const job = { ...jobs[i] };
    if (opts.width) job.width = Number(opts.width);
    const tpl = opts.template || job.template;
    if (!tpl) {
      throw new Error(`Job #${i + 1} missing "template" field (or pass --template).`);
    }
    const transparent = Boolean(opts.transparent || job.transparent);
    const html = buildDocument(tpl, job, {
      transparent,
      game: job.game || opts.game,
      baseDir,
      tierStyle: opts["tier-style"] || job.tierStyle,
    });

    const outPath = isBatch
      ? path.resolve(opts.out, job.output || `card-${String(i + 1).padStart(2, "0")}.png`)
      : path.resolve(opts.out);
    fs.mkdirSync(path.dirname(outPath), { recursive: true });

    if (!isBatch && opts["html-out"]) {
      const htmlPath = path.resolve(opts["html-out"]);
      fs.mkdirSync(path.dirname(htmlPath), { recursive: true });
      fs.writeFileSync(htmlPath, html, "utf8");
    }

    await page.setContent(html, { waitUntil: "load" });
    await page.evaluate(async () => {
      await document.fonts.ready;
      const imgs = Array.from(document.images);
      await Promise.all(
        imgs.map((img) =>
          img.complete
            ? Promise.resolve()
            : new Promise((resolve) => {
                img.onload = resolve;
                img.onerror = resolve;
              }),
        ),
      );
    });

    const root = page.locator("#card-root");
    await root.screenshot({
      path: outPath,
      type: "png",
      omitBackground: transparent,
    });
    const box = await root.boundingBox();
    console.log(
      `[OK] ${outPath} (${Math.round((box?.width || 0) * scale)}x${Math.round((box?.height || 0) * scale)}px, template=${tpl}, source=tools/card-renderer/templates/index.mjs)`,
    );
  }
} finally {
  await browser.close();
}
