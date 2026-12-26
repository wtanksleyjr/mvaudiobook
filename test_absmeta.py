#!/usr/bin/env python
import json
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from absmeta import (
    get_updated_tags,
    abs_from_libation,
    abs_from_librisync,
    abs_from_pylibby,
    abs_from_soundbooth,
    abs_from_ybk,
    convert_odm_to_abs,
    convert_odm_to_abs_chapters,
    should_add_litrpg,
    is_nonfiction_book,
    is_scifi_or_fantasy_book,
    isbn10_to_isbn13,
    to_hms,
    to_seconds,
    PRIMARY_GENRES,
)

class TestLitRPGExpansion(unittest.TestCase):

    def test_subtitle_adds_litrpg_when_untagged(self):
        genres, tags = get_updated_tags(
            genres=[],
            tags=[],
            subtitle="A LitRPG Adventure",
            description="",
            title="Dungeon Crawler Carl",
        )
        self.assertIn("LitRPG", tags)
        self.assertIn("LitRPG", genres)

    def test_subtitle_in_title_adds_litrpg(self):
        genres, tags = get_updated_tags(
            genres=[],
            tags=["Audible"],
            subtitle="",
            description="",
            title="The Land: Founding: A LitRPG Saga",
        )
        self.assertIn("LitRPG", tags)
        self.assertIn("LitRPG", genres)

    def test_title_without_colon_adds_litrpg(self):
        genres, tags = get_updated_tags(
            genres=[],
            tags=["Audible"],
            subtitle="",
            description="",
            title="The LitRPG Adventurer",
        )
        self.assertIn("LitRPG", tags)
        self.assertIn("LitRPG", genres)

    def test_title_with_fullwidth_colon_adds_litrpg(self):
        genres, tags = get_updated_tags(
            genres=[],
            tags=["Audible"],
            subtitle="",
            description="",
            title="Wage Slave to Archmage：An Isekai LitRPG Adventure (BOOK 2)",
        )
        self.assertIn("LitRPG", tags)
        self.assertIn("LitRPG", genres)

    def test_subtitle_case_and_dash_variants(self):
        for sub in ["An Isekai lit-rpg", "A LITRPG NOVEL", "Lit RPG Series", "One of the best LitRPGs"]:
            with self.subTest(subtitle=sub):
                genres, tags = get_updated_tags(
                    genres=[],
                    tags=[],
                    subtitle=sub,
                )
                self.assertIn("LitRPG", tags)
                self.assertIn("LitRPG", genres)

    def test_subtitle_does_not_add_litrpg_if_nonfiction(self):
        genres, tags = get_updated_tags(
            genres=["History"],
            tags=["History", "Nonfiction"],
            subtitle="From Tabletop to LitRPG: A History of Gaming",
            description="An academic analysis of LitRPG genres.",
            title="Gaming History",
        )
        self.assertNotIn("LitRPG", tags)
        self.assertNotIn("LitRPG", genres)
        self.assertIn("History", genres)

    def test_subtitle_adds_litrpg_if_fiction(self):
        genres, tags = get_updated_tags(
            genres=["Fantasy"],
            tags=["Fantasy"],
            subtitle="A LitRPG Adventure",
            title="The Primal Hunter",
        )
        self.assertIn("LitRPG", tags)
        self.assertIn("LitRPG", genres)
        self.assertIn("Fantasy", genres)

    def test_description_adds_litrpg_if_scifi(self):
        genres, tags = get_updated_tags(
            genres=["Science Fiction"],
            tags=["Science Fiction"],
            subtitle="Book 1",
            description="The explosive new LitRPG series set in a futuristic VR world.",
            title="Virtual Reality Online",
        )
        self.assertIn("LitRPG", tags)
        self.assertIn("LitRPG", genres)
        self.assertIn("Science Fiction", genres)

    def test_description_adds_litrpg_if_fantasy(self):
        genres, tags = get_updated_tags(
            genres=["Fantasy"],
            tags=["Fantasy"],
            subtitle="Volume 1",
            description="An epic lit-rpg adventure with magic and leveling up.",
            title="Spellsword",
        )
        self.assertIn("LitRPG", tags)
        self.assertIn("LitRPG", genres)
        self.assertIn("Fantasy", genres)

    def test_description_adds_litrpg_if_subgenre_of_fantasy_or_scifi(self):
        # Cyberpunk is subgenre of Science Fiction
        genres, tags = get_updated_tags(
            genres=[],
            tags=["Cyberpunk"],
            subtitle="",
            description="A thrilling LitRPG novel in a neon-lit future.",
            title="Neon Runner",
        )
        self.assertIn("LitRPG", tags)
        self.assertIn("LitRPG", genres)
        self.assertIn("Science Fiction", genres)

    def test_description_adds_litrpg_if_umbrella_scifi_fantasy(self):
        genres, tags = get_updated_tags(
            genres=[],
            tags=["Science Fiction & Fantasy"],
            subtitle="",
            description="A thrilling LitRPG novel with game stats and leveling.",
            title="Level Up",
        )
        self.assertIn("LitRPG", tags)
        self.assertIn("LitRPG", genres)

    def test_description_does_not_add_litrpg_if_unrelated_fiction(self):
        genres, tags = get_updated_tags(
            genres=["Romance"],
            tags=["Romance"],
            subtitle="A Sweet Romance",
            description="When she meets him, he is obsessed with reading LitRPG novels.",
            title="Love Across the Coffee Shop",
        )
        self.assertNotIn("LitRPG", tags)
        self.assertNotIn("LitRPG", genres)
        self.assertIn("Romance", genres)

    def test_description_does_not_add_litrpg_if_untagged(self):
        genres, tags = get_updated_tags(
            genres=[],
            tags=[],
            subtitle="",
            description="Some random description mentioning litrpg without any other genre tags.",
            title="Unknown Book",
        )
        self.assertNotIn("LitRPG", tags)
        self.assertNotIn("LitRPG", genres)

    def test_unrelated_words_do_not_match(self):
        genres, tags = get_updated_tags(
            genres=["Fantasy"],
            tags=["Fantasy"],
            subtitle="Classic Literature",
            description="A work of great literature and drama.",
            title="Old Tale",
        )
        self.assertNotIn("LitRPG", tags)
        self.assertNotIn("LitRPG", genres)

    def test_abs_from_libation(self):
        input_data = {
            "title": "He Who Fights with Monsters 1: A LitRPG Adventure",
            "authors": [{"name": "Shirtaloon"}],
            "publication_datetime": "2021-03-09",
            "publisher_name": "Podium Audio",
            "publisher_summary": "Jason wakes up in a fantasy world with game-like stats.",
            "asin": "B08WCTCZ4C",
            "language": "english",
            "category_ladders": [
                {
                    "ladder": [
                        {"name": "Sci-Fi & Fantasy"},
                        {"name": "Fantasy"}
                    ]
                }
            ]
        }
        output = abs_from_libation(input_data)
        self.assertIn("LitRPG", output["tags"])
        self.assertIn("LitRPG", output["genres"])
        self.assertIn("Fantasy", output["genres"])
        self.assertEqual(output["title"], "He Who Fights with Monsters 1")
        self.assertEqual(output["subtitle"], "A LitRPG Adventure")
        self.assertEqual(output["tags"][:2], ["Autoloaded", "Audible"])
        self.assertEqual(output["publishedYear"], "2021")
        self.assertEqual(output["publishedDate"], "2021-03-09")
        self.assertNotIn("explicit", output)
        self.assertNotIn("abridged", output)
        self.assertNotIn("chapters", output)

    def test_abs_from_libation_explicit_abridged_and_chapters(self):
        input_data = {
            "title": "Mort",
            "subtitle": "Discworld, Book 4",
            "authors": [{"name": "Terry Pratchett"}],
            "narrators": [{"name": "Sian Clifford"}, {"name": "Bill Nighy"}],
            "series": [
                {"title": "Discworld: Death", "sequence": "1"},
                {"title": "Discworld", "sequence": "4"},
            ],
            "publication_datetime": "2022-10-27T07:00:00Z",
            "publisher_name": "Penguin Audio",
            "publisher_summary": "Death comes to us all.",
            "asin": "B09LZ58X8G",
            "isbn": "9781804990898",
            "language": "english",
            "is_adult_product": False,
            "format_type": "unabridged",
            "category_ladders": [
                {"ladder": [{"name": "Science Fiction & Fantasy"}, {"name": "Fantasy"}]}
            ],
            "ChapterInfo": {
                "chapters": [
                    {
                        "chapters": None,
                        "length_ms": 114798,
                        "start_offset_ms": 0,
                        "start_offset_sec": 0,
                        "title": "Opening Credits",
                    },
                    {
                        "chapters": [
                            {
                                "chapters": None,
                                "length_ms": 153855,
                                "start_offset_ms": 114798,
                                "start_offset_sec": 115,
                                "title": "One",
                            }
                        ],
                        "length_ms": 153855,
                        "start_offset_ms": 114798,
                        "title": "Part 1",
                    },
                ]
            },
        }
        output = abs_from_libation(input_data)
        self.assertEqual(output["title"], "Mort")
        self.assertEqual(output["subtitle"], "Discworld, Book 4")
        self.assertEqual(output["authors"], ["Terry Pratchett"])
        self.assertEqual(output["narrators"], ["Sian Clifford", "Bill Nighy"])
        self.assertEqual(output["series"], ["Discworld: Death #1", "Discworld #4"])
        self.assertEqual(output["publisher"], "Penguin Audio")
        self.assertEqual(output["isbn"], "9781804990898")
        self.assertEqual(output["asin"], "B09LZ58X8G")
        self.assertEqual(output["language"], "English")
        self.assertEqual(output["publishedYear"], "2022")
        self.assertEqual(output["publishedDate"], "2022-10-27")
        self.assertIs(output["explicit"], False)
        self.assertIs(output["abridged"], False)
        self.assertIn("Fantasy", output["genres"])
        self.assertEqual(
            output["chapters"],
            [
                {"id": 0, "title": "Opening Credits", "start": 0.0, "end": 114.798},
                {"id": 1, "title": "One", "start": 114.798, "end": 268.653},
            ],
        )

    def test_abs_from_libation_chapter_subsecond_precision(self):
        output = abs_from_libation({
            "title": "Subsecond Chapters",
            "asin": "B000000002",
            "ChapterInfo": {
                "chapters": [
                    {
                        "title": "Intro",
                        "start_offset_ms": 1500,
                        "length_ms": 2500,
                    },
                    {
                        "title": "From seconds",
                        "start_offset_sec": 4.25,
                        "length_ms": 750,
                    },
                ]
            },
        })
        self.assertEqual(
            output["chapters"],
            [
                {"id": 0, "title": "Intro", "start": 1.5, "end": 4.0},
                {"id": 1, "title": "From seconds", "start": 4.25, "end": 5.0},
            ],
        )

    def test_abs_from_libation_abridged_and_explicit_true(self):
        output = abs_from_libation({
            "title": "Adult Abridged",
            "asin": "B000000099",
            "is_adult_product": True,
            "format_type": "Abridged",
        })
        self.assertIs(output["explicit"], True)
        self.assertIs(output["abridged"], True)

    def test_abs_from_libation_without_source_tags(self):
        output = abs_from_libation(
            {
                "title": "Mort",
                "asin": "B09LZ58X8G",
                "category_ladders": [{"ladder": [{"name": "Fantasy"}]}],
            },
            include_source_tags=False,
        )
        self.assertNotIn("Autoloaded", output["tags"])
        self.assertNotIn("Audible", output["tags"])
        self.assertIn("Fantasy", output["tags"])

    def test_abs_from_libation_fullwidth_colon(self):
        input_data = {
            "title": "Wage Slave to Archmage：An Isekai LitRPG Adventure (BOOK 2)",
            "authors": [{"name": "Mike Blackmoor"}],
            "publication_datetime": "2026-04-14",
            "publisher_name": "Independently Published",
            "publisher_summary": "Finn has finally secured a foothold...",
            "asin": "B0FLD2XSLC",
            "language": "english",
            "category_ladders": [
                {
                    "ladder": [
                        {"name": "Literature & Fiction"},
                        {"name": "Action & Adventure"}
                    ]
                },
                {
                    "ladder": [
                        {"name": "Science Fiction & Fantasy"},
                        {"name": "Fantasy"}
                    ]
                }
            ]
        }
        output = abs_from_libation(input_data)
        self.assertIn("LitRPG", output["tags"])
        self.assertIn("LitRPG", output["genres"])
        self.assertIn("Fantasy", output["genres"])
        self.assertEqual(output["title"], "Wage Slave to Archmage")
        self.assertEqual(output["subtitle"], "An Isekai LitRPG Adventure (BOOK 2)")

    def test_abs_from_pylibby(self):
        input_data = {
            "title": "Defiance of the Fall",
            "subtitle": "A LitRPG Adventure",
            "subjects": [{"name": "Fantasy"}],
            "bisac": [{"description": "FICTION / Fantasy / Action & Adventure"}],
            "creators": [{"name": "TheFirstDefier", "role": "Author"}],
            "publisherAccount": {"name": "Aethon Books"},
            "description": "Zac was alone in the forest when the world changed.",
        }
        output = abs_from_pylibby(input_data)
        self.assertIn("LitRPG", output["tags"])
        self.assertIn("LitRPG", output["genres"])

    def test_abs_from_ybk(self):
        bk = SimpleNamespace(
            categories=["Science Fiction & Fantasy", "Science Fiction"],
            tags=["Cyberpunk"],
            series=[],
            collaborators=[["aut", "RavensDagger"]],
            title="Stray Cat Strut",
            subtitle="A Cyberpunk LitRPG",
            publisher="Aethon Books",
            description="Cat gets a magical cyberpunk interface.",
        )
        output = abs_from_ybk(bk)
        self.assertIn("LitRPG", output["tags"])
        self.assertIn("LitRPG", output["genres"])
        self.assertIn("Science Fiction", output["genres"])

    def test_single_call_canonicalization_audible_litrpg_rpg(self):
        input_data = {
            "title": "Random Progression Novel",
            "subtitle": "Book 1",
            "authors": [{"name": "Author Name"}],
            "publication_datetime": "2022-01-01",
            "publisher_name": "Some Publisher",
            "publisher_summary": "A hero trains hard and gets stronger.",
            "asin": "B123456789",
            "language": "english",
            "category_ladders": [
                {
                    "ladder": [
                        {"name": "Sci-Fi & Fantasy"},
                        {"name": "LitRPG (Literary RPG)"}
                    ]
                }
            ]
        }
        output = abs_from_libation(input_data)
        self.assertIn("LitRPG", output["tags"])
        self.assertNotIn("LitRPG (Literary RPG)", output["tags"])
        self.assertIn("Science Fiction & Fantasy", output["tags"])
        self.assertNotIn("Sci-Fi & Fantasy", output["tags"])
        self.assertIn("LitRPG", output["genres"])
        self.assertNotIn("Science Fiction & Fantasy", output["genres"])

    def test_single_call_canonicalization_pylibby_bisac(self):
        input_data = {
            "title": "A Great Self Help Book",
            "subtitle": "How to succeed",
            "subjects": [{"name": "Self Help"}],
            "bisac": [{"description": "NONFICTION / Self-Improvement / General"}],
            "creators": [{"name": "Self Help Author", "role": "Author"}],
            "publisherAccount": {"name": "Self Help Press"},
            "description": "Improve your life.",
        }
        output = abs_from_pylibby(input_data)
        self.assertIn("Self-Help", output["tags"])
        self.assertNotIn("Self Help", output["tags"])
        self.assertNotIn("Self-Improvement", output["tags"])
        self.assertIn("Health & Wellness", output["genres"])

    def test_needs_genre_triage_removed_when_genre_present(self):
        # A book previously flagged with NeedsGenreTriage gets it removed when updated with genre tags
        genres, tags = get_updated_tags(
            genres=[],
            tags=["NeedsGenreTriage", "LitRPG (Literary RPG)"],
            subtitle="",
            description="",
            title="Some Book",
        )
        self.assertIn("LitRPG", genres)
        self.assertIn("LitRPG", tags)
        self.assertNotIn("NeedsGenreTriage", tags)

    def test_needs_genre_triage_kept_when_still_no_genre(self):
        # A book with untaggable tags keeps NeedsGenreTriage if already present
        genres, tags = get_updated_tags(
            genres=[],
            tags=["NeedsGenreTriage", "SomeRandomUnrecognizedTag"],
            subtitle="",
            description="",
            title="Mystery Book Without Any Clues",
        )
        self.assertEqual(genres, [])
        self.assertIn("NeedsGenreTriage", tags)
        self.assertIn("SomeRandomUnrecognizedTag", tags)


