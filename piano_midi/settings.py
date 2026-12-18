"""Small per-program preferences kept beside the application."""

import json
import os
from pathlib import Path

from .ui import PROJECT


class Settings(dict):
    def __init__(self, name):
        super().__init__()
        self.path = PROJECT / f".ajustes-{name}.json"
        try:
            self.update(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass

    def folder(self, key, fallback):
        value = self.get(key)
        return Path(value) if value and Path(value).is_dir() else fallback

    def save(self):
        staged = self.path.with_suffix(".tmp")
        try:
            staged.write_text(json.dumps(self, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(staged, self.path)
        except OSError:
            pass
