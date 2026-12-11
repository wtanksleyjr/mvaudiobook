#!/usr/bin/env python
import os
import tempfile
import json
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from asin_canonicalizer import (
    clean_asin,
    format_fallback_asin,
    split_sku,
    extract_market_from_dirname,
    load_libation_csv,
    inspect_abs_metadata,
    inspect_local_metadata,
    extract_narrators_list,
    norm_name,
    clean_title_main,
    match_production,
    AsinCanonicalizer,
)


class TestAsinCanonicalizer(unittest.TestCase):

    def test_clean_asin(self):
        self.assertEqual(clean_asin("B0CPTDVZWD"), ("B0CPTDVZWD", None))
        self.assertEqual(clean_asin("b0cptdvzwd"), ("B0CPTDVZWD", None))
        self.assertEqual(clean_asin("B0CPTDVZWD_AU"), ("B0CPTDVZWD", "AU"))
        self.assertEqual(clean_asin("B0CPTDVZWD_UK"), ("B0CPTDVZWD", "UK"))
        self.assertEqual(clean_asin("B0CPTDVZWD_CA"), ("B0CPTDVZWD", "CA"))
        self.assertEqual(clean_asin("B0CPTDVZWD_XX"), ("B0CPTDVZWD", "XX"))
        self.assertEqual(clean_asin(""), ("", None))

    def test_format_fallback_asin(self):
        self.assertEqual(format_fallback_asin("B0CPTDVZWD", "AU"), "B0CPTDVZWD_AU")
        self.assertEqual(format_fallback_asin("B0CPTDVZWD", "UK"), "B0CPTDVZWD_UK")
        self.assertEqual(format_fallback_asin("B0CPTDVZWD", "CA"), "B0CPTDVZWD_CA")
        self.assertEqual(format_fallback_asin("B0CPTDVZWD", "US"), "B0CPTDVZWD")
        self.assertEqual(format_fallback_asin("B0CPTDVZWD", None), "B0CPTDVZWD_XX")
        self.assertEqual(format_fallback_asin("B0CPTDVZWD", "unknown"), "B0CPTDVZWD_XX")
        # Prevents double suffixing
        self.assertEqual(format_fallback_asin("B0CPTDVZWD_AU", "AU"), "B0CPTDVZWD_AU")
        self.assertEqual(format_fallback_asin("B0CPTDVZWD_XX", "AU"), "B0CPTDVZWD_AU")

    def test_split_sku(self):
        self.assertEqual(split_sku("BK_PODM_006516AU"), ("BK_PODM_006516", "AU"))
        self.assertEqual(split_sku("BK_GRPH_004662UK"), ("BK_GRPH_004662", "UK"))
        self.assertEqual(split_sku("BK_DSRT_000100CA"), ("BK_DSRT_000100", "CA"))
        self.assertEqual(split_sku("BK_ACX0_349648"), ("BK_ACX0_349648", "US"))
        self.assertEqual(split_sku("SE_RIES_062759"), ("SE_RIES_062759", "US"))
        self.assertEqual(split_sku("SOMETHING_ELSE"), ("SOMETHING_ELSE", "XX"))

    def test_extract_market_from_dirname(self):
        self.assertEqual(extract_market_from_dirname("The Cub - us - B09JHZGV8J"), "US")
        self.assertEqual(extract_market_from_dirname("Merchant Crab (Book 2) - australia - B0GHSSPW9G"), "AU")
        self.assertEqual(extract_market_from_dirname("Fantasy Book - uk - B09PQ6ZHLN"), "UK")
        self.assertEqual(extract_market_from_dirname("Northern Tale - canada - B012345678"), "CA")
        self.assertEqual(extract_market_from_dirname("Author - Title [B0CPTDVZWD_AU]"), "AU")
        self.assertIsNone(extract_market_from_dirname("Author - Standard Book [B000000001]"))

    def test_load_libation_csv(self):
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".csv") as f:
            f.write("AudibleProductId,Title,Locale\n")
            f.write("B0CPTDVZWD,Secrets and Strife,australia\n")
            f.write("B09PQ6ZHLN,Theft of Swords,uk\n")
            f.write("B09JHZGV8J,The Cub,us\n")
            csv_path = f.name
        try:
            mapping = load_libation_csv(csv_path)
            self.assertEqual(mapping.get("B0CPTDVZWD"), "AU")
            self.assertEqual(mapping.get("B09PQ6ZHLN"), "UK")
            self.assertEqual(mapping.get("B09JHZGV8J"), "US")
        finally:
            os.unlink(csv_path)

    def test_inspect_abs_metadata_override(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            meta = {"title": "Test Book", "asin": "B0CPTBF8H1"}  # Manual US ASIN
            (folder / "metadata.json").write_text(json.dumps(meta))

            # Original was AU asin B0CPTDVZWD
            override = inspect_abs_metadata(folder, "B0CPTDVZWD")
            self.assertEqual(override, "B0CPTBF8H1")

            # If metadata.json has identical ASIN, no override
            self.assertIsNone(inspect_abs_metadata(folder, "B0CPTBF8H1"))

            # If metadata.json has _AU suffix, not a US override
            (folder / "metadata.json").write_text(json.dumps({"asin": "B0CPTDVZWD_AU"}))
            self.assertIsNone(inspect_abs_metadata(folder, "B0CPTDVZWD"))

            # If metadata.json has explicit null ASIN, returns None cleanly
            (folder / "metadata.json").write_text(json.dumps({"asin": None}))
            self.assertIsNone(inspect_abs_metadata(folder, "B0CPTDVZWD"))

    def test_inspect_local_metadata(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            folder = Path(tmpdir)
            raw = {
                "asin": "B0CPTDVZWD",
                "title": "Secrets and Strife",
                "sku": "BK_PODM_006516AU",
                "narrators": ["Travis Baldree"],
                "runtime_length_min": 600,
            }
            (folder / "B0CPTDVZWD.metadata.json").write_text(json.dumps(raw))

            sku, market, title, author, narrators, runtime = inspect_local_metadata(folder, "B0CPTDVZWD")
            self.assertEqual(sku, "BK_PODM_006516AU")
            self.assertEqual(market, "AU")
            self.assertEqual(title, "Secrets and Strife")
            self.assertIsNone(author)
            self.assertEqual(narrators, ["Travis Baldree"])
            self.assertEqual(runtime, 600)

    def test_canonicalize_already_us_via_folder(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = Path(tmpdir) / "cache.json"
            canon = AsinCanonicalizer(cache_file=cache_file, throttle_delay=0.0)
            canon.preloaded_metadata.clear()

            folder = Path(tmpdir) / "The Cub - us - B09JHZGV8J"
            folder.mkdir()

            asin, reason = canon.canonicalize("B09JHZGV8J", folder=folder)
            self.assertEqual(asin, "B09JHZGV8J")
            self.assertEqual(reason, "already_us")
            # Verify cached
            self.assertEqual(canon.cache.get("B09JHZGV8J"), "B09JHZGV8J")

    def test_canonicalize_us_sku_match_via_search(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = Path(tmpdir) / "cache.json"
            canon = AsinCanonicalizer(cache_file=cache_file, throttle_delay=0.0)
            canon.preloaded_metadata.clear()

            folder = Path(tmpdir) / "Secrets and Strife - australia - B0CPTDVZWD"
            folder.mkdir()
            # Write raw metadata with AU SKU
            (folder / "B0CPTDVZWD.metadata.json").write_text(
                json.dumps({"title": "Secrets and Strife", "sku": "BK_PODM_006516AU"})
            )

            # Mock AU product fetch and US search call (avoid live network calls)
            with patch.object(canon, "fetch_audible_product", return_value=None), \
                 patch.object(canon, "search_us_catalog", return_value=("B0CPTBF8H1", "us_sku_match")) as mock_search:
                asin, reason = canon.canonicalize("B0CPTDVZWD", folder=folder)
                self.assertEqual(asin, "B0CPTBF8H1")
                self.assertEqual(reason, "us_sku_match")
                mock_search.assert_called_once()
                self.assertEqual(mock_search.call_args[0][0], "Secrets and Strife")
                self.assertEqual(mock_search.call_args[1]["target_sku_lite"], "BK_PODM_006516")

    def test_canonicalize_fallback_when_foreign_and_no_match(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = Path(tmpdir) / "cache.json"
            canon = AsinCanonicalizer(cache_file=cache_file, throttle_delay=0.0)
            canon.preloaded_metadata.clear()

            folder = Path(tmpdir) / "Exclusive Audio - australia - B012345678"
            folder.mkdir()
            (folder / "B012345678.metadata.json").write_text(
                json.dumps({"title": "Exclusive Book", "sku": "BK_EXCL_000001AU"})
            )

            with patch.object(canon, "search_us_catalog", return_value=(None, None)):
                asin, reason = canon.canonicalize("B012345678", folder=folder)
                self.assertEqual(asin, "B012345678_AU")
                self.assertEqual(reason, "fallback_au")

    def test_canonicalize_fallback_unknown_market(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = Path(tmpdir) / "cache.json"
            canon = AsinCanonicalizer(cache_file=cache_file, throttle_delay=0.0)
            canon.preloaded_metadata.clear()

            # No folder, no metadata, probe returns nothing
            with patch.object(canon, "probe_foreign_markets", return_value=(None, None)):
                asin, reason = canon.canonicalize("B099999999")
                self.assertEqual(asin, "B099999999_XX")
                self.assertEqual(reason, "fallback_unknown")

    def test_preload(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir) / "cache"
            src_dir = Path(tmpdir) / "sources"
            src_dir.mkdir()
            (src_dir / "Book US - us - B000000001").mkdir()
            (src_dir / "Book US - us - B000000001" / "B000000001.metadata.json").write_text(
                json.dumps({"asin": "B000000001", "sku": "BK_TEST_000001", "title": "Book US"})
            )

            (src_dir / "Book AU - australia - B000000002").mkdir()
            (src_dir / "Book AU - australia - B000000002" / "B000000002.metadata.json").write_text(
                json.dumps({"asin": "B000000002", "sku": "BK_TEST_000002AU", "title": "Book AU"})
            )

            csv_file = Path(tmpdir) / "books.csv"
            csv_file.write_text("Audible Product Id,Title,Locale\nB000000001,Book US,us\nB000000002,Book AU,australia\n")

            canon = AsinCanonicalizer(cache_dir=cache_dir, throttle_delay=0.0)
            stats = canon.preload(csv_path=csv_file, sources_dir=src_dir, verbose=False)

            self.assertEqual(stats["csv_records"], 2)
            self.assertEqual(stats["scanned_files"], 2)
            self.assertIn("B000000001", canon.cache)
            self.assertEqual(canon.cache["B000000001"], "B000000001")
            self.assertIn("B000000002", canon.preloaded_metadata)
            self.assertEqual(canon.preloaded_metadata["B000000002"]["sku_lite"], "BK_TEST_000002")

    def test_canonicalize_with_preloaded_metadata(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir) / "cache"
            canon = AsinCanonicalizer(cache_dir=cache_dir, throttle_delay=0.0)

            # Pre-populate preloaded_metadata
            canon.preloaded_metadata["B000000002"] = {
                "market": "AU",
                "sku_lite": "BK_TEST_000002",
                "title": "Book AU",
            }

            # Canonicalize should pick up sku_lite and title from preloaded_metadata without folder or API probe
            with patch.object(canon, "search_us_catalog", return_value=("B000000US2", "us_sku_match")) as mock_search:
                asin, reason = canon.canonicalize("B000000002")
                self.assertEqual(asin, "B000000US2")
                self.assertEqual(reason, "us_sku_match")
                mock_search.assert_called_once()
                self.assertEqual(mock_search.call_args[0][0], "Book AU")
                self.assertEqual(mock_search.call_args[1]["target_sku_lite"], "BK_TEST_000002")

    def test_canonicalize_offline_only(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir) / "cache"
            canon = AsinCanonicalizer(cache_dir=cache_dir, throttle_delay=0.0)
            canon.preloaded_metadata["B000000002"] = {
                "market": "AU",
                "sku_lite": "BK_TEST_000002",
                "title": "Book AU",
            }

            with patch.object(canon, "search_us_catalog") as mock_search:
                asin, reason = canon.canonicalize("B000000002", offline_only=True)
                self.assertEqual(asin, "B000000002_AU")
                self.assertEqual(reason, "fallback_au")
                mock_search.assert_not_called()

    def test_resolve_foreign(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = Path(tmpdir) / "cache"
            canon = AsinCanonicalizer(cache_dir=cache_dir, throttle_delay=0.0)
            canon.preloaded_metadata["B000000002"] = {
                "market": "AU",
                "sku_lite": "BK_TEST_000002",
                "title": "Book AU",
                "author": "Author AU",
            }
            canon.preloaded_metadata["B000000003"] = {
                "market": "UK",
                "sku_lite": "BK_TEST_000003",
                "title": "Book UK",
                "author": "Author UK",
            }

            def fake_search(title, target_sku_lite=None, author=None, **kwargs):
                if target_sku_lite == "BK_TEST_000002":
                    self.assertEqual(author, "Author AU")
                    return "B000000US2", "us_sku_match"
                return None, None

            with patch.object(canon, "search_us_catalog", side_effect=fake_search):
                stats = canon.resolve_foreign(verbose=False)
                self.assertEqual(stats["matched_us"], 1)
                self.assertEqual(stats["fallback"], 1)
                self.assertEqual(canon.cache["B000000002"], "B000000US2")
                self.assertEqual(canon.cache["B000000003"], "B000000003_UK")

    def test_search_us_catalog_by_sku_query_limit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            canon = AsinCanonicalizer(cache_dir=Path(tmpdir), throttle_delay=0.0)
            fake_resp = MagicMock()
            fake_resp.json.return_value = {
                "products": [
                    {"asin": "B0DW246XR6", "sku": "BK_TANT_050147"}
                ]
            }
            fake_resp.raise_for_status = MagicMock()
            with patch.object(canon.session, "get", return_value=fake_resp) as mock_get:
                matched = canon.search_us_catalog_by_sku("The Hunter's Code: Book 5", "BK_TANT_050147")
                self.assertEqual(matched, "B0DW246XR6")
                mock_get.assert_called_once()
                params = mock_get.call_args[1]["params"]
                self.assertEqual(params.get("num_results"), 50)
                self.assertEqual(params.get("keywords"), "The Hunter's Code")

    def test_search_us_catalog_by_sku_with_author(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            canon = AsinCanonicalizer(cache_dir=Path(tmpdir), throttle_delay=0.0)
            fake_resp = MagicMock()
            fake_resp.json.return_value = {
                "products": [
                    {"asin": "B0GSDDPY81", "sku": "OR_ORIG_002733"}
                ]
            }
            fake_resp.raise_for_status = MagicMock()
            with patch.object(canon.session, "get", return_value=fake_resp) as mock_get:
                matched = canon.search_us_catalog_by_sku("Eight", "OR_ORIG_002733", author="Kevin Missal")
                self.assertEqual(matched, "B0GSDDPY81")
                mock_get.assert_called_once()
                params = mock_get.call_args[1]["params"]
                self.assertEqual(params.get("num_results"), 50)
                self.assertEqual(params.get("keywords"), "Eight Kevin Missal")

    def test_extract_narrators_list(self):
        self.assertEqual(extract_narrators_list(None), [])
        self.assertEqual(extract_narrators_list("Scott Brick"), ["Scott Brick"])
        self.assertEqual(extract_narrators_list("Scott Brick, Edoardo Ballerini"), ["Scott Brick", "Edoardo Ballerini"])
        self.assertEqual(extract_narrators_list(["Scott Brick", "Edoardo Ballerini"]), ["Scott Brick", "Edoardo Ballerini"])
        self.assertEqual(extract_narrators_list([{"name": "Scott Brick"}]), ["Scott Brick"])

    def test_clean_title_main(self):
        self.assertEqual(clean_title_main("The Last Orphan: An Orphan X Novel"), "thelastorphan")
        self.assertEqual(clean_title_main("Nemesis (An Orphan X Novel)"), "nemesis")
        self.assertEqual(clean_title_main("The Twisted Ones [Dramatized Adaptation]"), "thetwistedones")

    def test_match_production_single_narrator_and_diff_boundary(self):
        cand = {
            "title": "The Last Orphan: An Orphan X Novel",
            "authors": [{"name": "Gregg Hurwitz"}],
            "narrators": [{"name": "Scott Brick"}],
            "runtime_length_min": 706,
        }
        # diff 1 min -> True
        ok, reason = match_production("The Last Orphan", "Gregg Hurwitz", ["Scott Brick"], 707, cand, max_runtime_diff=5)
        self.assertTrue(ok)
        self.assertIn("diff=1m", reason)

        # diff 5 mins -> True (boundary)
        ok, reason = match_production("The Last Orphan", "Gregg Hurwitz", ["Scott Brick"], 711, cand, max_runtime_diff=5)
        self.assertTrue(ok)

        # diff 6 mins -> False (exceeds max_runtime_diff=5)
        ok, reason = match_production("The Last Orphan", "Gregg Hurwitz", ["Scott Brick"], 712, cand, max_runtime_diff=5)
        self.assertFalse(ok)
        self.assertIn("runtime_diff_6m_exceeds_5m", reason)

    def test_match_production_different_narrator_rejected(self):
        cand = {
            "title": "The Twisted Ones",
            "authors": [{"name": "T. Kingfisher"}],
            "narrators": [{"name": "Hillary Huber"}],
            "runtime_length_min": 648,
        }
        # Different narrator Laurel Lefkow vs Hillary Huber -> False
        ok, reason = match_production("The Twisted Ones", "T. Kingfisher", ["Laurel Lefkow"], 648, cand, max_runtime_diff=5)
        self.assertFalse(ok)
        self.assertIn("narrator_mismatch", reason)

    def test_match_production_multi_narrator_cast(self):
        cand = {
            "title": "To Die For: A 6:20 Man Thriller",
            "authors": [{"name": "David Baldacci"}],
            "narrators": [
                {"name": "Zachary Webber"},
                {"name": "Mercedes Bodnar"},
                {"name": "Machelle Williams"},
                {"name": "Michael Crouch"},
            ],
            "runtime_length_min": 718,
        }
        # Target with 4 narrators, diff 1m
        target_narrators = ["Zachary Webber", "Mercedes Bodnar", "Machelle Williams", "Michael Crouch"]
        ok, reason = match_production("To Die For", "David Baldacci", target_narrators, 719, cand, max_runtime_diff=5)
        self.assertTrue(ok)
        self.assertIn("diff=1m", reason)

    def test_search_us_catalog_tier2_production_match(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            canon = AsinCanonicalizer(cache_dir=Path(tmpdir), throttle_delay=0.0)
            fake_resp = MagicMock()
            fake_resp.json.return_value = {
                "products": [
                    {
                        "asin": "B09YGBSQ4Z",
                        "title": "The Last Orphan",
                        "authors": [{"name": "Gregg Hurwitz"}],
                        "sku": "BK_AREN_006899",  # US SKU differs from AU SKU BK_HOWE_010834
                        "narrators": [{"name": "Scott Brick"}],
                        "runtime_length_min": 706,
                    }
                ]
            }
            fake_resp.raise_for_status = MagicMock()
            with patch.object(canon.session, "get", return_value=fake_resp):
                matched, match_type = canon.search_us_catalog(
                    title="The Last Orphan",
                    target_sku_lite="BK_HOWE_010834",
                    author="Gregg Hurwitz",
                    narrators=["Scott Brick"],
                    runtime_min=707,
                    max_runtime_diff=5,
                )
                self.assertEqual(matched, "B09YGBSQ4Z")
                self.assertEqual(match_type, "us_production_match")

    def test_search_us_catalog_tier2_rejects_different_narrator(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            canon = AsinCanonicalizer(cache_dir=Path(tmpdir), throttle_delay=0.0)
            fake_resp = MagicMock()
            fake_resp.json.return_value = {
                "products": [
                    {
                        "asin": "B07VKKYVVT",
                        "title": "The Twisted Ones",
                        "authors": [{"name": "T. Kingfisher"}],
                        "sku": "BK_SANS_009999",
                        "narrators": [{"name": "Hillary Huber"}],
                        "runtime_length_min": 648,
                    }
                ]
            }
            fake_resp.raise_for_status = MagicMock()
            with patch.object(canon.session, "get", return_value=fake_resp):
                matched, match_type = canon.search_us_catalog(
                    title="The Twisted Ones",
                    target_sku_lite="BK_HOWE_999999",
                    author="T. Kingfisher",
                    narrators=["Laurel Lefkow"],
                    runtime_min=648,
                    max_runtime_diff=5,
                )
                self.assertIsNone(matched)
                self.assertIsNone(match_type)


if __name__ == "__main__":
    unittest.main()

