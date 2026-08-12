"""Descartar lo descargado que no se va a publicar. Borra de disco: cuidado."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse_dl import discard
from pulse_dl.catalog import Catalog
from pulse_dl.config import Settings
from pulse_dl.models import TrackRecord

PAYLOAD = {
    "artists": [{"id": "a1", "slug": "radiohead", "name": "Radiohead", "genres": []}],
    "albums": [{"id": "b1", "slug": "ok-computer", "title": "OK Computer",
                "artistId": "a1", "year": 1997, "coverUrl": "/media/covers/ok.jpg"}],
    "tracks": [{"id": "t1", "slug": "no-surprises", "title": "No Surprises",
                "artistId": "a1", "albumId": "b1"}],
}


def _catalogo() -> Catalog:
    return Catalog.from_payload(PAYLOAD)


def _pista(raiz: Path, titulo: str, album: str = "OK Computer", artista: str = "Radiohead"):
    audio = raiz / "audio"
    covers = raiz / "covers"
    audio.mkdir(parents=True, exist_ok=True)
    covers.mkdir(parents=True, exist_ok=True)
    archivo = audio / f"{artista} - {titulo}.mp3"
    archivo.write_bytes(b"audio")
    from pulse_dl.titles import slugify
    (covers / f"{slugify(album)}.jpg").write_bytes(b"jpg")

    return TrackRecord(url="u", title=titulo, artist=artista, album=album, year=1997,
                       duration=200, codec="MP3", file_name=archivo.name,
                       file_path=archivo)


def test_it_only_offers_what_is_not_published() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        publicada = _pista(raiz, "No Surprises")
        nueva = _pista(raiz, "Karma Police")

        sobrantes = discard.discardable([publicada, nueva], _catalogo())
        assert [r.title for r in sobrantes] == ["Karma Police"]


def test_a_published_track_is_protected() -> None:
    """Borrarla dejaría a Pulse sirviendo un archivo que ya no existe."""
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        settings = Settings(out_dir=raiz)
        publicada = _pista(raiz, "No Surprises")

        informe = discard.run([publicada], settings, _catalogo())

        assert informe.discarded == []
        assert informe.protected == ["Radiohead — No Surprises"]
        assert publicada.file_path.is_file(), "no debía tocarse"


def test_it_deletes_the_file_and_the_row() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        settings = Settings(out_dir=raiz)
        nueva = _pista(raiz, "Karma Police")

        informe = discard.run([nueva], settings, _catalogo())

        assert informe.discarded == ["Radiohead — Karma Police"]
        assert not nueva.file_path.is_file()


def test_a_shared_cover_survives() -> None:
    """Las pistas de un disco comparten carátula: no se va con la primera."""
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        settings = Settings(out_dir=raiz)
        se_va = _pista(raiz, "Karma Police")
        se_queda = _pista(raiz, "Let Down")

        discard.run([se_va], settings, _catalogo(), remaining=[se_va, se_queda])

        assert (settings.covers_dir / "ok-computer.jpg").is_file()
        assert se_queda.file_path.is_file()


def test_the_last_track_of_an_album_takes_its_cover() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        settings = Settings(out_dir=raiz)
        sola = _pista(raiz, "Karma Police", album="Un disco suyo")

        informe = discard.run([sola], settings, _catalogo())

        assert informe.covers == 1
        assert not (settings.covers_dir / "un-disco-suyo.jpg").is_file()


def test_the_dry_run_deletes_nothing() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        settings = Settings(out_dir=raiz)
        nueva = _pista(raiz, "Karma Police")

        informe = discard.run([nueva], settings, _catalogo(), dry_run=True)

        assert len(informe.discarded) == 1
        assert nueva.file_path.is_file()


def test_without_a_catalog_nothing_can_be_discarded() -> None:
    """Sin saber qué está publicado, borrar sería a ciegas."""
    with tempfile.TemporaryDirectory() as tmp:
        raiz = Path(tmp)
        nueva = _pista(raiz, "Karma Police")

        assert discard.discardable([nueva], None) == []
        informe = discard.run([nueva], Settings(out_dir=raiz), None)
        assert informe.discarded == []
        assert nueva.file_path.is_file()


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
