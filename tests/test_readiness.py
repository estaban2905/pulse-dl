"""La comprobación previa a publicar: qué entra, qué entra mal y qué no entra."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse_dl import readiness
from pulse_dl.catalog import Catalog
from pulse_dl.models import TrackRecord


def _completa(tmp: Path, **extra) -> TrackRecord:
    """Una pista a la que no le falta nada."""
    audio = tmp / "audio"
    audio.mkdir(parents=True, exist_ok=True)
    (audio / "a.mp3").write_bytes(b"audio")
    portada = tmp / "covers"
    portada.mkdir(parents=True, exist_ok=True)
    (portada / "ok-computer.jpg").write_bytes(b"jpg")

    base = dict(url="u", title="No Surprises", artist="Radiohead",
                album="OK Computer", year=1997, duration=227, bitrate=192,
                codec="MP3", file_name="a.mp3", file_path=audio / "a.mp3",
                cover_path=portada / "ok-computer.jpg")
    base.update(extra)
    return TrackRecord(**base)


def test_a_complete_track_is_ready() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        veredicto = readiness.check(_completa(Path(tmp)), Path(tmp) / "audio")
        assert veredicto.ready
        assert veredicto.summary == "lista"


def test_without_album_or_year_it_enters_degraded() -> None:
    """Es de donde salen las pistas con año 0 y «Sin clasificar»."""
    with tempfile.TemporaryDirectory() as tmp:
        registro = _completa(Path(tmp), album=None, year=None)
        veredicto = readiness.check(registro, Path(tmp) / "audio")

        assert veredicto.publishable, "el importador sí la aceptaría"
        assert not veredicto.ready
        assert "álbum" in veredicto.incomplete and "año" in veredicto.incomplete


def test_without_an_artist_it_does_not_enter() -> None:
    """El importador la descarta: no tiene a quién colgarla."""
    with tempfile.TemporaryDirectory() as tmp:
        veredicto = readiness.check(_completa(Path(tmp), artist=None), Path(tmp) / "audio")
        assert not veredicto.publishable
        assert "artista" in veredicto.blocking


def test_a_missing_file_blocks_it() -> None:
    """Estar en el historial no basta: el archivo tiene que estar en la carpeta."""
    with tempfile.TemporaryDirectory() as tmp:
        registro = _completa(Path(tmp))
        (Path(tmp) / "audio" / "a.mp3").unlink()
        veredicto = readiness.check(registro, Path(tmp) / "audio")

        assert not veredicto.publishable
        assert "el archivo no está" in veredicto.blocking


def test_an_unsupported_codec_blocks_it() -> None:
    """El esquema de Pulse solo acepta MP3, AAC y FLAC."""
    with tempfile.TemporaryDirectory() as tmp:
        veredicto = readiness.check(_completa(Path(tmp), codec="OPUS"), Path(tmp) / "audio")
        assert not veredicto.publishable
        assert any("OPUS" in m for m in veredicto.blocking)


def test_a_missing_cover_does_not_hold_a_track_back() -> None:
    """Sin portada se publica igual, con la de relleno.

    Esta mesa exigía carátula y la API no, así que marcaba «incompleta» una
    pista que iba a publicarse sin problema. Dos criterios para la misma
    pregunta era la razón de que los recuentos de aquí nunca cuadraran con los
    del catálogo.
    """
    with tempfile.TemporaryDirectory() as tmp:
        registro = _completa(Path(tmp), album="Un disco sin portada", cover_path=None)
        veredicto = readiness.check(registro, Path(tmp) / "audio")
        assert veredicto.publishable
        assert veredicto.ready, "álbum y año están: es lo único que exige la API"
        assert veredicto.incomplete == ()


def test_a_cover_on_disk_counts_even_if_the_record_forgot_it() -> None:
    """`cover_path` solo se rellena si `enrich` llegó a descargarla.

    Una ficha recuperada del historial llega sin él aunque el archivo esté en
    `covers/`. Preguntar por el campo en vez de por el archivo daba por
    incompletos discos que sí tenían carátula.
    """
    with tempfile.TemporaryDirectory() as tmp:
        # El fixture deja covers/ok-computer.jpg, que es el disco de la ficha.
        registro = _completa(Path(tmp), cover_path=None)
        assert readiness.check(registro, Path(tmp) / "audio").ready


def test_a_cover_already_published_counts_too() -> None:
    """La API no pisa una portada buena con nada: no falta.

    Solo escribe `coverUrl` cuando la importación trae un archivo nuevo, así
    que un disco ya publicado con carátula sigue teniéndola.
    """
    catalogo = Catalog.from_payload({
        "artists": [{"id": "a1", "slug": "radiohead", "name": "Radiohead", "genres": []}],
        "albums": [{"id": "b1", "slug": "ok-computer", "title": "OK Computer",
                    "artistId": "a1", "year": 1997,
                    "coverUrl": "/media/covers/ok-computer.jpg"}],
        "tracks": [],
    })
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        registro = _completa(raiz, cover_path=None)
        (raiz / "covers" / "ok-computer.jpg").unlink()   # tampoco está en disco

        assert not readiness.has_cover(registro, raiz / "covers")
        assert readiness.has_cover(registro, raiz / "covers", catalogo)


def test_the_report_separates_the_three_groups() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        informe = readiness.review(
            [
                _completa(raiz),
                _completa(raiz, title="Karma Police", year=None),
                _completa(raiz, title="Let Down", artist=None),
            ],
            raiz / "audio",
        )
        assert len(informe.ready) == 1
        assert len(informe.incomplete) == 1
        assert len(informe.blocked) == 1
        assert "1 listas" in informe.summary


def test_unselected_tracks_are_left_out() -> None:
    """Lo mismo que hace el manifiesto: si la desmarcaste, no cuenta."""
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        informe = readiness.review(
            [_completa(raiz), _completa(raiz, title="Karma Police", selected=False)],
            raiz / "audio",
        )
        assert len(informe.verdicts) == 1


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
