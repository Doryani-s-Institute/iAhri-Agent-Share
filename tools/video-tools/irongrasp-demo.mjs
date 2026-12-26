import { mkdir, readFile } from "node:fs/promises";
import path from "node:path";
import { parseArgs } from "node:util";
import { chromium } from "./node_modules/playwright-core/index.mjs";
import { resolveBrowser } from "../browser.mjs";

const source = new URL("./templates/irongrasp.html", import.meta.url);
const { values: options, positionals } = parseArgs({
  allowPositionals: true,
  options: {
    preview: { type: "boolean" },
    "check-only": { type: "boolean" },
    item: { type: "string" },
    variant: { type: "string" },
    "cue-plan": { type: "string" },
    chrome: { type: "string" },
  },
});
if (positionals.length > 1) throw new Error("Expected at most one output directory.");
const output = path.resolve(positionals[0] ?? "irongrasp-video");
const previewOnly = options.preview;
const readJson = async file => JSON.parse((await readFile(file, "utf8")).replace(/^\uFEFF/, ""));
const variant = options.variant;
const itemSource = options.item ? await readJson(options.item) : null;
if (variant && !itemSource?.variants?.[variant]) throw new Error(`Unknown item variant: ${variant}`);
const item = variant ? { ...itemSource, ...itemSource.variants[variant] } : itemSource;

const limits = { rare: 3, magic: 1, normal: 0 };
function prepareAffixes(item) {
  if (!Object.hasOwn(limits, item.rarity)) throw new Error(`Invalid rarity: ${item.rarity}`);
  const limit = limits[item.rarity];
  const groups = [["prefixes", "前缀"], ["suffixes", "后缀"]].map(([group, label]) => {
    const affixes = item.affixes[group] ?? [];
    if (!Array.isArray(affixes) || affixes.length > limit) {
      throw new Error(`${item.rarity} allows ${limit} ${group}.`);
    }
    return Array.from({ length: limit }, (_, index) => {
      const affix = affixes[index] ?? { state: "any" };
      switch (affix.state) {
        case "mod":
        case "revealed":
          if (typeof affix.text !== "string" || !affix.text.trim()) {
            throw new Error(`Missing text for ${group} slot ${index + 1}.`);
          }
          return affix;
        case "empty":
          return { state: affix.state, text: `空${label}` };
        case "any":
          return { state: affix.state, text: `任意${label}` };
        case "unrevealed":
          if (!item.runeSprites?.[group]) throw new Error(`A rune sprite is required for ${group}.`);
          return { state: affix.state, text: "", label: `未揭露亵渎${label}`, sprite: item.runeSprites[group] };
        default:
          throw new Error(`Invalid affix state: ${affix.state}`);
      }
    });
  });
  const rows = groups.flat();
  const desecratedCount = rows.filter(row => row.state === "revealed" || row.state === "unrevealed").length;
  if (desecratedCount > 1) {
    throw new Error(`PoE2 items allow at most 1 desecrated affix (revealed + unrevealed), got ${desecratedCount}.`);
  }
  return { rows, prefixCount: groups[0].length };
}
const affixes = item?.affixes ? prepareAffixes(item) : null;
const cardItem = affixes ? { ...item, englishName: item.englishName ?? "", mods: affixes.rows.map(row => row.text) } : item;
const fps = 30;
const cueRows = affixes
  ? affixes.rows.map((row, modIndex) => ({ ...row, modIndex })).filter(row => row.state === "mod" || row.state === "revealed")
  : (item ? item.mods : ["示例四", "示例五"]).map(text => ({ text }));
const timings = [
  { captionAt: 1.95, start: 2.16, end: 3.56 },
  { captionAt: 3.56, start: 3.76, end: 5.64 },
];
const defaultCues = cueRows.slice(0, 2).map(({ text, modIndex }, index) => ({
  ...timings[index], name: text, modIndex, caption: item?.captions?.[index],
}));

