import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { after, describe, test } from "node:test";
import { fileURLToPath } from "node:url";
import {
  BROWSER_ERROR_CODES,
  BrowserResolutionError,
  resolveBrowser,
} from "../tools/browser.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const BROWSER_MODULE_PATH = path.resolve(__dirname, "..", "tools", "browser.mjs");

const tempRoots = [];

function createTempDir(prefix = "poe-browser-test-") {
  let dir;
  try {
    dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  } catch (error) {
    if (!["EPERM", "EACCES", "ENOENT"].includes(error.code)) throw error;
    // Some Windows profiles expose an inaccessible short TMP path.
    dir = fs.mkdtempSync(path.join(__dirname, prefix));
  }
  dir = fs.realpathSync(dir);
  tempRoots.push(dir);
  return dir;
}

function touchFile(filePath, content = "stub") {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, content, "utf8");
  return path.resolve(filePath);
}

function createIsolatedProject(rootName = "项目 浏览器 #1") {
  const base = createTempDir();
  const projectRoot = path.join(base, rootName);
  fs.mkdirSync(projectRoot, { recursive: true });
  return { base, projectRoot };
}

function createChildBaseEnv(tempDir) {
  const env = {};
  for (const key of ["SystemRoot", "WINDIR", "COMSPEC"]) {
    if (process.env[key]) env[key] = process.env[key];
  }
  env.TEMP = tempDir;
  env.TMP = tempDir;
  return env;
}

function runProbeCli(scriptPath, args, env, cwd) {
  return spawnSync(process.execPath, [scriptPath, ...args], {
    env,
    cwd,
    encoding: "utf8",
    windowsHide: true,
  });
}

