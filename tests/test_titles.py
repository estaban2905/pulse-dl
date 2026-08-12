"""Casos tomados de los MP3 ya descargados a mano en el escritorio."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse_dl.titles import clean_title, parse_title, safe_filename, slugify

# (crudo, artista esperado, título esperado)
REAL_CASES = [
    ("Radiohead - No Surprises", "Radiohead", "No Surprises"),
    ("Bedroom - In my head (Subtitulado  Español  Lyrics).", "Bedroom", "In my head"),
    ("Cigarettes After Sex - Apocalypse (Lyrics)", "Cigarettes After Sex", "Apocalypse"),
    ("Cigarettes After Sex - Cry (Lyrics)", "Cigarettes After Sex", "Cry"),
    ("Keane - Somewhere Only We Know (Official Music Video)", "Keane", "Somewhere Only We Know"),
    ("My Chemical Romance - I Don't Love You [Official Music Video] [HD]",
     "My Chemical Romance", "I Don't Love You"),
    ("Tame Impala - Feels Like We Only Go Backwards (Official Video)",
     "Tame Impala", "Feels Like We Only Go Backwards"),
    ("Tame Impala - The Less I Know The Better (Audio)",
     "Tame Impala", "The Less I Know The Better"),
    ("Tame Impala - Let It Happen (Official Video)", "Tame Impala", "Let It Happen"),
    ("The Strokes - Selfless (Lyrics  Sub. Español)", "The Strokes", "Selfless"),
    ("The Strokes - You Only Live Once  Sub. Español (video oficial)",
     "The Strokes", "You Only Live Once"),
    # El paréntesis SÍ es parte del título: no debe perderse.
    ("Thirty Seconds To Mars - The Kill (Bury Me) (Lyrics)",
     "Thirty Seconds To Mars", "The Kill (Bury Me)"),
]

# Casos donde no hay guion: el artista no es deducible del título.
NO_ARTIST_CASES = [
    ("Daft Punk  Something About Us Sub Español", "Daft Punk Something About Us"),
    ("Jigsaw Falling Into Place", "Jigsaw Falling Into Place"),
]

# Paréntesis con carga semántica que deben conservarse siempre.
MUST_KEEP = [
    ("Artist - Song (Live at Reading)", "Song (Live at Reading)"),
    ("Artist - Song (Remix)", "Song (Remix)"),
    ("Artist - Song (feat. Someone)", "Song (feat. Someone)"),
    ("Artist - Song (Acoustic)", "Song (Acoustic)"),
]


def test_real_filenames_split_artist_and_title() -> None:
    for raw, artist, title in REAL_CASES:
        parsed = parse_title(raw)
        assert parsed.artist == artist, f"{raw!r} -> artista {parsed.artist!r}"
        assert parsed.title == title, f"{raw!r} -> título {parsed.title!r}"
        assert not parsed.needs_review, f"{raw!r} no debería requerir revisión"


def test_titles_without_dash_are_flagged() -> None:
    for raw, expected_title in NO_ARTIST_CASES:
        parsed = parse_title(raw)
        assert parsed.title == expected_title, f"{raw!r} -> {parsed.title!r}"
        assert parsed.needs_review, f"{raw!r} debería requerir revisión"
        assert parsed.artist is None


def test_uploader_fills_in_when_there_is_no_dash() -> None:
    parsed = parse_title("Something About Us", uploader="Daft Punk")
    assert parsed.artist == "Daft Punk"
    assert parsed.needs_review
    assert "canal" in parsed.notes[0]


def test_meaningful_parentheses_survive() -> None:
    for raw, expected in MUST_KEEP:
        assert parse_title(raw).title == expected, f"{raw!r} -> {clean_title(raw)!r}"


def test_slugs_match_the_existing_catalog() -> None:
    assert slugify("Jigsaw Falling Into Place") == "jigsaw-falling-into-place"
    assert slugify("The Less I Know The Better") == "the-less-i-know-the-better"
    assert slugify("How to Disappear Completely") == "how-to-disappear-completely"
    assert slugify("I Don't Love You") == "i-don-t-love-you"
    assert slugify("Somewhere Only We Know") == "somewhere-only-we-know"


def test_filenames_are_safe_on_windows() -> None:
    assert ":" not in safe_filename("AC/DC: Song?")
    assert "/" not in safe_filename("AC/DC: Song?")
    assert safe_filename("  spaced.  ") == "spaced"
    assert safe_filename("CON.mp3").startswith("_")
    assert safe_filename("") == "pista"


def _run() -> int:
    failures = 0
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_") or not callable(fn):
            continue
        try:
            fn()
        except AssertionError as error:
            failures += 1
            print(f"FALLA  {name}\n       {error}")
        else:
            print(f"ok     {name}")
    print("\nTodo verde." if not failures else f"\n{failures} prueba(s) fallando.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(_run())
