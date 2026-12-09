"""The 66 books of the Protestant canon: USFM code, German name, short
name and every spelling the operator may type.

Names and abbreviations follow the Lutherbibel / Loccumer Richtlinien
(Joh, Röm, 1. Kor, Offb ...), plus Elberfelder / Einheitsübersetzung
spellings (Ijob, Kohelet, Ezechiel, Zefanja ...) and Latin names (Genesis,
Exodus ...). A reference is matched after normalize(): lower case, umlauts
spelt out, no dots or spaces, a leading Roman numeral as a digit
("I. Kor" = "1kor").
"""

from __future__ import annotations

import re
from typing import Dict, List, NamedTuple, Optional, Tuple


class Book(NamedTuple):
    code: str        # USFM book code, also the key in a translation file
    name: str        # how it is shown: "Johannes", "1. Korinther"
    short: str       # Loccumer abbreviation: "Joh", "1. Kor"
    aliases: Tuple[str, ...]


def _numbered(number: int, names: Tuple[str, ...]) -> Tuple[str, ...]:
    return tuple(f"{number}{name}" for name in names)


# (code, name, short, more spellings); numbered books get "1. ", "1" and "I." forms through normalize().
_BOOKS = [
    ("GEN", "1. Mose", "1. Mose", ("1mo", "1mos", "1mose", "genesis", "gen", "gn")),
    ("EXO", "2. Mose", "2. Mose", ("2mo", "2mos", "2mose", "exodus", "ex", "exo")),
    ("LEV", "3. Mose", "3. Mose", ("3mo", "3mos", "3mose", "levitikus", "leviticus", "lev")),
    ("NUM", "4. Mose", "4. Mose", ("4mo", "4mos", "4mose", "numeri", "num")),
    ("DEU", "5. Mose", "5. Mose", ("5mo", "5mos", "5mose", "deuteronomium", "dtn", "deut", "dt")),
    ("JOS", "Josua", "Jos", ("josua", "jos")),
    ("JDG", "Richter", "Ri", ("richter", "ri", "richt")),
    ("RUT", "Rut", "Rut", ("rut", "ruth", "rt")),
    ("1SA", "1. Samuel", "1. Sam", _numbered(1, ("samuel", "sam", "sa"))),
    ("2SA", "2. Samuel", "2. Sam", _numbered(2, ("samuel", "sam", "sa"))),
    ("1KI", "1. Könige", "1. Kön", _numbered(1, ("koenige", "koen", "kon", "kge", "kg"))),
    ("2KI", "2. Könige", "2. Kön", _numbered(2, ("koenige", "koen", "kon", "kge", "kg"))),
    ("1CH", "1. Chronik", "1. Chr", _numbered(1, ("chronik", "chr", "chron"))),
    ("2CH", "2. Chronik", "2. Chr", _numbered(2, ("chronik", "chr", "chron"))),
    ("EZR", "Esra", "Esr", ("esra", "esr")),
    ("NEH", "Nehemia", "Neh", ("nehemia", "neh")),
    ("EST", "Ester", "Est", ("ester", "esther", "est")),
    ("JOB", "Hiob", "Hi", ("hiob", "hi", "ijob", "ijb", "job")),
    ("PSA", "Psalm", "Ps", ("psalm", "psalmen", "ps", "psa")),
    ("PRO", "Sprüche", "Spr", ("sprueche", "spr", "sprichwoerter", "sprichw")),
    ("ECC", "Prediger", "Pred", ("prediger", "pred", "kohelet", "koh", "ekklesiastes")),
    ("SNG", "Hoheslied", "Hld", ("hoheslied", "hohelied", "hld", "hl")),
    ("ISA", "Jesaja", "Jes", ("jesaja", "jes")),
    ("JER", "Jeremia", "Jer", ("jeremia", "jer")),
    ("LAM", "Klagelieder", "Klgl", ("klagelieder", "klgl", "klg")),
    ("EZK", "Hesekiel", "Hes", ("hesekiel", "hes", "ezechiel", "ez")),
    ("DAN", "Daniel", "Dan", ("daniel", "dan", "dn")),
    ("HOS", "Hosea", "Hos", ("hosea", "hos")),
    ("JOL", "Joel", "Joel", ("joel",)),
    ("AMO", "Amos", "Am", ("amos", "am")),
    ("OBA", "Obadja", "Obd", ("obadja", "obd", "obad", "ob")),
    ("JON", "Jona", "Jona", ("jona", "jon")),
    ("MIC", "Micha", "Mi", ("micha", "mi", "mich")),
    ("NAM", "Nahum", "Nah", ("nahum", "nah")),
    ("HAB", "Habakuk", "Hab", ("habakuk", "hab")),
    ("ZEP", "Zefanja", "Zef", ("zefanja", "zephanja", "zef", "zeph")),
    ("HAG", "Haggai", "Hag", ("haggai", "hag")),
    ("ZEC", "Sacharja", "Sach", ("sacharja", "sach", "secharja")),
    ("MAL", "Maleachi", "Mal", ("maleachi", "mal")),
    ("MAT", "Matthäus", "Mt", ("matthaeus", "mattaeus", "mt", "matth", "mat")),
    ("MRK", "Markus", "Mk", ("markus", "mk", "mark", "mr")),
    ("LUK", "Lukas", "Lk", ("lukas", "lk", "luk")),
    ("JHN", "Johannes", "Joh", ("johannes", "joh", "jh")),
    ("ACT", "Apostelgeschichte", "Apg", ("apostelgeschichte", "apg", "apostelg")),
    ("ROM", "Römer", "Röm", ("roemer", "roem", "rom")),
    ("1CO", "1. Korinther", "1. Kor", _numbered(1, ("korinther", "kor"))),
    ("2CO", "2. Korinther", "2. Kor", _numbered(2, ("korinther", "kor"))),
    ("GAL", "Galater", "Gal", ("galater", "gal")),
    ("EPH", "Epheser", "Eph", ("epheser", "eph")),
    ("PHP", "Philipper", "Phil", ("philipper", "phil", "php")),
    ("COL", "Kolosser", "Kol", ("kolosser", "kol")),
    ("1TH", "1. Thessalonicher", "1. Thess", _numbered(1, ("thessalonicher", "thess", "thes", "th"))),
    ("2TH", "2. Thessalonicher", "2. Thess", _numbered(2, ("thessalonicher", "thess", "thes", "th"))),
    ("1TI", "1. Timotheus", "1. Tim", _numbered(1, ("timotheus", "tim"))),
    ("2TI", "2. Timotheus", "2. Tim", _numbered(2, ("timotheus", "tim"))),
    ("TIT", "Titus", "Tit", ("titus", "tit")),
    ("PHM", "Philemon", "Phlm", ("philemon", "phlm", "phm")),
    ("HEB", "Hebräer", "Hebr", ("hebraeer", "hebr", "heb")),
    ("JAS", "Jakobus", "Jak", ("jakobus", "jak", "jk")),
    ("1PE", "1. Petrus", "1. Petr", _numbered(1, ("petrus", "petr", "pt", "pe"))),
    ("2PE", "2. Petrus", "2. Petr", _numbered(2, ("petrus", "petr", "pt", "pe"))),
    ("1JN", "1. Johannes", "1. Joh", _numbered(1, ("johannes", "joh", "jh"))),
    ("2JN", "2. Johannes", "2. Joh", _numbered(2, ("johannes", "joh", "jh"))),
    ("3JN", "3. Johannes", "3. Joh", _numbered(3, ("johannes", "joh", "jh"))),
    ("JUD", "Judas", "Jud", ("judas", "jud")),
    ("REV", "Offenbarung", "Offb", ("offenbarung", "offb", "off", "apokalypse", "apk")),
]

