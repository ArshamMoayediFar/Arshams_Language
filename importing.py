"""Read the notebook's Excel vocabulary rows and numbered sentence packs."""

import re
from io import BytesIO
from zipfile import ZipFile

from openpyxl import load_workbook

from renderer import DEFAULT_TAGLINE

ARTICLES = ("der", "die", "das")
MAX_BATCH_ENTRIES = 250
NUMBER = re.compile(r"[0-9]{1,6}(?:\.0+)?")
NUMBER_HEADERS = {"#", "no", "no.", "nr", "nr.", "number", "nummer", "id"}
WORD_HEADERS = {"article", "artikel", "word", "words", "wort", "german", "deutsch", "noun"}
TRANSLATION_HEADERS = {"translation", "übersetzung", "english", "meaning", "definition", "persian"}
SEPARATOR = re.compile(r"\s*\|\s*|\t+|\s*;\s*| {3,}|\s[=–—-]\s")


def cells(row):
    return [str(value).strip() for value in row if value is not None and str(value).strip()]


def read_words(data):
    with ZipFile(BytesIO(data)) as archive:
        if sum(item.file_size for item in archive.infolist()) > 10 * 1024 * 1024:
            raise ValueError("The Excel workbook expands beyond 10 MB.")
    workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            sheet.reset_dimensions()
            rows = (cells(row) for row in sheet.iter_rows(values_only=True))
            first = next((row for row in rows if row), None)
            if first is None:
                continue
            labels = [value.lower().rstrip(":") for value in first]
            header = labels[0] in NUMBER_HEADERS or (
                labels[0] in WORD_HEADERS
                and (len(labels) == 1 or any(label in WORD_HEADERS | TRANSLATION_HEADERS for label in labels[1:]))
            )
            words = [] if header else [first]
            for row in rows:
                if row:
                    words.append(row)
                if len(words) > MAX_BATCH_ENTRIES:
                    raise ValueError(f"Import up to {MAX_BATCH_ENTRIES} vocabulary rows at a time.")
            return words
        return []
    finally:
        workbook.close()


def read_packs(data):
    lines = data.decode("utf-8-sig").strip().splitlines()
    if any(not line.strip() for line in lines):
        packs = re.split(r"\n(?:[^\S\n]*\n)+", "\n".join(lines))
        blocks = [pack.splitlines() for pack in packs]
    else:
        blocks = [lines[index:index + 3] for index in range(0, len(lines), 3)]
    result = []
    for block in blocks:
        sentences = []
        for line in block:
            german, *translation = SEPARATOR.split(line.strip(), maxsplit=1)
            sentences.append({"german": german.strip(), "translation": translation[0].strip() if translation else ""})
        result.append(sentences)
    return result


def import_entries(words_data, sentences_data):
    packs = read_packs(sentences_data)
    entries = []
    for index, row in enumerate(read_words(words_data), start=1):
        number = index
        if NUMBER.fullmatch(row[0]):
            number, row = int(row[0].split(".")[0]), row[1:]
        if not row:
            raise ValueError(f"Vocabulary row {index} is missing a word.")
        first, *rest = row
        head, *tail = first.split(maxsplit=1)
        article = ""
        word = first
        if head.lower() in ARTICLES and (tail or rest):
            article = head.lower()
            word = tail[0] if tail else rest.pop(0)
            word = word[:1].upper() + word[1:]
        if not 1 <= number <= len(packs) or len(packs[number - 1]) != 3:
            raise ValueError(f"Word {number} ({word}) needs a sentence pack with exactly three examples.")
        entries.append({
            "number": number, "article": article, "word": word,
            "translation": rest[0] if rest else "", "tagline": DEFAULT_TAGLINE,
            "examples": packs[number - 1],
        })
    if not entries:
        raise ValueError("The first populated worksheet needs at least one vocabulary row.")
    return entries
