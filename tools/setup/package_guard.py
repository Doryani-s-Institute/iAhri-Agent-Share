"""Check the project lock, ownership and entry points without importing any site package."""
import base64
import csv
from email.parser import BytesParser
import hashlib
from pathlib import Path
import re
import os


def canonical(name):
    return re.sub("[-_.]+", "-", name).lower()


def owned_files(root, lock, *, deep=False):
    if Path(root).is_junction() or Path(root).is_symlink():
        raise ValueError("Linked environment root")
    root = Path(root).resolve()
    site = root / "Lib/site-packages"
    scripts = root / "Scripts"
    wanted = {}
    for line in lock.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, version = line.strip().split("==")
        if canonical(name) in wanted:
            raise ValueError("Duplicate pin: " + name)
        wanted[canonical(name)] = version
    owners, found, problems = {}, {}, []
    for info in site.glob("*.dist-info"):
        meta = BytesParser().parsebytes((info / "METADATA").read_bytes(), headersonly=True)
        pkg = canonical(meta["Name"])
        if pkg in found:
            problems.append("Duplicate package " + pkg)
        found[pkg] = meta["Version"]
        if (info / "direct_url.json").exists():
            problems.append("Non-index origin: " + pkg)
        record = info / "RECORD"
        with record.open(encoding="utf-8", newline="") as src:
            for rel, digest, length in csv.reader(src):
                path = Path(os.path.abspath(site / rel))
                if not path.is_relative_to(root):
                    raise ValueError(f"RECORD outside environment: {pkg}: {rel}")
                if path.suffix == ".pyc":
                    continue
                if path in owners and owners[path] != pkg:
                    problems.append(f"Multiple owners: {rel}")
                owners[path] = pkg
                if not path.is_file():
                    problems.append("Missing " + rel)
                    continue
                if length and path.stat().st_size != int(length):
                    problems.append("Size mismatch: " + rel)
                if path != record and not digest:
                    problems.append("Unhashed " + rel)
                if digest and (deep or scripts in path.parents or path.suffix == ".pth"):
                    algo, value = digest.split("=", 1)
                    with path.open("rb") as file:
                        actual = hashlib.file_digest(file, algo).digest()
                    if base64.urlsafe_b64encode(actual).rstrip(b"=").decode() != value:
                        problems.append("RECORD mismatch: " + rel)
    for name in sorted(wanted.keys() | found.keys()):
        if wanted.get(name) != found.get(name):
            problems.append(f"{name}: expected {wanted.get(name)}, installed {found.get(name)}")
    std = {"python.exe", "pythonw.exe", "activate", "activate.bat", "activate.ps1", "deactivate.bat"}
    for base in (root,):
        for folder, dirs, files in os.walk(base, onerror=raise_error):
            for d in dirs[:]:
                child = Path(folder, d)
                if child.is_junction() or child.is_symlink():
                    problems.append("Linked package directory " + str(child))
                    dirs.remove(d)
            for name in files:
                path = Path(folder, name)
                if path.is_symlink():
                    problems.append("Linked package file " + str(path))
                if path.suffix == ".pyc" and path.parent.name == "__pycache__":
                    if not (path.parent.parent / (path.name.split(".")[0] + ".py")).is_file():
                        problems.append("Orphan bytecode " + str(path.relative_to(root)))
                    elif deep and b".local/bootstrap-" in path.read_bytes().lower().replace(b"\\",b"/"):
                        problems.append("Stale bytecode " + str(path.relative_to(root)))
                    continue
                if path == root / "pyvenv.cfg":
                    continue
                if path.parent == scripts and name.lower() in std:
                    continue
                if path not in owners:
                    problems.append("Unowned " + str(path.relative_to(root)))
                if path.suffix == ".pth" or path.parent == scripts and path.suffix.lower() in (".exe", ".bat", ".ps1", ""):
                    content = path.read_bytes().lower().replace(b"\\", b"/")
                    if b".local/bootstrap-" in content or b"/.extract-" in content:
                        problems.append("Retired reference " + name)
                    if path.suffix == ".pth":
                        for line in content.splitlines():
                            if line.strip() and not line.startswith((b"#", b"import ")) and not (site / os.fsdecode(line)).resolve().is_relative_to(root):
                                problems.append("External .pth " + name)
    if problems:
        raise RuntimeError(f"{len(problems)} environment defects: " + " | ".join(problems[:10]))
    return len(found), len(owners)


def raise_error(error):
    raise error
