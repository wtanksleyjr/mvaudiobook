#!/usr/bin/env python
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


class TestMvAudiobookLibrisync(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_mvaudiobook_ls_")
        self.src_dir = os.path.join(self.tmpdir, "src")
        self.dst_dir = os.path.join(self.tmpdir, "dst")
        os.makedirs(self.src_dir)
        os.makedirs(self.dst_dir)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_librisync_book(
        self,
        root_dir,
        rel_path,
        book_id="chirp_407512",
        title="Neuroscience For Dummies",
        series=None,
        audio_names=("Neuroscience For Dummies.m4b",),
    ):
        book_dir = os.path.join(root_dir, rel_path)
        os.makedirs(book_dir, exist_ok=True)
        for audio in audio_names:
            Path(os.path.join(book_dir, audio)).write_bytes(b"fake audio")
        series_xml = f'    <meta name="calibre:series" content="{series}"/>\n' if series else ""
        opf = f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="BookId">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>{title}</dc:title>
    <dc:creator opf:role="aut">Author Name</dc:creator>
    <dc:creator opf:role="nrt">Narrator Name</dc:creator>
    <dc:date>2020-01-01</dc:date>
    <dc:language>en</dc:language>
    <dc:description>Description text.</dc:description>
    <dc:identifier id="BookId" opf:scheme="LibriSync">{book_id}</dc:identifier>
{series_xml}  </metadata>
</package>
"""
        Path(os.path.join(book_dir, "metadata.opf")).write_text(opf, encoding="utf-8")
        return book_dir

    def test_detect_source_type_librisync(self):
        self._make_librisync_book(
            self.src_dir,
            os.path.join("Author Name", "For Dummies", "Neuroscience For Dummies"),
            series="For Dummies",
        )
        self.assertEqual(mvaudiobook.detect_source_type(self.src_dir), "librisync")

    def test_librisync_new_book_move_and_tags(self):
        src_book = self._make_librisync_book(
            self.src_dir,
            os.path.join("Author Name", "For Dummies", "Neuroscience For Dummies"),
            book_id="chirp_407512",
            series="For Dummies",
        )
        self._make_librisync_book(
            self.src_dir,
            os.path.join("Other Author", "Some Book [audiobooksdotcom_12345]"),
            book_id="audiobooksdotcom_12345",
            title="Some Book",
            audio_names=("Some Book.mp3",),
        )
        ids_file = os.path.join(self.tmpdir, "ids.txt")
        script = os.path.abspath("mvaudiobook.py")
        res = subprocess.run(
            [sys.executable, script, self.src_dir, self.dst_dir, "--ids", ids_file],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(src_book))

        dst_chirp = os.path.join(self.dst_dir, "Neuroscience For Dummies")
        self.assertTrue(os.path.isdir(dst_chirp))
        meta_chirp = json.loads(Path(os.path.join(dst_chirp, "metadata.json")).read_text(encoding="utf-8"))
        self.assertEqual(meta_chirp["tags"], ["Autoloaded", "Librisync", "Librisync Chirp"])
        self.assertEqual(meta_chirp["series"], ["For Dummies"])

        dst_ab = os.path.join(self.dst_dir, "Some Book [audiobooksdotcom_12345]")
        self.assertTrue(os.path.isdir(dst_ab))
        meta_ab = json.loads(Path(os.path.join(dst_ab, "metadata.json")).read_text(encoding="utf-8"))
        self.assertEqual(meta_ab["tags"], ["Autoloaded", "Librisync", "Librisync Audiobooks.com"])

        self.assertEqual(
            Path(ids_file).read_text(encoding="utf-8").strip().splitlines(),
            ["audiobooksdotcom_12345", "chirp_407512"],
        )

    def test_librisync_dryrun(self):
        src_book = self._make_librisync_book(
            self.src_dir,
            os.path.join("Author Name", "Book Title"),
            book_id="999888",
            title="Book Title",
            audio_names=("Book Title.mp3",),
        )
        script = os.path.abspath("mvaudiobook.py")
        res = subprocess.run(
            [sys.executable, script, "-n", self.src_dir, self.dst_dir],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.isdir(src_book))
        self.assertFalse(os.path.exists(os.path.join(src_book, "metadata.json")))
        self.assertFalse(os.path.exists(os.path.join(self.dst_dir, "Book Title")))

    def test_librisync_update_replaces_audio(self):
        dst_book = self._make_librisync_book(
            self.dst_dir,
            "Book Title",
            book_id="999888",
            title="Book Title",
            audio_names=("old.mp3",),
        )
        Path(os.path.join(dst_book, "metadata.json")).write_text(json.dumps({"title": "Book Title"}), encoding="utf-8")

        src_book = self._make_librisync_book(
            self.src_dir,
            os.path.join("Author Name", "Book Title"),
            book_id="999888",
            title="Book Title",
            audio_names=("new.mp3",),
        )
        script = os.path.abspath("mvaudiobook.py")
        res = subprocess.run(
            [sys.executable, script, self.src_dir, self.dst_dir],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(src_book))
        self.assertFalse(os.path.exists(os.path.join(dst_book, "old.mp3")))
        self.assertTrue(os.path.isfile(os.path.join(dst_book, "new.mp3")))

    def test_empty_source_auto_exits_cleanly(self):
        os.makedirs(os.path.join(self.src_dir, "Neal Shusterman"), exist_ok=True)
        self.assertIsNone(mvaudiobook.detect_source_type(self.src_dir))
        script = os.path.abspath("mvaudiobook.py")
        res = subprocess.run(
            [sys.executable, script, self.src_dir, self.dst_dir],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("No audiobooks found", res.stdout)

    def test_librisync_isbn_identifier_with_meta_id(self):
        book_dir = os.path.join(self.src_dir, "Barbara Tversky", "Mind in Motion")
        os.makedirs(book_dir, exist_ok=True)
        Path(os.path.join(book_dir, "Mind in Motion.m4b")).write_bytes(b"fake m4b")
        opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="BookId">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>Mind in Motion</dc:title>
    <dc:creator opf:role="aut">Barbara Tversky</dc:creator>
    <dc:identifier id="BookId" opf:scheme="ISBN">9781978683174</dc:identifier>
    <dc:tag>Libro.fm</dc:tag>
    <meta name="librisync:source" content="librofm"/>
    <meta name="librisync:id" content="9781978683174"/>
  </metadata>
</package>"""
        Path(os.path.join(book_dir, "metadata.opf")).write_text(opf, encoding="utf-8")
        self.assertEqual(mvaudiobook.detect_source_type(self.src_dir), "librisync")
        items = mvaudiobook.get_librisync_items(self.src_dir)
        self.assertIn("9781978683174", items)

    def test_librisync_dest_match_by_folder_name_without_opf(self):
        # Destination has only audio + [audiobooksdotcom_332713] in folder name (no metadata.opf)
        dst_book = os.path.join(self.dst_dir, "Parasite Rex [audiobooksdotcom_332713]")
        os.makedirs(dst_book, exist_ok=True)
        Path(os.path.join(dst_book, "old.mp3")).write_bytes(b"old audio")

        src_book = self._make_librisync_book(
            self.src_dir,
            os.path.join("Carl Zimmer", "Parasite Rex [audiobooksdotcom_332713]"),
            book_id="audiobooksdotcom_332713",
            title="Parasite Rex",
            audio_names=("Parasite Rex.m4b",),
        )
        script = os.path.abspath("mvaudiobook.py")
        res = subprocess.run(
            [sys.executable, script, self.src_dir, self.dst_dir],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(src_book))
        self.assertFalse(os.path.exists(os.path.join(dst_book, "old.mp3")))
        self.assertTrue(os.path.isfile(os.path.join(dst_book, "Parasite Rex.m4b")))
        self.assertTrue(os.path.isfile(os.path.join(dst_book, "metadata.json")))


class TestMvAudiobookSoundbooth(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_mvaudiobook_sb_")
        self.src_dir = os.path.join(self.tmpdir, "src")
        self.dst_dir = os.path.join(self.tmpdir, "dst")
        os.makedirs(self.src_dir)
        os.makedirs(self.dst_dir)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_soundbooth_book(self, root_dir, rel_path, book_id="6756dbde429f2290fcd6cb84", title="Morningwood", audio_names=("01 - Intro.mp3",)):
        book_dir = os.path.join(root_dir, rel_path)
        os.makedirs(book_dir, exist_ok=True)
        for audio in audio_names:
            Path(os.path.join(book_dir, audio)).write_bytes(b"fake mp3")
        sb = {
            "book": {
                "id": book_id,
                "title": title,
                "series": "Everybody Loves Large Chests",
                "people": [{"name": "Neven Iliev"}, {"name": "Jeff Hays"}],
                "sitePage": "https://soundbooth.app/everybody-loves-large-chests/volume-1",
            },
            "chapters": [{"name": "Intro", "duration": 15}],
            "streamUrls": {"1": "/player/api/stream/1?quality=192k"},
        }
        Path(os.path.join(book_dir, "metadata.json")).write_text(json.dumps(sb), encoding="utf-8")
        return book_dir

    def test_detect_source_type_soundbooth(self):
        self._make_soundbooth_book(self.src_dir, os.path.join("Everybody Loves Large Chests", "Morningwood"))
        self.assertEqual(mvaudiobook.detect_source_type(self.src_dir), "soundbooth")

    def test_soundbooth_new_book_move_and_backup(self):
        src_book = self._make_soundbooth_book(self.src_dir, os.path.join("Everybody Loves Large Chests", "Morningwood"))
        ids_file = os.path.join(self.tmpdir, "ids.txt")
        script = os.path.abspath("mvaudiobook.py")
        res = subprocess.run(
            [sys.executable, script, self.src_dir, self.dst_dir, "--ids", ids_file],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(src_book))

        dst_book = os.path.join(self.dst_dir, "Morningwood")
        self.assertTrue(os.path.isdir(dst_book))
        bak = json.loads(Path(os.path.join(dst_book, "metadata.json.bak")).read_text(encoding="utf-8"))
        self.assertEqual(bak["book"]["id"], "6756dbde429f2290fcd6cb84")
        meta = json.loads(Path(os.path.join(dst_book, "metadata.json")).read_text(encoding="utf-8"))
        self.assertEqual(meta["tags"], ["Autoloaded", "Soundbooth"])
        self.assertEqual(meta["series"], ["Everybody Loves Large Chests"])
        self.assertEqual(Path(ids_file).read_text(encoding="utf-8").strip(), "6756dbde429f2290fcd6cb84")

    def test_soundbooth_update_matches_via_bak(self):
        # First move creates dst/Morningwood with metadata.json + metadata.json.bak
        self._make_soundbooth_book(self.src_dir, os.path.join("Everybody Loves Large Chests", "Morningwood"), audio_names=("old.mp3",))
        script = os.path.abspath("mvaudiobook.py")
        res1 = subprocess.run([sys.executable, script, self.src_dir, self.dst_dir], capture_output=True, text=True)
        self.assertEqual(res1.returncode, 0, res1.stderr)

        # Second download of same book updates audio in dst
        src2 = self._make_soundbooth_book(self.src_dir, os.path.join("Everybody Loves Large Chests", "Morningwood"), audio_names=("new.mp3",))
        res2 = subprocess.run([sys.executable, script, self.src_dir, self.dst_dir], capture_output=True, text=True)
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self.assertFalse(os.path.exists(src2))
        dst_book = os.path.join(self.dst_dir, "Morningwood")
        self.assertFalse(os.path.exists(os.path.join(dst_book, "old.mp3")))
        self.assertTrue(os.path.isfile(os.path.join(dst_book, "new.mp3")))

    def test_soundbooth_skips_json_missing_book_id(self):
        bad_dir = os.path.join(self.src_dir, "Other")
        os.makedirs(bad_dir, exist_ok=True)
        Path(os.path.join(bad_dir, "metadata.json")).write_text(
            json.dumps({"book": {"title": "No ID"}, "streamUrls": {}}),
            encoding="utf-8",
        )
        null_dir = os.path.join(self.src_dir, "NullId")
        os.makedirs(null_dir, exist_ok=True)
        Path(os.path.join(null_dir, "metadata.json")).write_text(
            json.dumps({"book": {"id": None, "title": "Null ID"}, "streamUrls": {}}),
            encoding="utf-8",
        )
        self.assertEqual(mvaudiobook.get_soundbooth_items(self.src_dir), {})


LIBATION_MORT = {
    "asin": "B09LZ58X8G",
    "title": "Mort",
    "subtitle": "Discworld, Book 4",
    "authors": [{"asin": "B000APIGH4", "name": "Terry Pratchett"}],
    "narrators": [{"name": "Sian Clifford"}, {"name": "Bill Nighy"}],
    "series": [
        {"asin": "B07MF44L9C", "sequence": "1", "title": "Discworld: Death"},
        {"asin": "B006K1LRQO", "sequence": "4", "title": "Discworld"},
    ],
    "publication_datetime": "2022-10-27T07:00:00Z",
    "publisher_name": "Penguin Audio",
    "publisher_summary": "Death comes to us all.",
    "isbn": "9781804990898",
    "language": "english",
    "is_adult_product": False,
    "format_type": "unabridged",
    "category_ladders": [
        {
            "ladder": [
                {"name": "Science Fiction & Fantasy"},
                {"name": "Fantasy"},
            ]
        }
    ],
    "ChapterInfo": {
        "chapters": [
            {
                "chapters": None,
                "length_ms": 114798,
                "start_offset_ms": 0,
                "start_offset_sec": 0,
                "title": "Opening Credits",
            }
        ]
    },
}


class TestMvAudiobookMetadataOnly(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_mvaudiobook_meta_")
        self.library = os.path.join(self.tmpdir, "library")
        os.makedirs(self.library)
        self.script = os.path.abspath("mvaudiobook.py")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _snapshot(self, root):
        entries = {}
        for dirpath, dirnames, filenames in os.walk(root):
            rel_dir = os.path.relpath(dirpath, root)
            entries[rel_dir] = {
                "dirs": sorted(dirnames),
                "files": {
                    name: Path(os.path.join(dirpath, name)).read_bytes()
                    for name in sorted(filenames)
                },
            }
        return entries

    def _make_libation_book(self, rel_path, asin="B09LZ58X8G", title="Mort", metadata=None, extra_sidecars=None):
        book_dir = os.path.join(self.library, rel_path)
        os.makedirs(book_dir, exist_ok=True)
        audio_name = f"{title} [{asin}].m4b"
        Path(os.path.join(book_dir, audio_name)).write_bytes(b"fake m4b audio")
        sidecar = f"{title} [{asin}].metadata.json"
        payload = dict(metadata or LIBATION_MORT)
        payload["asin"] = asin
        payload["title"] = title
        Path(os.path.join(book_dir, sidecar)).write_text(json.dumps(payload), encoding="utf-8")
        for extra_name, extra_payload in (extra_sidecars or {}).items():
            Path(os.path.join(book_dir, extra_name)).write_text(json.dumps(extra_payload), encoding="utf-8")
        return book_dir, audio_name, sidecar

    def _run(self, *extra):
        return subprocess.run(
            [sys.executable, self.script, "--metadata-only", self.library, *extra],
            capture_output=True,
            text=True,
        )

    def test_converts_libation_sidecar_without_books_json(self):
        book_dir, audio_name, sidecar = self._make_libation_book(
            os.path.join("Terry Pratchett", "Mort [B09LZ58X8G]")
        )
        before = self._snapshot(self.library)
        res = self._run()
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.library, "books.json")))
        meta_path = os.path.join(book_dir, "metadata.json")
        self.assertTrue(os.path.isfile(meta_path))
        meta = json.loads(Path(meta_path).read_text(encoding="utf-8"))
        self.assertEqual(meta["title"], "Mort")
        self.assertEqual(meta["subtitle"], "Discworld, Book 4")
        self.assertEqual(meta["authors"], ["Terry Pratchett"])
        self.assertEqual(meta["narrators"], ["Sian Clifford", "Bill Nighy"])
        self.assertEqual(meta["series"], ["Discworld: Death #1", "Discworld #4"])
        self.assertIn("Fantasy", meta["genres"])
        self.assertNotIn("Autoloaded", meta["tags"])
        self.assertNotIn("Audible", meta["tags"])
        self.assertIn("Fantasy", meta["tags"])
        self.assertEqual(meta["publishedYear"], "2022")
        self.assertEqual(meta["publisher"], "Penguin Audio")
        self.assertEqual(meta["description"], "Death comes to us all.")
        self.assertEqual(meta["isbn"], "9781804990898")
        self.assertEqual(meta["asin"], "B09LZ58X8G")
        self.assertEqual(meta["language"], "English")
        self.assertIs(meta["explicit"], False)
        self.assertIs(meta["abridged"], False)
        self.assertEqual(meta["chapters"][0]["title"], "Opening Credits")
        self.assertEqual(meta["chapters"][0]["start"], 0.0)
        self.assertEqual(meta["chapters"][0]["end"], 114.798)
        after = self._snapshot(self.library)
        self.assertEqual(after[os.path.relpath(book_dir, self.library)]["files"][audio_name], before[os.path.relpath(book_dir, self.library)]["files"][audio_name])
        self.assertEqual(after[os.path.relpath(book_dir, self.library)]["files"][sidecar], before[os.path.relpath(book_dir, self.library)]["files"][sidecar])
        self.assertIn("created: 1", res.stdout)
        self.assertIn("skipped (metadata.json exists): 0", res.stdout)

    def test_does_not_move_rename_or_delete_library_files(self):
        book_dir, audio_name, sidecar = self._make_libation_book(
            os.path.join("Terry Pratchett", "Mort [B09LZ58X8G]")
        )
        extra = os.path.join(book_dir, "cover.jpg")
        Path(extra).write_bytes(b"jpeg")
        before = self._snapshot(self.library)
        res = self._run("--in-place")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        after = self._snapshot(self.library)
        self.assertEqual(set(before), set(after))
        for rel, info in before.items():
            self.assertEqual(info["dirs"], after[rel]["dirs"])
            for name, content in info["files"].items():
                self.assertIn(name, after[rel]["files"])
                self.assertEqual(after[rel]["files"][name], content)
        self.assertTrue(os.path.isdir(book_dir))
        self.assertTrue(os.path.isfile(os.path.join(book_dir, audio_name)))
        self.assertTrue(os.path.isfile(os.path.join(book_dir, sidecar)))
        self.assertTrue(os.path.isfile(extra))

    def test_preserves_existing_metadata_json_unless_overwrite(self):
        book_dir, _, _ = self._make_libation_book(
            os.path.join("Terry Pratchett", "Mort [B09LZ58X8G]")
        )
        existing = {"title": "Keep Me", "authors": ["Original"]}
        meta_path = os.path.join(book_dir, "metadata.json")
        Path(meta_path).write_text(json.dumps(existing), encoding="utf-8")

        res = self._run()
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertEqual(json.loads(Path(meta_path).read_text(encoding="utf-8")), existing)
        self.assertIn("skipped (metadata.json exists): 1", res.stdout)
        self.assertIn("created: 0", res.stdout)

        res_overwrite = self._run("--overwrite")
        self.assertEqual(res_overwrite.returncode, 0, res_overwrite.stderr + res_overwrite.stdout)
        updated = json.loads(Path(meta_path).read_text(encoding="utf-8"))
        self.assertEqual(updated["title"], "Mort")
        self.assertEqual(updated["asin"], "B09LZ58X8G")
        self.assertIn("overwritten: 1", res_overwrite.stdout)

    def test_dryrun_writes_zero_files(self):
        book_dir, _, sidecar = self._make_libation_book(
            os.path.join("Terry Pratchett", "Mort [B09LZ58X8G]")
        )
        before = self._snapshot(self.library)
        res = self._run("-n")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        after = self._snapshot(self.library)
        self.assertEqual(before, after)
        self.assertFalse(os.path.exists(os.path.join(book_dir, "metadata.json")))
        self.assertTrue(os.path.isfile(os.path.join(book_dir, sidecar)))
        self.assertIn("Would create", res.stdout)
        self.assertIn("would create: 1", res.stdout)

    def test_ambiguous_multiple_libation_sidecars_are_skipped(self):
        book_dir, audio_name, sidecar = self._make_libation_book(
            os.path.join("Terry Pratchett", "Mort [B09LZ58X8G]"),
            extra_sidecars={"Other [B000000001].metadata.json": {"title": "Other", "asin": "B000000001"}},
        )
        before = self._snapshot(self.library)
        res = self._run()
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        after = self._snapshot(self.library)
        self.assertEqual(before, after)
        self.assertFalse(os.path.exists(os.path.join(book_dir, "metadata.json")))
        self.assertTrue(os.path.isfile(os.path.join(book_dir, audio_name)))
        self.assertTrue(os.path.isfile(os.path.join(book_dir, sidecar)))
        self.assertIn("Skipping", res.stdout)
        self.assertIn("skipped (ambiguous *.metadata.json): 1", res.stdout)
        self.assertIn("created: 0", res.stdout)

    def test_rejects_destination_argument(self):
        dest = os.path.join(self.tmpdir, "dest")
        os.makedirs(dest)
        res = subprocess.run(
            [sys.executable, self.script, "--metadata-only", self.library, dest],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 3)
        self.assertIn("single library directory path", res.stdout)

    def test_clean_run_exits_zero(self):
        self._make_libation_book(os.path.join("Terry Pratchett", "Mort [B09LZ58X8G]"))
        res = self._run()
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("errors: 0", res.stdout)

    def test_conversion_error_exits_nonzero_after_processing_remaining_folders(self):
        good_dir, _, _ = self._make_libation_book(
            os.path.join("Terry Pratchett", "Mort [B09LZ58X8G]")
        )
        bad_dir = os.path.join(self.library, "Broken Book [B000000099]")
        os.makedirs(bad_dir)
        Path(os.path.join(bad_dir, "Broken Book [B000000099].m4b")).write_bytes(b"fake m4b audio")
        Path(os.path.join(bad_dir, "Broken Book [B000000099].metadata.json")).write_text(
            "{not valid json", encoding="utf-8"
        )

        res = self._run()
        self.assertNotEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertEqual(res.returncode, 1, res.stderr + res.stdout)
        self.assertTrue(os.path.isfile(os.path.join(good_dir, "metadata.json")))
        self.assertFalse(os.path.exists(os.path.join(bad_dir, "metadata.json")))
        self.assertIn("Error converting", res.stdout)
        self.assertIn("created: 1", res.stdout)
        self.assertIn("errors: 1", res.stdout)


