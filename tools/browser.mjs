import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const DEFAULT_PROJECT_ROOT = path.resolve(__dirname, "..");

const PORTABLE_REL_PATH = path.join("tools", "runtime", "browser", "chrome-headless-shell.exe");
const ENV_PATH_KEYS = ["POE_BROWSER_PATH", "CARD_BROWSER_PATH"];
const SYSTEM_ROOT_ENV_KEYS = ["ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"];
const SYSTEM_BROWSER_REL_PATHS = [
  path.join("Microsoft", "Edge", "Application", "msedge.exe"),
  path.join("Google", "Chrome", "Application", "chrome.exe"),
];

export const BROWSER_ERROR_CODES = Object.freeze({
  INVALID_EXPLICIT: "BROWSER_INVALID_EXPLICIT",
  NOT_FOUND: "BROWSER_NOT_FOUND",
});

export class BrowserResolutionError extends Error {
  constructor(message, { code, exitCode, source, candidatePath } = {}) {
    super(message);
    this.name = "BrowserResolutionError";
    this.code = code ?? BROWSER_ERROR_CODES.NOT_FOUND;
    this.exitCode = exitCode ?? (this.code === BROWSER_ERROR_CODES.INVALID_EXPLICIT ? 1 : 2);
    this.source = source ?? "auto";
    if (candidatePath !== undefined) {
      this.candidatePath = candidatePath;
    }
  }
}

function defaultIsFile(targetPath) {
  try {
    return fs.statSync(targetPath).isFile();
  } catch {
    return false;
  }
}

function getEnv(env, key) {
  if (!env || typeof env !== "object") return undefined;
  if (typeof env[key] === "string") return env[key];
  const lower = key.toLowerCase();
  for (const k of Object.keys(env)) {
    if (k.toLowerCase() === lower && typeof env[k] === "string") {
      return env[k];
    }
  }
  return undefined;
}

function unwrapMatchingQuotes(raw) {
  let value = raw.trim();
  while (value.length >= 2) {
    const first = value[0];
    const last = value[value.length - 1];
    if ((first === '"' && last === '"') || (first === "'" && last === "'")) {
      value = value.slice(1, -1).trim();
    } else {
      break;
    }
  }
  return value;
}

function resolveExplicitCandidate(raw, source, cwd, isFile) {
  const trimmed = raw.trim();
  const unwrapped = unwrapMatchingQuotes(trimmed);
  if (!unwrapped) {
    throw new BrowserResolutionError(
      `Invalid ${source} browser path: path is empty (${JSON.stringify(raw)}).`,
      { code: BROWSER_ERROR_CODES.INVALID_EXPLICIT, exitCode: 1, source, candidatePath: raw },
    );
  }
  if (trimmed !== unwrapped && !trimmed.startsWith('"')) {
    const literalAbs = path.resolve(cwd, trimmed);
    if (isFile(literalAbs)) return literalAbs;
  }
  const absPath = path.resolve(cwd, unwrapped);
  if (!isFile(absPath)) {
    throw new BrowserResolutionError(
      `Invalid ${source} browser path: "${absPath}" does not exist or is not a file.`,
      { code: BROWSER_ERROR_CODES.INVALID_EXPLICIT, exitCode: 1, source, candidatePath: absPath },
    );
  }
  return absPath;
}

/**
 * Synchronously resolve a Chromium/Edge browser executable absolute path.
 *
 * Priority:
 * 1. explicit (--chrome)
 * 2. POE_BROWSER_PATH (disabled when POE_BROWSER=portable)
 * 3. CARD_BROWSER_PATH (disabled when POE_BROWSER=portable)
 * 4. <projectRoot>/tools/runtime/browser/chrome-headless-shell.exe
 * 5. System Edge/Chrome under ProgramFiles(x86), ProgramFiles, LOCALAPPDATA (disabled when POE_BROWSER=portable)
 *
 * @param {string | undefined | null} explicit
 * @param {{ env?: Record<string, string | undefined>, projectRoot?: string, cwd?: string, isFile?: (p: string) => boolean }} [options]
 * @returns {string}
 */
