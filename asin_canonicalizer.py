#!/usr/bin/env python3
"""
asin_canonicalizer.py

Canonicalizes Audible ASINs across international marketplaces to canonical US ASINs.

Preemption Cascade (order of resolution):
1. Local Cache: Returns previously resolved canonical ASINs immediately.
2. ABS Manual Override: If existing metadata.json in destination has an ASIN differing
   from the original folder/Libation ASIN, assumes it was manually corrected to US in ABS.
3. Preloaded Metadata: Uses offline SKU and marketplace data harvested from
   Libation's books.csv and sources/Audible metadata files via --preload.
4. Folder Name Marketplace Code: Checks for patterns like ' - us - <ASIN>' or
   ' - australia - <ASIN>' in directory names.
5. Libation books.csv: Checks offline export for 'Locale' field.
6. In-Folder Raw Metadata: Checks '{asin}.metadata.json' for the 'sku' field.
   If SKU ends in digits -> US. If ending in AU/UK/CA -> market & sku_lite known offline.
7. US Catalog Lookup & SKU Match: Searches US catalog (keywords=Title) requesting
   the SKU response group, and confirms the match against sku_lite.
8. Fallback:
   - If foreign market is known (e.g. AU) but no US counterpart/SKU matches:
     appends market suffix, e.g. 'B0CPTDVZWD_AU'.
   - If market cannot be determined or lookup fails completely:
     appends unknown suffix, e.g. 'B0CPTDVZWD_XX'.
"""

from __future__ import annotations

import os
import re
import csv
import json
import time
from pathlib import Path
from typing import Tuple, Dict, Optional, Any
from atomicwrites import atomic_write
import requests

MARKETS = ["US", "AU", "UK", "CA"]
URL_MARKET_MAP = {
    "US": "com",
    "AU": "com.au",
    "UK": "co.uk",
    "CA": "ca",
}

REGION_ALIASES = {
    "us": "US",
    "usa": "US",
    "united states": "US",
    "au": "AU",
    "aus": "AU",
    "australia": "AU",
    "uk": "UK",
    "gb": "UK",
    "great britain": "UK",
    "united kingdom": "UK",
    "ca": "CA",
    "can": "CA",
    "canada": "CA",
}

# Regex to match ' - <region> - <asin>' at the end of folder names
FOLDER_REGION_RE = re.compile(r" - ([a-zA-Z\s]+) - ([A-Za-z0-9_]{10,})\s*$", re.IGNORECASE)
# Regex to match '[<asin>]' at the end of folder names
FOLDER_BRACKET_ASIN_RE = re.compile(r"\[([A-Za-z0-9_]{10,})\]\s*$", re.IGNORECASE)
# Regex matching standalone 10-character ASIN token
ASIN_TOKEN_RE = re.compile(r"\b([B0-9][A-Za-z0-9]{9})\b", re.IGNORECASE)
# Regex for already suffixed ASIN, e.g. B0CPTDVZWD_AU or B0CPTDVZWD_XX
ASIN_SUFFIX_RE = re.compile(r"^([A-Za-z0-9]{10})_([A-Z]{2})$")

RESPONSE_GROUPS = "contributors,media,product_attrs,product_desc,product_extended_attrs,sku,relationships"

DOWNLOADS_DIR = Path.home() / "au/sources/downloads"
if DOWNLOADS_DIR.is_dir():
    DEFAULT_CACHE_DIR = DOWNLOADS_DIR / "asin_cache"
else:
    DEFAULT_CACHE_DIR = Path("asin_cache")

DEFAULT_CACHE_FILE = DEFAULT_CACHE_DIR / "canonical_asin_cache.json"
DEFAULT_PRELOAD_FILE = DEFAULT_CACHE_DIR / "preloaded_metadata.json"


def clean_asin(asin: str) -> Tuple[str, Optional[str]]:
    """
    Strips trailing _AU, _UK, _CA, _XX from an ASIN if present.
    Returns (base_asin, suffix).
    """
    if not asin:
        return "", None
    m = ASIN_SUFFIX_RE.match(asin.strip())
    if m:
        return m.group(1).upper(), m.group(2).upper()
    return asin.strip().upper(), None


