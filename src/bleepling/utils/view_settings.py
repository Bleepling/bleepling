"""Local interface preferences, shared by all recordings and projects on this PC."""
import json
from pathlib import Path

from bleepling.utils.file_io import atomic_write_text


class ViewSettings:
    def __init__(self, path: Path):
        self.path = path
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.values = data if isinstance(data, dict) else {}

    def put(self, key, value):
        if self.values.get(key) == value:
            return
        self.values[key] = value
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps(self.values,ensure_ascii=False))
