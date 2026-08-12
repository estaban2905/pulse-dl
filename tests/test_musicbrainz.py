"""Capa 1: la lógica de elección de lanzamiento. Sin red.

La parte HTTP no se prueba aquí; lo que importa —y lo que puede equivocarse en
silencio— es cuál de los quince lanzamientos candidatos acaba en el catálogo.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse_dl.musicbrainz import _escape, _year_of, choose_release, match_from


def _release(title, primary, *, secondary=None, date=None, rid="r1", gid="g1"):
    return {
        "id": rid,
        "title": title,
        "date": date,
        "release-group": {
            "id": gid,
            "title": title,
            "primary-type": primary,
            "secondary-types": secondary or [],
            "first-release-date": date,
        },
    }


def _recording(score, releases, title="No Surprises", artist="Radiohead"):
    return {
        "score": score,
        "title": title,
        "artist-credit": [{"artist": {"name": artist}}],
        "releases": releases,
    }


def test_studio_album_beats_compilation_and_live() -> None:
    recordings = [_recording(100, [
        _release("Grandes éxitos", "Album", secondary=["Compilation"], date="2008"),
        _release("En directo en Wembley", "Album", secondary=["Live"], date="2012"),
        _release("OK Computer", "Album", date="1997", rid="r3", gid="g3"),
    ])]
    _, release = choose_release(recordings)
    assert release["title"] == "OK Computer"


def test_album_beats_single() -> None:
    recordings = [_recording(100, [
        _release("No Surprises", "Single", date="1998"),
        _release("OK Computer", "Album", date="1997", rid="r2", gid="g2"),
    ])]
    _, release = choose_release(recordings)
    assert release["title"] == "OK Computer"


def test_earliest_edition_wins_over_reissue() -> None:
    """Una reedición de 2017 no debe desplazar al original de 1997."""
    recordings = [_recording(100, [
        _release("OK Computer OKNOTOK", "Album", date="2017", rid="r1", gid="g1"),
        _release("OK Computer", "Album", date="1997", rid="r2", gid="g2"),
    ])]
    _, release = choose_release(recordings)
    assert release["date"] == "1997"


def test_higher_scoring_recording_is_preferred() -> None:
    recordings = [
        _recording(40, [_release("Disco flojo", "Album", date="1997")]),
        _recording(100, [_release("Disco bueno", "Album", date="1997", rid="r2", gid="g2")]),
    ]
    _, release = choose_release(recordings)
    assert release["title"] == "Disco bueno"


def test_various_artists_compilation_is_rejected() -> None:
    """Regresión: «No Surprises» elegía «OK MTV», un sampler de varios artistas.

    El sampler no lleva etiqueta de recopilatorio; lo que lo delata es que el
    disco se acredita a otro nombre distinto al de la grabación.
    """
    sampler = _release("OK MTV", "Album", date="1997", rid="r1", gid="g1")
    sampler["artist-credit"] = [{"artist": {"name": "Various Artists"}}]
    album = _release("OK Computer", "Album", date="1997", rid="r2", gid="g2")
    album["artist-credit"] = [{"artist": {"name": "Radiohead"}}]

    _, release = choose_release([_recording(100, [sampler, album])])
    assert release["title"] == "OK Computer"


def test_promos_and_bootlegs_lose_to_the_official_edition() -> None:
    promo = _release("Edición promocional", "Album", date="1997", rid="r1", gid="g1")
    promo["status"] = "Promotion"
    oficial = _release("OK Computer", "Album", date="1997", rid="r2", gid="g2")
    oficial["status"] = "Official"

    _, release = choose_release([_recording(100, [promo, oficial])])
    assert release["title"] == "OK Computer"


def test_artist_comparison_ignores_case_and_accents() -> None:
    disco = _release("Un disco", "Album", date="2000")
    disco["artist-credit"] = [{"artist": {"name": "BJÖRK"}}]
    recording = _recording(100, [disco], artist="Björk")
    # Mismo artista escrito distinto: no debe penalizarse.
    _, release = choose_release([recording])
    assert release["title"] == "Un disco"


def test_no_candidates_returns_none() -> None:
    assert choose_release([]) is None
    assert choose_release([_recording(100, [])]) is None


def test_match_extracts_the_fields_pulse_needs() -> None:
    recordings = [_recording(95, [_release("OK Computer", "Album", date="1997-05-21")])]
    match = match_from(*choose_release(recordings))
    assert match.artist == "Radiohead"
    assert match.title == "No Surprises"
    assert match.album == "OK Computer"
    assert match.year == 1997
    assert match.release_group_id == "g1"


def test_reissue_date_does_not_become_the_album_year() -> None:
    """Regresión: «OK Computer» salía como 2009, la fecha de una reedición."""
    reedicion = _release("OK Computer", "Album", date="2009", rid="r1", gid="g1")
    original = _release("OK Computer", "Album", date="1997", rid="r2", gid="g1")
    recordings = [_recording(100, [reedicion]), _recording(90, [original])]

    recording, release = choose_release(recordings)
    match = match_from(recording, release, all_recordings=recordings)
    assert match.year == 1997, "el año del disco es el de su edición más temprana"


def test_earliest_year_only_looks_at_the_same_group() -> None:
    from pulse_dl.musicbrainz import earliest_year_of_group

    recordings = [_recording(100, [
        _release("Otro disco", "Album", date="1980", rid="r1", gid="otro"),
        _release("El nuestro", "Album", date="1997", rid="r2", gid="g1"),
    ])]
    assert earliest_year_of_group(recordings, "g1") == 1997
    assert earliest_year_of_group(recordings, None) is None


def test_years_are_parsed_and_bounded() -> None:
    assert _year_of("1997-05-21") == 1997
    assert _year_of("1997") == 1997
    assert _year_of(None) is None
    assert _year_of("no es fecha") is None
    assert _year_of("0001") is None


def test_lucene_special_characters_are_escaped() -> None:
    """Un título con comillas o dos puntos rompería la consulta sin escapar."""
    for char in '+-!(){}[]^"~*?:\\/':
        assert "\\" + char in _escape(f"a{char}b"), char
    assert _escape("AC/DC") == "AC\\/DC"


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