BOOKS: List[Book] = [Book(code, name, short, aliases) for code, name, short, aliases in _BOOKS]
BY_CODE: Dict[str, Book] = {book.code: book for book in BOOKS}
ORDER: Dict[str, int] = {book.code: index for index, book in enumerate(BOOKS)}

_ROMAN = {"iii": "3", "ii": "2", "i": "1"}
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "ae", "Ö": "oe", "Ü": "ue"})


def normalize(name: str) -> str:
    """"1. Kor" -> "1kor", "I. Korinther" -> "1korinther", "Röm" -> "roem"."""
    text = name.translate(_UMLAUTS).lower().strip()
    match = re.match(r"^(iii|ii|i)[\s.]+(?=[a-z])", text)
    if match:
        text = _ROMAN[match.group(1)] + text[match.end():]
    return re.sub(r"[\s.]+", "", text)


_ALIASES: Dict[str, str] = {}
for _book in BOOKS:
    for _alias in (_book.name, _book.short, *_book.aliases):
        _ALIASES.setdefault(normalize(_alias), _book.code)


class BookMatch(NamedTuple):
    book: Optional[Book]
    candidates: Tuple[Book, ...]   # several when the name is ambiguous


def find_book(name: str) -> BookMatch:
    """The book a typed name means: an exact spelling, else the one book
    whose spellings start with it ("Phili" -> Philipper). Ambiguous
    ("Jo": Josua, Joel, Jona, Johannes) -> no book, the candidates."""
    key = normalize(name)
    if not key:
        return BookMatch(None, ())
    code = _ALIASES.get(key)
    if code is not None:
        return BookMatch(BY_CODE[code], ())
    codes = sorted({code for alias, code in _ALIASES.items() if alias.startswith(key)}, key=ORDER.get)
    if len(codes) == 1:
        return BookMatch(BY_CODE[codes[0]], ())
    return BookMatch(None, tuple(BY_CODE[code] for code in codes))


# The book picker of the Bibel panel (BibleShow-like): genre (its colour)
# and testament of each book, in canon order; the last code of each genre.
GENRES = (
    ("law", "Gesetz", "DEU"),
    ("history", "Geschichte", "EST"),
    ("poetry", "Poesie", "SNG"),
    ("major-prophets", "Große Propheten", "DAN"),
    ("minor-prophets", "Kleine Propheten", "MAL"),
    ("gospels", "Evangelien", "JHN"),
    ("acts", "Apostelgeschichte", "ACT"),
    ("paul", "Paulusbriefe", "PHM"),
    ("general-letters", "Allgemeine Briefe", "JUD"),
    ("revelation", "Offenbarung", "REV"),
)
NEW_TESTAMENT_FROM = "MAT"


def genre_of(code: str) -> str:
    index = ORDER[code]
    return next(key for key, _name, last in GENRES if index <= ORDER[last])


def testament_of(code: str) -> str:
    return "nt" if ORDER[code] >= ORDER[NEW_TESTAMENT_FROM] else "at"


def grid_label(book: Book) -> str:
    """The short name on a picker key: Luther's abbreviation without the
    space ("1. Kor" -> "1Kor", "1. Mose" -> "1Mo")."""
    return re.sub(r"^(\d)\.\s*", r"\1", book.short).replace("Mose", "Mo")
