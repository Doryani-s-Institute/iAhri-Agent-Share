import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdir, readFile, realpath, rename, rm, stat } from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';
import { existsSync as hasResolver } from 'node:fs';

const resolverURL = new URL('../../../../tools/browser.mjs', import.meta.url);
const browserOptions = hasResolver(resolverURL)
  ? (await import(resolverURL.href)).resolveBrowser
  : null;
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

const require = createRequire(import.meta.url);
const workspace = fileURLToPath(new URL('../../', import.meta.url));
const toolRoots = [path.resolve(workspace, '../../tools'), workspace, process.cwd()];
const preview = fileURLToPath(new URL('../assets/preview.html', import.meta.url));
const origin = 'https://poe-build-motion.invalid';
const previewUrl = `${origin}/preview.html?capture=1`;
const assetTypes = new Map([
  ['.avif', 'image/avif'], ['.gif', 'image/gif'], ['.jpeg', 'image/jpeg'],
  ['.jpg', 'image/jpeg'], ['.png', 'image/png'], ['.svg', 'image/svg+xml'],
  ['.webp', 'image/webp'],
]);
const usage = `node render.mjs --plan PATH --out PATH.mov [--fps 30] [--width 1920] [--height 1080]
                [--chrome PATH] [--ffmpeg PATH] [--playwright PATH] [--start SEC] [--end SEC]`;

async function main() {
  const { values } = parseArgs({
    options: {
      plan: { type: 'string' },
      out: { type: 'string' },
      fps: { type: 'string', default: '30' },
      width: { type: 'string', default: '1920' },
      height: { type: 'string', default: '1080' },
      chrome: { type: 'string' },
      ffmpeg: { type: 'string' },
      playwright: { type: 'string' },
      start: { type: 'string', default: '0' },
      end: { type: 'string' },
      help: { type: 'boolean', short: 'h' },
    },
  });
  if (values.help) {
    console.log(usage);
    return;
  }
  if (!values.plan || !values.out) throw new Error(`请指定 --plan 和 --out。\n${usage}`);

  const planPath = path.resolve(values.plan);
  const output = path.resolve(values.out);
  if (path.extname(output).toLowerCase() !== '.mov') throw new Error('--out 需要使用 .mov 扩展名。');
  const fps = readNumber(values.fps, 'fps');
  const width = readNumber(values.width, 'width');
  const height = readNumber(values.height, 'height');
  if (fps <= 0) throw new Error('--fps 必须大于 0。');
  if (![width, height].every(dimension => Number.isSafeInteger(dimension) && dimension > 0)) {
    throw new Error('--width 和 --height 必须为正整数。');
  }

  const plan = JSON.parse((await readFile(planPath, 'utf8')).replace(/^\uFEFF/u, ''));
  if (!Number.isFinite(plan?.duration) || plan.duration <= 0 || !Array.isArray(plan.shots)) {
    throw new Error('渲染计划需要正数 duration 和 shots 数组。');
  }

  const start = readNumber(values.start, 'start');
  const end = values.end === undefined ? plan.duration : readNumber(values.end, 'end');
  if (start < 0 || end <= start || end > plan.duration) {
    throw new Error(`渲染区间须满足 0 ≤ start < end ≤ ${plan.duration}。`);
  }
  const frameSpan = (end - start) * fps;
  const frames = Math.max(1, Math.ceil(frameSpan - frameSpan * Number.EPSILON * 4));
  if (!Number.isSafeInteger(frames)) throw new Error('渲染帧数超出支持范围。');

  const routes = await prepareRoutes(plan, path.dirname(planPath));
  const images = [...routes].flatMap(([url, { reference }]) => reference ? [{ url, reference }] : []);
  const { chromium } = loadPlaywright(values.playwright);
  const chrome = values.chrome && path.resolve(values.chrome);
  const localFfmpeg = toolRoots
    .map(root => path.join(root, 'video-tools', 'ffmpeg', 'bin', process.platform === 'win32' ? 'ffmpeg.exe' : 'ffmpeg'))
    .find(existsSync);
  const ffmpeg = values.ffmpeg ? path.resolve(values.ffmpeg) : localFfmpeg ?? 'ffmpeg';

  await mkdir(path.dirname(output), { recursive: true });
  const temporary = path.join(path.dirname(output), `.${randomUUID()}.mov`);
  const browser = await chromium.launch({ headless: true, ...(browserOptions ? { executablePath: browserOptions(chrome) } : chrome ? { executablePath: chrome } : { channel: 'chrome' }) });
  try {
    const context = await browser.newContext({
      viewport: { width, height },
      deviceScaleFactor: 1,
      serviceWorkers: 'block',
    });
    await context.route('**/*', async route => {
      const resource = routes.get(route.request().url());
      if (resource) {
        await route.fulfill({ status: 200, contentType: resource.type, path: resource.file });
      } else {
        await route.abort();
      }
    });

    const page = await context.newPage();
    await page.goto(previewUrl);
    await page.evaluate(async ({ plan, images }) => {
      if (typeof window.loadPlan !== 'function' || typeof window.seek !== 'function') {
        throw new Error('预览页面缺少 loadPlan 或 seek API。');
      }
      await Promise.all(images.map(async ({ url, reference }) => {
        const image = new Image();
        image.src = url;
        try {
          await image.decode();
        } catch {
          throw new Error(`无法解码图片 ${reference}。`);
        }
      }));
      await window.loadPlan(plan);
      await document.fonts.ready;
    }, { plan, images });

    console.log(`渲染 ${frames} 帧，${width}×${height}，${fps} fps。`);
    await encode(ffmpeg, temporary, fps, async writeFrame => {
      for (let frame = 0; frame < frames; frame += 1) {
        await page.evaluate(time => window.seek(time), start + frame / fps);
        await writeFrame(await page.screenshot({ omitBackground: true, type: 'png' }));
        if ((frame + 1) % 120 === 0 && frame + 1 < frames) console.log(`已渲染 ${frame + 1}/${frames} 帧。`);
      }
    });
    await rename(temporary, output);
  } finally {
    await Promise.all([browser.close(), rm(temporary, { force: true })]);
  }
  console.log(output);
}

