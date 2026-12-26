"""Opt-in import of two pinned historical documents and registered UI textures."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from import_assets import assert_no_reparse_points, validate_image_file, _safe_copy_exclusive


def prepare(root, source):
    archives = json.loads((HERE / "archives.json").read_text(encoding="utf8"))
    textures = json.loads((HERE / "textures.json").read_text(encoding="utf8"))
    for key in [*archives, *textures]:
        rel = Path(key)
        prefix = "templates/archive/" if key in archives else "poe-knowledge/icons/"
        if (not key.startswith(prefix) or rel.anchor or ".." in rel.parts or ":" in key
                or rel.as_posix() != key):
            raise ValueError(f"Invalid asset path: {key}")
        dest = root / rel
        assert_no_reparse_points(root, rel.parts, side="dest")
        current = dest
        if not dest.exists() and source:
            assert_no_reparse_points(source, rel.parts, side="source")
            current = source / rel
        if not current.is_file():
            yield key, "missing"
            continue
        if key in archives:
            data = current.read_bytes()
            if hashlib.sha256(data).hexdigest() != archives[key]:
                raise ValueError(f"Unrecognized archive: {key}")
            if current != dest:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as out:
                    out.write(data)
        else:
            initial = current.stat()
            validate_image_file(current, current.suffix.lower())
            if current != dest:
                _safe_copy_exclusive(current, dest, root / "poe-knowledge", initial)
        yield key, "imported" if current != dest else "present"


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", type=Path, nargs="?")
    ap.add_argument("--require-all", action="store_true")
    opts = ap.parse_args()
    if opts.source and not opts.source.is_dir():
        ap.error("Source directory not found")
    status = dict(prepare(HERE.parent, opts.source.absolute() if opts.source else None))
    print(json.dumps(status, ensure_ascii=False, indent=2))
    sys.exit(int(opts.require_all and "missing" in status.values()))
