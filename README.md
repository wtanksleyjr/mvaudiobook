# mvaudiobook

A unified CLI utility (`mvaudiobook`) and metadata conversion library (`absmeta`) for preparing and moving audiobooks (Audible/Libation, Libby/OverDrive, etc.) into an [Audiobookshelf](https://www.audiobookshelf.org/) library.

## Components

- **`absmeta.py`**: Converts Libation (Audible) and PyLibby/OverDrive (`info.json`, `chapters.json`) metadata into Audiobookshelf `metadata.json` format, normalizes/classifies tags and genres, converts ISBN-10 to ISBN-13, and provides MP3 duration/chapter helpers.
- **`asin_canonicalizer.py`**: Canonicalizes foreign-market Audible ASINs to their US catalog equivalents.
- **`mvaudiobook.py`**: Moves new audiobook folders into the destination library and updates existing ones in-place (preserving ABS paths/progress), supporting both Audible and Libby/OverDrive sources.

## Installation

```bash
pip install -e .
```

Or install directly from GitHub:

```bash
pip install git+https://github.com/wtanksleyjr/mvaudiobook.git
```

## Usage

```bash
# Auto-detect source type (audible or libby)
mvaudiobook /path/to/downloads /path/to/abs/library

# Dry run with explicit source type
mvaudiobook -n --type libby /path/to/libby-downloads /path/to/abs/libby

# Write Audiobookshelf metadata.json next to Libation *.metadata.json files
# without moving, renaming, or deleting anything. books.json is not required.
mvaudiobook --metadata-only /path/to/libation/library
mvaudiobook --in-place -n /path/to/libation/library
mvaudiobook --metadata-only --overwrite /path/to/libation/library
```

`--metadata-only` (alias `--in-place`) walks an existing library, converts each folder's single Libation `*.metadata.json` sidecar with `abs_from_libation()`, and writes `metadata.json` for Audiobookshelf. Existing `metadata.json` files are left unchanged unless `--overwrite` is passed. Folders with more than one `*.metadata.json` file are skipped. `-n` reports planned writes and creates no files. The command still processes every folder and prints a summary when some conversions fail, then exits `1` if any errors occurred.

## Testing

```bash
pytest
```

## License

MIT License. See [LICENSE](LICENSE).
