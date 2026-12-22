"""Bounded, persistent, least-recently-used cache."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional


class CacheManager:
    INDEX_NAME = "index.json"
    WORK_PREFIX = ".work-"
    _SUFFIX_PATTERN = re.compile(r"\.[A-Za-z0-9][A-Za-z0-9._-]*\Z")

    def __init__(self, directory: str | os.PathLike[str], max_size_mb: float = 512):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.max_size_bytes = max(0, int(max_size_mb * 1024 * 1024))
        self._lock = threading.RLock()
        self._index_path = self.directory / self.INDEX_NAME
        self._index: dict[str, dict[str, Any]] = self._load_index()
        self._discard_missing()

    @staticmethod
    def make_key(*parts: Any, **parameters: Any) -> str:
        """Return a stable key for JSON-compatible (and stringable) inputs."""
        value = {"parts": parts, "parameters": parameters}
        encoded = json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            default=lambda item: str(item),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    cache_key = make_key
    build_key = make_key

    def _load_index(self) -> dict[str, dict[str, Any]]:
        try:
            value = json.loads(self._index_path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_index(self) -> None:
        fd, temporary = tempfile.mkstemp(prefix=".index-", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(self._index, stream, sort_keys=True)
            os.replace(temporary, self._index_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _discard_missing(self) -> None:
        with self._lock:
            normalized: dict[str, dict[str, Any]] = {}
            for key, entry in self._index.items():
                safe_entry = self._normalize_entry(key, entry)
                if safe_entry is not None:
                    normalized[key] = safe_entry
            self._index = normalized
            self._save_index()

    def _filename(self, key: str, suffix: str = ".bin") -> str:
        safe_suffix = self._normalize_suffix(suffix)
        return f"{hashlib.sha256(key.encode('utf-8')).hexdigest()}{safe_suffix}"

    @classmethod
    def _normalize_suffix(cls, suffix: str) -> str:
        if not isinstance(suffix, str):
            raise TypeError("suffix deve ser texto")
        normalized = suffix if suffix.startswith(".") else "." + suffix
        if not cls._SUFFIX_PATTERN.fullmatch(normalized):
            raise ValueError("suffix deve ser uma extensao de arquivo simples")
        return normalized

    def _entry_path(self, key: str, entry: Any) -> Optional[Path]:
        if not isinstance(key, str) or not isinstance(entry, dict):
            return None
        name = entry.get("file")
        if not isinstance(name, str):
            return None
        expected_prefix = hashlib.sha256(key.encode("utf-8")).hexdigest()
        suffix = name[len(expected_prefix):]
        if not name.startswith(expected_prefix):
            return None
        try:
            if self._normalize_suffix(suffix) != suffix:
                return None
        except (TypeError, ValueError):
            return None
        path = self.directory / name
        if path.parent != self.directory or path.is_symlink():
            return None
        return path

    @staticmethod
    def _safe_timestamp(value: Any, fallback: float) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return fallback
        numeric = float(value)
        return numeric if math.isfinite(numeric) and numeric >= 0 else fallback

    def _normalize_entry(self, key: str, entry: Any) -> Optional[dict[str, Any]]:
        path = self._entry_path(key, entry)
        if path is None:
            return None
        try:
            if not path.is_file() or path.is_symlink():
                return None
            stat = path.stat()
        except OSError:
            return None
        fallback = max(0.0, stat.st_mtime)
        return {
            "file": path.name,
            "size": stat.st_size,
            "accessed": self._safe_timestamp(entry.get("accessed"), fallback),
            "created": self._safe_timestamp(entry.get("created"), fallback),
        }

    def put_bytes(self, key: str, data: bytes, suffix: str = ".bin") -> Path:
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("data deve ser bytes")
        with self._lock:
            name = self._filename(key, suffix)
            target = self.directory / name
            fd, temporary = tempfile.mkstemp(prefix=".cache-", dir=self.directory)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                os.replace(temporary, target)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            old = self._index.get(key)
            if old and old.get("file") != name:
                old_path = self._entry_path(key, old)
                if old_path is not None:
                    self._try_unlink(old_path)
            now = time.time()
            self._index[key] = {
                "file": name, "size": len(data), "accessed": now, "created": now
            }
            self._evict()
            self._save_index()
            return target

    set_bytes = put_bytes

    def put_json(self, key: str, value: Any) -> Path:
        data = json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
        return self.put_bytes(key, data, ".json")

    set_json = put_json

    def set(self, key: str, value: Any) -> Path:
        return self.put_json(key, value)

    def put_file(self, key: str, source: str | os.PathLike[str],
                 suffix: Optional[str] = None) -> Path:
        path = Path(source)
        return self.put_bytes(key, path.read_bytes(), suffix or path.suffix or ".bin")

    def get_path(self, key: str) -> Optional[Path]:
        with self._lock:
            entry = self._index.get(key)
            if not entry:
                return None
            path = self._entry_path(key, entry)
            if path is None or not path.is_file() or path.is_symlink():
                self._index.pop(key, None)
                self._save_index()
                return None
            entry["accessed"] = time.time()
            self._save_index()
            return path

    def get_bytes(self, key: str) -> Optional[bytes]:
        path = self.get_path(key)
        return path.read_bytes() if path else None

    def get_json(self, key: str, default: Any = None) -> Any:
        data = self.get_bytes(key)
        if data is None:
            return default
        try:
            return json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return default

    def get(self, key: str, default: Any = None) -> Any:
        return self.get_json(key, default)

    def contains(self, key: str) -> bool:
        return self.get_path(key) is not None

    def invalidate(self, key: str) -> bool:
        with self._lock:
            entry = self._index.pop(key, None)
            if not entry:
                return False
            path = self._entry_path(key, entry)
            if path is not None:
                path.unlink(missing_ok=True)
            self._save_index()
            return True

    remove = invalidate

    def invalidate_prefix(self, prefix: str) -> int:
        keys = [key for key in self._index if key.startswith(prefix)]
        for key in keys:
            self.invalidate(key)
        return len(keys)

    @property
    def size_bytes(self) -> int:
        return sum(int(entry.get("size", 0)) for entry in self._index.values())

    @staticmethod
    def _try_unlink(path: Path) -> bool:
        """Delete a file; on Windows it may still be open as a map layer."""
        try:
            path.unlink(missing_ok=True)
        except OSError:
            return False
        return True

    def _evict(self) -> None:
        oldest_first = sorted(
            self._index, key=lambda item: self._index[item].get("accessed", 0))
        for key in oldest_first:
            if self.size_bytes <= self.max_size_bytes:
                return
            path = self._entry_path(key, self._index[key])
            if path is None or self._try_unlink(path):
                del self._index[key]

    def set_max_size(self, max_size_mb: float) -> None:
        """Apply a new limit immediately."""
        with self._lock:
            self.max_size_bytes = max(0, int(max_size_mb * 1024 * 1024))
            self._evict()
            self._save_index()

    def temporary_path(self, suffix: str) -> Path:
        """Return an unused name for work in progress inside the cache."""
        return self.directory / f"{self.WORK_PREFIX}{uuid.uuid4().hex}{suffix}"

    def remove_leftovers(self, min_age_seconds: float = 0) -> None:
        """Delete work files abandoned by interrupted operations."""
        limit = time.time() - min_age_seconds
        for pattern in (f"{self.WORK_PREFIX}*", ".*.preview.tif", ".cache-*"):
            for path in self.directory.glob(pattern):
                try:
                    if path.is_file() and path.stat().st_mtime <= limit:
                        path.unlink()
                except OSError:
                    continue

    def clear(self) -> int:
        """Empty the cache and return how many files are still in use."""
        with self._lock:
            for key, entry in list(self._index.items()):
                path = self._entry_path(key, entry)
                if path is None or self._try_unlink(path):
                    del self._index[key]
            self.remove_leftovers()
            self._save_index()
            return len(self._index)

    def close(self) -> None:
        with self._lock:
            self._save_index()

    def __enter__(self) -> "CacheManager":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()
