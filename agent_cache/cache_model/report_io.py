"""Read and atomically write JSON reports, including compressed request traces."""
import gzip
import json
from pathlib import Path


def read_json(path):
    path = Path(path)
    if not path.exists():
        alternate = Path(str(path)[:-3]) if path.suffix == ".gz" else Path(str(path) + ".gz")
        if alternate.exists():
            path = alternate
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    opener = gzip.open if path.suffix == ".gz" else open
    try:
        with opener(temporary, "wt", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, allow_nan=False)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
