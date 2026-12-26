#!/usr/bin/env python
import os
import json, sys, string, itertools, re
import pathlib
import shutil
import xml.etree.ElementTree as ET
from typing import List, Set

import atomicwrites
from mutagen.mp3 import MP3

def normalize_tag(tag: str) -> str:
    t = tag.strip()
    if not t:
        return ""
    t_lower = t.lower()
    if t_lower in CANONICAL_TAGS_LOWER:
        return CANONICAL_TAGS_LOWER[t_lower]
    if LITRPG_TAG_REGEX.match(t):
        return "LitRPG"
    if SCIFI_FANTASY_TAG_REGEX.match(t):
        return "Science Fiction & Fantasy"
    if SCIFI_TAG_REGEX.match(t):
        return "Science Fiction"
    if SELF_HELP_TAG_REGEX.match(t):
        return "Self-Help"
    if t.isupper():
        t = string.capwords(t)
    return canonical_tags.get(t, t)

# Canonical tags: Standardize aliases/synonyms. Operated in normalize_tag.
canonical_tags = {
    'Alternative History': "Alternate History",
    'Self Help': "Self-Help",
    'Self Improvement': "Self-Help",
    'Self-Improvement': "Self-Help",
    'Self Development': "Self-Help",
    'Self-Development': "Self-Help",
    'LitRPG (Literary Role-Playing Game)': "LitRPG",
    'LitRPG (Literary RPG)': "LitRPG",
    'LitRPG (Literary Role Playing Game)': "LitRPG",
    'Light Novel (Ranobe)': "Ranobe",
    'Sci-Fi & Fantasy': "Science Fiction & Fantasy",
    'Sci-Fi / Fantasy': "Science Fiction & Fantasy",
    'Sci-Fi/Fantasy': "Science Fiction & Fantasy",
    'Science Fiction / Fantasy': "Science Fiction & Fantasy",
    'Sci-Fi': "Science Fiction",
    'Sci-fi': "Science Fiction",
    'Sci Fi': "Science Fiction",
    'Science-Fiction': "Science Fiction",
    'Litrpg': "LitRPG",
    'litrpg': "LitRPG",
    'Lit-RPG': "LitRPG",
    'Lit-rpg': "LitRPG",
    'Lit RPG': "LitRPG",
    'Lit rpg': "LitRPG",
    'lit-rpg': "LitRPG",
    'lit rpg': "LitRPG",
}

CANONICAL_TAGS_LOWER = {k.lower(): v for k, v in canonical_tags.items()}

LITRPG_TAG_REGEX = re.compile(r'^(?:FICTION\s*/\s*)?lit-?rpgs?(?:\s*\(.*?\))?$', re.IGNORECASE)
SCIFI_FANTASY_TAG_REGEX = re.compile(r'^(?:FICTION\s*/\s*)?sci-?fi\s*[/&]\s*fantasy$', re.IGNORECASE)
SCIFI_TAG_REGEX = re.compile(r'^(?:FICTION\s*/\s*)?sci-?fi$', re.IGNORECASE)
SELF_HELP_TAG_REGEX = re.compile(r'^(?:NONFICTION\s*/\s*)?self[- ]?(?:help|improvement|development)$', re.IGNORECASE)

def isbn10_to_isbn13(isbn10: str) -> str | None:
    """Convert a valid 10-digit ISBN to an ISBN-13 string, or None if invalid."""
    if not isbn10 or not isinstance(isbn10, str):
        return None
    s = isbn10.strip().upper()
    if len(s) != 10 or not s[:9].isdigit():
        return None
    val = 10 if s[9] == "X" else (int(s[9]) if s[9].isdigit() else -1)
    if val < 0:
        return None
    total = sum((10 - i) * (int(c) if c != "X" else 10) for i, c in enumerate(s))
    if total % 11 != 0:
        return None
    prefix = "978" + s[:9]
    check = (10 - sum((1 if i % 2 == 0 else 3) * int(c) for i, c in enumerate(prefix)) % 10) % 10
    return prefix + str(check)

def abs_from_ybk(bk):
    raw_tags = set(list(bk.categories) + list(bk.tags))
    subtitle = bk.subtitle or ""
    if subtitle == "null":
        subtitle = ""
    description = bk.description or ""
    title = bk.title or ""

    genres, tags = get_updated_tags(
        genres=[],
        tags=raw_tags,
        subtitle=subtitle,
        description=description,
        title=title,
    )

    orders = []
    for idx, name in bk.series:
        if idx or idx == 0:
            order = name + ' #' + str(idx)
        else:
            order = name
        orders.append(order)

    authors, narrators = [], []
    person = None
    for role, *names in bk.collaborators:
        if not len(names):
            continue
        name, *_ = names
        person = name
        if role == 'aut':
            authors.append(name)
        if role == 'nrt':
            narrators.append(name)
    if person and not authors:
        authors.append(person)

    output_data = {
        "genres": genres,
        "tags": ["Autoloaded", "HandLoaded"] + [t for t in tags if t not in {"Autoloaded", "HandLoaded"}],
        "series": orders,
        "title": bk.title,
        "authors": authors,
        "narrators": narrators,
        "language": "English"
    }
    if bk.subtitle:
        output_data["subtitle"] = bk.subtitle
    if bk.publisher:
        output_data["publisher"] = bk.publisher
    if bk.description:
        output_data["description"] = bk.description # html_to_markdown(bk.description)
    if getattr(bk, "isbn", None):
        output_data["isbn"] = str(bk.isbn)
    return output_data

