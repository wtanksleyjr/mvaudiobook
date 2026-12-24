#!/usr/bin/env python

import argparse
import glob
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from atomicwrites import atomic_write
import requests

from absmeta import (
    abs_from_libation,
    abs_from_librisync,
    abs_from_soundbooth,
    build_libby_metadata,
    fetch_overdrive_metadata,
    is_soundbooth_metadata,
    isbn10_to_isbn13,
    parse_librisync_opf,
)
from asin_canonicalizer import AsinCanonicalizer

AUDIO_EXTENSIONS = (".m4b", ".mp3", ".mka")

# Settings globals (kept for compatibility with cpaudible callers/tests)
verbose = 0
dryrun = False
force = False
nuke = False

# Regexes finding ASINs:
# 1. ASIN at end of folder name in brackets, parentheses, after separator, or end of string
asin_end_re = re.compile(r"(?:\[|\(|\b|_)([A-Za-z0-9]{10})(?:\]|\)|\b|_)\s*$", re.IGNORECASE)
# 2. ASIN in brackets or parentheses anywhere
asin_bracket_re = re.compile(r"[\[\(]([A-Za-z0-9]{10})[\]\)]", re.IGNORECASE)
# 3. ASIN pattern (starts with B or digit, 10 alphanumeric) with word boundary
asin_word_re = re.compile(r"\b([B0-9][A-Za-z0-9]{9})\b", re.IGNORECASE)

# OverDrive UUID or numeric ID pattern
odm_uuid_re = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?:-425)?$", re.IGNORECASE)

# LibriSync bracketed product ID pattern in folder names (e.g. [audiobooksdotcom_332713], [chirp_587500], [435943], [9781978683174], [B002V0G75K])
librisync_bracket_re = re.compile(
    r"\[((?:audible|audiobooksdotcom|chirp|librisync|librivox|librofm)_[A-Za-z0-9_-]+|[0-9]{5,}|[B0-9][A-Za-z0-9]{9})\]",
    re.IGNORECASE,
)
librisync_end_re = re.compile(
    r"\[((?:audible|audiobooksdotcom|chirp|librisync|librivox|librofm)_[A-Za-z0-9_-]+|[0-9]{5,}|[B0-9][A-Za-z0-9]{9})\]\s*$",
    re.IGNORECASE,
)


def get_audible_metadata(asin_list, max_retries=3, timeout=30):
    """
    Fetches metadata for a list of ASINs from the Audible API. (This is the API Libation uses.)

    Args:
        asin_list (list): A list of strings (e.g., ["B002V0G75K", "B002V1O6TW"])
        max_retries (int): Maximum number of retry attempts
        timeout (int): Request timeout in seconds

    Returns:
        dict: A mapping of {asin: product_object}
    """
    asins_param = ",".join(asin_list)
    url = "https://api.audible.com/1.0/catalog/products/"
    params = {
        "response_groups": (
            "contributors,media,product_attrs,product_desc,"
            "product_extended_attrs,product_plan_details,product_plans,"
            "rating,review_attrs,reviews,sample,sku,relationships,"
            "category_ladders,claim_code_url,price,provided_review,series,product_details"
        ),
        "asins": asins_param,
    }

    for attempt in range(1, max_retries + 1):
        try:
            response = requests.get(url, params=params, timeout=timeout)
            response.raise_for_status()
            products = response.json().get("products", [])
            return {item["asin"]: item for item in products}
        except requests.exceptions.RequestException as e:
            if attempt == max_retries:
                print(f"Error fetching metadata: {e}")
                return {}
            time.sleep(2 * attempt)
    return {}


def get_single_audible_metadata(asin):
    res = get_audible_metadata([asin]).get(asin)
    if not res:
        return None
    if len(res.get("asin", "")) == 1:
        return None
    return res


def fetch_audible_isbns(asin_list, max_retries=3, timeout=30):
    """
    Batch fetches ISBNs for a list of ASINs from the Audible API (in chunks of up to 50).

    Args:
        asin_list (list): A list of ASIN strings
        max_retries (int): Maximum retry attempts per batch chunk
        timeout (int): Request timeout in seconds

    Returns:
        dict: A mapping of {asin: isbn_or_None}
    """
    results = {}
    if not asin_list:
        return results
    url = "https://api.audible.com/1.0/catalog/products/"
    for i in range(0, len(asin_list), 50):
        chunk = [a.split("_")[0] for a in asin_list[i : i + 50]]
        params = {
            "asins": ",".join(chunk),
            "response_groups": "product_details",
        }
        success = False
        for attempt in range(1, max_retries + 1):
            try:
                response = requests.get(url, params=params, timeout=timeout)
                if response.status_code == 200:
                    returned_asins = set()
                    for item in response.json().get("products", []):
                        p_asin = item.get("asin")
                        p_isbn = item.get("isbn")
                        returned_asins.add(p_asin)
                        if not p_isbn:
                            p_isbn = isbn10_to_isbn13(p_asin)
                        results[p_asin] = p_isbn
                    for a in chunk:
                        if a not in returned_asins:
                            results[a] = isbn10_to_isbn13(a)
                    success = True
                    break
                elif verbose:
                    print(
                        f"Audible API returned HTTP {response.status_code} for batch of {len(chunk)} ASINs "
                        f"(attempt {attempt}/{max_retries})"
                    )
            except requests.exceptions.RequestException as e:
                if verbose:
                    print(f"Error fetching Audible ISBNs: {e} (attempt {attempt}/{max_retries})")
            if attempt < max_retries:
                time.sleep(2 * attempt)
        if not success:
            for a in chunk:
                if a not in results:
                    results[a] = isbn10_to_isbn13(a)
    return results


