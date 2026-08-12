"""Verificación sin red: URLs, slugs y ffprobe sobre archivos reales."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse_dl.config import Settings
from pulse_dl.models import TrackRecord, derive_slug
from pulse_dl.probe import probe
from pulse_dl.tools import missing_tools
from pulse_dl.urls import parse_urls

# La biblioteca de trabajo: aquí es donde el motor deja los MP3. Antes estas
# pruebas leían del escritorio, que era donde vivían las descargas hechas a
# mano antes de que existiera `salida/`.
AUDIO = Settings(out_dir=Path(__file__).resolve().parents[1] / "salida").audio_dir


def test_urls_are_classified() -> None:
    result = parse_urls(
        """
        # un comentario
        https://example.com/watch?v=aaa
        https://www.example.com/watch?v=aaa
        https://example.com/watch?v=bbb
        no soy una url
        - https://example.com/watch?v=ccc
        """
    )
    assert len(result.valid) == 3, result.valid
    assert len(result.duplicates) == 1, result.duplicates
    assert len(result.invalid) == 1, result.invalid


def test_truncated_youtube_ids_are_flagged() -> None:
    """El caso real que provocó el fallo: la URL se cortó al copiarla."""
    result = parse_urls(
        "https://www.youtube.com/watch?v=V_Ydoe\n"
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ\n"
        "https://youtu.be/abc\n"
        "https://youtu.be/dQw4w9WgXcQ\n"
        "https://example.com/algo\n"
    )
    # Se encolan todas: el aviso no bloquea.
    assert len(result.valid) == 5
    assert len(result.truncated) == 2, result.truncated
    assert "V_Ydoe" in result.truncated[0]
    assert "abc" in result.truncated[1]
    assert "cortadas" in result.summary


def test_wellformed_youtube_ids_are_not_flagged() -> None:
    for url in (
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://music.youtube.com/watch?v=dQw4w9WgXcQ&list=RD",
        "https://youtu.be/dQw4w9WgXcQ?t=42",
        "https://vimeo.com/12345",
    ):
        assert not parse_urls(url).truncated, url


def test_probe_reads_real_mp3s() -> None:
    if missing_tools():
        print("       (saltada: falta ffprobe)")
        return
    samples = sorted(AUDIO.glob("*.mp3"))[:4]
    assert samples, f"no se encontraron MP3 de muestra en {AUDIO}"
    for sample in samples:
        info = probe(sample)
        assert info.duration > 0, sample.name
        assert info.codec == "mp3", f"{sample.name} -> {info.codec}"
        print(f"       {sample.name[:44]:44} {info.duration:>4}s  {info.bitrate}k")


def test_the_slug_carries_the_artist_in_front() -> None:
    """Sin el artista delante, dos canciones homónimas colisionan.

    En Postgres el slug es único global, así que «Yellow» de Coldplay y la de
    cualquier otro grupo producirían la misma clave: la segunda subida no
    crearía una pista nueva, **sustituiría** a la primera apuntándola a otro
    audio, y sin un solo error por consola.
    """
    coldplay = TrackRecord(url="u1", title="Yellow", artist="Coldplay",
                           album="Parachutes", duration=269)
    otros = TrackRecord(url="u2", title="Yellow", artist="Otro Grupo", duration=200)

    assert coldplay.slug == "coldplay-yellow"
    assert coldplay.slug != otros.slug
    assert coldplay.artist_slug == "coldplay"
    # El álbum sigue la misma regla, y por el mismo motivo.
    assert coldplay.album_slug == "coldplay-parachutes"


def test_a_published_slug_wins_over_the_derived_one() -> None:
    """Una vez publicada, el slug es su identidad: renombrar no la duplica."""
    record = TrackRecord(url="u", title="Yellow", artist="Coldplay",
                         catalog_slug="yellow")
    assert record.slug == "yellow"


def test_a_track_without_an_album_has_no_album_slug() -> None:
    suelta = TrackRecord(url="u", title="Suelta", artist="Alguien", duration=90)
    assert suelta.album_slug is None
    assert suelta.slug == "alguien-suelta"


def test_derive_slug_survives_a_track_with_no_artist() -> None:
    """No es exportable, pero derivar su slug no debe reventar."""
    assert derive_slug(None, "Sin Artista") == "sin-artista"
    assert derive_slug(None, None) == "pista"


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
        except Exception as error:  # noqa: BLE001 - queremos el informe completo
            failures += 1
            print(f"ERROR  {name}\n       {type(error).__name__}: {error}")
        else:
            print(f"ok     {name}")
    print("\nTodo verde." if not failures else f"\n{failures} prueba(s) fallando.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(_run())
