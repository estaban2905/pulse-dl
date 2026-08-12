"""Recuperar en local lo que está publicado y aquí no. Sin red: se simula."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse_dl import recover
from pulse_dl.catalog import Catalog
from pulse_dl.config import Settings
from pulse_dl.models import TrackRecord

PAYLOAD = {
    "artists": [{"id": "a1", "slug": "radiohead", "name": "Radiohead", "genres": ["Rock"]}],
    "albums": [{"id": "b1", "slug": "ok-computer", "title": "OK Computer",
                "artistId": "a1", "year": 1997,
                "coverUrl": "/media/covers/ok-computer.jpg"}],
    "tracks": [
        {"id": "t1", "slug": "no-surprises", "title": "No Surprises",
         "artistId": "a1", "albumId": "b1",
         "streamUrl": "http://localhost:4000/v1/tracks/t1/stream"},
        {"id": "t2", "slug": "karma-police", "title": "Karma Police",
         "artistId": "a1", "albumId": "b1",
         "streamUrl": "http://localhost:4000/v1/tracks/t2/stream"},
    ],
}


def _sin_red(monkeypatched: dict) -> None:
    """Sustituye la descarga por escribir un archivo, sin tocar la red."""
    def falsa(url: str, destino: Path, *, timeout: int = 60) -> None:
        monkeypatched.setdefault("urls", []).append(url)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(b"\xff\xfb" + b"\x00" * 4096)

    recover._download = falsa


def test_it_knows_what_is_missing() -> None:
    """Lo que falta se decide mirando la carpeta, no un registro paralelo."""
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(out_dir=Path(tmp))
        settings.ensure_dirs()
        (settings.audio_dir / "Radiohead - No Surprises.mp3").write_bytes(b"\xff\xfb")

        faltan = recover.missing(Catalog.from_payload(PAYLOAD), settings)
        assert [p.slug for p in faltan] == ["karma-police"]


def test_it_recovers_the_audio_and_the_data() -> None:
    """El audio viene de la API; los datos, del catálogo; la duración, de ffprobe."""
    llamadas: dict = {}
    _sin_red(llamadas)

    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(out_dir=Path(tmp))
        informe = recover.run(Catalog.from_payload(PAYLOAD), settings)

        assert len(informe.recovered) == 2
        assert not informe.failed
        # Dos audios y la portada del disco que comparten.
        assert len(llamadas["urls"]) == 3
        assert informe.covers == 1

        # El archivo escrito es la única anotación que hace falta: la bandeja lo
        # encontrará al escanear, y la API ya lo tiene, así que no lo propondrá.
        assert (settings.audio_dir / "Radiohead - No Surprises.mp3").is_file()
        assert (settings.audio_dir / "Radiohead - Karma Police.mp3").is_file()


def test_it_brings_the_covers_too() -> None:
    """«Tiene carátula en la app y aquí no» es la pregunta que esto evita."""
    _sin_red({})
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(out_dir=Path(tmp))
        traidas, fallos = recover.covers(Catalog.from_payload(PAYLOAD), settings)

        assert traidas == 1 and not fallos
        assert (settings.covers_dir / "ok-computer.jpg").is_file()


def test_a_cover_keeps_its_real_format() -> None:
    """La de Currents es .webp; renombrarla a .jpg la serviría con el tipo malo."""
    _sin_red({})
    payload = {**PAYLOAD, "albums": [{**PAYLOAD["albums"][0],
                                      "coverUrl": "/media/covers/ok-computer.webp"}]}
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(out_dir=Path(tmp))
        recover.covers(Catalog.from_payload(payload), settings)
        assert (settings.covers_dir / "ok-computer.webp").is_file()


def test_a_placeholder_cover_is_not_brought() -> None:
    """Traer la de relleno impediría volver a buscar la buena."""
    _sin_red({})
    payload = {**PAYLOAD, "albums": [{**PAYLOAD["albums"][0],
                                      "coverUrl": "/media/covers/placeholder.png"}]}
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(out_dir=Path(tmp))
        traidas, _ = recover.covers(Catalog.from_payload(payload), settings)
        assert traidas == 0


def test_a_cover_already_on_disk_is_not_downloaded_again() -> None:
    _sin_red({})
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(out_dir=Path(tmp))
        settings.ensure_dirs()
        (settings.covers_dir / "ok-computer.webp").write_bytes(b"ya estaba")

        traidas, _ = recover.covers(Catalog.from_payload(PAYLOAD), settings)
        assert traidas == 0, "la encontró en otro formato y no la repitió"


def test_running_it_twice_changes_nothing() -> None:
    """Tiene que poder relanzarse: la segunda pasada no encuentra nada que traer."""
    _sin_red({})
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(out_dir=Path(tmp))
        catalogo = Catalog.from_payload(PAYLOAD)

        recover.run(catalogo, settings)
        segunda = recover.run(catalogo, settings)

        assert segunda.recovered == []
        assert len(list(settings.audio_dir.glob("*.mp3"))) == 2


def test_a_track_without_stream_url_is_reported_not_crashed() -> None:
    """Una pista sin sitio de donde bajarla se anota y el resto continúa."""
    _sin_red({})
    payload = {**PAYLOAD, "tracks": [{**PAYLOAD["tracks"][0], "streamUrl": None},
                                     PAYLOAD["tracks"][1]]}
    with tempfile.TemporaryDirectory() as tmp:
        informe = recover.run(Catalog.from_payload(payload), Settings(out_dir=Path(tmp)))

        assert len(informe.recovered) == 1
        assert len(informe.failed) == 1
        assert "streamUrl" in informe.failed[0][1]


def test_the_dry_run_writes_nothing() -> None:
    _sin_red({})
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(out_dir=Path(tmp))
        informe = recover.run(Catalog.from_payload(PAYLOAD), settings, dry_run=True)

        assert len(informe.recovered) == 2
        assert not list(settings.audio_dir.glob("*.mp3"))


def _run() -> int:
    original = recover._download
    failures = 0
    for name, fn in sorted(globals().items()):
        if not name.startswith("test_") or not callable(fn):
            continue
        recover._download = original      # cada prueba parte de lo real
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
    recover._download = original
    print("\nTodo verde." if not failures else f"\n{failures} prueba(s) fallando.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(_run())
