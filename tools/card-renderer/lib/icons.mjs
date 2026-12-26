import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WORKSPACE_ROOT = path.resolve(HERE, "..", "..", "..");
const KNOWLEDGE_DIR = path.join(WORKSPACE_ROOT, "poe-knowledge");
const ICON_INDEX_PATH = path.join(KNOWLEDGE_DIR, "icon-index.json");

const MIME_BY_EXT = {
  ".png": "image/png",
  ".webp": "image/webp",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".svg": "image/svg+xml",
  ".gif": "image/gif",
};

const AMBIGUOUS_SPEC_RE = /[+＋/／\\|｜、]|\s+(?:或|or)\s+/i;

const GRANTED_NOTE_BODY =
  "(?:[^()（）]+?\\s*(?:赋予|賦予|自带|自帶|\\bgranted\\b)(?:\\s*技能)?|(?:(?:由\\s*)?(?:装备|裝備|武器|防具|首饰|首飾|传奇|傳奇|暗金)?\\s*)?(?:赋予|賦予|自带|自帶)\\s*[:：]\\s*[^()（）]+|\\b(?:skill\\s+)?granted\\s+by\\s+[^()（）]+)";

const GRANTED_NOTE_SUFFIX_RE = new RegExp(
  `\\s*(?:（\\s*${GRANTED_NOTE_BODY}\\s*）|\\(\\s*${GRANTED_NOTE_BODY}\\s*\\))\\s*$`,
  "i",
);

let cachedLookup = null;

function normalizeGame(game) {
  if (game == null) return "poe2";
  if (typeof game !== "string") return null;
  const g = game.trim().toLowerCase();
  if (g === "poe1" || g === "poe2") return g;
  return null;
}

export function normalizeIconKey(str) {
  return String(str || "")
    .trim()
    .toLowerCase()
    .replace(/[\s_\-'’]+/g, "");
}

export function isAmbiguousIconSpec(spec) {
  if (typeof spec !== "string") return false;
  return AMBIGUOUS_SPEC_RE.test(spec.trim());
}

export function stripEquipmentGrantNote(spec) {
  if (typeof spec !== "string") return "";
  const trimmed = spec.trim();
  if (!trimmed) return "";
  const stripped = trimmed.replace(GRANTED_NOTE_SUFFIX_RE, "").trim();
  return stripped || trimmed;
}

function collectEntryKeys(item) {
  if (!item) return [];
  if (typeof item === "string") return item.trim() ? [item] : [];
  return [
    item.id,
    item.names?.zh_TW,
    item.names?.zh_CN,
    item.names?.en,
  ].filter((v) => typeof v === "string" && v.trim());
}

function registerKeys(map, keys, absPath) {
  for (const k of keys) {
    const nk = normalizeIconKey(k);
    if (!nk || map.has(nk)) continue;
    map.set(nk, absPath);
  }
}

export function buildIconLookup(entries, { knowledgeDir = KNOWLEDGE_DIR } = {}) {
  const byGame = { poe2: new Map(), poe1: new Map() };
  if (!Array.isArray(entries)) return byGame;

  const valid = [];
  for (const entry of entries) {
    if (!entry || typeof entry.path !== "string" || !entry.path.trim()) continue;
    const game = normalizeGame(entry.game);
    if (!game) continue;
    const absPath = path.isAbsolute(entry.path)
      ? entry.path
      : path.join(knowledgeDir, entry.path);
    valid.push({ entry, game, absPath });
  }

  // Pass 1: primary id and trilingual names take precedence over aliases within the same game
  for (const { entry, game, absPath } of valid) {
    registerKeys(byGame[game], collectEntryKeys(entry), absPath);
  }

  // Pass 2: aliases (e.g. multiple skill levels sharing one original image)
  for (const { entry, game, absPath } of valid) {
    if (!Array.isArray(entry.aliases)) continue;
    for (const alias of entry.aliases) {
      registerKeys(byGame[game], collectEntryKeys(alias), absPath);
    }
  }

  return byGame;
}

function getDefaultLookup() {
  if (cachedLookup) return cachedLookup;
  let entries = [];
  if (fs.existsSync(ICON_INDEX_PATH)) {
    try {
      const raw = JSON.parse(
        fs.readFileSync(ICON_INDEX_PATH, "utf8").replace(/^\uFEFF/, ""),
      );
      if (Array.isArray(raw)) entries = raw;
    } catch {
      // Ignore malformed index and degrade gracefully
    }
  }
  cachedLookup = buildIconLookup(entries, { knowledgeDir: KNOWLEDGE_DIR });
  return cachedLookup;
}

export function lookupIconPath(spec, { game = "poe2", lookup } = {}) {
  if (typeof spec !== "string") return null;
  const trimmed = spec.trim();
  if (!trimmed || isAmbiguousIconSpec(trimmed)) return null;

  const targetGame = normalizeGame(game);
  if (!targetGame) return null;

  const tableByGame = lookup ?? getDefaultLookup();
  const gameMap = tableByGame?.[targetGame];
  if (!(gameMap instanceof Map)) return null;

  const direct = gameMap.get(normalizeIconKey(trimmed));
  if (direct) return direct;

  const stripped = stripEquipmentGrantNote(trimmed);
  if (stripped && stripped !== trimmed && !isAmbiguousIconSpec(stripped)) {
    return gameMap.get(normalizeIconKey(stripped)) || null;
  }

  return null;
}

function isExistingFile(filePath) {
  if (!filePath || filePath.includes("\0")) return false;
  try {
    return fs.existsSync(filePath) && fs.statSync(filePath).isFile();
  } catch {
    return false;
  }
}

function toDataUri(filePath) {
  if (!isExistingFile(filePath)) return null;
  const ext = path.extname(filePath).toLowerCase();
  const mime = MIME_BY_EXT[ext] || "application/octet-stream";
  const b64 = fs.readFileSync(filePath).toString("base64");
  return `data:${mime};base64,${b64}`;
}

/**
 * Resolve an icon specifier (file path, URL, or PoE item/gem name) to an inline data URI.
 */
export function resolveIcon(
  spec,
  { game = "poe2", baseDir = process.cwd(), lookup } = {},
) {
  if (!spec || typeof spec !== "string") return null;
  const trimmed = spec.trim();
  if (!trimmed) return null;
  if (/^data:image\//i.test(trimmed) || /^https?:\/\//i.test(trimmed)) return trimmed;

  // 1. Direct file path (absolute or relative to JSON file / workspace)
  const candidates = path.isAbsolute(trimmed)
    ? [trimmed]
    : [
        path.resolve(baseDir, trimmed),
        path.resolve(KNOWLEDGE_DIR, trimmed),
        path.resolve(WORKSPACE_ROOT, trimmed),
      ];
  for (const c of candidates) {
    if (isExistingFile(c)) {
      return toDataUri(c);
    }
  }

  // 2. Per-game lookup in poe-knowledge/icon-index.json (no cross-game fallback)
  const found = lookupIconPath(trimmed, { game, lookup });
  if (found && isExistingFile(found)) {
    return toDataUri(found);
  }
  return null;
}