def abs_from_pylibby(container, mark_autoloaded=["Misordered"]):
    # pylibby uses two different formats, not sure why.
    if 'media_info' in container:
        input_data = container["media_info"]
        # The subtitle (if any) is in a different path.
        subtitle = container.get("openbook", {}).get("title", {}).get("subtitle", "")
    else:
        input_data = container
        subtitle = container.get("subtitle", "")
    if subtitle == "null":
        subtitle = ""

    raw_tags = set()
    for tag in input_data.get("subjects", []):
        if "name" in tag:
            raw_tags.add(tag["name"])
    for cat in input_data.get("bisac", []):
        # There's something really wrong in the tag data here, extra spaces and strange all-caps...
        for name in cat.get("description", "").split(" / "):
            if name.strip():
                raw_tags.add(name.strip())

    description_key = 'fullDescription' if 'fullDescription' in input_data else 'description'
    description = input_data.get(description_key, "")
    title = input_data.get("title", "")

    genres, tags = get_updated_tags(
        genres=[],
        tags=raw_tags,
        subtitle=subtitle,
        description=description,
        title=title,
    )

    orders = []
    if series := input_data.get("detailedSeries"):
        if (seq := series.get("readingOrder")) or seq == 0:
            order = series["seriesName"] + ' #' + str(seq)
        else:
            order = series["seriesName"]
        orders.append(order)

    creators = input_data.get("creators", [])
    prefix_tags = list(mark_autoloaded) if mark_autoloaded else []

    output_data = {
        "tags": prefix_tags + [t for t in tags if t not in prefix_tags],
        "series": orders,
        "title": input_data.get("title", ""),
        "authors": [creator["name"] for creator in creators if creator.get("role") == 'Author'],
        "narrators": [creator["name"] for creator in creators if creator.get("role") == 'Narrator'],
        "publisher": input_data.get("publisherAccount", {}).get("name", ""),
        "description": input_data.get(description_key, ""), # html_to_markdown(input_data[description_key]),
        "genres": genres
    }
    if subtitle:
        output_data["subtitle"] = subtitle

    # Turns out to be stored in odd places, but no problem even if it's missing.
    if 'publishDate' in input_data:
        output_data["publishedYear"] = input_data['publishDate'].split("-")[0]
    elif 'estimatedReleaseDate' in input_data:
        output_data["publishedYear"] = input_data['estimatedReleaseDate'].split("-")[0]
    else:
        for fmt in input_data.get("formats", []):
            if 'onSaleDateUtc' in fmt and 'estimatedReleaseDate' in input_data:
                output_data["publishedYear"] = input_data['estimatedReleaseDate'].split("-")[0]
                break

    pylibby_isbn = input_data.get("isbn")
    if not pylibby_isbn:
        for fmt in input_data.get("formats", []):
            for ident in fmt.get("identifiers", []):
                if ident.get("type") == "ISBN" and ident.get("value"):
                    pylibby_isbn = ident["value"]
                    break
            if pylibby_isbn:
                break
    if pylibby_isbn:
        output_data["isbn"] = str(pylibby_isbn)

    if not (langs := input_data.get('languages')):
        output_data['language'] = 'English' # Presumable
    else:
        languages = set(lang["name"].title() for lang in langs if "name" in lang)
        if languages & {'English', 'Eng', 'Xxx', ''}:
            output_data['language'] = 'English' # Presumable
        elif languages:
            output_data['language'] = languages.pop() # pick an arbitrary one, there's probably only one
        else:
            output_data['language'] = 'English'

    return output_data

def abs_from_libation(input_data, canonical_asin=None, isbn=None, include_source_tags=True):
    # Extracting tags from each ladder
    raw_tags = set()
    for ladder_group in input_data.get("category_ladders", []):
        for ladder in ladder_group.get("ladder", []):
            tag = ladder.get("name")
            if tag:
                raw_tags.add(tag)

    title_raw = input_data.get("title", "")
    colon = "：" if "：" in title_raw else (":" if ":" in title_raw else None)
    if colon:
        title_main = title_raw.partition(colon)[0].strip()
        subtitle_raw = input_data.get("subtitle", "") or title_raw.partition(colon)[2].strip()
    else:
        title_main = title_raw
        subtitle_raw = input_data.get("subtitle", "")
    if subtitle_raw == "null":
        subtitle_raw = ""
    description_raw = input_data.get("publisher_summary", "") or input_data.get("description", "")

    genres, tags = get_updated_tags(
        genres=[],
        tags=raw_tags,
        subtitle=subtitle_raw,
        description=description_raw,
        title=title_raw,
    )

    orders = []
    for series in input_data.get("series") or []:
        if not isinstance(series, dict) or not series.get("title"):
            continue
        if (seq := series.get("sequence")) or seq == 0:
            # ABS format doesn't support spaces inside of the series sequence, audible does.
            seq, *_ = str(seq).split(" ")
            order = series["title"] + ' #' + str(seq)
        else:
            order = series["title"]
        orders.append(order)

    lang = input_data.get("language", "English")
    if lang:
        lang = lang.title()

    book_isbn = isbn or input_data.get("isbn") or (input_data.get("product_details") or {}).get("isbn")
    if not book_isbn:
        raw_asin = canonical_asin or input_data.get("asin", "")
        book_isbn = isbn10_to_isbn13(raw_asin)

    published_raw = input_data.get("publication_datetime") or input_data.get("release_date") or ""
    published_year = str(published_raw).split("-")[0] if published_raw else ""
    published_date = str(published_raw)[:10] if published_raw else ""

    source_tags = ["Autoloaded", "Audible"] if include_source_tags else []
    output_data = {
        "genres": genres,
        "tags": source_tags + [t for t in tags if t not in {"Autoloaded", "Audible"}],
        "series": orders,
        "title": title_main,
        "subtitle": subtitle_raw,
        "authors": _libation_person_names(input_data.get("authors")),
        "publishedYear": published_year,
        "publisher": input_data.get("publisher_name", "") or "",
        "description": description_raw, # html_to_markdown(input_data["publisher_summary"]),
        "isbn": str(book_isbn) if book_isbn else None,
        "asin": canonical_asin or input_data.get("asin", ""),
        "language": lang
    }
    if published_date:
        output_data["publishedDate"] = published_date
    narrators = _libation_person_names(input_data.get("narrators"))
    if narrators:
        output_data["narrators"] = narrators
    if "is_adult_product" in input_data and input_data.get("is_adult_product") is not None:
        output_data["explicit"] = bool(input_data.get("is_adult_product"))
    format_type = input_data.get("format_type")
    if isinstance(format_type, str) and format_type.strip():
        lowered = format_type.strip().lower()
        if lowered in {"abridged", "unabridged"}:
            output_data["abridged"] = lowered == "abridged"
    chapters = _abs_chapters_from_libation(input_data)
    if chapters:
        output_data["chapters"] = chapters
    return output_data