def fetch_audible_isbn(asin):
    if not asin:
        return None
    clean = asin.split("_")[0]
    res = fetch_audible_isbns([clean])
    return res.get(clean)


def extract_asin(dirname, asin_keys):
    # Priority 1: ASIN at the end of the folder name
    m = asin_end_re.search(dirname)
    if m:
        return m.group(1).upper()

    # Priority 2: ASIN in brackets or parentheses anywhere in folder name
    matches = [x.upper() for x in asin_bracket_re.findall(dirname)]
    if len(matches) == 1:
        return matches[0]
    elif len(matches) > 1:
        filtered = set(matches) & asin_keys
        if len(filtered) == 1:
            return list(filtered)[0]

    # Priority 3: Standalone 10-char ASIN token
    matches = set(x.upper() for x in asin_word_re.findall(dirname))
    if len(matches) == 1:
        return list(matches)[0]
    elif len(matches) > 1:
        filtered = matches & asin_keys
        if len(filtered) == 1:
            return list(filtered)[0]

    return None


def getASINs(path, is_input):
    # return dict of subfolders in path keyed by 10-alnum ASIN
    asins = dict()

    db_path = os.path.join(path, "books.json")
    if os.path.isfile(db_path):
        with open(db_path) as f:
            db_list = json.load(f)
        for obj in db_list:
            if "AudibleProductId" not in obj and "asin" in obj:
                obj["AudibleProductId"] = obj["asin"]
        asins["db"] = db = {i["AudibleProductId"]: i for i in db_list if "AudibleProductId" in i}
    else:
        asins["db"] = db = {}
    asin_keys = set(db.keys())

    for root, dirs, _ in os.walk(path):
        for d in dirs:
            asin = extract_asin(d, asin_keys)
            if not asin:
                continue
            if asin in asins:
                if verbose > 1:
                    print(f"Skipping '{root}/{d}', already in '{asins[asin]['path']}'")
                continue
            candidates = glob.glob("*.metadata.json", root_dir=os.path.join(root, d))
            if len(candidates) == 1:
                metadata = candidates[0]
                asins[asin] = {"metadata": os.path.join(root, d, metadata), "path": os.path.join(root, d)}
                continue
            elif len(candidates) == 0 and is_input:
                answer = get_single_audible_metadata(asin)
                if answer is not None:
                    fn = os.path.join(root, d, f"{asin}.metadata.json")
                    if dryrun:
                        asins[asin] = {
                            "metadata": None,
                            "path": os.path.join(root, d),
                            "fetched": answer,
                        }
                    else:
                        with atomic_write(fn, overwrite=True) as f:
                            json.dump(answer, f)
                        asins[asin] = {"metadata": fn, "path": os.path.join(root, d)}
                    continue
            asins[asin] = {"metadata": None, "path": os.path.join(root, d)}
    return asins


def get_m4b(path):
    """Given a folder path, get the single m4b file in it; return None if not exactly one."""
    candidates = glob.glob("*.m4b", root_dir=path)
    if len(candidates) != 1:
        return None
    return os.path.join(path, candidates[0])


def get_audio_files(path):
    """Return sorted list of audio file paths in a folder."""
    files = []
    for entry in sorted(os.listdir(path)):
        full = os.path.join(path, entry)
        if os.path.isfile(full) and entry.lower().endswith(AUDIO_EXTENSIONS):
            files.append(full)
    return files


def sync_pdfs(src, dst, is_dryrun, verbosity):
    """Copy PDFs from src to dst, replacing old PDFs in dst when src has PDFs."""
    src_pdfs = list(Path(src).glob("*.pdf"))
    copied_pdfs = {(pdf, os.path.join(dst, os.path.basename(pdf))) for pdf in src_pdfs}
    if copied_pdfs:
        for pdf in Path(dst).glob("*.pdf"):
            if verbosity:
                print(f"  Removing old PDF file {pdf}")
            if not is_dryrun:
                os.remove(pdf)
    if verbosity == 0 and src_pdfs:
        print(f"  Copying {len(copied_pdfs)} PDF files.")
    for pdf, dst_pdf in copied_pdfs:
        if verbosity:
            print(f"  Copying PDF file {pdf}")
        if not is_dryrun:
            shutil.copy(pdf, dst_pdf)
    return len(src_pdfs)


def extract_librisync_id_from_dirname(dirname: str) -> str | None:
    """Extract a LibriSync product ID from a folder name (e.g. 'Title [audiobooksdotcom_332713]')."""
    m = librisync_end_re.search(dirname)
    if m:
        return m.group(1)
    matches = librisync_bracket_re.findall(dirname)
    if len(matches) == 1:
        return matches[0]
    return None


