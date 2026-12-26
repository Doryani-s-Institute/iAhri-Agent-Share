"""Restore trusted local snapshots via wheels. Exclude everything outside the lock and RECORD."""
import base64
import csv
import hashlib
import io
from pathlib import Path
import re
import zipfile
from importlib import metadata


def rebuild(source, destination, lock):
    site = source / "Lib/site-packages"
    if not site.is_dir():
        raise FileNotFoundError(site)
    wanted = {line.lower().replace("_", "-") for line in lock.read_text().splitlines()}
    for dist in metadata.distributions(path=[str(site)]):
        if (dist.name + "==" + dist.version).lower().replace("_", "-") not in wanted:
            continue
        info = Path(next(f for f in dist.files if f.name == "RECORD" and f.parent.name.endswith(".dist-info")).parent)
        stem = info.name.removesuffix(".dist-info")
        tags = [s[5:] for s in dist.read_text("WHEEL").splitlines() if s.startswith("Tag: ")]
        tag = next(t for t in tags if not t.startswith(("py2-", "cp2")))
        name = f"{stem}-{tag}.whl"
        if not re.fullmatch(r"[\w.+-]+\.whl", name):
            raise ValueError(name)
        records = io.StringIO(newline="")
        writer = csv.writer(records)
        with zipfile.ZipFile(destination / name, "x") as archive:
            for rel, digest, length in csv.reader(io.StringIO(dist.read_text("RECORD"))):
                if rel.endswith(".pyc") or rel.startswith("../../Scripts/") and rel.endswith(".exe"):
                    continue
                if Path(rel).parent == info and Path(rel).name in {"RECORD", "INSTALLER", "direct_url.json", "REQUESTED", "uv_cache.json", "uv_build.json"}:
                    continue
                f = (site / rel).resolve()
                arc = rel
                if rel.startswith("../../Scripts/"):
                    arc = stem + ".data/scripts/" + f.name
                elif rel.startswith(("../../share/", "../../include/")):
                    arc = stem + ".data/data/" + rel[6:]
                if not f.is_relative_to(source.resolve()) or ".." in Path(arc).parts or Path(arc).anchor:
                    raise ValueError(rel)
                h = hashlib.sha256()
                with f.open("rb") as stream, archive.open(arc, "w", force_zip64=True) as out:
                    if rel == "../../Scripts/numba":
                        first = stream.readline()
                        if not first.startswith(b"#!"):
                            raise ValueError(rel)
                        h.update(first)
                        out.write(b"#!python\n")
                    while block := stream.read(1024 * 1024):
                        h.update(block)
                        out.write(block)
                actual = "sha256=" + base64.urlsafe_b64encode(h.digest()).decode().rstrip("=")
                if actual != digest or int(length) != f.stat().st_size:
                    raise ValueError("Invalid snapshot file " + rel)
                if rel == "../../Scripts/numba":
                    data = b"#!python\n" + f.read_bytes()[len(first):]
                    length = len(data)
                    digest = "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
                writer.writerow([arc, digest, length])
            record = info.as_posix() + "/RECORD"
            writer.writerow([record, "", ""])
            archive.writestr(record, records.getvalue())