def _libation_person_names(people) -> list[str]:
    """Return contributor names from Libation/Audible author or narrator lists."""
    names = []
    if not people:
        return names
    if isinstance(people, str):
        people = [people]
    for person in people:
        if isinstance(person, str) and person.strip():
            names.append(person.strip())
        elif isinstance(person, dict):
            name = (person.get("name") or "").strip()
            if name:
                names.append(name)
    return names


def _flatten_libation_chapters(raw_chapters, collected: list) -> None:
    if not isinstance(raw_chapters, list):
        return
    for chapter in raw_chapters:
        if not isinstance(chapter, dict):
            continue
        nested = chapter.get("chapters")
        if nested:
            _flatten_libation_chapters(nested, collected)
            continue
        title = chapter.get("title") or ""
        start_ms = chapter.get("start_offset_ms")
        length_ms = float(chapter.get("length_ms") or 0)
        if start_ms is None and chapter.get("start_offset_sec") is not None:
            start = float(chapter.get("start_offset_sec") or 0)
            end = start + length_ms / 1000.0
        elif start_ms is not None:
            start = float(start_ms) / 1000.0
            end = (float(start_ms) + length_ms) / 1000.0
        else:
            continue
        collected.append({"title": title, "start": start, "end": end})


def _abs_chapters_from_libation(input_data) -> list[dict]:
    """Convert Libation ChapterInfo into Audiobookshelf chapter objects."""
    chapter_info = input_data.get("ChapterInfo") or input_data.get("chapter_info")
    if not isinstance(chapter_info, dict):
        return []
    collected = []
    _flatten_libation_chapters(chapter_info.get("chapters"), collected)
    return [
        {"id": idx, "title": chapter["title"], "start": chapter["start"], "end": chapter["end"]}
        for idx, chapter in enumerate(collected)
    ]

def html_to_markdown(html_content):
    """Convert HTML content to Markdown."""
    import html2text
    text_maker = html2text.HTML2Text()
    text_maker.body_width = 0  # Set to 0 to avoid wrapping lines
    text_maker.ignore_links = True  # Ignore converting links if not needed
    markdown_content = text_maker.handle(html_content)
    return markdown_content

# Tier 1: Primary Genres (The ONLY genres allowed in metadata.genres)
# LitRPG is kept as an independent primary genre.
PRIMARY_GENRES = {
    "Fiction": {
        "LitRPG",
        "Fantasy",
        "Science Fiction",
        "Mystery",
        "Thriller",
        "Horror",
        "Historical Fiction",
        "Romance",
        "Literary Fiction",
        "Crime Fiction",
        "Western",
        "Humor (Fiction)",
        "Alternate History",
        "Light Novel",
    },
    "Nonfiction": {
        "History",
        "Science",
        "Biography & Autobiography",
        "Philosophy",
        "Religious Studies",
        "Psychology",
        "Sociology",
        "Business & Economics",
        "Health & Wellness",
        "Technology",
        "Nature",
        "Education",
        "True Crime",
        "Humor (Nonfiction)",
        "Art",
        "Music",
        "Law",
        "Travel",
        "Cooking & Food",
        "Poetry",
        "Drama & Plays",
    }
}

