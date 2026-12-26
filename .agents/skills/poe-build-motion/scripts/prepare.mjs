import fs from 'node:fs/promises';
import path from 'node:path';

const [command, ...args] = process.argv.slice(2);
const read = async filename => (await fs.readFile(filename, 'utf8')).replace(/^\uFEFF/, '');

function requireValue(condition, message) {
  if (!condition) throw new Error(message);
}

function seconds(hours, minutes, whole, fraction) {
  return Number(hours) * 3600 + Number(minutes) * 60 + Number(whole) + Number(fraction) / 1000;
}

async function importSrt(input, output) {
  const raw = (await read(input)).replace(/\r\n?/g, '\n').trim();
  requireValue(raw, 'SRT 为空');
  const transcript = raw.split(/\n[ \t]*\n+/).map((block, index) => {
    const match = /^(?:\d+[ \t]*\n)?(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})[ \t]+-->[ \t]+(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})(?:[ \t][^\n]*)?\n([\s\S]+)$/.exec(block.trim());
    requireValue(match, `第 ${index + 1} 个字幕块格式错误`);
    const start = seconds(...match.slice(1, 5));
    const end = seconds(...match.slice(5, 9));
    requireValue(start < end, `第 ${index + 1} 个字幕块时长无效`);
    return { id: `L${String(index + 1).padStart(3, '0')}`, start, end, text: match[9].trim() };
  });
  await fs.writeFile(output, JSON.stringify({ source: path.basename(input), transcript }, null, 2) + '\n', { flag: 'wx' });
  console.log(`已导入 ${transcript.length} 句 → ${output}`);
}

async function checkPlan(filename) {
  const { duration, shots } = JSON.parse(await read(filename));
  requireValue(Number.isFinite(duration) && duration > 0 && Array.isArray(shots), '需要有效的 duration 和 shots');
  const folder = await fs.realpath(path.dirname(filename));
  const ids = new Set();
  const laneEnds = [0, 0];
  let lastStart = 0;
  const checkImage = async (image, id) => {
    if (image === undefined) return;
    requireValue(typeof image === 'string' && image.split('/').every(part => part && part !== '.' && part !== '..') && !/[\\:#?%]/.test(image), `${id} 的图片必须使用计划目录内的相对路径`);
    const real = await fs.realpath(path.join(folder, image));
    const relative = path.relative(folder, real);
    requireValue(relative && relative !== '..' && !relative.startsWith('..' + path.sep) && !path.isAbsolute(relative) && (await fs.stat(real)).isFile(), `${id} 的图片路径无效`);
  };
  for (const shot of shots) {
    const { id, type, start, end, title, lines, image } = shot;
    requireValue(typeof id === 'string' && id.trim() && !ids.has(id), '镜头 ID 缺失或重复');
    ids.add(id);
    requireValue(['item', 'skill-chain', 'mechanic', 'compare'].includes(type), `${id} 的镜头类型无效`);
    requireValue(Number.isFinite(start) && Number.isFinite(end) && start >= lastStart && start < end && end <= duration, `${id} 时段越界或乱序`);
    const lane = laneEnds.findIndex(laneEnd => laneEnd <= start);
    requireValue(lane !== -1, `${id} 同一时刻最多显示两张卡片`);
    requireValue(typeof title === 'string' && title.trim() && Array.isArray(lines) && lines.length > 0, `${id} 缺少标题或要点`);
    lastStart = start;
    laneEnds[lane] = end;
    await checkImage(image, id);
    let lastAt = start;
    for (const { text, at, image: lineImage } of lines) {
      requireValue(typeof text === 'string' && text.trim() && Number.isFinite(at) && at >= lastAt && at < end, `${id} 的要点文字或时间无效`);
      lastAt = at;
      await checkImage(lineImage, id);
    }
  }
  console.log(`通过：${shots.length} 个镜头，时长 ${duration} 秒`);
}

const hosts = { poe1: ['poedb.tw', 'cdn.poedb.tw'], poe2: ['poe2db.tw', 'cdn.poe2db.tw'] };

function signature(bytes) {
  if (bytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]))) return 'png';
  if (bytes.subarray(0, 4).toString() === 'RIFF' && bytes.subarray(8, 12).toString() === 'WEBP') return 'webp';
  if (bytes[0] === 255 && bytes[1] === 216 && bytes[2] === 255) return 'jpg';
  if (['GIF87a', 'GIF89a'].includes(bytes.subarray(0, 6).toString())) return 'gif';
  return '';
}

async function download(game, entry, image, output) {
  const page = new URL(entry);
  const asset = new URL(image);
  const allowed = url => url.protocol === 'https:' && !url.port && !url.username && !url.password;
  requireValue(allowed(page) && allowed(asset) && hosts[game]?.[0] === page.hostname && hosts[game].includes(asset.hostname), '条目与原图须使用对应代的编年史 HTTPS 地址');
  const response = await fetch(asset, {
    headers: { Accept: 'image/webp,image/png,image/jpeg,image/gif', Referer: page.href, 'User-Agent': 'Mozilla/5.0' },
    redirect: 'error',
    signal: AbortSignal.timeout(20000),
  });
  requireValue(response.ok && response.body, `下载失败 HTTP ${response.status}`);
  const chunks = [];
  let size = 0;
  for await (const chunk of response.body) {
    size += chunk.length;
    requireValue(size <= 12 * 1024 * 1024, '图像超过 12 MiB');
    chunks.push(chunk);
  }
  const bytes = Buffer.concat(chunks);
  const format = signature(bytes);
  const extension = path.extname(output).slice(1).toLowerCase().replace(/^jpeg$/, 'jpg');
  requireValue(format && format === extension, `文件内容与输出扩展名不符，识别到 ${format || '未知格式'}`);
  await fs.mkdir(path.dirname(output), { recursive: true });
  await fs.writeFile(output, bytes, { flag: 'wx' });
  console.log(`${game} ${bytes.length} bytes → ${output}`);
}

try {
  if (command === 'srt' && args.length === 2) await importSrt(...args);
  else if (command === 'check' && args.length === 1) await checkPlan(...args);
  else if (command === 'image' && args.length === 4) await download(...args);
  else throw new Error('用法\n  prepare.mjs srt INPUT.srt OUTPUT.json\n  prepare.mjs check PLAN.json\n  prepare.mjs image poe1|poe2 ENTRY_URL IMAGE_URL OUTPUT');
} catch (error) {
  console.error(error.message, error.cause?.message ?? '');
  process.exitCode = 1;
}