after(() => {
  for (const dir of tempRoots) {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

describe("resolveBrowser priority and fallback", () => {
  test("prefers explicit --chrome over env paths, portable, and system browsers", () => {
    const { base, projectRoot } = createIsolatedProject();
    const explicitExe = touchFile(path.join(base, "explicit", "chrome.exe"));
    const poeEnvExe = touchFile(path.join(base, "poe-env", "chrome.exe"));
    const cardEnvExe = touchFile(path.join(base, "card-env", "chrome.exe"));
    touchFile(path.join(projectRoot, "tools", "runtime", "browser", "chrome-headless-shell.exe"));
    const pf86 = path.join(base, "pf86");
    touchFile(path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"));

    const resolved = resolveBrowser(explicitExe, {
      projectRoot,
      env: {
        POE_BROWSER_PATH: poeEnvExe,
        CARD_BROWSER_PATH: cardEnvExe,
        "ProgramFiles(x86)": pf86,
      },
    });
    assert.equal(resolved, explicitExe);
  });

  test("prefers POE_BROWSER_PATH over CARD_BROWSER_PATH, portable, and system browsers", () => {
    const { base, projectRoot } = createIsolatedProject();
    const poeEnvExe = touchFile(path.join(base, "poe-env", "chrome.exe"));
    const cardEnvExe = touchFile(path.join(base, "card-env", "chrome.exe"));
    touchFile(path.join(projectRoot, "tools", "runtime", "browser", "chrome-headless-shell.exe"));
    const pf86 = path.join(base, "pf86");
    touchFile(path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"));

    const resolved = resolveBrowser(undefined, {
      projectRoot,
      env: {
        POE_BROWSER_PATH: poeEnvExe,
        CARD_BROWSER_PATH: cardEnvExe,
        "ProgramFiles(x86)": pf86,
      },
    });
    assert.equal(resolved, poeEnvExe);
  });

  test("prefers CARD_BROWSER_PATH when POE_BROWSER_PATH is unset or empty", () => {
    const { base, projectRoot } = createIsolatedProject();
    const cardEnvExe = touchFile(path.join(base, "card-env", "chrome.exe"));
    touchFile(path.join(projectRoot, "tools", "runtime", "browser", "chrome-headless-shell.exe"));

    const resolved = resolveBrowser("", {
      projectRoot,
      env: {
        POE_BROWSER_PATH: "   ",
        CARD_BROWSER_PATH: cardEnvExe,
      },
    });
    assert.equal(resolved, cardEnvExe);
  });

  test("prefers project portable chrome-headless-shell.exe over system Edge/Chrome", () => {
    const { base, projectRoot } = createIsolatedProject();
    const portableExe = touchFile(
      path.join(projectRoot, "tools", "runtime", "browser", "chrome-headless-shell.exe"),
    );
    const pf86 = path.join(base, "pf86");
    const pf = path.join(base, "pf");
    touchFile(path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"));
    touchFile(path.join(pf, "Google", "Chrome", "Application", "chrome.exe"));

    const resolved = resolveBrowser(undefined, {
      projectRoot,
      env: {
        "ProgramFiles(x86)": pf86,
        ProgramFiles: pf,
      },
    });
    assert.equal(resolved, portableExe);
  });

  test("falls back across ProgramFiles(x86), ProgramFiles, and LOCALAPPDATA for Edge/Chrome", () => {
    const { base, projectRoot } = createIsolatedProject();
    const pf86 = path.join(base, "pf86");
    const pf = path.join(base, "pf");
    const localAppData = path.join(base, "local");

    const localChrome = touchFile(
      path.join(localAppData, "Google", "Chrome", "Application", "chrome.exe"),
    );
    assert.equal(
      resolveBrowser(undefined, {
        projectRoot,
        env: { "ProgramFiles(x86)": pf86, ProgramFiles: pf, LOCALAPPDATA: localAppData },
      }),
      localChrome,
    );

    const pfChrome = touchFile(path.join(pf, "Google", "Chrome", "Application", "chrome.exe"));
    assert.equal(
      resolveBrowser(undefined, {
        projectRoot,
        env: { "ProgramFiles(x86)": pf86, ProgramFiles: pf, LOCALAPPDATA: localAppData },
      }),
      pfChrome,
    );

    const pfEdge = touchFile(path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe"));
    assert.equal(
      resolveBrowser(undefined, {
        projectRoot,
        env: { "ProgramFiles(x86)": pf86, ProgramFiles: pf, LOCALAPPDATA: localAppData },
      }),
      pfEdge,
    );

    const pf86Edge = touchFile(path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"));
    assert.equal(
      resolveBrowser(undefined, {
        projectRoot,
        env: { "ProgramFiles(x86)": pf86, ProgramFiles: pf, LOCALAPPDATA: localAppData },
      }),
      pf86Edge,
    );
  });

  test("resolves relative explicit path against injected cwd and returns absolute path", () => {
    const { base, projectRoot } = createIsolatedProject();
    const relTarget = path.join("子目录 #2", "my-chrome.exe");
    const absTarget = touchFile(path.join(base, relTarget));

    const resolved = resolveBrowser(relTarget, {
      projectRoot,
      cwd: base,
      env: {},
    });
    assert.equal(resolved, absTarget);
    assert.equal(path.isAbsolute(resolved), true);
  });

  test("supports pure dependency injection via isFile without touching disk", () => {
    const fakeRoot = path.resolve(os.tmpdir(), "injected-root");
    const expected = path.join(fakeRoot, "tools", "runtime", "browser", "chrome-headless-shell.exe");
    const resolved = resolveBrowser(undefined, {
      projectRoot: fakeRoot,
      env: {},
      isFile: (p) => p === expected,
    });
    assert.equal(resolved, expected);
  });
});

describe("resolveBrowser explicit errors and missing errors", () => {
  test("throws INVALID_EXPLICIT when --chrome does not exist even if fallbacks exist", () => {
    const { base, projectRoot } = createIsolatedProject();
    touchFile(path.join(projectRoot, "tools", "runtime", "browser", "chrome-headless-shell.exe"));
    const missing = path.join(base, "missing", "chrome.exe");

    assert.throws(
      () => resolveBrowser(missing, { projectRoot, env: {} }),
      (err) => {
        assert.ok(err instanceof BrowserResolutionError);
        assert.equal(err.code, BROWSER_ERROR_CODES.INVALID_EXPLICIT);
        assert.equal(err.exitCode, 1);
        assert.match(err.message, /--chrome/);
        return true;
      },
    );
  });

  test("throws INVALID_EXPLICIT when --chrome points to a directory or empty quotes", () => {
    const { base, projectRoot } = createIsolatedProject();
    touchFile(path.join(projectRoot, "tools", "runtime", "browser", "chrome-headless-shell.exe"));

    for (const badExplicit of [base, "   ", '""', "''"]) {
      assert.throws(
        () => resolveBrowser(badExplicit, { projectRoot, env: {} }),
        (err) => {
          assert.ok(err instanceof BrowserResolutionError);
          assert.equal(err.code, BROWSER_ERROR_CODES.INVALID_EXPLICIT);
          assert.equal(err.exitCode, 1);
          return true;
        },
      );
    }
  });

  test("throws INVALID_EXPLICIT when POE_BROWSER_PATH or CARD_BROWSER_PATH is invalid", () => {
    const { base, projectRoot } = createIsolatedProject();
    const validCard = touchFile(path.join(base, "valid", "chrome.exe"));
    touchFile(path.join(projectRoot, "tools", "runtime", "browser", "chrome-headless-shell.exe"));
    const missing = path.join(base, "nope.exe");

    assert.throws(
      () =>
        resolveBrowser(undefined, {
          projectRoot,
          env: { POE_BROWSER_PATH: missing, CARD_BROWSER_PATH: validCard },
        }),
      (err) => {
        assert.ok(err instanceof BrowserResolutionError);
        assert.equal(err.code, BROWSER_ERROR_CODES.INVALID_EXPLICIT);
        assert.equal(err.exitCode, 1);
        assert.match(err.message, /POE_BROWSER_PATH/);
        return true;
      },
    );

    assert.throws(
      () =>
        resolveBrowser(undefined, {
          projectRoot,
          env: { CARD_BROWSER_PATH: missing },
        }),
      (err) => {
        assert.ok(err instanceof BrowserResolutionError);
        assert.equal(err.code, BROWSER_ERROR_CODES.INVALID_EXPLICIT);
        assert.equal(err.exitCode, 1);
        assert.match(err.message, /CARD_BROWSER_PATH/);
        return true;
      },
    );
  });

  test("throws NOT_FOUND (exitCode 2) when no browser is available", () => {
    const { projectRoot } = createIsolatedProject();

    assert.throws(
      () => resolveBrowser(undefined, { projectRoot, env: {} }),
      (err) => {
        assert.ok(err instanceof BrowserResolutionError);
        assert.equal(err.code, BROWSER_ERROR_CODES.NOT_FOUND);
        assert.equal(err.exitCode, 2);
        return true;
      },
    );
  });
});

describe("POE_BROWSER=portable mode", () => {
  test("disables env paths and system browsers, using project portable browser only", () => {
    const { base, projectRoot } = createIsolatedProject();
    const poeEnvExe = touchFile(path.join(base, "poe-env", "chrome.exe"));
    const cardEnvExe = touchFile(path.join(base, "card-env", "chrome.exe"));
    const pf86 = path.join(base, "pf86");
    touchFile(path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"));
    const portableExe = touchFile(
      path.join(projectRoot, "tools", "runtime", "browser", "chrome-headless-shell.exe"),
    );

    const resolved = resolveBrowser(undefined, {
      projectRoot,
      env: {
        POE_BROWSER: "portable",
        POE_BROWSER_PATH: poeEnvExe,
        CARD_BROWSER_PATH: cardEnvExe,
        "ProgramFiles(x86)": pf86,
      },
    });
    assert.equal(resolved, portableExe);
  });

  test("throws NOT_FOUND when portable browser is missing even if env and system browsers exist", () => {
    const { base, projectRoot } = createIsolatedProject();
    const poeEnvExe = touchFile(path.join(base, "poe-env", "chrome.exe"));
    const pf = path.join(base, "pf");
    touchFile(path.join(pf, "Google", "Chrome", "Application", "chrome.exe"));

    assert.throws(
      () =>
        resolveBrowser(undefined, {
          projectRoot,
          env: {
            POE_BROWSER: ' "PORTABLE" ',
            POE_BROWSER_PATH: poeEnvExe,
            ProgramFiles: pf,
          },
        }),
      (err) => {
        assert.ok(err instanceof BrowserResolutionError);
        assert.equal(err.code, BROWSER_ERROR_CODES.NOT_FOUND);
        assert.equal(err.exitCode, 2);
        assert.match(err.message, /POE_BROWSER=portable/i);
        return true;
      },
    );
  });

  test("ignores invalid env paths in portable mode when portable browser exists", () => {
    const { base, projectRoot } = createIsolatedProject();
    const portableExe = touchFile(
      path.join(projectRoot, "tools", "runtime", "browser", "chrome-headless-shell.exe"),
    );

    const resolved = resolveBrowser(undefined, {
      projectRoot,
      env: {
        POE_BROWSER: "portable",
        POE_BROWSER_PATH: path.join(base, "does-not-exist.exe"),
        CARD_BROWSER_PATH: path.join(base, "also-missing.exe"),
      },
    });
    assert.equal(resolved, portableExe);
  });

  test("still honors explicit --chrome in portable mode and rejects invalid --chrome", () => {
    const { base, projectRoot } = createIsolatedProject();
    const explicitExe = touchFile(path.join(base, "explicit", "chrome.exe"));
    const missingExe = path.join(base, "explicit", "missing.exe");

    assert.equal(
      resolveBrowser(explicitExe, {
        projectRoot,
        env: { POE_BROWSER: "portable" },
      }),
      explicitExe,
    );

    assert.throws(
      () =>
        resolveBrowser(missingExe, {
          projectRoot,
          env: { POE_BROWSER: "portable" },
        }),
      (err) => {
        assert.ok(err instanceof BrowserResolutionError);
        assert.equal(err.code, BROWSER_ERROR_CODES.INVALID_EXPLICIT);
        assert.equal(err.exitCode, 1);
        return true;
      },
    );
  });
});

describe("Special characters: Chinese, spaces, #, and quotes", () => {
  test("handles quoted explicit, env, portable, and system paths with Chinese, spaces, #, and apostrophe", () => {
    const { base, projectRoot } = createIsolatedProject("测试 目录 #1 O'Brien");
    const specialExe = touchFile(
      path.join(base, "中文 路径 #2", "O'Brien's dir", "chrome #1.exe"),
    );

    assert.equal(
      resolveBrowser(`"${specialExe}"`, { projectRoot, env: {} }),
      specialExe,
    );
    assert.equal(
      resolveBrowser(`'${specialExe}'`, { projectRoot, env: {} }),
      specialExe,
    );
    assert.equal(
      resolveBrowser(undefined, {
        projectRoot,
        env: { POE_BROWSER_PATH: ` "${specialExe}" ` },
      }),
      specialExe,
    );

    const specialLocal = path.join(base, "用户 数据 #3");
    const localChrome = touchFile(
      path.join(specialLocal, "Google", "Chrome", "Application", "chrome.exe"),
    );
    assert.equal(
      resolveBrowser(undefined, {
        projectRoot,
        env: { localappdata: `"${specialLocal}"` },
      }),
      localChrome,
    );

    const portableExe = touchFile(
      path.join(projectRoot, "tools", "runtime", "browser", "chrome-headless-shell.exe"),
    );
    assert.equal(
      resolveBrowser(undefined, { projectRoot, env: {} }),
      portableExe,
    );
  });
});

describe("CLI node tools/browser.mjs --probe", () => {
  function setupIsolatedCli() {
    const { base, projectRoot } = createIsolatedProject("CLI 探测 #1 目录");
    const cliPath = path.join(projectRoot, "tools", "browser.mjs");
    fs.mkdirSync(path.dirname(cliPath), { recursive: true });
    fs.copyFileSync(BROWSER_MODULE_PATH, cliPath);
    const childEnv = createChildBaseEnv(base);
    return { base, projectRoot, cliPath, childEnv };
  }

  test("returns 0 and prints only the resolved absolute path on stdout when found", () => {
    const { projectRoot, cliPath, childEnv } = setupIsolatedCli();
    const portableExe = touchFile(
      path.join(projectRoot, "tools", "runtime", "browser", "chrome-headless-shell.exe"),
    );

    const res = runProbeCli(cliPath, ["--probe"], childEnv, projectRoot);
    assert.equal(res.error, undefined);
    assert.equal(res.status, 0);
    assert.equal(res.stdout.replace(/\r\n/g, "\n"), `${portableExe}\n`);
    assert.equal(res.stderr, "");
  });

  test("returns 0 for --probe with quoted --chrome containing Chinese, spaces, and #", () => {
    const { base, projectRoot, cliPath, childEnv } = setupIsolatedCli();
    const explicitExe = touchFile(path.join(base, "显式 浏览器 #9", "chrome.exe"));

    const res = runProbeCli(cliPath, ["--probe", "--chrome", `"${explicitExe}"`], childEnv, projectRoot);
    assert.equal(res.error, undefined);
    assert.equal(res.status, 0);
    assert.equal(res.stdout.replace(/\r\n/g, "\n"), `${explicitExe}\n`);
    assert.equal(res.stderr, "");
  });

  test("returns 2 with empty stdout when browser is missing", () => {
    const { projectRoot, cliPath, childEnv } = setupIsolatedCli();

    const res = runProbeCli(cliPath, ["--probe"], childEnv, projectRoot);
    assert.equal(res.error, undefined);
    assert.equal(res.status, 2);
    assert.equal(res.stdout, "");
    assert.ok(res.stderr.trim().length > 0);
  });

  test("returns 2 in POE_BROWSER=portable mode when portable browser is missing", () => {
    const { base, projectRoot, cliPath, childEnv } = setupIsolatedCli();
    const envExe = touchFile(path.join(base, "env-browser", "chrome.exe"));
    const pf = path.join(base, "pf");
    touchFile(path.join(pf, "Google", "Chrome", "Application", "chrome.exe"));

    const res = runProbeCli(
      cliPath,
      ["--probe"],
      {
        ...childEnv,
        POE_BROWSER: "portable",
        POE_BROWSER_PATH: envExe,
        ProgramFiles: pf,
      },
      projectRoot,
    );
    assert.equal(res.status, 2);
    assert.equal(res.stdout, "");
    assert.match(res.stderr, /POE_BROWSER=portable/i);
  });

  test("returns 1 on explicit --chrome or env path errors", () => {
    const { base, projectRoot, cliPath, childEnv } = setupIsolatedCli();
    touchFile(path.join(projectRoot, "tools", "runtime", "browser", "chrome-headless-shell.exe"));
    const missingExe = path.join(base, "不存在 #1", "chrome.exe");

    const badArg = runProbeCli(cliPath, ["--probe", "--chrome", missingExe], childEnv, projectRoot);
    assert.equal(badArg.status, 1);
    assert.equal(badArg.stdout, "");
    assert.match(badArg.stderr, /--chrome/);

    const emptyArg = runProbeCli(cliPath, ["--probe", "--chrome", ""], childEnv, projectRoot);
    assert.equal(emptyArg.status, 1);
    assert.equal(emptyArg.stdout, "");
    assert.ok(emptyArg.stderr.trim().length > 0);

    const badEnv = runProbeCli(
      cliPath,
      ["--probe"],
      { ...childEnv, POE_BROWSER_PATH: missingExe },
      projectRoot,
    );
    assert.equal(badEnv.status, 1);
    assert.equal(badEnv.stdout, "");
    assert.match(badEnv.stderr, /POE_BROWSER_PATH/);
  });
});
