"""Provision or verify the two Windows environments without touching system Python."""
import argparse
import os
import tempfile
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import venv

SETUP = Path(__file__).resolve().parent
sys.path.insert(0, str(SETUP))
from package_guard import owned_files
from snapshot import rebuild

TOOLS = SETUP.parent
BASE = TOOLS / "runtime/python"
ENVS = {"poe": TOOLS / "poe-kit/servers", "video": TOOLS / "video-tools/whisper-env"}


def _canonical_path(path):
    return Path(os.path.normcase(os.path.realpath(os.fspath(path))))


def _is_base_interpreter():
    exe = Path(sys.executable)
    return (exe.name.lower() == "python.exe"
            and _canonical_path(exe) == _canonical_path(BASE / "python.exe")
            and _canonical_path(exe.parent) == _canonical_path(BASE)
            and all(_canonical_path(p) == _canonical_path(BASE)
                    for p in (sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix)))


def provision():
    source = Path(os.path.realpath(sys.base_prefix))
    if _canonical_path(BASE).is_relative_to(_canonical_path(source)) or _canonical_path(sys.prefix) != _canonical_path(source):
        raise ValueError("Use a separate full CPython installation")
    BASE.mkdir(parents=True, exist_ok=False)
    for folder in ("Lib", "DLLs", "include", "libs", "tcl"):
        shutil.copytree(source / folder, BASE / folder,
                        ignore=shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc"))
    for pattern in ("python.exe", "pythonw.exe", "*.dll", "LICENSE.txt"):
        for file in source.glob(pattern):
            shutil.copy2(file, BASE / file.name)


def install(name, root, snapshot, wheelhouse):
    lock = SETUP / f"requirements-{name}.txt"
    if root.exists():
        raise FileExistsError(f"Refusing to overwrite {root}")
    with tempfile.TemporaryDirectory(prefix="project-wheels-") as temp:
        options = []
        if snapshot or wheelhouse:
            options.append("--no-index")
        if snapshot:
            rebuild(snapshot / name, Path(temp), lock)
            options.extend(["--find-links", temp])
        if wheelhouse:
            options.extend(["--find-links", wheelhouse])
        venv.EnvBuilder(with_pip=True).create(root)
        pip = [root / "Scripts/python.exe", "-I", "-B", "-m", "pip", "--isolated", "--disable-pip-version-check", "--no-cache-dir"]
        if not options and name == "video":
            subprocess.run(pip + ["install", "--no-deps", "--index-url",
                                  "https://download.pytorch.org/whl/cu128", "torch==2.11.0+cu128"], check=True)
        subprocess.run(pip + ["install", "--no-compile",*(["--only-binary=:all:"] if name=="poe" else []), *options, "-r", lock], check=True)


def check(name, root, deep=False):
    count, files = owned_files(root, SETUP / f"requirements-{name}.txt", deep=deep)
    scripts = root / "Scripts"
    exe = scripts / "python.exe"
    probe = """
import os, sys, site, ssl, sqlite3, ctypes, sysconfig
from pathlib import Path
norm = lambda p: Path(os.path.normcase(os.path.realpath(p)))
base, env = map(norm, sys.argv[1:])
if norm(sys.base_prefix) != base or norm(sys.prefix) != env or norm(sys.prefix) == norm(sys.base_prefix) or site.ENABLE_USER_SITE:
    raise RuntimeError((sys.base_prefix, sys.prefix, site.ENABLE_USER_SITE))
for entry in [*sys.path, sys._base_executable, sysconfig.get_path('stdlib')]:
    if not any(norm(entry).is_relative_to(p) for p in (base, env)):
        raise RuntimeError('External Python path: ' + entry)
"""
    probe += ("import server, mcp, win32api, curl_cffi, bs4, PIL.Image, pandas, playwright.async_api, lxml.etree, watchfiles" if name == "poe"
              else "import whisper, torch, numpy, numba; print('Torch', torch.__version__, 'CUDA', torch.cuda.is_available())")
    subprocess.run([exe, "-B", "-E", "-P", "-c", probe, BASE, root], check=True)
    subprocess.run([exe, "-I", "-B", "-m", "pip", "--disable-pip-version-check", "check"], check=True)
    for launcher in scripts.glob("*.exe"):
        if launcher.name.lower() in ("python.exe", "pythonw.exe"):
            continue
        if str(exe).encode().lower() not in launcher.read_bytes().lower():
            raise RuntimeError(f"Incorrect launcher path: {launcher}")
    print(f"{name}: {count} pinned packages, {files} registered files, imports, isolation and launchers OK")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["provision", "install", "check"])
    parser.add_argument("--env", choices=[*ENVS, "all"], default="all")
    parser.add_argument("--deep", action="store_true")
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--wheelhouse", type=Path)
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8 or sys.platform != "win32":
        parser.error("Windows x64 CPython 3.12 required")
    if args.mode == "provision":
        return provision()
    if not _is_base_interpreter():
        parser.error("Run via tools/setup/install.ps1")
    selected = ENVS if args.env == "all" else {args.env: ENVS[args.env]}
    if args.mode == "install":
        for root in selected.values():
            if root.exists():
                parser.error(f"Existing environment, use -Check or back it up and move it first: {root}")
    for name, root in selected.items():
        if args.mode == "install":
            install(name, root, args.snapshot, args.wheelhouse)
        check(name, root, args.deep)


if __name__ == "__main__":
    main()
