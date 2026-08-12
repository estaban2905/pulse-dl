"""Capa 0: aprovechar la metadata que la fuente ya entrega. Sin red."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse_dl.metadata import artist_from, from_source_info, thumbnail_from, year_from

# Forma que devuelve yt-dlp para una URL de YouTube Music: los campos musicales
# vienen resueltos y no hay nada que deducir del título.
MUSIC = {
    "id": "abc12345678",
    "title": "No Surprises (Official Music Video)",
    "track": "No Surprises",
    "artists": ["Radiohead"],
    "album": "OK Computer",
    "release_year": 1997,
    "uploader": "Radiohead",
    "webpage_url": "https://music.youtube.com/watch?v=abc12345678",
    "abr": 130.2,
}

# Un vídeo normal: sin campos musicales, todo sale del título.
PLAIN = {
    "id": "def12345678",
    "title": "Tame Impala - The Less I Know The Better (Audio)",
    "uploader": "TameImpalaVEVO",
    "webpage_url": "https://www.youtube.com/watch?v=def12345678",
}

# Caso intermedio: hay artista pero no pista.
PARTIAL = {
    "id": "ghi12345678",
    "title": "Something About Us",
    "artist": "Daft Punk, Thomas Bangalter",
    "release_date": "20010312",
    "uploader": "Canal cualquiera",
}


def test_music_metadata_wins_over_the_title() -> None:
    record = from_source_info(MUSIC, MUSIC["webpage_url"])
    assert record.title == "No Surprises", "no debe deducirse del título del vídeo"
    assert record.artist == "Radiohead"
    assert record.album == "OK Computer"
    assert record.year == 1997
    assert not record.needs_review, "con álbum y año no queda nada que revisar"


def test_music_metadata_leaves_no_missing_fields() -> None:
    record = from_source_info(MUSIC, MUSIC["webpage_url"])
    assert record.missing_fields() == ["duración"], record.missing_fields()
    assert record.is_exportable() is False  # falta la duración, que da ffprobe


def test_plain_video_falls_back_to_parsing_the_title() -> None:
    record = from_source_info(PLAIN, PLAIN["webpage_url"])
    assert record.artist == "Tame Impala"
    assert record.title == "The Less I Know The Better"
    assert record.album is None
    assert record.needs_review, "sin álbum ni año hay que revisar"


def test_partial_metadata_is_combined() -> None:
    record = from_source_info(PARTIAL, "https://x")
    assert record.artist == "Daft Punk", "debe quedarse con el primer artista"
    assert record.title == "Something About Us"
    assert record.year == 2001, "el año sale de release_date"


def test_artist_accepts_both_shapes() -> None:
    assert artist_from({"artists": ["A", "B"]}) == "A"
    assert artist_from({"artist": "A, B"}) == "A"
    assert artist_from({"artist": "  "}) is None
    assert artist_from({}) is None


def test_year_accepts_both_shapes_and_rejects_nonsense() -> None:
    assert year_from({"release_year": 1997}) == 1997
    assert year_from({"release_year": "1997"}) == 1997
    assert year_from({"release_date": "19970521"}) == 1997
    assert year_from({"release_date": "no es una fecha"}) is None
    assert year_from({"release_year": None, "release_date": "0001"}) is None
    assert year_from({}) is None


def test_best_thumbnail_is_chosen_by_area() -> None:
    info = {"thumbnails": [
        {"url": "chica", "width": 120, "height": 90},
        {"url": "grande", "width": 1280, "height": 720},
        {"url": "sin medidas"},
    ]}
    assert thumbnail_from(info) == "grande"
    assert thumbnail_from({"thumbnail": "unica"}) == "unica"
    assert thumbnail_from({}) is None


def test_source_bitrate_is_recorded_for_auditing() -> None:
    record = from_source_info(MUSIC, MUSIC["webpage_url"])
    assert record.source_bitrate == 130, "hay que poder auditar la calidad de origen"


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
        except Exception as error:  # noqa: BLE001
            failures += 1
            print(f"ERROR  {name}\n       {type(error).__name__}: {error}")
        else:
            print(f"ok     {name}")
    print("\nTodo verde." if not failures else f"\n{failures} prueba(s) fallando.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(_run())