class TestISBNExtraction(unittest.TestCase):

    def test_isbn10_to_isbn13_valid_standard(self):
        self.assertEqual(isbn10_to_isbn13("0310101182"), "9780310101185")

    def test_isbn10_to_isbn13_valid_with_x(self):
        self.assertEqual(isbn10_to_isbn13("140017063X"), "9781400170630")
        self.assertEqual(isbn10_to_isbn13("140017063x"), "9781400170630")

    def test_isbn10_to_isbn13_invalid(self):
        self.assertIsNone(isbn10_to_isbn13("B0C25FBS1C"))
        self.assertIsNone(isbn10_to_isbn13("0310101189"))  # bad checksum
        self.assertIsNone(isbn10_to_isbn13(""))
        self.assertIsNone(isbn10_to_isbn13(None))
        self.assertIsNone(isbn10_to_isbn13("123"))

    def test_abs_from_libation_with_explicit_isbn(self):
        data = {"title": "Test Title", "asin": "B000000001"}
        out = abs_from_libation(data, isbn="9781234567890")
        self.assertEqual(out["isbn"], "9781234567890")

    def test_abs_from_libation_with_isbn_in_input(self):
        data = {"title": "Test Title", "asin": "B000000001", "isbn": "9781234567890"}
        out = abs_from_libation(data)
        self.assertEqual(out["isbn"], "9781234567890")

    def test_abs_from_libation_with_isbn10_asin_auto_conversion(self):
        data = {"title": "Paul Book", "asin": "0310101182"}
        out = abs_from_libation(data)
        self.assertEqual(out["isbn"], "9780310101185")

    def test_abs_from_libation_no_isbn(self):
        data = {"title": "Test Title", "asin": "B000000001"}
        out = abs_from_libation(data)
        self.assertIsNone(out["isbn"])

    def test_abs_from_pylibby_with_isbn(self):
        data = {"title": "Libby Book", "isbn": "9781111111111"}
        out = abs_from_pylibby(data)
        self.assertEqual(out["isbn"], "9781111111111")

    def test_abs_from_pylibby_with_format_identifier(self):
        data = {
            "title": "Libby Book 2",
            "formats": [
                {"identifiers": [{"type": "ISBN", "value": "9782222222222"}]}
            ]
        }
        out = abs_from_pylibby(data)
        self.assertEqual(out["isbn"], "9782222222222")

    def test_abs_from_ybk_with_isbn(self):
        bk = SimpleNamespace(
            categories=[],
            tags=[],
            subtitle="",
            description="",
            title="YBK Book",
            series=[],
            collaborators=[],
            publisher="",
            isbn="9783333333333",
        )
        out = abs_from_ybk(bk)
        self.assertEqual(out["isbn"], "9783333333333")