# Tier 2: Subgenre -> Primary Genre Mappings
SUBGENRE_TO_GENRE = {
    # LitRPG / Light Novel
    "GameLit": "LitRPG",
    "Progression Fantasy": "LitRPG",
    "Isekai": "LitRPG",
    "LitRPG (Literary Role-Playing Game)": "LitRPG",
    "Litrpg": "LitRPG",
    "litrpg": "LitRPG",
    "Lit-RPG": "LitRPG",
    "Lit-rpg": "LitRPG",
    "Lit RPG": "LitRPG",
    "Lit rpg": "LitRPG",
    "Ranobe": "Light Novel",

    # Sci-Fi Subgenres -> Science Fiction
    "Space Opera": "Science Fiction",
    "Hard Science Fiction": "Science Fiction",
    "Cyberpunk": "Science Fiction",
    "First Contact": "Science Fiction",
    "Dystopian": "Science Fiction",
    "Post-Apocalyptic": "Science Fiction",
    "Time Travel": "Science Fiction",
    "Military Fiction": "Science Fiction",
    "Military Sci-Fi": "Science Fiction",
    "War & Military": "Science Fiction",
    "Space Exploration": "Science Fiction",
    "Aliens": "Science Fiction",
    "Steampunk": "Science Fiction",

    # Fantasy Subgenres -> Fantasy
    "Urban Fantasy": "Fantasy",
    "Epic Fantasy": "Fantasy",
    "Sword & Sorcery": "Fantasy",
    "Dark Fantasy": "Fantasy",
    "Dragons & Mythical Creatures": "Fantasy",
    "Fairy Tales": "Fantasy",
    "Magical Realism": "Fantasy",
    "Fantasy & Magic": "Fantasy",
    "Paranormal & Urban": "Fantasy",
    "Paranormal & Supernatural": "Fantasy",
    "Gothic": "Fantasy",
    "Gaslamp": "Fantasy",
    "Mythology": "Fantasy",

    # Mystery & Thriller Subgenres
    "Police Procedurals": "Mystery",
    "Cozy Mystery": "Mystery",
    "Traditional Detectives": "Mystery",
    "Private Investigators": "Mystery",
    "Hard-Boiled": "Mystery",
    "Noir": "Mystery",
    "Mysteries": "Mystery",
    "Mystery & Detective": "Mystery",
    "Crime Fiction": "Mystery",
    "Crime Thrillers": "Thriller",
    "Technothrillers": "Thriller",
    "Domestic Thrillers": "Thriller",
    "Supernatural Thriller": "Thriller",
    "Espionage": "Thriller",
    "Spies & Politics": "Thriller",
    "Suspense": "Thriller",
    "Romantic Suspense": "Thriller",

    # Nonfiction Subgenres
    "Bible Study": "Religious Studies",
    "Christian Living": "Religious Studies",
    "Theology": "Religious Studies",
    "Biblical History & Culture": "Religious Studies",
    "Christianity": "Religious Studies",
    "Judaism": "Religious Studies",
    "Christian Nonfiction": "Religious Studies",
    "Christian Fiction": "Religious Studies",
    "Catholicism": "Religious Studies",
    "Apologetics": "Religious Studies",
    "Evangelism": "Religious Studies",
    "Physics": "Science",
    "Chemistry": "Science",
    "Biology": "Science",
    "Mathematics": "Science",
    "Ecology": "Science",
    "Astronomy": "Science",
    "Natural History": "Science",
    "Computer Technology": "Technology",
    "Data Science": "Technology",
    "Computers & Technology": "Technology",
    "Programming & Software Development": "Technology",
    "Biotechnology": "Technology",
    "Engineering": "Technology",
    "Science & Engineering": "Technology",
    "Economics": "Business & Economics",
    "Personal Finance": "Business & Economics",
    "Finance": "Business & Economics",
    "Money & Finance": "Business & Economics",
    "Management & Leadership": "Business & Economics",
    "Business Development & Entrepreneurship": "Business & Economics",
    "Sales & Marketing": "Business & Economics",
    "Business & Careers": "Business & Economics",
    "Medicine & Health Care Industry": "Health & Wellness",
    "Health & Fitness": "Health & Wellness",
    "Nutrition": "Health & Wellness",
    "Alternative & Complementary Medicine": "Health & Wellness",
    "Physical Illness & Disease": "Health & Wellness",
    "Self-Help": "Health & Wellness",
    "Self Help": "Health & Wellness",
    "Self-Improvement": "Health & Wellness",
    "Self Improvement": "Health & Wellness",
    "Personal Development": "Health & Wellness",
    "Anthropology": "Sociology",
    "Politics & Social Sciences": "Sociology",
    "Politics & Government": "Sociology",
    "Political Science": "Sociology",
}

# Tier 3: Umbrella / Department Tags
# Allowed in media.tags, but STRICTLY FORBIDDEN from metadata.genres.
UMBRELLA_TAGS = {
    "Science Fiction & Fantasy",
    "Literature & Fiction",
    "Genre Fiction",
    "Action & Adventure",
    "Teen & Young Adult",
    "Juvenile Literature",
    "Young Adult Literature",
    "Juvenile Fiction",
    "Young Adult Fiction",
    "Juvenile Nonfiction",
    "Children's Audiobooks",
    "Children",
    "Fiction",
    "Nonfiction",
    "Literature",
    "General",
}

# Tag augmentation mapping for expand_tagset
augment_tags = {
    "Urban Fantasy": {"Urban", "Fantasy"},
    "Humor (Fiction)": {"Humorous"},
    "Humor (Nonfiction)": {"Humorous"},
    "Comedy & Humor": {"Humorous"},
    "War & Military": {"Military Fiction", "Science Fiction"},
    "Crime Thrillers": {"Thriller"},
    "Domestic Thrillers": {"Thriller"},
    "Supernatural": {"Supernatural Thriller"},
    "Technothrillers": {"Thriller"},
    "Ranobe": {"Light Novel"},
    "Mystery & Detective": {"Mystery"},
    "Mysteries": {"Mystery"},
    "Fantasy & Magic": {"Fantasy"},
    "Fitness, Diet & Nutrition": {"Health & Wellness"},
    "Cognitive Psychology & Cognition": {"Cognition"},
    "Computers & Technology": {"Technology", "Computer Technology"},
    "Politics & Social Sciences": {"Sociology"},
    "Literary History & Criticism": {"Literary Criticism"},
    "Literature & Fiction": {"Fiction"},
    "Relationships, Parenting & Personal Development": {"Relationships", "Parenting & Families"},
    "Travel & Tourism": {"Travel"}
}
# Include subgenre implications in augment_tags
for _sub, _prim in SUBGENRE_TO_GENRE.items():
    augment_tags.setdefault(_sub, set()).add(_prim)

