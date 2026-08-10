import json
import os
import tempfile
import unittest
from pathlib import Path

from core.cache_manager import CacheManager


class CacheSafetyTests(unittest.TestCase):
    @staticmethod
    def _write_index(directory: Path, entries: object) -> None:
        (directory / CacheManager.INDEX_NAME).write_text(
            json.dumps(entries), encoding="utf-8"
        )

    def test_clear_never_deletes_traversal_target_from_index(self):
        with tempfile.TemporaryDirectory() as parent:
            root = Path(parent)
            cache_directory = root / "cache"
            cache_directory.mkdir()
            outside = root / "outside.txt"
            outside.write_bytes(b"keep")
            self._write_index(
                cache_directory,
                {
                    "malicious": {
                        "file": "../outside.txt",
                        "size": 4,
                        "accessed": 1,
                        "created": 1,
                    }
                },
            )

            cache = CacheManager(cache_directory)
            cache.clear()

            self.assertEqual(b"keep", outside.read_bytes())
            self.assertFalse(cache.invalidate("malicious"))
            saved_index = (cache_directory / "index.json").read_text()
            self.assertEqual({}, json.loads(saved_index))

    def test_invalidate_never_deletes_absolute_target_from_index(self):
        with tempfile.TemporaryDirectory() as parent:
            root = Path(parent)
            cache_directory = root / "cache"
            cache_directory.mkdir()
            outside = root / "outside.txt"
            outside.write_bytes(b"keep")
            self._write_index(
                cache_directory,
                {
                    "malicious": {
                        "file": str(outside.resolve()),
                        "size": 4,
                        "accessed": 1,
                        "created": 1,
                    }
                },
            )

            cache = CacheManager(cache_directory)
            invalidated = cache.invalidate("malicious")

            self.assertFalse(invalidated)
            self.assertEqual(b"keep", outside.read_bytes())

    def test_clear_ignores_internal_file_not_generated_by_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_directory = Path(directory)
            unrelated = cache_directory / "notes.txt"
            unrelated.write_bytes(b"keep")
            self._write_index(
                cache_directory,
                {
                    "malicious": {
                        "file": unrelated.name,
                        "size": 4,
                        "accessed": 1,
                        "created": 1,
                    }
                },
            )

            cache = CacheManager(cache_directory)
            cache.clear()

            self.assertEqual(b"keep", unrelated.read_bytes())

    def test_corrupt_entries_are_normalized_without_touching_external_files(self):
        with tempfile.TemporaryDirectory() as parent:
            root = Path(parent)
            cache_directory = root / "cache"
            cache_directory.mkdir()
            outside = root / "outside.txt"
            outside.write_bytes(b"keep")
            self._write_index(
                cache_directory,
                {
                    "none": None,
                    "list": [],
                    "text": "../outside.txt",
                    "missing_file": {"size": "invalid"},
                    "external": {"file": "../outside.txt", "size": 4},
                },
            )

            cache = CacheManager(cache_directory)

            self.assertEqual(0, cache.size_bytes)
            self.assertEqual(b"keep", outside.read_bytes())
            saved_index = (cache_directory / "index.json").read_text()
            self.assertEqual({}, json.loads(saved_index))

    def test_indexed_symlink_is_not_read_or_deleted(self):
        with tempfile.TemporaryDirectory() as parent:
            root = Path(parent)
            cache_directory = root / "cache"
            cache_directory.mkdir()
            outside = root / "outside.txt"
            outside.write_bytes(b"keep")
            initial_cache = CacheManager(cache_directory)
            name = initial_cache._filename("malicious", ".bin")
            link = cache_directory / name
            try:
                os.symlink(outside, link)
            except OSError as error:
                self.skipTest(f"symlinks indisponiveis: {error}")
            self._write_index(
                cache_directory,
                {
                    "malicious": {
                        "file": name,
                        "size": 4,
                        "accessed": 1,
                        "created": 1,
                    }
                },
            )

            cache = CacheManager(cache_directory)

            self.assertIsNone(cache.get_bytes("malicious"))
            cache.clear()
            self.assertEqual(b"keep", outside.read_bytes())
            self.assertTrue(link.is_symlink())

    def test_put_bytes_rejects_suffix_that_is_not_a_simple_extension(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = CacheManager(directory)

            with self.assertRaises(ValueError):
                cache.put_bytes("key", b"data", "../payload")

    def test_eviction_never_deletes_unsafe_entry_target(self):
        with tempfile.TemporaryDirectory() as parent:
            root = Path(parent)
            cache_directory = root / "cache"
            outside = root / "outside.txt"
            outside.write_bytes(b"keep")
            cache = CacheManager(
                cache_directory, max_size_mb=4 / (1024 * 1024)
            )
            cache._index = {
                "malicious": {
                    "file": "../outside.txt",
                    "size": 5,
                    "accessed": 0,
                    "created": 0,
                }
            }

            cache.put_bytes("safe", b"data")

            self.assertEqual(b"keep", outside.read_bytes())
            self.assertEqual(b"data", cache.get_bytes("safe"))

    def test_eviction_remains_least_recently_used(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = CacheManager(directory, max_size_mb=8 / (1024 * 1024))
            cache.put_bytes("old", b"aaaa")
            cache.put_bytes("recent", b"bbbb")
            cache.get_bytes("old")

            cache.put_bytes("new", b"cccc")

            self.assertEqual(b"aaaa", cache.get_bytes("old"))
            self.assertIsNone(cache.get_bytes("recent"))
            self.assertEqual(b"cccc", cache.get_bytes("new"))


if __name__ == "__main__":
    unittest.main()