function readNumber(value, flag) {
  const number = Number(value);
  if (!value.trim() || !Number.isFinite(number)) throw new Error(`--${flag} 需要有效数值。`);
  return number;
}

function loadPlaywright(explicit) {
  if (explicit) return require(path.resolve(explicit));
  const local = toolRoots.map(root => path.join(root, 'video-tools', 'node_modules', 'playwright-core')).find(existsSync);
  if (local) return require(local);
  try {
    return require('playwright-core');
  } catch (error) {
    throw new Error('找不到 playwright-core。可用 --playwright 指定包目录。', { cause: error });
  }
}

async function prepareRoutes(plan, directory) {
  const routes = new Map([[previewUrl, { type: 'text/html; charset=utf-8', file: preview }]]);
  const root = await realpath(directory);
  const urls = new Map();
  for (const shot of plan.shots) {
    if (shot?.image !== undefined) shot.image = await registerImage(shot.image);
    if (Array.isArray(shot?.lines)) {
      for (const line of shot.lines) {
        if (line?.image !== undefined) line.image = await registerImage(line.image);
      }
    }
  }
  return routes;

  async function registerImage(reference) {
    if (urls.has(reference)) return urls.get(reference);
    if (typeof reference !== 'string' || /[\\:#?%]/u.test(reference)
        || !reference.split('/').every(part => part && part !== '.' && part !== '..')) {
      throw new Error(`图片须使用渲染计划目录内的相对路径。收到 ${JSON.stringify(reference)}。`);
    }
    const type = assetTypes.get(path.extname(reference).toLowerCase());
    if (!type) throw new Error(`不支持的图片格式 ${reference}。`);
    const file = await realpath(path.resolve(root, reference));
    const relative = path.relative(root, file);
    if (relative === '..' || relative.startsWith(`..${path.sep}`) || path.isAbsolute(relative)) {
      throw new Error(`图片路径超出渲染计划目录 ${reference}。`);
    }
    if (!(await stat(file)).isFile()) throw new Error(`图片路径需要指向文件 ${reference}。`);
    const url = `${origin}/image/${urls.size}`;
    routes.set(url, { type, file, reference });
    urls.set(reference, url);
    return url;
  }
}

async function encode(ffmpeg, output, fps, capture) {
  const child = spawn(ffmpeg, [
    '-hide_banner', '-loglevel', 'error', '-nostdin', '-f', 'image2pipe', '-framerate', String(fps),
    '-c:v', 'png', '-i', 'pipe:0', '-an', '-c:v', 'prores_ks', '-profile:v', '4444',
    '-pix_fmt', 'yuva444p10le', '-alpha_bits', '16', '-movflags', '+faststart', output,
  ], { stdio: ['pipe', 'ignore', 'inherit'], windowsHide: true });

  const completion = new Promise(resolve => {
    child.on('error', resolve);
    child.on('close', (code, signal) => resolve(code === 0 ? null : new Error(`FFmpeg 退出状态 ${signal ?? code}。`)));
  });
  // FFmpeg can close the pipe while a screenshot is in progress. Surface the error from the write or child result.
  child.stdin.on('error', () => {});

  try {
    await capture(frame => new Promise((resolve, reject) => {
      child.stdin.write(frame, error => error ? reject(error) : resolve());
    }));
    child.stdin.end();
  } catch (error) {
    child.kill();
    const failure = await completion;
    throw error.code === 'EPIPE' || error.code === 'ERR_STREAM_DESTROYED' ? failure ?? error : error;
  }
  const failure = await completion;
  if (failure) throw failure;
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