# Found by running a graph analysis on the metadata, see scan_ladders.py.
communities = {
    # TODO: Consider adding automatic processing for exceptions?
    # Removed 'Humorous' because I use it differently from how Audible does.
    # 'Family & Relationships' was apparently in Fiction due to presence in JYA fiction, but it's too common in nonfiction.
    # 'Wars & Conflicts'
    'Nonfiction': frozenset({'Humor (Nonfiction)', 'Christian Living', 'Social Sciences', 'Philosophy', 'International Relations', 'Science & Technology', 'Engineering', 'Judaism', 'Alternative & Complementary Medicine', 'Business & Careers', 'Ecology', 'Other Religions, Practices & Sacred Texts', 'Personal Finance', 'Systematic', 'Christology', 'Parenting & Families', 'Evolution & Genetics', 'Church & Church Leadership', 'Pneumatology', 'World', 'Religion & Spirituality', 'Business Development & Entrepreneurship', 'Middle East', 'Botany & Plants', 'Anthropology', 'Biblical History & Culture', 'Serial Killers', 'Greek & Roman', 'Management', 'Agricultural & Food Sciences', 'Expeditions & Discoveries', 'Personal Development', 'Economic', 'Evolution', 'Mathematics', 'Management & Leadership', 'Economic History', 'Money Management & Budgeting', 'Technology & Society', 'Literary History & Criticism', 'Social Issues', 'Theology', 'Physics', 'Reincarnation', 'Computers & Technology', 'Science', 'Economics', 'Medicine & Health Care Industry', 'Psychology', 'Natural History', 'Catholicism', 'Apologetics', 'Social Psychology & Interactions', 'Relationships, Parenting & Personal Development', 'Murder', 'History & Culture', 'Consciousness & Thought', 'Mental Health', 'Bible Study', 'Biology', 'Relationships', 'Meditation', 'Biblical Biography', 'Church & State', 'History & Commentary', 'Salvation Theory', 'Spiritual Growth', 'Public Policy', 'Memory Improvement', 'Essays', 'Industrial & Manufacturing', "Women's Christian Living", 'Communication & Social Skills', 'Education & Learning', 'Environmental', 'Sociology', 'Archaeology', 'Natural Resources', 'Biological Sciences', 'Study Guides', 'Environment', 'France', 'History', 'Evangelism', 'Ministry & Evangelism', 'Conservation', 'Stress Management', 'Motivation & Self-Improvement', 'Trades & Tariffs', 'Marriage & Relationships', 'Money & Finance', 'Biographies & Memoirs', 'Ecclesiology', 'New Testament', 'True Crime', 'Unexplained Mysteries', 'Future Studies', 'Death & Grief', 'Politics & Social Sciences', 'Egypt', 'Ideologies & Doctrines', 'Science & Engineering', 'Ethics', 'Nature & Ecology', 'Popular Culture', 'Civilization', 'History & Philosophy', 'Professionals & Academics', 'Personal Success', 'Saints & Sainthood', 'Aging & Longevity', 'Bibles & Bible Study', 'Science & Religion', 'Asia', 'Health & Wellness', 'Religious Studies', 'Love, Dating & Attraction', 'Travel Writing & Commentary', 'State & Local', 'Discipleship', 'Psychology & Mental Health', 'Chemistry', 'Emotions', 'Christian Eschatology', 'Programming & Software Development', 'Commentaries', 'Human Geography', 'Politics & Government', 'Data Science', 'Biotechnology', 'Career Success', 'Genetics', 'Christianity', 'Media Studies', 'Political Science', 'Metaphysics', 'Education', 'Physical Illness & Disease'}),
    'Fiction': frozenset({'Humor (Fiction)', 'LitRPG', 'Light Novel', 'GameLit', 'Progression Fantasy', 'Isekai', 'Military Fiction', 'Difficult Situations', 'Gothic', 'Mystery', 'World Literature', "Women's Adventure", "Women's Fiction", 'Teen & Young Adult', 'Steampunk', 'Literature & Fiction', 'Chapter Books & Readers', 'First Contact', 'Epic', 'Contemporary', 'Police Procedurals', 'Anthologies', 'Suspense', 'Sword & Sorcery', 'Historical Fiction', 'Romantic Suspense', 'Paranormal & Urban', 'Horror', 'Gaslamp', 'Paranormal & Supernatural', 'Dramatizations', 'Supernatural', 'Private Investigators', 'Adventure', 'Science Fiction & Fantasy', 'Literary Fiction', 'Dystopian', 'Halloween', 'Superhero', 'Space Exploration', 'Fantasy', 'Westerns', 'Mash-Ups', 'Thriller & Suspense', 'Genetic Engineering', 'Hard-Boiled', 'Anthologies & Short Stories', 'Christian Fiction', 'Mysteries', 'Mystery & Suspense', 'Time Travel', 'Fairy Tales', 'Alternate History', 'Cyberpunk', 'Genre Fiction', 'Paranormal', 'Dragons & Mythical Creatures', 'Sagas', 'Science Fiction', 'Spies & Politics', 'Short Stories', 'Scary Stories', 'Ghosts', 'International Mystery & Crime', 'Biographical Fiction', 'Holidays & Celebrations', 'Crime Thrillers', 'Espionage', 'Aliens', 'Hard Science Fiction', 'Mystery, Thriller & Suspense', 'Traditional Detectives', 'American Civil War', 'Romance', 'Psychological', 'Growing Up & Facts of Life', 'Fantasy & Magic', 'Dark Humor', 'Space Opera', 'War & Military', 'Magical Realism', 'Crime Fiction', 'Technothrillers', 'Metaphysical & Visionary', 'Noir', 'Domestic Thrillers', 'Post-Apocalyptic', 'Action & Adventure'}),
}

# Tags that represent Sci-Fi, Fantasy, LitRPG or related subgenres
SCIFI_OR_FANTASY_TAGS = {
    "Science Fiction",
    "Fantasy",
    "Science Fiction & Fantasy",
} | {
    sub for sub, prim in SUBGENRE_TO_GENRE.items()
    if prim in {"Science Fiction", "Fantasy", "LitRPG", "Light Novel"}
}

LITRPG_REGEX = re.compile(r'\b(lit-?rpgs?|lit\s+rpgs?)\b', re.IGNORECASE)

def is_nonfiction_book(tags: Set[str], genres: Set[str] = None) -> bool:
    all_tags = set(tags)
    if genres:
        all_tags.update(genres)

    fiction_markers = (
        PRIMARY_GENRES["Fiction"]
        | communities.get("Fiction", frozenset())
        | {"Fiction", "Science Fiction & Fantasy", "Juvenile Fiction", "Young Adult Fiction"}
    )
    if all_tags & fiction_markers:
        return False

    nonfiction_markers = (
        PRIMARY_GENRES["Nonfiction"]
        | communities.get("Nonfiction", frozenset())
        | {"Nonfiction", "Juvenile Nonfiction"}
    )
    return bool(all_tags & nonfiction_markers)

def is_scifi_or_fantasy_book(tags: Set[str], genres: Set[str] = None) -> bool:
    all_tags = set(tags)
    if genres:
        all_tags.update(genres)
    return bool(all_tags & SCIFI_OR_FANTASY_TAGS)

