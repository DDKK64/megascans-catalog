"""Local catalog transactions and standalone gallery generation."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = ROOT / "catalog.json"


def read(path):
    data = json.loads(path.read_bytes())
    if data.get("version") != 1 or not isinstance(data.get("listings"), dict):
        raise ValueError("expected a version 1 catalog")
    return data


def atomic_write(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        try:
            file.write(content.encode())
            file.flush()
            os.fsync(file.fileno())
            temp.replace(path)
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            temp.unlink(missing_ok=True)


@contextmanager
def locked(path):
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def merge(path, apply):
    with locked(path):
        data = read(path)
        if apply(data["listings"]):
            atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def build(path):
    with locked(path):
        rows = []
        for uid, entry in read(path)["listings"].items():
            rows.append(dict(id=uid, url="https://www.fab.com/listings/" + uid,
                             title=entry.get("title") or uid, tags=entry.get("tags") or [],
                             thumbnail=entry.get("thumbnail"), category=entry.get("category") or ""))
        folder = ROOT / "viewer"
        html = (folder / "gallery.html").read_text()
        html = html.replace("<!--STYLE-->", (folder / "gallery.css").read_text())
        html = html.replace("<!--SCRIPT-->", (folder / "gallery.js").read_text())
        payload = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
        output = path.with_name("index.html") if path.resolve() == DEFAULT else path.with_suffix(".html")
        atomic_write(output, html.replace("<!--DATA-->", payload))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Build the local gallery")
    parser.add_argument("catalog", type=Path, nargs="?", default=DEFAULT)
    build(parser.parse_args().catalog)
