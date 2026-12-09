"""Bible display: our own replacement for BibleShow.

    books.py      the 66 books, German names and abbreviations
    parse.py      "Joh 3,16-18; 1. Kor 13,4-7" -> references
    store.py      translations stored on the service (offline) and their import
    pages.py      a passage in pages for the lower third / full slide
    service.py    settings, the live passage and page, the OBS source in use
    obs_setup.py  the OBS browser source in the camera scenes
    online.py     a web API as fallback (BIBLE_API_URL)
"""

from .errors import BibleError
from .parse import Reference, parse

__all__ = ["BibleError", "Reference", "parse"]