class TestMvAudiobookAudibleDryrun(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="test_mvaudiobook_aud_")
        self.src_dir = os.path.join(self.tmpdir, "src")
        self.dst_dir = os.path.join(self.tmpdir, "dst")
        os.makedirs(self.src_dir)
        os.makedirs(self.dst_dir)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_audible_dryrun_writes_no_files(self):
        asin = "B09LZ58X8G"
        folder = f"Mort [{asin}]"
        book_dir = os.path.join(self.src_dir, folder)
        os.makedirs(book_dir)
        Path(os.path.join(book_dir, f"{folder}.m4b")).write_bytes(b"fake m4b")
        Path(os.path.join(book_dir, f"{folder}.metadata.json")).write_text(
            json.dumps(LIBATION_MORT), encoding="utf-8"
        )
        Path(os.path.join(self.src_dir, "books.json")).write_text(
            json.dumps([{"AudibleProductId": asin, "title": "Mort"}]),
            encoding="utf-8",
        )
        before_src = {}
        for dirpath, _, filenames in os.walk(self.src_dir):
            for name in filenames:
                path = os.path.join(dirpath, name)
                before_src[path] = Path(path).read_bytes()

        script = os.path.abspath("mvaudiobook.py")
        res = subprocess.run(
            [sys.executable, script, "-n", "--no-canonicalize", self.src_dir, self.dst_dir],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertTrue(os.path.isdir(book_dir))
        self.assertFalse(os.path.exists(os.path.join(book_dir, "metadata.json")))
        self.assertFalse(os.path.exists(os.path.join(self.dst_dir, folder)))
        self.assertEqual(os.listdir(self.dst_dir), [])
        after_src = {}
        for dirpath, _, filenames in os.walk(self.src_dir):
            for name in filenames:
                path = os.path.join(dirpath, name)
                after_src[path] = Path(path).read_bytes()
        self.assertEqual(before_src, after_src)


if __name__ == "__main__":
    unittest.main()