def should_add_litrpg(tags: Set[str], genres: Set[str] = None, subtitle: str = "", description: str = "", title: str = "") -> bool:
    texts_to_check = []
    if title:
        texts_to_check.append(title)
    if subtitle and subtitle != "null":
        texts_to_check.append(subtitle)

    for text in texts_to_check:
        if LITRPG_REGEX.search(text):
            if not is_nonfiction_book(tags, genres):
                return True

    if description and isinstance(description, str) and LITRPG_REGEX.search(description):
        if is_scifi_or_fantasy_book(tags, genres):
            return True

    return False

def expand_tagset(tags: set[str]):
    # Simple "respellings" of tags - then update to replace with canonical forms.
    new = set(normalize_tag(tag) for tag in tags if tag and tag.strip())
    tags.clear()
    tags.update(new)

    # Tags implied by the presence of other tags
    implied = set()
    for tag in tags:
        if tag in augment_tags:
            implied.update(augment_tags[tag])
    tags.update(implied)

    for community, members in communities.items():
        if tags & members:
            tags.add(community)
    total = sorted(communities.keys())
    if len(tags.intersection(total)) > 1:
        # Join the tags pairwise to show the book somehow belongs to both communities.
        for i in range(len(total)):
            for j in range(i+1, len(total)):
                canonicalName = total[i] + "Mixed" + total[j]
                most = communities[total[i]] & tags
                least = communities[total[j]] & tags
                if len(most) < len(least):
                    most, least = least, most
                    j,i = i,j
                if len(least) == 0:
                    tags.difference_update({total[j], canonicalName})
                    continue
                if len(least) == 1 and len(most) > len(least):
                    tags.difference_update({total[j], canonicalName})
                    continue
                tags.add(canonicalName)

def pick_generes_given_tags(tag_set: Set[str]) -> List[str]:
    all_primaries = PRIMARY_GENRES["Fiction"] | PRIMARY_GENRES["Nonfiction"]
    # 1. Any direct primary genres present
    genres = set(tag_set & all_primaries)
    
    # 2. Any subgenres that map to a primary genre
    for tag in tag_set:
        if tag in SUBGENRE_TO_GENRE:
            genres.add(SUBGENRE_TO_GENRE[tag])
            
    # 3. Strictly strip any umbrella tags
    genres.difference_update(UMBRELLA_TAGS)
    
    return sorted(genres)

def get_updated_tags(genres, tags, subtitle="", description="", title="") -> tuple[list, list]:
    ts = set(tags or []) | set(genres or [])
    if not ts and not subtitle and not description and not title:
        return [], []
    expand_tagset(ts)

    if should_add_litrpg(ts, genres=set(genres or []), subtitle=subtitle, description=description, title=title):
        ts.add("LitRPG")
        expand_tagset(ts)

    final_genres = pick_generes_given_tags(ts)
    if final_genres:
        ts.discard("NeedsGenreTriage")
    return final_genres, sorted(ts)

def get_mp3_duration(filelike) -> int:
    """Returns the duration of an MP3 file in seconds."""
    mp3 = MP3(filelike)
    length = int(mp3.info.length)
    if mp3.info.sketchy:  # type: ignore[attr-defined]
        raise ValueError("Corrupted MP3 file")
    return length

def get_total_duration(directory) -> int:
    """Calculates the total duration of all MP3 files in a directory."""
    total_duration = 0
    for filename in os.listdir(directory):
        if filename.endswith(".mp3"):
            filepath = os.path.join(directory, filename)
            total_duration += get_mp3_duration(filepath)
    return int(total_duration)

def to_seconds(hms: str) -> int:
    parts = list(map(int, hms.split(":")))
    return sum(x * 60**i for i, x in enumerate(reversed(parts)))

def to_hms(seconds: int) -> str:
    seconds = int(seconds)
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    seconds = seconds % 60
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

def convert_odm_to_abs_chapters(chs: list[tuple[str, str, str]]) -> list[dict]:
    chapters = []
    for i, ch in enumerate(chs):
        title, start, end = ch
        if not title:
            title = ""
        chapters.append({"id": i, "title": title, "start": to_seconds(start), "end": to_seconds(end)})
    return chapters

def create_metadata_from_scratch(
    output_path: pathlib.Path,
    chapters: list[dict] | None = None,
    title: str | None = None,
    author: str | None = None,
):
    output_data = {
        "title": title or "",
        "authors": [author] if author else [],
        "narrators": [],
        "series": [],
        "genres": [],
        "tags": ["Autoloaded", "OdmpyNG"],
        "chapters": chapters or [],
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output_data, f, indent=2, ensure_ascii=False)

def build_libby_metadata(
    input_data: dict,
    chapters_path: pathlib.Path | str | None = None,
    chapters: list[dict] | None = None,
    mark_autoloaded=("Autoloaded", "OdmpyNG"),
    title: str | None = None,
    author: str | None = None,
) -> dict:
    """Build ABS metadata dict from OverDrive/Libby info data and optional chapters."""
    if chapters is None and chapters_path is not None:
        cp = pathlib.Path(chapters_path)
        if cp.exists():
            with open(cp, encoding="utf-8") as f:
                chapters = convert_odm_to_abs_chapters(json.load(f))

    output_data = abs_from_pylibby(input_data, list(mark_autoloaded) if mark_autoloaded else [])
    if chapters:
        output_data["chapters"] = chapters
    if not output_data.get("title") and title:
        output_data["title"] = title
    if not output_data.get("authors") and author:
        output_data["authors"] = [author]
    return output_data

def convert_odm_with_info(
    filename: pathlib.Path,
    chapters: list[dict] | None = None,
    output_path: pathlib.Path | None = None,
    title=None,
    author=None,
):
    filename = pathlib.Path(filename)
    dir_path = filename.parent
    ofilename = output_path if output_path is not None else dir_path / "metadata.json"

    with open(filename, "r", encoding="utf-8") as file:
        input_data = json.load(file)

    output_data = build_libby_metadata(
        input_data,
        chapters_path=dir_path / "chapters.json",
        chapters=chapters,
        title=title,
        author=author,
    )

    with open(ofilename, "w", encoding="utf-8") as f:
        json.dump(output_data, f, indent=2, ensure_ascii=False)