def extract_librisync_id(opf_path: str) -> str | None:
    """Return the LibriSync identifier from a metadata.opf file, or None if not LibriSync."""
    try:
        parsed = parse_librisync_opf(opf_path)
    except Exception as e:
        if verbose:
            print(f"Warning: could not parse {opf_path}: {e}")
        return None
    ident = parsed.get("librisync_id", "").strip()
    return ident or None


def _load_soundbooth_metadata(path: str) -> dict | None:
    """Load JSON from path if it is a Soundbooth metadata payload; otherwise return None."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    if is_soundbooth_metadata(data):
        return data
    return None


def detect_source_type(source_path: str) -> str | None:
    """Auto-detect whether source_path is an Audible, Libby/OverDrive, LibriSync, or Soundbooth directory."""
    if os.path.isfile(os.path.join(source_path, "books.json")):
        return "audible"

    has_audible_file = False
    has_libby_file = False
    has_librisync_file = False
    has_soundbooth_file = False
    has_audible_dir = False
    has_libby_dir = False

    for root, dirs, files in os.walk(source_path):
        for f in files:
            if f.endswith(".metadata.json"):
                has_audible_file = True
            elif f in ("info.json", "info2.json", "info3.json", "chapters.json"):
                has_libby_file = True
            elif f == "metadata.opf" and extract_librisync_id(os.path.join(root, f)):
                has_librisync_file = True
            elif f in ("metadata.json", "metadata.json.bak") and _load_soundbooth_metadata(os.path.join(root, f)):
                has_soundbooth_file = True
        for d in dirs:
            if extract_asin(d, set()):
                has_audible_dir = True
            elif d.isdigit() or odm_uuid_re.match(d):
                has_libby_dir = True
        if has_audible_file or has_libby_file or has_librisync_file or has_soundbooth_file:
            break

    if has_librisync_file and not has_audible_file and not has_libby_file and not has_soundbooth_file:
        return "librisync"
    if has_soundbooth_file and not has_audible_file and not has_libby_file and not has_librisync_file:
        return "soundbooth"
    if has_libby_file and not has_audible_file and not has_librisync_file and not has_soundbooth_file:
        return "libby"
    if has_audible_file:
        return "audible"
    if has_libby_dir and not has_audible_dir:
        return "libby"
    return None


def run_audible(args):
    """Process Audible/Libation downloads from args.source into args.dest."""
    if not os.path.isfile(os.path.join(args.source, "books.json")):
        print("Source must contain a books.json file.")
        sys.exit(3)

    source_asins = getASINs(args.source, is_input=True)
    dest_asins = getASINs(args.dest, is_input=False)
    source_db = source_asins.pop("db")
    dest_db = dest_asins.pop("db")
    all_dest_asins = set(dest_db.keys())

    new_asins = set(source_asins.keys()) - set(dest_asins.keys())
    duplicate_asins = set(source_asins.keys()) & set(dest_asins.keys())
    print(f"{len(new_asins)} new ASINs, plus {len(duplicate_asins)} previously downloaded.")

    canonicalizer = None
    if not args.no_canonicalize:
        canonicalizer = AsinCanonicalizer(cache_dir=args.cache_dir)

    ids_out = args.ids
    for asin in new_asins | duplicate_asins:
        is_update = asin in duplicate_asins
        if "path" not in source_asins[asin] or not Path(source_asins[asin]["path"]).is_dir():
            print(f"ASIN {asin} marked for download but not yet retrieved.")
            continue

        src = source_asins[asin]["path"]

        if not is_update:
            src_m4b = get_m4b(src)
            if not src_m4b:
                print("Examining", src, "as new")
                print(f"  ERROR: source folder {src} has no m4b file (or has more than one).")
                continue
            if source_asins[asin].get("metadata") is None and source_asins[asin].get("fetched") is None:
                print("Examining", src, "REJECTED as having no/unreadable metadata.")
                continue
            print("Examining", src, "as new")
            raw_meta = source_asins[asin].get("fetched")
            if raw_meta is None:
                with open(source_asins[asin]["metadata"]) as file:
                    raw_meta = json.load(file)
            else:
                raw_meta = dict(raw_meta)
            canonical_asin = None
            if canonicalizer:
                canonical_asin, reason = canonicalizer.canonicalize(
                    asin,
                    title=raw_meta.get("title"),
                    folder=src,
                    original_metadata=raw_meta,
                )
                if verbose:
                    print(f"  Canonicalized ASIN {asin} -> {canonical_asin} ({reason})")
            isbn = raw_meta.get("isbn")
            if not isbn:
                target_asin = canonical_asin or asin
                isbn = fetch_audible_isbn(target_asin)
                if not isbn and canonical_asin and canonical_asin != asin:
                    isbn = fetch_audible_isbn(asin)
                if isbn:
                    raw_meta["isbn"] = isbn
                    if verbose:
                        print(f"  Fetched ISBN for {target_asin}: {isbn}")
            metadata = abs_from_libation(raw_meta, canonical_asin=canonical_asin, isbn=isbn)
            source_db[canonical_asin or asin] = metadata
            m_string = json.dumps(metadata)
            dst = os.path.join(args.dest, os.path.basename(src))
            if nuke:
                print("  No need to nuke, no older files present.")
                continue
            if not dryrun:
                with atomic_write(os.path.join(src, "metadata.json"), overwrite=True) as f:
                    f.write(m_string)
            print(f"  Moving whole folder {src} to {dst}")
            if not dryrun:
                shutil.move(src, dst)
                all_dest_asins.add(asin)
                if canonical_asin:
                    all_dest_asins.add(canonical_asin)
        else:
            dst = dest_asins[asin]["path"]
            if nuke:
                print("Examining", src, "as update")
                print(f"  Nuking {dst}")
                if not dryrun:
                    shutil.rmtree(dst, ignore_errors=True)
                continue
            print("Examining", src, "as update")
            metadata_file = os.path.join(dst, "metadata.json")
            if os.path.isfile(metadata_file):
                with open(metadata_file) as file:
                    old_metadata = json.load(file)
                    if not old_metadata.get("isbn"):
                        isbn = fetch_audible_isbn(asin)
                        if isbn:
                            old_metadata["isbn"] = isbn
                            if verbose:
                                print(f"  Updated missing ISBN for {asin}: {isbn}")
                            if not dryrun:
                                with atomic_write(metadata_file, overwrite=True) as mf:
                                    json.dump(old_metadata, mf)
                    dest_db[asin] = old_metadata

            src_m4b = get_m4b(src)
            src_pdfs = list(Path(src).glob("*.pdf"))

            if not src_m4b and not src_pdfs:
                print(f"  ERROR: source folder {src} has no m4b or pdf files.")
                continue

            if src_m4b:
                dst_m4b = get_m4b(dst)
                if not dst_m4b:
                    print(f"  ERROR: destination folder {dst} has no m4b file (or has more than one).")
                    continue

            sync_pdfs(src, dst, dryrun, verbose)

            if src_m4b:
                if dest_asins[asin].get("metadata") is None and source_asins[asin].get("metadata") is not None:
                    dst_metadata = os.path.join(dst, os.path.basename(source_asins[asin]["metadata"]))
                    for old_metadata_file in Path(dst).glob("*.metadata.json"):
                        if verbose:
                            print(f"  Removing old metadata file {old_metadata_file}")
                        if not dryrun:
                            os.remove(old_metadata_file)
                    print(f"  Adding new metadata file {dst_metadata}")
                    if not dryrun:
                        shutil.copy(source_asins[asin]["metadata"], dst_metadata)
                    dest_asins[asin]["metadata"] = dst_metadata
                print(f"  Updating M4B file: {dst_m4b}")
                if not dryrun:
                    shutil.move(src_m4b, dst_m4b)
                new_filename = os.path.join(dst, os.path.basename(src_m4b))
                if new_filename != dst_m4b:
                    if verbose:
                        print(f"  Renaming M4B file to: {new_filename}")
                    if not dryrun:
                        os.rename(dst_m4b, new_filename)

            print(f"  Removing source: {src}")
            if not dryrun:
                shutil.rmtree(src, ignore_errors=True)

    if not dryrun:
        with atomic_write(os.path.join(args.dest, "books.json"), overwrite=True) as f:
            json.dump(list(dest_db.values()), f)
    if not dryrun and ids_out:
        with atomic_write(ids_out, overwrite=True) as f:
            f.write("\n".join(all_dest_asins))


def _find_libby_info_file(folder: str) -> str | None:
    for fspec in ("info2.json", "info3.json", "info.json"):
        candidate = os.path.join(folder, fspec)
        if os.path.isfile(candidate):
            return candidate
    return None


def _extract_libby_id(folder: str, info_data: dict | None) -> str | None:
    if info_data:
        media_info = info_data.get("media_info", info_data)
        if raw_id := (media_info.get("id") or media_info.get("reserveId")):
            return str(raw_id)
    name = os.path.basename(folder)
    if name.endswith("-425"):
        name = name[:-4]
    if name.isdigit() or odm_uuid_re.match(name):
        return name
    return None


def get_libby_items(path: str, is_input: bool, use_thunder: bool = True) -> dict[str, dict]:
    """Scan path for Libby/OverDrive book folders keyed by OverDrive media/reserve ID."""
    items = {}
    for root, dirs, _ in os.walk(path):
        for d in dirs:
            folder = os.path.join(root, d)
            info_file = _find_libby_info_file(folder)
            info_data = None
            if info_file:
                try:
                    with open(info_file, "r", encoding="utf-8") as f:
                        info_data = json.load(f)
                except Exception as e:
                    if verbose:
                        print(f"Warning: could not parse {info_file}: {e}")

            audio_files = get_audio_files(folder)
            meta_file = os.path.join(folder, "metadata.json")
            has_meta = os.path.isfile(meta_file)
            if not info_file and not audio_files and not has_meta:
                continue

            book_id = _extract_libby_id(folder, info_data)
            if not book_id:
                continue

            if not info_file and is_input and use_thunder:
                fetched = fetch_overdrive_metadata(book_id)
                if fetched:
                    info_data = fetched
                    if not dryrun:
                        info_file = os.path.join(folder, "info.json")
                        with atomic_write(info_file, overwrite=True, encoding="utf-8") as f:
                            json.dump(fetched, f, indent=2, ensure_ascii=False)

            if book_id in items:
                if verbose > 1:
                    print(f"Skipping '{folder}', already in '{items[book_id]['path']}'")
                continue

            items[book_id] = {
                "path": folder,
                "info_file": info_file,
                "info_data": info_data,
                "metadata": meta_file if has_meta else None,
            }
    return items


def _build_libby_abs_metadata(src: str, info_data: dict | None) -> dict | None:
    """Build ABS metadata dict for a Libby/OverDrive folder from info_data + optional chapters.json."""
    if not info_data:
        return None
    return build_libby_metadata(info_data, chapters_path=os.path.join(src, "chapters.json"))


def _replace_audio_files(src: str, dst: str, src_audio: list[str]) -> None:
    """Replace audio files in dst with src_audio, preserving M4B single-file update behavior."""
    if not src_audio:
        return
    dst_audio = get_audio_files(dst)
    if (
        len(src_audio) == 1
        and len(dst_audio) == 1
        and src_audio[0].lower().endswith(".m4b")
        and dst_audio[0].lower().endswith(".m4b")
    ):
        print(f"  Updating M4B file: {dst_audio[0]}")
        if not dryrun:
            shutil.move(src_audio[0], dst_audio[0])
        new_filename = os.path.join(dst, os.path.basename(src_audio[0]))
        if new_filename != dst_audio[0]:
            if verbose:
                print(f"  Renaming M4B file to: {new_filename}")
            if not dryrun:
                os.rename(dst_audio[0], new_filename)
    else:
        print(f"  Updating {len(src_audio)} audio file(s) in {dst}")
        if not dryrun:
            for old_f in dst_audio:
                os.remove(old_f)
            for new_f in src_audio:
                shutil.move(new_f, os.path.join(dst, os.path.basename(new_f)))


def run_libby(args):
    """Process Libby/OverDrive downloads from args.source into args.dest."""
    source_items = get_libby_items(args.source, is_input=True, use_thunder=not args.no_thunder)
    dest_items = get_libby_items(args.dest, is_input=False, use_thunder=False)

    new_ids = set(source_items.keys()) - set(dest_items.keys())
    duplicate_ids = set(source_items.keys()) & set(dest_items.keys())
    print(f"{len(new_ids)} new Libby items, plus {len(duplicate_ids)} previously downloaded.")

    all_dest_ids = set(dest_items.keys())
    ids_out = args.ids

    for book_id in sorted(new_ids | duplicate_ids):
        is_update = book_id in duplicate_ids
        src = source_items[book_id]["path"]
        info_data = source_items[book_id].get("info_data")

        if not is_update:
            audio_files = get_audio_files(src)
            if not audio_files:
                print("Examining", src, "as new")
                print(f"  ERROR: source folder {src} has no audio files.")
                continue

            print("Examining", src, "as new")
            dst = os.path.join(args.dest, os.path.basename(src))
            if nuke:
                print("  No need to nuke, no older files present.")
                continue

            if not source_items[book_id].get("metadata"):
                abs_data = _build_libby_abs_metadata(src, info_data)
                if abs_data is not None and not dryrun:
                    with atomic_write(os.path.join(src, "metadata.json"), overwrite=True, encoding="utf-8") as f:
                        json.dump(abs_data, f, indent=2, ensure_ascii=False)

            print(f"  Moving whole folder {src} to {dst}")
            if not dryrun:
                shutil.move(src, dst)
                all_dest_ids.add(book_id)
        else:
            dst = dest_items[book_id]["path"]
            if nuke:
                print("Examining", src, "as update")
                print(f"  Nuking {dst}")
                if not dryrun:
                    shutil.rmtree(dst, ignore_errors=True)
                continue

            print("Examining", src, "as update")
            dst_meta_file = os.path.join(dst, "metadata.json")
            new_abs = _build_libby_abs_metadata(src, info_data)
            if os.path.isfile(dst_meta_file):
                with open(dst_meta_file, "r", encoding="utf-8") as f:
                    old_meta = json.load(f)
                if not old_meta.get("isbn") and new_abs and new_abs.get("isbn"):
                    old_meta["isbn"] = new_abs["isbn"]
                    if verbose:
                        print(f"  Updated missing ISBN for {book_id}: {old_meta['isbn']}")
                    if not dryrun:
                        with atomic_write(dst_meta_file, overwrite=True, encoding="utf-8") as mf:
                            json.dump(old_meta, mf, indent=2, ensure_ascii=False)
            elif new_abs:
                if verbose:
                    print(f"  Writing missing metadata.json for {book_id}")
                if not dryrun:
                    with atomic_write(dst_meta_file, overwrite=True, encoding="utf-8") as mf:
                        json.dump(new_abs, mf, indent=2, ensure_ascii=False)

            src_audio = get_audio_files(src)
            src_pdfs = list(Path(src).glob("*.pdf"))
            if not src_audio and not src_pdfs:
                print(f"  ERROR: source folder {src} has no audio or pdf files.")
                continue

            sync_pdfs(src, dst, dryrun, verbose)
            _replace_audio_files(src, dst, src_audio)

            print(f"  Removing source: {src}")
            if not dryrun:
                shutil.rmtree(src, ignore_errors=True)

    if not dryrun and ids_out:
        with atomic_write(ids_out, overwrite=True) as f:
            f.write("\n".join(sorted(all_dest_ids)))


def get_librisync_items(path: str) -> dict[str, dict]:
    """Scan path for LibriSync book folders keyed by LibriSync ID (from metadata.opf or folder name)."""
    items = {}
    for root, _, files in os.walk(path):
        opf_file = os.path.join(root, "metadata.opf") if "metadata.opf" in files else None
        book_id = extract_librisync_id(opf_file) if opf_file else None
        if not book_id:
            has_meta = "metadata.json" in files
            if has_meta or get_audio_files(root):
                book_id = extract_librisync_id_from_dirname(os.path.basename(root))
                opf_file = None
        if not book_id:
            continue
        if book_id in items:
            if verbose > 1:
                print(f"Skipping '{root}', already in '{items[book_id]['path']}'")
            continue
        meta_file = os.path.join(root, "metadata.json")
        items[book_id] = {
            "path": root,
            "opf_file": opf_file,
            "metadata": meta_file if os.path.isfile(meta_file) else None,
        }
    return items


def run_librisync(args):
    """Process LibriSync downloads from args.source into args.dest."""
    source_items = get_librisync_items(args.source)
    dest_items = get_librisync_items(args.dest)

    new_ids = set(source_items.keys()) - set(dest_items.keys())
    duplicate_ids = set(source_items.keys()) & set(dest_items.keys())
    print(f"{len(new_ids)} new LibriSync items, plus {len(duplicate_ids)} previously downloaded.")

    all_dest_ids = set(dest_items.keys())
    ids_out = args.ids

    for book_id in sorted(new_ids | duplicate_ids):
        is_update = book_id in duplicate_ids
        src = source_items[book_id]["path"]
        opf_file = source_items[book_id]["opf_file"]

        if not is_update:
            audio_files = get_audio_files(src)
            if not audio_files:
                print("Examining", src, "as new")
                print(f"  ERROR: source folder {src} has no audio files.")
                continue

            print("Examining", src, "as new")
            dst = os.path.join(args.dest, os.path.basename(src))
            if nuke:
                print("  No need to nuke, no older files present.")
                continue

            if not source_items[book_id].get("metadata") and opf_file:
                abs_data = abs_from_librisync(opf_file)
                if not dryrun:
                    with atomic_write(os.path.join(src, "metadata.json"), overwrite=True, encoding="utf-8") as f:
                        json.dump(abs_data, f, indent=2, ensure_ascii=False)

            print(f"  Moving whole folder {src} to {dst}")
            if not dryrun:
                shutil.move(src, dst)
                all_dest_ids.add(book_id)
        else:
            dst = dest_items[book_id]["path"]
            if nuke:
                print("Examining", src, "as update")
                print(f"  Nuking {dst}")
                if not dryrun:
                    shutil.rmtree(dst, ignore_errors=True)
                continue

            print("Examining", src, "as update")
            dst_meta_file = os.path.join(dst, "metadata.json")
            new_abs = abs_from_librisync(opf_file) if opf_file else None
            if os.path.isfile(dst_meta_file):
                with open(dst_meta_file, "r", encoding="utf-8") as f:
                    old_meta = json.load(f)
                if new_abs and not old_meta.get("isbn") and new_abs.get("isbn"):
                    old_meta["isbn"] = new_abs["isbn"]
                    if verbose:
                        print(f"  Updated missing ISBN for {book_id}: {old_meta['isbn']}")
                    if not dryrun:
                        with atomic_write(dst_meta_file, overwrite=True, encoding="utf-8") as mf:
                            json.dump(old_meta, mf, indent=2, ensure_ascii=False)
            elif new_abs:
                if verbose:
                    print(f"  Writing missing metadata.json for {book_id}")
                if not dryrun:
                    with atomic_write(dst_meta_file, overwrite=True, encoding="utf-8") as mf:
                        json.dump(new_abs, mf, indent=2, ensure_ascii=False)

            src_audio = get_audio_files(src)
            src_pdfs = list(Path(src).glob("*.pdf"))
            if not src_audio and not src_pdfs:
                print(f"  ERROR: source folder {src} has no audio or pdf files.")
                continue

            sync_pdfs(src, dst, dryrun, verbose)
            _replace_audio_files(src, dst, src_audio)

            print(f"  Removing source: {src}")
            if not dryrun:
                shutil.rmtree(src, ignore_errors=True)

    if not dryrun and ids_out:
        with atomic_write(ids_out, overwrite=True) as f:
            f.write("\n".join(sorted(all_dest_ids)))


def get_soundbooth_items(path: str) -> dict[str, dict]:
    """Scan path for Soundbooth book folders keyed by Soundbooth book.id."""
    items = {}
    for root, _, files in os.walk(path):
        sb_file = None
        sb_data = None
        for candidate in ("metadata.json.bak", "metadata.json"):
            if candidate in files:
                cand_path = os.path.join(root, candidate)
                loaded = _load_soundbooth_metadata(cand_path)
                if loaded:
                    sb_file = cand_path
                    sb_data = loaded
                    break
        if not sb_data:
            continue
        book = sb_data.get("book", {})
        book_id = str(book.get("id") or "").strip() if isinstance(book, dict) else ""
        if not book_id:
            continue
        if book_id in items:
            if verbose > 1:
                print(f"Skipping '{root}', already in '{items[book_id]['path']}'")
            continue
        meta_file = os.path.join(root, "metadata.json")
        is_abs_meta = os.path.isfile(meta_file) and _load_soundbooth_metadata(meta_file) is None
        items[book_id] = {
            "path": root,
            "sb_file": sb_file,
            "sb_data": sb_data,
            "abs_metadata": meta_file if is_abs_meta else None,
        }
    return items


def run_soundbooth(args):
    """Process Soundbooth downloads from args.source into args.dest."""
    source_items = get_soundbooth_items(args.source)
    dest_items = get_soundbooth_items(args.dest)

    new_ids = set(source_items.keys()) - set(dest_items.keys())
    duplicate_ids = set(source_items.keys()) & set(dest_items.keys())
    print(f"{len(new_ids)} new Soundbooth items, plus {len(duplicate_ids)} previously downloaded.")

    all_dest_ids = set(dest_items.keys())
    ids_out = args.ids

    for book_id in sorted(new_ids | duplicate_ids):
        is_update = book_id in duplicate_ids
        src = source_items[book_id]["path"]
        sb_file = source_items[book_id]["sb_file"]
        sb_data = source_items[book_id]["sb_data"]

        if not is_update:
            audio_files = get_audio_files(src)
            if not audio_files:
                print("Examining", src, "as new")
                print(f"  ERROR: source folder {src} has no audio files.")
                continue

            print("Examining", src, "as new")
            dst = os.path.join(args.dest, os.path.basename(src))
            if nuke:
                print("  No need to nuke, no older files present.")
                continue

            abs_data = abs_from_soundbooth(sb_data)
            if not dryrun:
                bak_path = os.path.join(src, "metadata.json.bak")
                if sb_file and os.path.basename(sb_file) == "metadata.json":
                    shutil.move(sb_file, bak_path)
                if not source_items[book_id].get("abs_metadata"):
                    with atomic_write(os.path.join(src, "metadata.json"), overwrite=True, encoding="utf-8") as f:
                        json.dump(abs_data, f, indent=2, ensure_ascii=False)

            print(f"  Moving whole folder {src} to {dst}")
            if not dryrun:
                shutil.move(src, dst)
                all_dest_ids.add(book_id)
        else:
            dst = dest_items[book_id]["path"]
            if nuke:
                print("Examining", src, "as update")
                print(f"  Nuking {dst}")
                if not dryrun:
                    shutil.rmtree(dst, ignore_errors=True)
                continue

            print("Examining", src, "as update")
            dst_meta_file = os.path.join(dst, "metadata.json")
            dst_bak_file = os.path.join(dst, "metadata.json.bak")
            if sb_file and os.path.isfile(sb_file) and not dryrun:
                shutil.copy2(sb_file, dst_bak_file)
            if not os.path.isfile(dst_meta_file) or _load_soundbooth_metadata(dst_meta_file) is not None:
                abs_data = abs_from_soundbooth(sb_data)
                if verbose:
                    print(f"  Writing missing metadata.json for {book_id}")
                if not dryrun:
                    with atomic_write(dst_meta_file, overwrite=True, encoding="utf-8") as mf:
                        json.dump(abs_data, mf, indent=2, ensure_ascii=False)

            src_audio = get_audio_files(src)
            src_pdfs = list(Path(src).glob("*.pdf"))
            if not src_audio and not src_pdfs:
                print(f"  ERROR: source folder {src} has no audio or pdf files.")
                continue

            sync_pdfs(src, dst, dryrun, verbose)
            _replace_audio_files(src, dst, src_audio)

            print(f"  Removing source: {src}")
            if not dryrun:
                shutil.rmtree(src, ignore_errors=True)

    if not dryrun and ids_out:
        with atomic_write(ids_out, overwrite=True) as f:
            f.write("\n".join(sorted(all_dest_ids)))


def list_libation_metadata_files(folder: str) -> list[str]:
    """Return Libation sidecar names (`*.metadata.json`) in folder, excluding ABS `metadata.json`."""
    names = []
    try:
        entries = os.listdir(folder)
    except OSError:
        return names
    for name in entries:
        if name == "metadata.json" or not name.endswith(".metadata.json"):
            continue
        if os.path.isfile(os.path.join(folder, name)):
            names.append(name)
    return sorted(names)


def run_metadata_only(library: str, overwrite: bool = False) -> dict:
    """
    Generate Audiobookshelf metadata.json files beside Libation *.metadata.json sidecars.

    Never moves, renames, or deletes existing files or folders. Does not read or write books.json.
    """
    stats = {
        "created": 0,
        "overwritten": 0,
        "skipped_exists": 0,
        "skipped_ambiguous": 0,
        "errors": 0,
    }

    for root, dirs, _files in os.walk(library):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        candidates = list_libation_metadata_files(root)
        if not candidates:
            continue
        if len(candidates) > 1:
            stats["skipped_ambiguous"] += 1
            print(
                f"Skipping {root}: found {len(candidates)} Libation metadata files "
                f"({', '.join(candidates)}); expected exactly one."
            )
            continue

        src_meta = os.path.join(root, candidates[0])
        dest_meta = os.path.join(root, "metadata.json")
        exists = os.path.isfile(dest_meta)
        if exists and not overwrite:
            stats["skipped_exists"] += 1
            if verbose:
                print(f"Skipping {root}: metadata.json already exists.")
            continue

        try:
            with open(src_meta, "r", encoding="utf-8") as f:
                raw_meta = json.load(f)
            if not isinstance(raw_meta, dict):
                raise ValueError("Libation metadata is not a JSON object")
            abs_meta = abs_from_libation(raw_meta, include_source_tags=False)
            abs_meta["tags"] = [
                tag for tag in abs_meta.get("tags", [])
                if tag not in {"Autoloaded", "Audible"}
            ]
        except Exception as e:
            stats["errors"] += 1
            print(f"Error converting {src_meta}: {e}")
            continue

        action = "overwrite" if exists else "create"
        if dryrun:
            verb = "Would overwrite" if exists else "Would create"
            print(f"{verb} {dest_meta}")
        else:
            try:
                with atomic_write(dest_meta, overwrite=True, encoding="utf-8") as f:
                    json.dump(abs_meta, f, indent=2, ensure_ascii=False)
                    f.write("\n")
            except Exception as e:
                stats["errors"] += 1
                print(f"Error writing {dest_meta}: {e}")
                continue
            verb = "Overwrote" if exists else "Created"
            if verbose or exists:
                print(f"{verb} {dest_meta}")

        if action == "overwrite":
            stats["overwritten"] += 1
        else:
            stats["created"] += 1

    created_label = "would create" if dryrun else "created"
    overwritten_label = "would overwrite" if dryrun else "overwritten"
    print("Metadata-only summary:")
    print(f"  {created_label}: {stats['created']}")
    print(f"  {overwritten_label}: {stats['overwritten']}")
    print(f"  skipped (metadata.json exists): {stats['skipped_exists']}")
    print(f"  skipped (ambiguous *.metadata.json): {stats['skipped_ambiguous']}")
    print(f"  errors: {stats['errors']}")
    return stats


def main(argv=None, default_type="auto"):
    parser = argparse.ArgumentParser(
        description="Move and update audiobook folders (Audible, Libby/OverDrive, LibriSync, Soundbooth, etc.) into an ABS library."
    )
    parser.add_argument("source")
    parser.add_argument("dest", nargs="?", default=None)
    parser.add_argument(
        "-t", "--type",
        choices=["auto", "audible", "libby", "librisync", "soundbooth"],
        default=default_type,
        help="Source audiobook type (default: auto).",
    )
    parser.add_argument("-n", "--dryrun", action="store_true")
    parser.add_argument("-v", "--verbose", action="count", default=0)
    parser.add_argument(
        "-f", "--force",
        action="store_true",
        help="Overwrite entire existing folder (DISABLED - use --nuke so you can clean ABS).",
    )
    parser.add_argument(
        "--nuke",
        action="store_true",
        help="Remove any replacable files from destination (suppresses any copying, to let you clean ABS).",
    )
    parser.add_argument(
        "--ids", "--asins", "-a",
        dest="ids",
        type=str,
        help="Path to list of IDs/ASINs this will update.",
    )
    parser.add_argument("--no-canonicalize", action="store_true", help="Disable ASIN canonicalization to US market.")
    parser.add_argument("--cache-dir", type=Path, default=None, help="Cache directory for ASIN canonicalizer.")
    parser.add_argument("--no-thunder", action="store_true", help="Disable OverDrive Thunder API fallback for Libby.")
    parser.add_argument(
        "--metadata-only", "--in-place",
        dest="metadata_only",
        action="store_true",
        help="Generate Audiobookshelf metadata.json files in an existing Libation library without moving files.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace existing metadata.json files (only with --metadata-only).",
    )

    args = parser.parse_args(argv)

    global verbose, dryrun, force, nuke
    verbose = args.verbose
    dryrun = args.dryrun
    if args.force:
        print("--force is disabled.")
        print("Most of the time the existing rename logic will work without any issues.")
        print("For everything else, use --nuke, then clean up in ABS (nuke will only remove files that can be replaced).")
        sys.exit(3)
    nuke = args.nuke

    if args.metadata_only:
        if args.dest:
            print("--metadata-only takes a single library directory path.")
            sys.exit(3)
        if args.nuke:
            print("--nuke cannot be used with --metadata-only.")
            sys.exit(3)
        if not os.path.isdir(args.source):
            print("Library path must be a folder.")
            sys.exit(3)
        run_metadata_only(args.source, overwrite=args.overwrite)
        return

    if args.overwrite:
        print("--overwrite is only valid with --metadata-only.")
        sys.exit(3)

    if not args.dest or not os.path.isdir(args.source) or not os.path.isdir(args.dest):
        print("Source and destination must be folders.")
        sys.exit(3)

    source_type = detect_source_type(args.source) if args.type == "auto" else args.type
    if source_type is None:
        print(f"No audiobooks found in {args.source}.")
        return
    if source_type == "audible":
        run_audible(args)
    elif source_type == "libby":
        run_libby(args)
    elif source_type == "librisync":
        run_librisync(args)
    elif source_type == "soundbooth":
        run_soundbooth(args)
    else:
        print(f"Unsupported source type: {source_type}")
        sys.exit(3)


if __name__ == "__main__":
    main()