def format_fallback_asin(base_asin: str, market: Optional[str]) -> str:
    """
    Formats an ASIN when canonical US version cannot be found.
    - If market is US: returns base_asin unchanged.
    - If market is in (AU, UK, CA): returns f"{base_asin}_{market}".
    - If market is unknown or None: returns f"{base_asin}_XX".
    """
    clean_base, _ = clean_asin(base_asin)
    if not clean_base:
        return ""
    if not market or market.upper() in ("XX", "UNKNOWN", "NONE"):
        return f"{clean_base}_XX"
    market_upper = market.upper()
    if market_upper == "US":
        return clean_base
    if market_upper in MARKETS:
        return f"{clean_base}_{market_upper}"
    return f"{clean_base}_XX"


def split_sku(sku: str) -> Tuple[str, str]:
    """
    Splits Audible SKU into (sku_lite, market).
    E.g.:
      BK_PODM_006516AU -> ('BK_PODM_006516', 'AU')
      BK_GRPH_004662UK -> ('BK_GRPH_004662', 'UK')
      BK_ACX0_349648   -> ('BK_ACX0_349648', 'US')
      SE_RIES_062759   -> ('SE_RIES_062759', 'US')
    """
    if not sku:
        return "", "XX"
    sku = sku.strip()
    suffix2 = sku[-2:].upper()
    if suffix2 in ("AU", "UK", "CA"):
        return sku[:-2], suffix2
    if sku[-2:].isdigit():
        return sku, "US"
    return sku, "XX"


def extract_market_from_dirname(dirname: str, asin: Optional[str] = None) -> Optional[str]:
    """
    Extracts marketplace from folder name, such as:
      'The Cub - us - B09JHZGV8J' -> 'US'
      '[Traveling] Merchant Crab (Book 2) - australia - B0GHSSPW9G' -> 'AU'
    If `asin` is provided, ensures that if the folder contains an embedded ASIN,
    it matches `asin` (avoiding false market tags when ABS already holds the US ASIN).
    """
    if not dirname:
        return None
    m = FOLDER_REGION_RE.search(dirname)
    if m:
        folder_market = m.group(1).strip().lower()
        folder_asin = m.group(2).strip().upper()
        clean_folder_asin, _ = clean_asin(folder_asin)
        if asin:
            clean_target, _ = clean_asin(asin)
            if clean_folder_asin and clean_target and clean_folder_asin != clean_target:
                return None
        if folder_market in REGION_ALIASES:
            return REGION_ALIASES[folder_market]

    # Also check if folder ends in [ASIN_XX]
    mb = FOLDER_BRACKET_ASIN_RE.search(dirname)
    if mb:
        clean_b, suffix = clean_asin(mb.group(1))
        if asin:
            clean_target, _ = clean_asin(asin)
            if clean_b and clean_target and clean_b != clean_target:
                return None
        if suffix and suffix in MARKETS:
            return suffix

    return None


def load_libation_csv(csv_path: Path | str) -> Dict[str, str]:
    """
    Loads Libation's exported books.csv and returns {asin: market_code}.
    Looks for headers like 'Audible Product Id', 'AudibleProductId', 'ASIN', and 'Locale'.
    """
    p = Path(csv_path)
    if not p.is_file():
        return {}
    results = {}
    try:
        with open(p, "r", encoding="utf-8-sig", errors="replace") as f:
            reader = csv.DictReader(f)
            for row in reader:
                asin = (
                    row.get("Audible Product Id")
                    or row.get("AudibleProductId")
                    or row.get("ASIN")
                    or row.get("asin")
                    or row.get("BookId")
                    or ""
                ).strip().upper()
                locale = (
                    row.get("Locale")
                    or row.get("Marketplace")
                    or row.get("Country")
                    or ""
                ).strip().lower()

                if asin and locale:
                    clean_b, _ = clean_asin(asin)
                    norm_market = REGION_ALIASES.get(locale)
                    if norm_market:
                        results[clean_b] = norm_market
    except Exception as e:
        print(f"Warning: failed to read Libation CSV at {p}: {e}")
    return results


