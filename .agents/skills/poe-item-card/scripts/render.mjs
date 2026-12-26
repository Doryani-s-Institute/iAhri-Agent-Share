// 逐帧渲染：Playwright 驱动本机 Chrome，按固定时间轴截图，输出 PNG 序列。
// 用法：node oe/render.mjs --page cards/item-card.html --data data/item.json --duration 10
import { createRequire } from 'node:module';
import fs from 'node:fs/promises';
import path from 'node:path';
import { existsSync as hasResolver } from 'node:fs';

const resolverURL = new URL('../../../../tools/browser.mjs', import.meta.url);
const browserOptions = hasResolver(resolverURL)
  ? (await import(resolverURL.href)).resolveBrowser
  : null;
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

function arg(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 ? process.argv[i + 1] : fallback;
}

const pageFile = arg('page', 'cards/item-card.html');
const fps = Number(arg('fps', 30));
const duration = Number(arg('duration', 10));
const width = Number(arg('width', 1920));
const height = Number(arg('height', 1080));
const dataFile = arg('data', null);
const outDir = arg('frames', path.join(__dirname, '..', 'out', 'frames'));
const total = Math.round(fps * duration);
const { chromium } = createRequire(import.meta.url)(arg('playwright', 'playwright-core'));

if (!Number.isSafeInteger(total) || total < 1) throw new Error('Duration and fps must produce at least one frame');
await fs.mkdir(outDir, { recursive: true });
if ((await fs.readdir(outDir)).length) throw new Error(`Frame directory is not empty: ${outDir}`);

const browser = await chromium.launch({
  ...(browserOptions ? { executablePath: browserOptions() } : { channel: 'chrome' }),
  args: ['--hide-scrollbars', '--force-color-profile=srgb', '--disable-lcd-text'],
});
const context = await browser.newContext({
  viewport: { width, height },
  deviceScaleFactor: 1,
  reducedMotion: 'no-preference',
});
const page = await context.newPage();

const fileUrl = 'file:///' + path.resolve(__dirname, pageFile).replace(/\\/g, '/');
await page.goto(fileUrl, { waitUntil: 'load' });

if (dataFile) {
  const data = JSON.parse(await fs.readFile(path.resolve(__dirname, dataFile), 'utf8'));
  await page.evaluate((d) => window.setData(d), data);
}

await page.waitForFunction(() => window.__ready === true, null, { timeout: 20000 });
await page.evaluate(() => document.fonts.ready);
await page.waitForTimeout(250);

const started = Date.now();
for (let i = 0; i < total; i++) {
  await page.evaluate((t) => window.seek(t), i / fps);
  await page.screenshot({
    path: path.join(outDir, `f${String(i + 1).padStart(4, '0')}.png`),
    animations: 'disabled',
    caret: 'hide',
  });
  if ((i + 1) % 60 === 0) {
    process.stdout.write(`  ${i + 1}/${total} 帧  ${((Date.now() - started) / 1000).toFixed(1)}s\n`);
  }
}

await browser.close();
await fs.writeFile(
  path.join(outDir, '..', 'render.json'),
  JSON.stringify({ fps, total, width, height, page: pageFile, data: dataFile }, null, 2),
);
console.log(`完成：${total} 帧 → ${outDir}`);