def convert_odm_to_abs(
    filename: pathlib.Path | None,
    chapters: list[dict] | None = None,
    output_path: pathlib.Path | None = None,
    title=None,
    author=None,
):
    if filename is None:
        if output_path is None:
            raise ValueError("output_path is required when filename is None")
        create_metadata_from_scratch(output_path, chapters, title, author)
    else:
        convert_odm_with_info(filename, chapters, output_path, title, author)

def fetch_overdrive_metadata(media_id: str, timeout: int = 15) -> dict | None:
    """Fetch metadata for an OverDrive/Libby media ID from the Thunder API."""
    if not media_id:
        return None
    import requests
    try:
        response = requests.get(
            f"https://thunder.api.overdrive.com/v2/media/{media_id}",
            timeout=timeout,
        )
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, dict) and data.get("id"):
                return data
    except requests.RequestException:
        pass
    return None

def abs_from_source(data: dict, source_type: str = "auto", **kwargs) -> dict:
    """Convert metadata dict from a supported source ('audible', 'libby', 'librisync', 'soundbooth', or 'auto') to ABS format."""
    if source_type == "auto":
        if "category_ladders" in data or "publisher_summary" in data or "publication_datetime" in data:
            source_type = "audible"
        elif "librisync_id" in data:
            source_type = "librisync"
        elif is_soundbooth_metadata(data):
            source_type = "soundbooth"
        else:
            source_type = "libby"
    if source_type == "audible":
        return abs_from_libation(
            data,
            canonical_asin=kwargs.get("canonical_asin"),
            isbn=kwargs.get("isbn"),
        )
    if source_type == "libby":
        mark_autoloaded = kwargs.get("mark_autoloaded", ["Misordered"])
        return abs_from_pylibby(data, mark_autoloaded=mark_autoloaded)
    if source_type == "librisync":
        return abs_from_librisync(data)
    if source_type == "soundbooth":
        return abs_from_soundbooth(data)
    raise ValueError(f"Unsupported source_type: {source_type}")


def is_soundbooth_metadata(data: dict) -> bool:
    """Return True if data looks like a Soundbooth Theater metadata.json payload."""
    book = data.get("book")
    if not isinstance(book, dict) or not str(book.get("id", "")).strip():
        return False
    site_page = str(book.get("sitePage", ""))
    cover = str(book.get("cover", ""))
    return (
        "soundbooth.app" in site_page
        or "sbt-assets." in cover
        or isinstance(data.get("streamUrls"), dict)
    )


def abs_from_soundbooth(data: dict) -> dict:
    """Convert Soundbooth Theater metadata.json dict into Audiobookshelf metadata format."""
    book = data.get("book") or {}
    title_raw = (book.get("title") or "").strip()
    colon = "：" if "：" in title_raw else (":" if ":" in title_raw else None)
    if colon:
        title_main = title_raw.partition(colon)[0].strip()
        subtitle_raw = title_raw.partition(colon)[2].strip()
    else:
        title_main = title_raw
        subtitle_raw = ""

    genres, extra_tags = get_updated_tags(
        genres=[],
        tags=set(),
        subtitle=subtitle_raw,
        description="",
        title=title_raw,
    )
    base_tags = ["Autoloaded", "Soundbooth"]
    tags = base_tags + [t for t in extra_tags if t not in set(base_tags)]

    authors = []
    for person in book.get("people") or []:
        name = (person.get("name") or "").strip() if isinstance(person, dict) else ""
        if name:
            authors.append(name)

    series_name = (book.get("series") or "").strip()
    series = [series_name] if series_name else []

    chapters = []
    pos = 0
    for idx, ch in enumerate(data.get("chapters") or []):
        if not isinstance(ch, dict):
            continue
        dur = int(ch.get("duration") or 0)
        ch_title = (ch.get("name") or "").strip()
        chapters.append({"id": idx, "title": ch_title, "start": pos, "end": pos + dur})
        pos += dur

    output_data = {
        "genres": genres,
        "tags": tags,
        "series": series,
        "title": title_main,
        "subtitle": subtitle_raw,
        "authors": authors,
        "narrators": [],
        "language": "English",
    }
    if chapters:
        output_data["chapters"] = chapters
    return output_data


_OPF_NS = "http://www.idpf.org/2007/opf"
_LIBRISYNC_LANG_MAP = {
    "en": "English",
    "eng": "English",
}


_LIBRISYNC_SOURCE_TAGS = {
    "audible": "Librisync Audible",
    "audiobooksdotcom": "Librisync Audiobooks.com",
    "chirp": "Librisync Chirp",
    "librivox": "Librisync LibriVox",
    "librofm": "Librisync Libro.fm",
    "librisync": "Librisync Server",
}


def librisync_source_tag(
    librisync_id: str | None = None,
    librisync_source: str | None = None,
    dc_tags: list[str] | None = None,
) -> str:
    """Return the deeper source tag for a LibriSync book."""
    src = (librisync_source or "").strip().lower()
    if src in _LIBRISYNC_SOURCE_TAGS:
        return _LIBRISYNC_SOURCE_TAGS[src]
    if src and dc_tags:
        first_tag = (dc_tags[0] or "").strip()
        if first_tag:
            return f"Librisync {first_tag}"

    ident = (librisync_id or "").strip().lower()
    if ident.startswith("chirp_"):
        return "Librisync Chirp"
    if ident.startswith("audiobooksdotcom_"):
        return "Librisync Audiobooks.com"
    return "Librisync Other"