def inspect_abs_metadata(folder_path: Path | str, original_asin: str) -> Optional[str]:
    """
    Inspects destination folder's metadata.json.
    If metadata.json['asin'] differs from original_asin and contains a clean US ASIN,
    it indicates the user manually corrected it to US in ABS.
    """
    if not folder_path:
        return None
    folder = Path(folder_path)
    meta_path = folder / "metadata.json"
    if not meta_path.is_file():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        saved_asin = (data.get("asin") or "").strip().upper()
        if not saved_asin:
            return None
        clean_saved, saved_suffix = clean_asin(saved_asin)
        clean_orig, _ = clean_asin(original_asin)

        # If it was saved with an explicit non-US suffix like _AU or _XX, that's not a US override
        if saved_suffix:
            return None
        if clean_saved and clean_saved != clean_orig:
            return clean_saved
    except Exception:
        pass
    return None


def extract_author_str(authors_obj: Any) -> Optional[str]:
    if not authors_obj:
        return None
    if isinstance(authors_obj, list) and authors_obj:
        first = authors_obj[0]
        if isinstance(first, dict):
            return first.get("name")
        return str(first)
    if isinstance(authors_obj, str):
        return authors_obj
    return None


def extract_narrators_list(narrators_obj: Any) -> List[str]:
    if not narrators_obj:
        return []
    if isinstance(narrators_obj, list):
        res = []
        for item in narrators_obj:
            if isinstance(item, dict):
                name = item.get("name")
                if name and name.strip():
                    res.append(name.strip())
            elif isinstance(item, str) and item.strip():
                res.append(item.strip())
        return res
    if isinstance(narrators_obj, str) and narrators_obj.strip():
        return [n.strip() for n in narrators_obj.split(",") if n.strip()]
    return []


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower()) if s else ""


def clean_title_main(t: str) -> str:
    if not t:
        return ""
    t_main = (
        t.replace("：", ":")
        .split(":")[0]
        .split("—")[0]
        .split(" - ")[0]
        .split("(")[0]
        .split("[")[0]
        .strip()
    )
    return norm_name(t_main)


def match_production(
    target_title: str,
    target_authors: List[str] | str,
    target_narrators: List[str],
    target_runtime_min: Optional[int],
    cand_prod: dict,
    max_runtime_diff: int = 5,
) -> Tuple[bool, str]:
    """
    Tier 2 Matcher: Verifies that a candidate audiobook is the same audio production
    as the target, despite having different regional publishers/SKUs.
    Criteria:
      1. Normalized main title must match.
      2. Normalized author must match.
      3. Narrator(s) must match (shared voice cast).
      4. Runtime must be within max_runtime_diff minutes (default 5 min).
    """
    t_target = clean_title_main(target_title)
    t_cand = clean_title_main(cand_prod.get("title", ""))
    if not t_target or t_target != t_cand:
        return False, "title_mismatch"

    target_authors_list = [target_authors] if isinstance(target_authors, str) else (target_authors or [])
    target_authors_norm = [norm_name(a) for a in target_authors_list if a]
    cand_authors_norm = [norm_name(a.get("name") if isinstance(a, dict) else a) for a in cand_prod.get("authors", [])]
    if target_authors_norm:
        if not cand_authors_norm or not any(
            (ta in ca or ca in ta) for ta in target_authors_norm for ca in cand_authors_norm
        ):
            return False, "author_mismatch"

    t_narr_norms = set(norm_name(n) for n in target_narrators if n)
    cand_narrs = [n.get("name") if isinstance(n, dict) else n for n in cand_prod.get("narrators", [])]
    c_narr_norms = set(norm_name(n) for n in cand_narrs if n)
    if not t_narr_norms or not c_narr_norms:
        return False, "missing_narrators"

    overlap = t_narr_norms & c_narr_norms
    if len(t_narr_norms) == 1 and len(c_narr_norms) == 1:
        if not overlap:
            return False, "narrator_mismatch"
    else:
        if len(overlap) < 2 and (len(overlap) / len(t_narr_norms)) < 0.5:
            return False, "narrator_overlap_insufficient"

    diff = None
    c_rt = cand_prod.get("runtime_length_min")
    if target_runtime_min and c_rt and target_runtime_min > 0 and c_rt > 0:
        diff = abs(target_runtime_min - c_rt)
        if diff > max_runtime_diff:
            return False, f"runtime_diff_{diff}m_exceeds_{max_runtime_diff}m"

    diff_msg = f"diff={diff}m" if diff is not None else "runtime_unknown"
    return True, f"match ({diff_msg})"


