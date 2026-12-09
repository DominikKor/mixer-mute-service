"""A small test translation ("test"): a few books with their real chapter
and verse counts, placeholder verses ("Johannes 3,5 Testvers.") and some
real verses of the Lutherbibel 1912 (public domain), so the overlay and
the panel look like the real thing in tests and in tools/run_local_test.py."""

from __future__ import annotations

# Verse counts per chapter (Luther numbering).
COUNTS = {
    "GEN": [31, 25],
    "PSA": [6, 12, 9, 9, 13, 11, 18, 10, 21, 18, 7, 9, 6, 7, 5, 11, 15, 51, 15, 10, 14, 32, 6],
    "JHN": [51, 25, 36, 54, 47, 71, 53, 59, 41, 42, 57, 50, 38, 31, 27, 33, 26, 40, 42, 31, 25],
    "ROM": [32, 29, 31, 25, 21, 23, 25, 39],
    "1CO": [31, 16, 23, 21, 13, 20, 40, 13, 27, 33, 34, 31, 13],
    "1JN": [10, 29, 24, 21, 21],
    "JUD": [25],
}
NAMES = {"GEN": "1. Mose", "PSA": "Psalm", "JHN": "Johannes", "ROM": "Römer", "1CO": "1. Korinther",
         "1JN": "1. Johannes", "JUD": "Judas"}

# Lutherbibel 1912 (public domain).
LUTHER = {
    ("GEN", 1, 1): "Am Anfang schuf Gott Himmel und Erde.",
    ("PSA", 23, 1): "Ein Psalm Davids. Der HERR ist mein Hirte; mir wird nichts mangeln.",
    ("PSA", 23, 2): "Er weidet mich auf einer grünen Aue und führet mich zum frischen Wasser.",
    ("PSA", 23, 3): "Er erquicket meine Seele; er führet mich auf rechter Straße um seines Namens willen.",
    ("PSA", 23, 4): ("Und ob ich schon wanderte im finstern Tal, fürchte ich kein Unglück; denn du bist bei mir, "
                     "dein Stecken und Stab trösten mich."),
    ("PSA", 23, 5): ("Du bereitest vor mir einen Tisch im Angesicht meiner Feinde. Du salbest mein Haupt mit Öl "
                     "und schenkest mir voll ein."),
    ("PSA", 23, 6): ("Gutes und Barmherzigkeit werden mir folgen mein Leben lang, und ich werde bleiben im Hause "
                     "des HERRN immerdar."),
    ("JHN", 1, 1): "Im Anfang war das Wort, und das Wort war bei Gott, und Gott war das Wort.",
    ("JHN", 3, 16): ("Also hat Gott die Welt geliebt, daß er seinen eingebornen Sohn gab, auf daß alle, die an ihn "
                     "glauben, nicht verloren werden, sondern das ewige Leben haben."),
    ("JHN", 3, 17): ("Denn Gott hat seinen Sohn nicht gesandt in die Welt, daß er die Welt richte, sondern daß die "
                     "Welt durch ihn selig werde."),
    ("JHN", 3, 18): ("Wer an ihn glaubt, der wird nicht gerichtet; wer aber nicht glaubt, der ist schon gerichtet; "
                     "denn er glaubt nicht an den Namen des eingebornen Sohnes Gottes."),
    ("ROM", 8, 28): ("Wir wissen aber, daß denen, die Gott lieben, alle Dinge zum Besten dienen, denen, die nach dem "
                     "Vorsatz berufen sind."),
    ("1CO", 13, 4): ("Die Liebe ist langmütig und freundlich, die Liebe eifert nicht, die Liebe treibt nicht "
                     "Mutwillen, sie blähet sich nicht,"),
    ("1CO", 13, 5): ("sie stellet sich nicht ungebärdig, sie suchet nicht das Ihre, sie lässet sich nicht "
                     "erbittern, sie rechnet das Böse nicht zu,"),
    ("1CO", 13, 6): "sie freuet sich nicht der Ungerechtigkeit, sie freuet sich aber der Wahrheit;",
    ("1CO", 13, 7): "sie verträget alles, sie glaubet alles, sie hoffet alles, sie duldet alles.",
    ("1CO", 13, 13): ("Nun aber bleibt Glaube, Hoffnung, Liebe, diese drei; aber die Liebe ist die größte unter "
                      "ihnen."),
}


def books() -> dict:
    return {
        code: [[LUTHER.get((code, c, v), f"{NAMES[code]} {c},{v} Testvers.") for v in range(1, count + 1)]
               for c, count in enumerate(counts, 1)]
        for code, counts in COUNTS.items()
    }


def translation(translation_id: str = "test") -> dict:
    return {"id": translation_id, "name": "Testbibel", "abbreviation": "TEST",
            "license": "Testdaten (Luther 1912: Public Domain)", "source": "tests/bible_fixture.py",
            "books": books()}