def parse_librisync_opf(opf_source: str | pathlib.Path) -> dict:
    """Parse a LibriSync metadata.opf file path or XML string into a normalized dict."""
    if isinstance(opf_source, str) and opf_source.lstrip().startswith("<"):
        root = ET.fromstring(opf_source)
    else:
        root = ET.parse(opf_source).getroot()

    title = ""
    authors: list[str] = []
    narrators: list[str] = []
    fallback_creators: list[str] = []
    publisher = ""
    date = ""
    language = ""
    description = ""
    subjects: list[str] = []
    dc_tags: list[str] = []
    librisync_id = ""
    librisync_source = ""
    isbn = ""
    asin = ""
    series = ""
    series_index = ""

    role_attr = f"{{{_OPF_NS}}}role"
    scheme_attr = f"{{{_OPF_NS}}}scheme"

    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        text = (elem.text or "").strip()

        if tag == "title" and not title:
            title = text
        elif tag == "creator" and text:
            role = (elem.attrib.get(role_attr) or elem.attrib.get("role") or "").strip().lower()
            if role == "aut":
                authors.append(text)
            elif role == "nrt":
                narrators.append(text)
            else:
                fallback_creators.append(text)
        elif tag == "publisher" and not publisher:
            publisher = text
        elif tag == "date" and not date:
            date = text
        elif tag == "language" and not language:
            language = text
        elif tag == "description" and not description:
            description = text
        elif tag == "subject" and text:
            subjects.append(text)
        elif tag == "tag" and text:
            dc_tags.append(text)
        elif tag == "identifier" and text:
            scheme = (elem.attrib.get(scheme_attr) or elem.attrib.get("scheme") or "").strip().lower()
            if scheme == "librisync" and not librisync_id:
                librisync_id = text
            elif scheme == "isbn" and not isbn:
                isbn = text
            elif scheme == "asin" and not asin:
                asin = text
        elif tag == "meta":
            name = elem.attrib.get("name", "").strip().lower()
            content = elem.attrib.get("content", "").strip()
            if name == "librisync:id" and content:
                librisync_id = content
            elif name == "librisync:source" and content and not librisync_source:
                librisync_source = content
            elif name == "calibre:series" and content and not series:
                series = content
            elif name == "calibre:series_index" and content and not series_index:
                series_index = content

    if not authors and fallback_creators:
        authors = fallback_creators

    return {
        "title": title,
        "authors": authors,
        "narrators": narrators,
        "publisher": publisher,
        "date": date,
        "language": language,
        "description": description,
        "subjects": subjects,
        "dc_tags": dc_tags,
        "librisync_id": librisync_id,
        "librisync_source": librisync_source,
        "isbn": isbn,
        "asin": asin,
        "series": series,
        "series_index": series_index,
    }


def abs_from_librisync(opf_source: str | pathlib.Path | dict) -> dict:
    """Convert a LibriSync metadata.opf file, XML string, or parsed dict to ABS metadata format."""
    parsed = opf_source if isinstance(opf_source, dict) else parse_librisync_opf(opf_source)

    title_raw = parsed.get("title", "")
    colon = "：" if "：" in title_raw else (":" if ":" in title_raw else None)
    if colon:
        title_main = title_raw.partition(colon)[0].strip()
        subtitle_raw = title_raw.partition(colon)[2].strip()
    else:
        title_main = title_raw
        subtitle_raw = ""

    description_raw = parsed.get("description", "")
    raw_tags = set(parsed.get("subjects", []))

    genres, extra_tags = get_updated_tags(
        genres=[],
        tags=raw_tags,
        subtitle=subtitle_raw,
        description=description_raw,
        title=title_raw,
    )

    sub_tag = librisync_source_tag(
        librisync_id=parsed.get("librisync_id"),
        librisync_source=parsed.get("librisync_source"),
        dc_tags=parsed.get("dc_tags"),
    )
    base_tags = ["Autoloaded", "Librisync", sub_tag]
    tags = base_tags + [t for t in extra_tags if t not in set(base_tags)]

    orders = []
    series_name = parsed.get("series", "")
    series_index = parsed.get("series_index", "")
    if series_name:
        if series_index:
            orders.append(f"{series_name} #{series_index}")
        else:
            orders.append(series_name)

    lang_raw = parsed.get("language", "").strip()
    if not lang_raw:
        lang = "English"
    else:
        lang = _LIBRISYNC_LANG_MAP.get(lang_raw.lower(), lang_raw.title())

    date_raw = parsed.get("date", "").strip()
    published_year = date_raw.split("-")[0] if date_raw else ""
    book_isbn = parsed.get("isbn", "").strip() or None
    book_asin = parsed.get("asin", "").strip() or None

    output_data = {
        "genres": genres,
        "tags": tags,
        "series": orders,
        "title": title_main,
        "subtitle": subtitle_raw,
        "authors": list(parsed.get("authors", [])),
        "narrators": list(parsed.get("narrators", [])),
        "publishedYear": published_year,
        "publisher": parsed.get("publisher", ""),
        "description": description_raw,
        "isbn": str(book_isbn) if book_isbn else None,
        "language": lang,
    }
    if book_asin:
        output_data["asin"] = book_asin
    return output_data

def main():
    if len(sys.argv) < 2:
        print("Usage: python convert_metadata.py <filename>")
        sys.exit(1)

    filename = pathlib.Path(sys.argv[1])

    with open(filename, "r", encoding="utf-8") as file:
        data = json.load(file)

    if isinstance(data, list):
        # ODM chapters file: update chapters in sibling metadata.json
        dir_path = filename.parent
        abs_meta = dir_path / "metadata.json"
        with open(abs_meta, "r", encoding="utf-8") as f:
            abs_data = json.load(f)
            abs_data["chapters"] = convert_odm_to_abs_chapters(data)

        if abs_meta.exists():
            shutil.move(abs_meta, abs_meta.with_suffix(".bak"))
        with atomicwrites.atomic_write(abs_meta, overwrite=True) as f:
            json.dump(abs_data, f, indent=2)
        if filename.exists():
            shutil.move(filename, filename.with_suffix(".bak"))
    else:
        output_data = abs_from_pylibby(data)
        print(json.dumps(output_data, indent=2))

if __name__ == "__main__":
    main()
