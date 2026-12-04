#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import absmeta
import mvaudiobook


class TestAbsmetaSource(unittest.TestCase):

    def test_abs_from_source_auto_audible(self):
        out = absmeta.abs_from_source({
            "title": "Audible Book",
            "asin": "B000000001",
            "publisher_summary": "A hero levels up.",
            "category_ladders": [{"ladder": [{"name": "Fantasy"}]}],
        })
        self.assertIn("Audible", out["tags"])
        self.assertIn("Fantasy", out["genres"])

    def test_abs_from_source_auto_libby(self):
        out = absmeta.abs_from_source({
            "title": "Libby Book",
            "subjects": [{"name": "Fantasy"}],
            "creators": [{"name": "Author A", "role": "Author"}],
            "description": "Magic everywhere.",
        })
        self.assertIn("Fantasy", out["genres"])
        self.assertIn("Misordered", out["tags"])


class TestMvAudiobookLibby(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_mvaudiobook_")
        self.src_dir = os.path.join(self.tmpdir, "src")
        self.dst_dir = os.path.join(self.tmpdir, "dst")
        os.makedirs(self.src_dir)
        os.makedirs(self.dst_dir)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_libby_book(self, root_dir, folder_name, book_id="12121433", with_info=True, with_chapters=True, audio_names=("part1.mp3", "part2.mp3")):
        book_dir = os.path.join(root_dir, folder_name)
        os.makedirs(book_dir, exist_ok=True)
        for audio in audio_names:
            Path(os.path.join(book_dir, audio)).write_bytes(b"fake mp3")
        if with_info:
            info = {
                "id": book_id,
                "title": "The Beasts Beneath the Winds",
                "subtitle": "Tales of Mythical Creatures",
                "subjects": [{"name": "Fantasy"}],
                "creators": [{"name": "Hanna Alkaf", "role": "Author"}],
                "publisherAccount": {"name": "Tantor Media"},
                "description": "Mythical creatures.",
                "isbn": "9798318532054",
            }
            Path(os.path.join(book_dir, "info.json")).write_text(json.dumps(info), encoding="utf-8")
        if with_chapters:
            chapters = [["Intro", "00:00:00", "00:01:00"]]
            Path(os.path.join(book_dir, "chapters.json")).write_text(json.dumps(chapters), encoding="utf-8")
        return book_dir

    def test_detect_source_type(self):
        self._make_libby_book(self.src_dir, "12121433")
        self.assertEqual(mvaudiobook.detect_source_type(self.src_dir), "libby")

        aud_dir = os.path.join(self.tmpdir, "aud")
        os.makedirs(aud_dir)
        Path(os.path.join(aud_dir, "books.json")).write_text("[]", encoding="utf-8")
        self.assertEqual(mvaudiobook.detect_source_type(aud_dir), "audible")

    def test_libby_new_book_move(self):
        self._make_libby_book(self.src_dir, "12121433")
        ids_file = os.path.join(self.tmpdir, "ids.txt")
        script = os.path.abspath("mvaudiobook.py")
        res = subprocess.run(
            [sys.executable, script, self.src_dir, self.dst_dir, "--ids", ids_file, "--no-thunder"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.src_dir, "12121433")))
        dst_book = os.path.join(self.dst_dir, "12121433")
        self.assertTrue(os.path.isdir(dst_book))
        meta = json.loads(Path(os.path.join(dst_book, "metadata.json")).read_text(encoding="utf-8"))
        self.assertEqual(meta["tags"][:2], ["Autoloaded", "OdmpyNG"])
        self.assertIn("Fantasy", meta["genres"])
        self.assertEqual(meta["isbn"], "9798318532054")
        self.assertEqual(meta["chapters"], [{"id": 0, "title": "Intro", "start": 0, "end": 60}])
        self.assertEqual(Path(ids_file).read_text(encoding="utf-8").strip(), "12121433")

    def test_libby_dryrun(self):
        self._make_libby_book(self.src_dir, "12121433")
        script = os.path.abspath("mvaudiobook.py")
        res = subprocess.run(
            [sys.executable, script, "-n", self.src_dir, self.dst_dir, "--no-thunder"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.isdir(os.path.join(self.src_dir, "12121433")))
        self.assertFalse(os.path.exists(os.path.join(self.dst_dir, "12121433")))
        self.assertFalse(os.path.exists(os.path.join(self.src_dir, "12121433", "metadata.json")))

    def test_libby_update_replaces_audio_and_fills_isbn(self):
        dst_book = self._make_libby_book(self.dst_dir, "12121433", with_info=False, with_chapters=False, audio_names=("old.mp3",))
        Path(os.path.join(dst_book, "metadata.json")).write_text(json.dumps({"title": "The Beasts Beneath the Winds"}), encoding="utf-8")

        self._make_libby_book(self.src_dir, "12121433", with_info=True, with_chapters=False, audio_names=("new1.mp3", "new2.mp3"))
        script = os.path.abspath("mvaudiobook.py")
        res = subprocess.run(
            [sys.executable, script, self.src_dir, self.dst_dir, "--no-thunder"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.src_dir, "12121433")))
        self.assertFalse(os.path.exists(os.path.join(dst_book, "old.mp3")))
        self.assertTrue(os.path.isfile(os.path.join(dst_book, "new1.mp3")))
        self.assertTrue(os.path.isfile(os.path.join(dst_book, "new2.mp3")))
        meta = json.loads(Path(os.path.join(dst_book, "metadata.json")).read_text(encoding="utf-8"))
        self.assertEqual(meta["isbn"], "9798318532054")

    def test_libby_nuke(self):
        self._make_libby_book(self.src_dir, "12121433")
        dst_book = self._make_libby_book(self.dst_dir, "12121433")
        script = os.path.abspath("mvaudiobook.py")
        res = subprocess.run(
            [sys.executable, script, "--nuke", self.src_dir, self.dst_dir, "--no-thunder"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(dst_book))
        self.assertTrue(os.path.isdir(os.path.join(self.src_dir, "12121433")))

    def test_libby_thunder_fallback(self):
        self._make_libby_book(self.src_dir, "999999", with_info=False, with_chapters=False, audio_names=("book.m4b",))
        fake_thunder = {
            "id": "999999",
            "title": "Thunder Book",
            "subjects": [{"name": "Science Fiction"}],
            "creators": [{"name": "Author T", "role": "Author"}],
            "description": "Space travel.",
        }
        with patch("mvaudiobook.fetch_overdrive_metadata", return_value=fake_thunder) as mock_fetch:
            mvaudiobook.main([self.src_dir, self.dst_dir, "--type", "libby"])
            mock_fetch.assert_called_once_with("999999")
        dst_book = os.path.join(self.dst_dir, "999999")
        self.assertTrue(os.path.isfile(os.path.join(dst_book, "info.json")))
        meta = json.loads(Path(os.path.join(dst_book, "metadata.json")).read_text(encoding="utf-8"))
        self.assertEqual(meta["title"], "Thunder Book")
        self.assertIn("Science Fiction", meta["genres"])


if __name__ == "__main__":
    unittest.main()