def inspect_local_metadata(
    folder_path: Path | str, asin: str
) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str], Optional[List[str]], Optional[int]]:
    """
    Inspects folder for raw '{asin}.metadata.json' or '*.metadata.json'.
    Returns (sku, market, title, author, narrators, runtime_min) if found.
    """
    if not folder_path:
        return None, None, None, None, None, None
    folder = Path(folder_path)
    clean_b, _ = clean_asin(asin)

    candidates = []
    # Check exact match first
    exact_file = folder / f"{clean_b}.metadata.json"
    if exact_file.is_file():
        candidates.append(exact_file)
    else:
        candidates = list(folder.glob("*.metadata.json"))

    for cand in candidates:
        try:
            data = json.loads(cand.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                sku = data.get("sku")
                title = data.get("title")
                author = extract_author_str(data.get("authors") or data.get("author"))
                narrators = extract_narrators_list(data.get("narrators") or data.get("narratorName"))
                runtime = data.get("runtime_length_min") or (
                    round(data.get("duration") / 60) if data.get("duration") else None
                )
                if sku:
                    _, market = split_sku(sku)
                    return sku, market, title, author, narrators, runtime
        except Exception:
            continue
    return None, None, None, None, None, None


class AsinCanonicalizer:
    """
    Handles resolving foreign or unknown ASINs to canonical US ASINs.
    """

    def __init__(
        self,
        cache_dir: Optional[Path | str] = None,
        cache_file: Optional[Path | str] = None,
        preload_file: Optional[Path | str] = None,
        libation_csv: Optional[Path | str] = None,
        throttle_delay: float = 0.25,
        session: Optional[requests.Session] = None,
    ):
        if cache_dir:
            self.cache_dir = Path(cache_dir)
            self.cache_file = self.cache_dir / "canonical_asin_cache.json"
            self.preload_file = self.cache_dir / "preloaded_metadata.json"
        else:
            self.cache_dir = DEFAULT_CACHE_DIR
            self.cache_file = Path(cache_file) if cache_file else DEFAULT_CACHE_FILE
            self.preload_file = Path(preload_file) if preload_file else DEFAULT_PRELOAD_FILE

        self.throttle_delay = throttle_delay
        self.session = session or requests.Session()
        self.cache: Dict[str, str] = {}
        self.preloaded_metadata: Dict[str, Dict[str, Any]] = {}
        self.libation_map: Dict[str, str] = {}

        self.load_cache()
        self.load_preloaded_metadata()

        if libation_csv:
            self.libation_map = load_libation_csv(libation_csv)
        else:
            # Check default Libation locations
            for candidate in [
                Path.home() / "au/sources/books.csv",
                Path("LibationBooks/books.csv"),
                Path.home() / "LibationBooks/books.csv",
                Path.home() / "au/sources/Audible/books.csv",
            ]:
                if candidate.is_file():
                    self.libation_map = load_libation_csv(candidate)
                    break

    def load_cache(self):
        if self.cache_file.is_file():
            try:
                self.cache = json.loads(self.cache_file.read_text(encoding="utf-8"))
            except Exception as e:
                print(f"Warning: could not read ASIN cache at {self.cache_file}: {e}")
                self.cache = {}

    def save_cache(self):
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            with atomic_write(self.cache_file, overwrite=True, encoding="utf-8") as f:
                json.dump(self.cache, f, indent=2, sort_keys=True)
        except Exception as e:
            print(f"Warning: failed to save ASIN cache to {self.cache_file}: {e}")

    def load_preloaded_metadata(self):
        if self.preload_file.is_file():
            try:
                self.preloaded_metadata = json.loads(self.preload_file.read_text(encoding="utf-8"))
            except Exception as e:
                print(f"Warning: could not read preloaded metadata at {self.preload_file}: {e}")
                self.preloaded_metadata = {}

    def save_preloaded_metadata(self):
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            with atomic_write(self.preload_file, overwrite=True, encoding="utf-8") as f:
                json.dump(self.preloaded_metadata, f, indent=2, sort_keys=True)
        except Exception as e:
            print(f"Warning: failed to save preloaded metadata to {self.preload_file}: {e}")

    def preload(
        self,
        csv_path: Optional[Path | str] = None,
        sources_dir: Optional[Path | str] = None,
        verbose: bool = True,
    ) -> Dict[str, int]:
        """
        Preloads cache from Libation's books.csv and scans sources/Audible metadata files.
        Populates:
          1. self.cache with all confirmed US ASINs (zero API calls needed later)
          2. self.preloaded_metadata with (market, sku_lite, title) for all foreign titles
        """
        # 1. Load books.csv
        csv_file = Path(csv_path) if csv_path else (Path.home() / "au/sources/books.csv")
        if not csv_file.is_file():
            for cand in [Path("LibationBooks/books.csv"), Path.home() / "LibationBooks/books.csv"]:
                if cand.is_file():
                    csv_file = cand
                    break

        csv_count = 0
        if csv_file.is_file():
            if verbose:
                print(f"Preloading from Libation CSV: {csv_file}")
            csv_data = load_libation_csv(csv_file)
            csv_count = len(csv_data)
            for asin, market in csv_data.items():
                if market == "US":
                    self.cache[asin] = asin
                else:
                    self.preloaded_metadata.setdefault(asin, {})["market"] = market

        # 2. Scan sources/Audible
        src_folder = Path(sources_dir) if sources_dir else (Path.home() / "au/sources/Audible")
        scanned_files = 0
        if src_folder.is_dir():
            if verbose:
                print(f"Scanning metadata files in: {src_folder}")
            for root, dirs, files in os.walk(src_folder):
                for f in files:
                    if f.endswith(".metadata.json"):
                        scanned_files += 1
                        try:
                            data = json.loads(Path(os.path.join(root, f)).read_text(encoding="utf-8"))
                            asin = data.get("asin")
                            sku = data.get("sku")
                            title = data.get("title", "")
                            author = extract_author_str(data.get("authors") or data.get("author"))
                            if asin and sku:
                                clean_b, _ = clean_asin(asin)
                                sku_lite, market = split_sku(sku)
                                if market == "US":
                                    self.cache[clean_b] = clean_b
                                elif market in MARKETS:
                                    self.preloaded_metadata[clean_b] = {
                                        "market": market,
                                        "sku_lite": sku_lite,
                                        "title": title,
                                        "author": author or "",
                                        "narrators": extract_narrators_list(data.get("narrators") or data.get("narratorName")),
                                        "runtime_length_min": data.get("runtime_length_min") or (
                                            round(data.get("duration") / 60) if data.get("duration") else None
                                        ),
                                    }
                        except Exception:
                            continue

                # Also inspect folder names for - <region> - <asin>
                for d in dirs:
                    market = extract_market_from_dirname(d)
                    if market:
                        m_asin = FOLDER_REGION_RE.search(d)
                        if m_asin:
                            d_asin, _ = clean_asin(m_asin.group(2))
                            if market == "US":
                                self.cache[d_asin] = d_asin
                            elif d_asin not in self.preloaded_metadata:
                                self.preloaded_metadata[d_asin] = {
                                    "market": market,
                                    "sku_lite": "",
                                    "title": "",
                                }

        self.save_cache()
        self.save_preloaded_metadata()

        us_cached = len(self.cache)
        foreign_staged = len(self.preloaded_metadata)

        if verbose:
            print("Preload Complete:")
            print(f"  Libation CSV records:      {csv_count}")
            print(f"  Source metadata scanned:   {scanned_files}")
            print(f"  US ASINs cached (0 API):   {us_cached}")
            print(f"  Foreign titles staged:     {foreign_staged}")
            print(f"  Cache written to:          {self.cache_dir}")

        return {
            "csv_records": csv_count,
            "scanned_files": scanned_files,
            "us_cached": us_cached,
            "foreign_staged": foreign_staged,
        }

    def fetch_audible_product(self, asin: str, market: str = "US") -> Optional[dict]:
        """
        Fetches single product metadata from the regional Audible API.
        """
        clean_b, _ = clean_asin(asin)
        tld = URL_MARKET_MAP.get(market.upper(), "com")
        url = f"https://api.audible.{tld}/1.0/catalog/products"
        params = {
            "response_groups": RESPONSE_GROUPS,
            "asins": clean_b,
        }
        time.sleep(self.throttle_delay)
        try:
            resp = self.session.get(url, params=params, timeout=10)
            resp.raise_for_status()
            products = [p for p in resp.json().get("products", []) if p.get("title") and p.get("sku")]
            if products:
                return products[0]
        except Exception:
            pass
        return None

    def search_us_catalog(
        self,
        title: str,
        target_sku_lite: Optional[str] = None,
        author: Optional[str] = None,
        narrators: Optional[List[str] | str] = None,
        runtime_min: Optional[int] = None,
        max_runtime_diff: int = 5,
    ) -> Tuple[Optional[str], Optional[str]]:
        """
        Searches US Audible catalog using keywords=title (+ optional author).
        Resolution order:
        1. Tier 1: Exact SKU lite match (returns matched_asin, 'us_sku_match')
        2. Tier 2: Same production match: exact title + author + narrator match
           and runtime within max_runtime_diff (returns matched_asin, 'us_production_match')
        """
        if not title:
            return None, None
        url = "https://api.audible.com/1.0/catalog/products"
        # Strip subtitles or punctuation after colon to maximize search recall
        search_title = title.replace("：", ":").split(":")[0].split("—")[0].strip()

        queries = []
        if author and author.strip():
            clean_author = author.strip()
            queries.append(f"{search_title} {clean_author}")
        queries.append(search_title)

        target_narrators = extract_narrators_list(narrators)

        for kw in queries:
            params = {
                "response_groups": "product_attrs,product_desc,contributors,sku",
                "keywords": kw,
                "num_results": 50,
            }
            time.sleep(self.throttle_delay)
            try:
                resp = self.session.get(url, params=params, timeout=10)
                resp.raise_for_status()
                products = resp.json().get("products", [])

                # Pass 1: Tier 1 SKU match
                if target_sku_lite:
                    for prod in products:
                        prod_sku = prod.get("sku", "")
                        prod_asin = prod.get("asin", "")
                        prod_sku_lite, _ = split_sku(prod_sku)
                        if prod_sku_lite == target_sku_lite and prod_asin:
                            return prod_asin.upper(), "us_sku_match"

                # Pass 2: Tier 2 Same Production match across publishers
                if target_narrators:
                    for prod in products:
                        prod_asin = prod.get("asin", "")
                        if not prod_asin:
                            continue
                        matched, _ = match_production(
                            title,
                            author or "",
                            target_narrators,
                            runtime_min,
                            prod,
                            max_runtime_diff=max_runtime_diff,
                        )
                        if matched:
                            return prod_asin.upper(), "us_production_match"
            except Exception:
                pass
        return None, None

    def search_us_catalog_by_sku(
        self, title: str, target_sku_lite: str, author: Optional[str] = None
    ) -> Optional[str]:
        """
        Searches US Audible catalog using keywords=title (+ optional author) and finds the item
        whose sku_lite matches target_sku_lite. Backwards-compatible wrapper around search_us_catalog.
        """
        matched, _ = self.search_us_catalog(title, target_sku_lite=target_sku_lite, author=author)
        return matched

    def probe_foreign_markets(self, asin: str) -> Tuple[Optional[dict], Optional[str]]:
        """
        Tries US, UK, AU, CA in order until valid product metadata is found.
        """
        clean_b, _ = clean_asin(asin)
        for m in ["US", "AU", "UK", "CA"]:
            data = self.fetch_audible_product(clean_b, market=m)
            if data and data.get("title") and data.get("sku"):
                return data, m
        return None, None

    def resolve_foreign(self, verbose: bool = True) -> Dict[str, int]:
        """
        Resolves preloaded foreign titles against Audible US catalog by (title, sku_lite).
        Updates self.cache with US ASINs or fallback suffixes.
        """
        stats = {"total": len(self.preloaded_metadata), "matched_us": 0, "fallback": 0, "already_cached": 0}
        if verbose:
            print(f"Resolving {len(self.preloaded_metadata)} staged foreign titles against Audible US catalog...")

        for idx, (clean_b, meta) in enumerate(self.preloaded_metadata.items(), 1):
            if clean_b in self.cache and "_" not in self.cache[clean_b]:
                stats["already_cached"] += 1
                continue

            market = meta.get("market") or "XX"
            sku_lite = meta.get("sku_lite")
            title = meta.get("title")
            author = meta.get("author")
            narrators = meta.get("narrators")
            runtime_min = meta.get("runtime_length_min")

            matched = None
            match_type = None
            if title:
                matched, match_type = self.search_us_catalog(
                    title,
                    target_sku_lite=sku_lite,
                    author=author,
                    narrators=narrators,
                    runtime_min=runtime_min,
                    max_runtime_diff=5,
                )

            if matched:
                self.cache[clean_b] = matched
                self.cache[matched] = matched
                stats["matched_us"] += 1
                tag = f"MATCH -> {matched} ({match_type})"
            else:
                fallback = format_fallback_asin(clean_b, market)
                self.cache[clean_b] = fallback
                stats["fallback"] += 1
                tag = f"FALLBACK -> {fallback}"

            if verbose:
                print(f"  [{idx}/{len(self.preloaded_metadata)}] {title} [{clean_b}]: {tag}", flush=True)

            # Save progress incrementally every 10 items
            if idx % 10 == 0:
                self.save_cache()

        self.save_cache()
        if verbose:
            print(f"Resolved {stats['matched_us']} US matches, {stats['fallback']} fallbacks, {stats['already_cached']} previously cached.", flush=True)
        return stats

    def canonicalize(
        self,
        asin: str,
        title: Optional[str] = None,
        author: Optional[str] = None,
        narrators: Optional[List[str] | str] = None,
        runtime_min: Optional[int] = None,
        folder: Optional[Path | str] = None,
        original_metadata: Optional[dict] = None,
        offline_only: bool = False,
        force: bool = False,
    ) -> Tuple[str, str]:
        """
        Resolves an ASIN to its canonical US ASIN using the preemption cascade.
        Returns: (canonical_asin, method_explanation)
        """
        clean_b, existing_suffix = clean_asin(asin)
        if not clean_b:
            return "", "empty_asin"

        # 1. Local Cache Check
        if clean_b in self.cache:
            cached_val = self.cache[clean_b]
            _, cached_suffix = clean_asin(cached_val)
            if not force or not cached_suffix:
                return cached_val, "cache_hit"

        folder_path = Path(folder) if folder else None

        # 2. ABS Manual Override Check
        if folder_path:
            abs_override = inspect_abs_metadata(folder_path, clean_b)
            if abs_override:
                self.cache[clean_b] = abs_override
                self.save_cache()
                return abs_override, "abs_manual_override"

        # 3. Check Preloaded Metadata
        market_detected = None
        sku_lite = None
        book_title = title
        book_author = author
        book_narrators = extract_narrators_list(narrators)
        book_runtime = runtime_min

        if clean_b in self.preloaded_metadata:
            p_data = self.preloaded_metadata[clean_b]
            market_detected = p_data.get("market") or market_detected
            sku_lite = p_data.get("sku_lite") or sku_lite
            book_title = book_title or p_data.get("title")
            book_author = book_author or p_data.get("author")
            if not book_narrators:
                book_narrators = extract_narrators_list(p_data.get("narrators"))
            if not book_runtime:
                book_runtime = p_data.get("runtime_length_min")

        # 4. Detect Market from Folder Name
        if not market_detected and folder_path:
            market_detected = extract_market_from_dirname(folder_path.name, asin=clean_b)

        # 5. Detect Market from Libation CSV
        if not market_detected and clean_b in self.libation_map:
            market_detected = self.libation_map[clean_b]

        # 6. Check Local Metadata for SKU, narrators, runtime
        local_sku, local_sku_market, local_title, local_author, local_narrators, local_runtime = (
            None, None, None, None, None, None
        )
        if original_metadata and original_metadata.get("sku"):
            local_sku = original_metadata["sku"]
            _, local_sku_market = split_sku(local_sku)
            local_title = original_metadata.get("title")
            local_author = extract_author_str(original_metadata.get("authors") or original_metadata.get("author"))
            local_narrators = extract_narrators_list(original_metadata.get("narrators") or original_metadata.get("narratorName"))
            local_runtime = original_metadata.get("runtime_length_min") or (
                round(original_metadata.get("duration") / 60) if original_metadata.get("duration") else None
            )
        elif folder_path:
            local_sku, local_sku_market, local_title, local_author, local_narrators, local_runtime = inspect_local_metadata(folder_path, clean_b)

        if local_sku_market and not market_detected:
            market_detected = local_sku_market

        book_title = book_title or local_title
        book_author = book_author or local_author
        if not book_narrators:
            book_narrators = local_narrators
        if not book_runtime:
            book_runtime = local_runtime

        # Check if already confirmed US
        if market_detected == "US" or (local_sku and split_sku(local_sku)[1] == "US"):
            self.cache[clean_b] = clean_b
            self.save_cache()
            return clean_b, "already_us"

        # If local SKU was found, extract sku_lite
        if local_sku and not sku_lite:
            sku_lite, sku_market = split_sku(local_sku)
            if not market_detected and sku_market != "XX":
                market_detected = sku_market

        # If SKU or narrators are not known locally or preloaded, fetch from detected market or probe
        if (not sku_lite or not book_narrators) and not offline_only:
            product_data = None
            if market_detected and market_detected in MARKETS:
                product_data = self.fetch_audible_product(clean_b, market=market_detected)
            else:
                product_data, found_m = self.probe_foreign_markets(clean_b)
                if found_m:
                    market_detected = found_m

            if product_data:
                raw_sku = product_data.get("sku", "")
                if not sku_lite and raw_sku:
                    sku_lite, _ = split_sku(raw_sku)
                if not book_title:
                    book_title = product_data.get("title")
                if not book_author:
                    book_author = extract_author_str(product_data.get("authors"))
                if not book_narrators:
                    book_narrators = extract_narrators_list(product_data.get("narrators"))
                if not book_runtime:
                    book_runtime = product_data.get("runtime_length_min")

        # Attempt US catalog match (Tier 1 SKU or Tier 2 Same Production)
        if book_title and not offline_only:
            us_asin, match_type = self.search_us_catalog(
                book_title,
                target_sku_lite=sku_lite,
                author=book_author,
                narrators=book_narrators,
                runtime_min=book_runtime,
                max_runtime_diff=5,
            )
            if us_asin:
                self.cache[clean_b] = us_asin
                self.save_cache()
                return us_asin, match_type

        # Fallback: could not resolve to US ASIN
        fallback_asin = format_fallback_asin(clean_b, market_detected or existing_suffix)
        if not offline_only:
            self.cache[clean_b] = fallback_asin
            self.save_cache()
        reason = f"fallback_{market_detected.lower()}" if market_detected else "fallback_unknown"
        return fallback_asin, reason


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Audible ASIN Canonicalizer CLI")
    parser.add_argument("asin", nargs="?", help="ASIN to canonicalize")
    parser.add_argument("--preload", action="store_true", help="Preload cache from books.csv and sources/Audible")
    parser.add_argument("--resolve-foreign", action="store_true", help="Resolve staged foreign titles against Audible US catalog")
    parser.add_argument("--csv", type=Path, help="Path to Libation books.csv")
    parser.add_argument("--sources", type=Path, help="Path to sources/Audible folder")
    parser.add_argument("--title", "-t", help="Book title to assist US catalog search")
    parser.add_argument("--folder", "-f", type=Path, help="Folder path containing book/metadata")
    parser.add_argument("--cache-dir", "-c", type=Path, help="Cache directory (default: ~/au/sources/downloads/asin_cache)")
    args = parser.parse_args()

    canonicalizer = AsinCanonicalizer(cache_dir=args.cache_dir)

    if args.preload:
        canonicalizer.preload(csv_path=args.csv, sources_dir=args.sources)

    if args.resolve_foreign:
        canonicalizer.resolve_foreign()

    if args.asin:
        res_asin, reason = canonicalizer.canonicalize(args.asin, title=args.title, folder=args.folder)
        print(f"Original:   {args.asin}")
        print(f"Canonical:  {res_asin}")
        print(f"Resolution: {reason}")


if __name__ == "__main__":
    main()