async function readCuePlan(planPath) {
  const plan = await readJson(planPath);
  const clipStart = plan.clip_start ?? 0;
  const duration = plan.duration ?? 6;
  if (!Number.isFinite(clipStart) || clipStart < 0 ||
      !Number.isFinite(duration) || duration < 1 ||
      Math.abs(Math.round(duration * fps) - duration * fps) > 1e-7) {
    throw new Error("Clip start must be nonnegative and duration must be at least 1 second on a 30 fps frame boundary.");
  }
  if (typeof plan.captions !== "string" || !Array.isArray(plan.cues) || !plan.cues.length) {
    throw new Error("The cue plan requires a captions file and at least one cue.");
  }
  const { captions } = await readJson(path.resolve(path.dirname(planPath), plan.captions));
  if (!Array.isArray(captions)) throw new Error("Invalid captions file.");
  const captionById = new Map(captions.map(caption => [caption.id, caption]));
  if (captionById.size !== captions.length) throw new Error("Caption IDs must be unique.");
  const relative = seconds => Number((seconds - clipStart).toFixed(9));
  const cues = plan.cues.map(cue => {
    const caption = captionById.get(cue.caption_id);
    if (!caption || !Number.isFinite(caption.t0) || !Number.isFinite(caption.t1) ||
        caption.t0 >= caption.t1 || typeof caption.zh !== "string" || !caption.zh.trim()) {
      throw new Error(`Invalid or missing caption ${cue.caption_id}.`);
    }
    const modIndex = cue.line - 1;
    const name = cardItem?.mods[modIndex];
    const eligible = affixes ? ["mod", "revealed"].includes(affixes.rows[modIndex]?.state)
      : !item || (typeof name === "string" && !!name.trim() && (!item.tiers || !!item.tiers[modIndex]));
    if (!Number.isInteger(cue.line) || modIndex < 0 || !eligible) {
      throw new Error(`Line ${cue.line} does not identify a visible affix.`);
    }
    const onset = cue.onset ?? caption.t0;
    const finish = cue.end ?? caption.t1;
    if (!Number.isFinite(onset) || !Number.isFinite(finish) || onset < clipStart ||
        onset < caption.t0 || onset >= caption.t1 || finish <= onset ||
        finish > clipStart + duration || Math.ceil(relative(onset) * fps - 1e-7) / fps >= relative(finish)) {
      throw new Error(`Invalid cue timing for ${cue.caption_id} at line ${cue.line}.`);
    }
    return {
      captionAt: Math.max(0, relative(caption.t0)),
      captionEnd: Math.min(duration, relative(caption.t1)),
      start: relative(onset), end: relative(finish),
      caption: caption.zh, name, modIndex,
    };
  }).sort((a, b) => a.start - b.start);
  if (cues.some((cue, index) => index && cue.start < cues[index - 1].end)) {
    throw new Error("Highlight intervals must not overlap.");
  }
  return { cues, duration };
}

const planned = options["cue-plan"] ? await readCuePlan(options["cue-plan"]) : null;
const { cues, duration } = planned ?? { cues: defaultCues, duration: 6 };
if (options["check-only"]) {
  const desecratedCount = affixes
    ? affixes.rows.filter(row => row.state === "revealed" || row.state === "unrevealed").length
    : 0;
  console.log(JSON.stringify({
    ok: true,
    base: cardItem?.base ?? "default",
    rarity: cardItem?.rarity ?? "default",
    affixRows: affixes ? affixes.rows.length : (cardItem?.mods?.length ?? 0),
    desecratedCount,
    cues: cues.length,
    duration,
  }));
  process.exit(0);
}
if (Object.hasOwn(options, "chrome") && !String(options.chrome).trim()) {
  throw new Error("Invalid --chrome browser path: value cannot be empty.");
}
const executablePath = resolveBrowser(options.chrome);
await mkdir(output, { recursive: true });
const browser = await chromium.launch({ executablePath, headless: true, args: ["--force-color-profile=srgb"] });