export function resolveBrowser(explicit, options = {}) {
  const env = options.env ?? process.env;
  const cwd = options.cwd ? path.resolve(options.cwd) : process.cwd();
  const projectRoot = options.projectRoot
    ? path.resolve(cwd, options.projectRoot)
    : DEFAULT_PROJECT_ROOT;
  const isFile = options.isFile ?? defaultIsFile;

  if (explicit !== undefined && explicit !== null) {
    if (typeof explicit !== "string") {
      throw new BrowserResolutionError(
        `Invalid --chrome browser path: expected a string path, received ${typeof explicit}.`,
        { code: BROWSER_ERROR_CODES.INVALID_EXPLICIT, exitCode: 1, source: "--chrome" },
      );
    }
    if (explicit !== "") {
      return resolveExplicitCandidate(explicit, "--chrome", cwd, isFile);
    }
  }

  const mode = unwrapMatchingQuotes(getEnv(env, "POE_BROWSER") ?? "").toLowerCase();
  const portableOnly = mode === "portable";

  if (!portableOnly) {
    for (const envKey of ENV_PATH_KEYS) {
      const rawEnvPath = getEnv(env, envKey);
      if (typeof rawEnvPath === "string" && rawEnvPath.trim() !== "") {
        return resolveExplicitCandidate(rawEnvPath, envKey, cwd, isFile);
      }
    }
  }

  const portablePath = path.join(projectRoot, PORTABLE_REL_PATH);
  if (isFile(portablePath)) {
    return portablePath;
  }

  const systemCandidates = [];
  if (!portableOnly) {
    const seenRoots = new Set();
    for (const envKey of SYSTEM_ROOT_ENV_KEYS) {
      const rawRoot = getEnv(env, envKey);
      if (typeof rawRoot !== "string") continue;
      const unwrappedRoot = unwrapMatchingQuotes(rawRoot);
      if (!unwrappedRoot) continue;
      const absRoot = path.resolve(cwd, unwrappedRoot);
      const dedupeKey = process.platform === "win32" ? absRoot.toLowerCase() : absRoot;
      if (seenRoots.has(dedupeKey)) continue;
      seenRoots.add(dedupeKey);

      for (const relPath of SYSTEM_BROWSER_REL_PATHS) {
        const candidate = path.join(absRoot, relPath);
        systemCandidates.push(candidate);
        if (isFile(candidate)) {
          return candidate;
        }
      }
    }
  }

  if (portableOnly) {
    throw new BrowserResolutionError(
      `Browser not found in portable mode (POE_BROWSER=portable): expected "${portablePath}". System browsers and environment paths are disabled.`,
      { code: BROWSER_ERROR_CODES.NOT_FOUND, exitCode: 2, source: "portable", candidatePath: portablePath },
    );
  }

  const checked = [portablePath, ...systemCandidates];
  throw new BrowserResolutionError(
    `No Chromium/Edge browser executable found. Checked: ${checked.join(", ")}. Pass --chrome <path>, set POE_BROWSER_PATH / CARD_BROWSER_PATH, or install tools/runtime/browser/chrome-headless-shell.exe.`,
    { code: BROWSER_ERROR_CODES.NOT_FOUND, exitCode: 2, source: "auto" },
  );
}

function canonicalPath(filePath) {
  const resolved = path.resolve(filePath);
  try {
    return fs.realpathSync(resolved);
  } catch {
    return resolved;
  }
}

function isDirectExecution() {
  if (!process.argv[1]) return false;
  const selfPath = canonicalPath(__filename);
  const entryPath = canonicalPath(process.argv[1]);
  if (process.platform === "win32") {
    return selfPath.toLowerCase() === entryPath.toLowerCase();
  }
  return selfPath === entryPath;
}

function runCli(argv) {
  let parsed;
  try {
    parsed = parseArgs({
      args: argv,
      allowPositionals: false,
      strict: true,
      options: {
        probe: { type: "boolean", default: false },
        chrome: { type: "string" },
        help: { type: "boolean", short: "h", default: false },
      },
    });
  } catch (err) {
    throw new BrowserResolutionError(
      `Invalid CLI arguments: ${err instanceof Error ? err.message : String(err)}`,
      { code: BROWSER_ERROR_CODES.INVALID_EXPLICIT, exitCode: 1, source: "cli" },
    );
  }

  const { values } = parsed;
  if (values.help) {
    process.stdout.write("Usage: node tools/browser.mjs --probe [--chrome <path>]\n");
    return 0;
  }
  if (!values.probe) {
    throw new BrowserResolutionError(
      "Missing required --probe flag. Usage: node tools/browser.mjs --probe [--chrome <path>]",
      { code: BROWSER_ERROR_CODES.INVALID_EXPLICIT, exitCode: 1, source: "cli" },
    );
  }

  const hasChrome = Object.hasOwn(values, "chrome");
  if (hasChrome && !String(values.chrome).trim()) {
    throw new BrowserResolutionError(
      "Invalid --chrome browser path: value cannot be empty.",
      { code: BROWSER_ERROR_CODES.INVALID_EXPLICIT, exitCode: 1, source: "--chrome" },
    );
  }

  const browserPath = resolveBrowser(hasChrome ? values.chrome : undefined);
  process.stdout.write(`${browserPath}\n`);
  return 0;
}

if (isDirectExecution()) {
  try {
    process.exitCode = runCli(process.argv.slice(2));
  } catch (err) {
    const exitCode = err instanceof BrowserResolutionError ? err.exitCode : 1;
    const message = err instanceof Error ? err.message : String(err);
    process.stderr.write(`${message}\n`);
    process.exitCode = exitCode;
  }
}