class TestOdmpyConversion(unittest.TestCase):

    def test_to_seconds_and_to_hms(self):
        self.assertEqual(to_seconds("01:02:03"), 3723)
        self.assertEqual(to_seconds("05:30"), 330)
        self.assertEqual(to_hms(3723), "01:02:03")

    def test_convert_odm_to_abs_chapters(self):
        chapters = convert_odm_to_abs_chapters([
            ("Intro", "00:00:00", "00:01:30"),
            ("", "00:01:30", "00:05:00"),
        ])
        self.assertEqual(chapters, [
            {"id": 0, "title": "Intro", "start": 0, "end": 90},
            {"id": 1, "title": "", "start": 90, "end": 300},
        ])

    def test_convert_odm_to_abs_from_scratch(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_path = pathlib.Path(tmp) / "metadata.json"
            chapters = [{"id": 0, "title": "Ch 1", "start": 0, "end": 60}]
            convert_odm_to_abs(None, chapters=chapters, output_path=out_path, title="My Book", author="Jane Doe")
            data = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(data["title"], "My Book")
            self.assertEqual(data["authors"], ["Jane Doe"])
            self.assertEqual(data["tags"], ["Autoloaded", "OdmpyNG"])
            self.assertEqual(data["chapters"], chapters)

    def test_convert_odm_to_abs_with_info_and_chapters(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = pathlib.Path(tmp)
            info_path = tmp_dir / "info.json"
            info_path.write_text(json.dumps({
                "title": "Libby LitRPG",
                "subtitle": "A LitRPG Tale",
                "subjects": [{"name": "Fantasy"}],
                "creators": [{"name": "Author A", "role": "Author"}],
                "publisherAccount": {"name": "Pub"},
                "description": "Hero levels up.",
            }), encoding="utf-8")
            (tmp_dir / "chapters.json").write_text(json.dumps([
                ["Part 1", "00:00:00", "00:10:00"],
            ]), encoding="utf-8")

            convert_odm_to_abs(info_path)
            data = json.loads((tmp_dir / "metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(data["tags"][:2], ["Autoloaded", "OdmpyNG"])
            self.assertIn("LitRPG", data["tags"])
            self.assertIn("LitRPG", data["genres"])
            self.assertEqual(data["chapters"], [{"id": 0, "title": "Part 1", "start": 0, "end": 600}])

    def test_abs_from_pylibby_mark_autoloaded_false(self):
        out = abs_from_pylibby({"title": "No Prefix", "subjects": [{"name": "Fantasy"}]}, mark_autoloaded=False)
        self.assertIn("Fantasy", out["tags"])
        self.assertNotIn("Misordered", out["tags"])

    def test_abs_from_librisync_chirp(self):
        opf_xml = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="BookId">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>Neuroscience For Dummies</dc:title>
    <dc:creator opf:role="aut">Frank Amthor</dc:creator>
    <dc:creator opf:role="nrt">Chris Sorensen</dc:creator>
    <dc:publisher>Tantor Media, Inc</dc:publisher>
    <dc:date>2019-06-25</dc:date>
    <dc:language>english</dc:language>
    <dc:description>Brain science.</dc:description>
    <dc:identifier id="BookId" opf:scheme="LibriSync">chirp_407512</dc:identifier>
    <meta name="calibre:series" content="For Dummies"/>
  </metadata>
</package>"""
        out = abs_from_librisync(opf_xml)
        self.assertEqual(out["tags"], ["Autoloaded", "Librisync", "Librisync Chirp"])
        self.assertEqual(out["title"], "Neuroscience For Dummies")
        self.assertEqual(out["subtitle"], "")
        self.assertEqual(out["authors"], ["Frank Amthor"])
        self.assertEqual(out["narrators"], ["Chris Sorensen"])
        self.assertEqual(out["publisher"], "Tantor Media, Inc")
        self.assertEqual(out["publishedYear"], "2019")
        self.assertEqual(out["language"], "English")
        self.assertEqual(out["series"], ["For Dummies"])
        self.assertIsNone(out["isbn"])

    def test_abs_from_librisync_audiobooks_dot_com_and_subtitle(self):
        opf_xml = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="BookId">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>River Out of Eden: A Darwinian View of Life</dc:title>
    <dc:creator opf:role="aut">Richard Dawkins</dc:creator>
    <dc:creator opf:role="nrt">Lalla Ward</dc:creator>
    <dc:creator opf:role="nrt">Richard Dawkins</dc:creator>
    <dc:date>2018-07-13</dc:date>
    <dc:language>en</dc:language>
    <dc:description>Evolution.</dc:description>
    <dc:identifier id="BookId" opf:scheme="LibriSync">audiobooksdotcom_342828</dc:identifier>
  </metadata>
</package>"""
        out = abs_from_librisync(opf_xml)
        self.assertEqual(out["tags"], ["Autoloaded", "Librisync", "Librisync Audiobooks.com"])
        self.assertEqual(out["title"], "River Out of Eden")
        self.assertEqual(out["subtitle"], "A Darwinian View of Life")
        self.assertEqual(out["narrators"], ["Lalla Ward", "Richard Dawkins"])
        self.assertEqual(out["language"], "English")
        self.assertEqual(out["publishedYear"], "2018")

    def test_abs_from_librisync_other_and_isbn(self):
        opf_xml = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="BookId">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>The Knife of Never Letting Go</dc:title>
    <dc:creator opf:role="aut">Patrick Ness</dc:creator>
    <dc:creator opf:role="nrt">Nick Podehl</dc:creator>
    <dc:date>2010-09-28</dc:date>
    <dc:language>en</dc:language>
    <dc:identifier id="BookId" opf:scheme="LibriSync">149617</dc:identifier>
    <dc:identifier opf:scheme="ISBN">9781406310252</dc:identifier>
  </metadata>
</package>"""
        out = abs_from_librisync(opf_xml)
        self.assertEqual(out["tags"], ["Autoloaded", "Librisync", "Librisync Other"])
        self.assertEqual(out["isbn"], "9781406310252")

    def test_abs_from_librisync_new_source_and_isbn_without_librisync_scheme(self):
        opf_xml = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="BookId">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>Mind in Motion</dc:title>
    <dc:creator opf:role="aut">Barbara Tversky</dc:creator>
    <dc:creator opf:role="nrt">Cassandra Campbell</dc:creator>
    <dc:language>english</dc:language>
    <dc:identifier id="BookId" opf:scheme="ISBN">9781978683174</dc:identifier>
    <dc:tag>Libro.fm</dc:tag>
    <meta name="librisync:source" content="librofm"/>
    <meta name="librisync:id" content="9781978683174"/>
  </metadata>
</package>"""
        out = abs_from_librisync(opf_xml)
        self.assertEqual(out["tags"], ["Autoloaded", "Librisync", "Librisync Libro.fm"])
        self.assertEqual(out["isbn"], "9781978683174")
        self.assertNotIn("asin", out)

    def test_abs_from_librisync_bare_id_with_audiobooksdotcom_source(self):
        opf_xml = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="BookId">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>How Your Brain Works: A User's Guide to Neuropsychology</dc:title>
    <dc:creator opf:role="aut">Gerald Griffin</dc:creator>
    <dc:date>2021-02-08</dc:date>
    <dc:language>en</dc:language>
    <dc:identifier id="BookId" opf:scheme="LibriSync">435943</dc:identifier>
    <dc:tag>Audiobooks.com</dc:tag>
    <meta name="librisync:source" content="audiobooksdotcom"/>
    <meta name="librisync:id" content="435943"/>
  </metadata>
</package>"""
        out = abs_from_librisync(opf_xml)
        self.assertEqual(out["tags"], ["Autoloaded", "Librisync", "Librisync Audiobooks.com"])
        self.assertEqual(out["title"], "How Your Brain Works")
        self.assertEqual(out["subtitle"], "A User's Guide to Neuropsychology")

    def test_abs_from_librisync_audible_asin_and_librivox(self):
        audible_xml = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="BookId">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>Audible Book</dc:title>
    <dc:identifier id="BookId" opf:scheme="ASIN">B000000001</dc:identifier>
    <dc:tag>Audible</dc:tag>
    <meta name="librisync:source" content="audible"/>
    <meta name="librisync:id" content="B000000001"/>
  </metadata>
</package>"""
        out = abs_from_librisync(audible_xml)
        self.assertEqual(out["tags"], ["Autoloaded", "Librisync", "Librisync Audible"])
        self.assertEqual(out["asin"], "B000000001")

        lv_xml = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="BookId">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>LibriVox Book</dc:title>
    <meta name="librisync:source" content="librivox"/>
    <meta name="librisync:id" content="librivox_123"/>
  </metadata>
</package>"""
        out_lv = abs_from_librisync(lv_xml)
        self.assertEqual(out_lv["tags"], ["Autoloaded", "Librisync", "Librisync LibriVox"])

    def test_abs_from_soundbooth(self):
        sb_data = {
            "book": {
                "id": "6756dbde429f2290fcd6cb84",
                "title": "Morningwood",
                "series": "Everybody Loves Large Chests",
                "people": [{"name": "Neven Iliev"}, {"name": "Jeff Hays"}],
                "sitePage": "https://soundbooth.app/everybody-loves-large-chests/volume-1",
            },
            "chapters": [
                {"name": "Opening Credits", "duration": 15},
                {"name": "Prologue", "duration": 210},
            ],
            "streamUrls": {"1": "/player/api/stream/1?quality=192k"},
        }
        out = abs_from_soundbooth(sb_data)
        self.assertEqual(out["tags"], ["Autoloaded", "Soundbooth"])
        self.assertEqual(out["title"], "Morningwood")
        self.assertEqual(out["series"], ["Everybody Loves Large Chests"])
        self.assertEqual(out["authors"], ["Neven Iliev", "Jeff Hays"])
        self.assertEqual(out["language"], "English")
        self.assertEqual(
            out["chapters"],
            [
                {"id": 0, "title": "Opening Credits", "start": 0, "end": 15},
                {"id": 1, "title": "Prologue", "start": 15, "end": 225},
            ],
        )

    def test_abs_from_soundbooth_explicit_nulls(self):
        out = abs_from_soundbooth({
            "book": {"id": "123", "title": None, "series": None, "people": None},
            "chapters": None,
            "streamUrls": {},
        })
        self.assertEqual(out["title"], "")
        self.assertEqual(out["series"], [])
        self.assertEqual(out["authors"], [])
        self.assertNotIn("chapters", out)


if __name__ == "__main__":
    unittest.main()