try {
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
  await page.goto(source.href);
  await page.waitForFunction(() => window.__ready === true);
  if (!cardItem && await page.locator(".art img").getAttribute("data-missing")) throw new Error("Missing art. Run deploy/art.py or provide --item with local icon.");
  if (cardItem) {
    await page.evaluate(async item => {
      setData(item);
      const art = document.querySelector(".art img");
      art.alt = item.base;
      document.querySelector(".composition").setAttribute("aria-label", item.base);
      await art.decode();
      await document.fonts.ready;
    }, cardItem);
  }
  await page.addStyleTag({ content: `
    body {
      overflow: hidden;
      background: radial-gradient(ellipse at 48% 42%, #30251e 0%, #171419 52%, #0d0d12 86%);
    }
    .composition {
      position: absolute;
      left: 50%;
      top: 46%;
      transform-origin: center;
      border-radius: 4px;
      box-shadow: 0 32px 90px #000b;
    }
    #video-caption {
      position: absolute;
      width: 100%;
      bottom: 66px;
      text-align: center;
      color: #fff2d8;
      font-size: 43px;
      font-weight: 700;
      text-shadow: 0 3px 14px #000c;
    }
    .mods li { transition: none; }
    .mods li.is-muted { opacity: 1; }
    .mods li.is-active {
      background: linear-gradient(90deg, rgb(230 166 79 / var(--pulse)), transparent 88%);
      text-shadow: 0 0 16px #ecbe82a0;
    }
    .composition.rare .heading {
      border-bottom-color: #75613b;
      background: linear-gradient(100deg, #2d271b, #4d3e20 60%, #30281a);
    }
    .composition.rare .name { color: #f4dd90; text-shadow: none; }
    .composition.rare .art {
      background: radial-gradient(ellipse, #5d492e 0%, #30281e 60%, #19161a 100%);
    }
    .composition.magic {
      background: radial-gradient(ellipse at 28% 50%, #242c48, #131520 68%);
    }
    .composition.magic .heading {
      border-bottom-color: #465a8b;
      background:
        linear-gradient(100deg, #20253e, #2d3a61 60%, #222945) padding-box,
        linear-gradient(90deg, #465a8b, #8297d9, #465a8b) border-box;
    }
    .composition.magic .name { color: #adbfff; text-shadow: none; }
    .composition.magic .base { color: #ced8f2; }
    .composition.magic .art {
      border-color: #465a8b;
      background: radial-gradient(ellipse, #3b4a69, #252c43 60%, #161823);
    }
    .composition.magic .tooltip {
      border-color: #6476a8;
      background: linear-gradient(172deg, #242c46, #191d2b 60%, #151823);
    }
    .composition.magic .mods, .composition.magic .mods li.suffix-start { border-color: #465a8b; }
    .magic .mods li.is-active {
      background: linear-gradient(90deg, rgb(126 158 249 / var(--pulse)), transparent 88%);
      color: #edf2ff;
      text-shadow: 0 0 16px #90aaffaa;
    }
    .composition.normal {
      background: radial-gradient(ellipse at 28% 50%, #333439, #151519 68%);
    }
    .composition.normal .heading {
      border-bottom-color: #5c5c64;
      background:
        linear-gradient(100deg, #2b2b31, #3c3d43 60%, #2d2d33) padding-box,
        linear-gradient(90deg, #55555e, #93939d, #55555e) border-box;
    }
    .composition.normal .name { color: #f1f1f4; text-shadow: none; }
    .composition.normal .base { color: #d0d0d7; }
    .composition.normal .art {
      border-color: #5c5c64;
      background: radial-gradient(ellipse, #4d4e56, #303138 60%, #18181e);
    }
    .composition.normal .tooltip {
      border-color: #777781;
      background: linear-gradient(172deg, #2e2e34, #202025 60%, #18181d);
    }
    .normal .defences, .normal .requirement { color: #d3d3db; }
    .composition .name span:empty, .mods:empty { display: none; }
    .equipment .mods li.placeholder { color: #a5a1a8; }
    .equipment .mods li.suffix-start {
      border-top: 1px solid #72583e;
      margin-top: 10px;
      padding-top: 8px;
    }
    .equipment .mods li.suffix-start:not(.is-active)::before { top: calc(50% + 2px); }
    .equipment .tier {
      position: absolute;
      top: 50%;
      right: 4px;
      transform: translateY(-50%);
      border: 1px solid #9b8350;
      border-radius: 3px;
      padding: 1px 7px;
      color: #f4dd90;
      font: 700 16px/1.4 Arial, sans-serif;
    }
    .magic .tier { border-color: #8195d1; color: #b9c9ff; }
    .equipment .mods li.revealed {
      --desecrated-edge: rgb(105 123 49 / 36%);
      background: linear-gradient(90deg, var(--desecrated-edge), transparent 28%, transparent 72%, var(--desecrated-edge));
      color: #d5dfb3;
    }
    .equipment .mods li.revealed.is-active {
      --desecrated-edge: rgb(140 169 64 / calc(0.3 + var(--pulse)));
      color: #efffd3;
      text-shadow: 0 0 14px #acc95999;
    }
    .equipment .mods li.revealed.has-art { isolation: isolate; background: none; }
    .equipment .mods li.revealed.has-art::after {
      content: "";
      position: absolute;
      inset: 0;
      z-index: -1;
      pointer-events: none;
      border: 1px solid transparent;
      border-image-source: var(--revealed-art);
      border-image-slice: 10 140 10 140 fill;
      border-image-width: auto 140px;
      filter: brightness(calc(1 + var(--pulse) * 0.6));
    }
    .equipment .mods li.revealed.has-art.suffix-start::after { top: 4px; }
    .equipment .revealed .tier { border-color: #839b48; color: #cae28b; background: #232d19; }
    .equipment .mods li.unrevealed { min-height: 1.48em; }
    .equipment .mods li.unrevealed::before { display: none; }
    .equipment .mods li.unrevealed.suffix-start { min-height: calc(1.48em + 9px); }
    .equipment .runes {
      position: absolute;
      top: 50%;
      left: 20px;
      transform: translateY(-50%);
      background-repeat: no-repeat;
    }
    .equipment .suffix-start .runes, .equipment .suffix-start .tier { top: calc(50% + 4px); }
  ` });
  await page.evaluate(async ({ cues, item, affixes, duration }) => {
    const composition = document.querySelector(".composition");
    const rows = [...document.querySelectorAll(".mods li")];
    const timedRows = cues.map(cue => ({
      ...cue, modIndex: cue.modIndex ?? rows.findIndex(row => row.firstElementChild.textContent === cue.name),
    }));
    if (timedRows.some(cue => !rows[cue.modIndex])) throw new Error("A cue does not match the shared card.");
    setTimeline(timedRows);
    let runeRows = [];
    if (item) {
      composition.classList.add("equipment", affixes ? item.rarity : "rare");
      const prefixCount = affixes?.prefixCount ?? item.prefixCount;
      if (prefixCount > 0 && rows.length > prefixCount) rows[prefixCount].classList.add("suffix-start");
      rows.forEach((row, index) => {
        const affix = affixes?.rows[index];
        const tier = affix ? affix.tier : item.tiers[index];
        if (affix?.state === "empty" || affix?.state === "any" || (!affix && !tier)) {
          row.classList.add("placeholder");
        }
        if (affix?.state === "revealed") row.classList.add("revealed");
        if (affix?.state === "unrevealed") {
          row.classList.add("unrevealed");
          row.setAttribute("aria-label", affix.label);
          const runes = document.createElement("span");
          runes.className = "runes";
          runes.setAttribute("aria-hidden", "true");
          row.append(runes);
          runeRows.push({ runes, sprite: affix.sprite, phase: Math.random() * affix.sprite.period });
        }
        if (tier) {
          const tag = document.createElement("span");
          tag.className = "tier";
          tag.textContent = tier;
          row.append(tag);
        }
      });
      const revealedRows = rows.filter(row => row.classList.contains("revealed"));
      if (revealedRows.length && item.revealedAsset) {
        const asset = new Image();
        asset.src = item.revealedAsset;
        await asset.decode();
        composition.style.setProperty("--revealed-art", `url("${asset.src}")`);
        for (const row of revealedRows) row.classList.add("has-art");
      }
      for (const { runes, sprite } of runeRows) {
        const asset = new Image();
        asset.src = sprite.path;
        await asset.decode();
        if (asset.naturalWidth !== sprite.width * sprite.frames * 2 || asset.naturalHeight !== sprite.height * 2) {
          throw new Error(`Unexpected sprite dimensions: ${asset.naturalWidth} × ${asset.naturalHeight}`);
        }
        runes.style.width = `${sprite.width}px`;
        runes.style.height = `${sprite.height}px`;
        runes.style.backgroundImage = `url("${asset.src}")`;
        runes.style.backgroundSize = `${sprite.width * sprite.frames}px ${sprite.height}px`;
      }
      fitTooltip();
      const tooltip = composition.querySelector(".tooltip");
      const decoratedRows = rows.filter(row => row.querySelector(".tier"));
      const extraWidth = Math.max(0, ...decoratedRows.map(row => {
        const labelRight = row.firstElementChild.getBoundingClientRect().right;
        const decorationLeft = row.querySelector(".tier").getBoundingClientRect().left;
        return Math.ceil(labelRight + 16 - decorationLeft);
      }));
      const runeWidth = Math.max(0, ...runeRows.map(({ sprite }) => sprite.width + 102));
      tooltip.style.setProperty("--tooltip-width", `${Math.max(runeWidth, tooltip.offsetWidth + extraWidth)}px`);
    }

    const caption = document.createElement("div");
    caption.id = "video-caption";
    document.body.append(caption);
    const scale = Math.min(1600 / composition.offsetWidth, 755 / composition.offsetHeight);
    const clamp = (x) => Math.max(0, Math.min(1, x));
    const progress = (t, start, length) => clamp((t - start) / length);
    const ease = (x) => 1 - (1 - x) ** 3;
    const pulse = (t, at, width) => Math.max(0, 1 - Math.abs(t - at) / width);
    window.videoSeek = (t) => {
      seek(t);
      const entry = ease(progress(t, 0.12, 0.54));
      const exit = progress(t, duration - 0.32, 0.32);
      const overshoot = pulse(t, 0.59, 0.17) * 0.025;
      composition.style.opacity = entry * (1 - exit);
      composition.style.transform = `translate(-50%, -50%) translateY(${(1 - entry) * 32 - exit * 16}px) scale(${scale * (0.88 + entry * 0.12 + overshoot - exit * 0.02)})`;
      const active = timedRows.find(cue => t >= cue.start && t < cue.end);
      const since = active ? t - active.start : 0;
      const glow = active ? 0.20 + 0.34 * pulse(since, 0.11, 0.11) + 0.26 * pulse(since, 0.42, 0.15) : 0;
      composition.style.setProperty("--pulse", glow.toFixed(3));
      for (const { runes, sprite, phase } of runeRows) {
        const frame = Math.floor((((t + phase) % sprite.period) / sprite.period) * (sprite.frames - 1));
        runes.style.backgroundPosition = `${-frame * sprite.width}px 0px`;
      }
      const current = timedRows.findLast(cue => t >= cue.captionAt && (cue.captionEnd === undefined || t < cue.captionEnd));
      caption.textContent = current?.caption ?? current?.name ?? "";
      caption.style.opacity = current ? ease(progress(t, current.captionAt, 0.18)) * (1 - exit) : 0;
    };
  }, { cues, item, affixes, duration });

  const expectedRows = affixes?.rows ?? item?.mods.map((text, index) => ({ text, tier: item.tiers[index] }));
  const prefixCount = affixes?.prefixCount ?? item?.prefixCount;
  const expectedSplit = prefixCount > 0 && expectedRows.length > prefixCount ? 1 : 0;
  const cardTime = Math.min(1.4, duration / 2);
  const runeTime = Math.min(2.1, duration * 0.8);
  const checkpoints = planned ? [cardTime, runeTime, ...cues.flatMap(cue => [
    Math.max(0, cue.start - 1 / fps), cue.start, cue.end,
  ])] : [1.4, 2.1, 2.27, 3.65, 3.87];
  let runeOverview;
  for (const time of checkpoints) {
    const expectedCue = cues.find(cue => cue.start <= time && time < cue.end);
    const state = await page.evaluate(time => {
      window.videoSeek(time);
      const rows = [...document.querySelectorAll(".mods li")];
      const runes = [...document.querySelectorAll(".mods .runes")];
      return {
        labels: rows.map(row => row.firstElementChild.textContent),
        active: rows.flatMap((row, index) => row.classList.contains("is-active") ? [index] : []),
        tiers: [...document.querySelectorAll(".mods .tier")].map(tag => tag.textContent),
        decorationOverlap: [...document.querySelectorAll(".mods .tier")].some(tag =>
          tag.parentElement.firstElementChild.getBoundingClientRect().right >= tag.getBoundingClientRect().left),
        split: document.querySelectorAll(".mods .suffix-start").length,
        dimmed: rows.some(row => getComputedStyle(row).opacity !== "1"),
        clipped: [...document.querySelectorAll(".tooltip, .mods li")].some(e => e.scrollWidth > e.clientWidth),
        artLoaded: document.querySelector(".art img").naturalWidth > 0,
        runeMotion: runes.map(rune => getComputedStyle(rune).backgroundPosition),
        revealed: rows.filter(row => row.classList.contains("revealed")).length,
      };
    }, time);
    const expectedIndex = expectedCue?.modIndex ?? state.labels.indexOf(expectedCue?.name);
    const activeMatches = expectedCue
      ? state.active.length === 1 && state.active[0] === expectedIndex
      : state.active.length === 0;
    if (state.clipped || state.decorationOverlap || state.dimmed || !state.artLoaded || !activeMatches) {
      throw new Error(`Invalid cue or layout at ${time}s: ${JSON.stringify(state)}`);
    }
    if (expectedRows) {
      const expectedTiers = expectedRows.filter(row => row.tier).map(row => row.tier);
      if (state.split !== expectedSplit || state.tiers.join(",") !== expectedTiers.join(",") ||
          state.labels.join("\n") !== expectedRows.map(row => row.text).join("\n") ||
          state.runeMotion.length !== expectedRows.filter(row => row.state === "unrevealed").length ||
          state.revealed !== expectedRows.filter(row => row.state === "revealed").length) {
        throw new Error(`Invalid affix rows at ${time}s: ${JSON.stringify(state)}`);
      }
    }
    if (state.runeMotion.length) {
      const current = JSON.stringify(state.runeMotion);
      if (time === runeTime && current === runeOverview) throw new Error(`Runes did not move at ${time}s.`);
      runeOverview ??= current;
    }
  }
  const stamp = new Date().toISOString().replace(/\D/g, "").slice(0, 14);
  const stills = [["card", cardTime]];
  cues.forEach((cue, index) => {
    const legacyName = item ? `prefix-${index + 1}` : ["iron-grip", "iron-will"][index];
    const slotType = cue.modIndex < prefixCount ? "prefix" : "suffix";
    const slotNumber = cue.modIndex < prefixCount ? cue.modIndex + 1 : cue.modIndex - prefixCount + 1;
    if (planned) {
      stills.push([`cue-${index + 1}-line-${cue.modIndex + 1}`, Math.min(cue.start + 0.11, (cue.start + cue.end) / 2)]);
    } else {
      stills.push([affixes ? `${slotType}-${slotNumber}` : legacyName, cue.start + 0.11]);
    }
  });
  if (affixes?.rows.some(row => row.state === "unrevealed")) stills.push(["unrevealed", Math.min(1.8, duration * 0.75)]);
  for (const [name, time] of stills) {
    await page.evaluate(t => window.videoSeek(t), time);
    await page.screenshot({ path: path.join(output, `${name}-${stamp}.png`) });
  }
  if (!previewOnly) {
    const frames = path.join(output, "frames");
    await mkdir(frames, { recursive: true });
    for (let i = 0; i < Math.round(duration * fps); i++) {
      await page.evaluate(t => window.videoSeek(t), i / fps);
      await page.screenshot({ path: path.join(frames, `f${String(i).padStart(4, "0")}.png`) });
    }
  }
} finally {
  await browser.close();
}
