"""Integración sobre archivos reales, sin red.

Recorre el tramo que va desde un archivo de audio en disco hasta el payload que
viaja a la API: limpieza del título, ffprobe, ficha y cuerpo de la petición. Lo
único que queda fuera es la descarga en sí, que necesita una URL viva.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pulse_dl.config import Settings
from pulse_dl.models import TrackRecord
from pulse_dl.probe import probe
from pulse_dl.publish import _multipart, _payload
from pulse_dl.titles import parse_title
from pulse_dl.tools import missing_tools

# Donde el motor deja los MP3. Estas pruebas leían del escritorio, que es donde
# vivían las descargas hechas a mano antes de que existiera `salida/`.
AUDIO = Settings(out_dir=Path(__file__).resolve().parents[1] / "salida").audio_dir

# Duraciones que ya están escritas a mano en pulse-api/src/catalog/catalog.data.ts.
# Si ffprobe coincide con ellas, el campo que hoy se teclea puede automatizarse.
# Los nombres son los que escribe el motor: ya limpios de «(Official Video)» y
# demás ruido de plataforma.
CATALOG_DURATIONS = {
    "Radiohead - No Surprises.mp3": 227,
    "Cigarettes After Sex - Apocalypse.mp3": 290,
    "Cigarettes After Sex - Cry.mp3": 257,
    "Daft Punk - Something About Us.mp3": 229,
    "Tame Impala - Let It Happen.mp3": 256,
    "Keane - Somewhere Only We Know.mp3": 236,
}


def _records_from_library() -> list[TrackRecord]:
    records = []
    for path in sorted(AUDIO.glob("*.mp3")):
        parsed = parse_title(path.stem)
        record = TrackRecord(
            url=f"local://{path.name}",
            title=parsed.title,
            artist=parsed.artist,
            file_name=path.name,
            file_path=path,
            needs_review=parsed.needs_review,
            notes=list(parsed.notes),
        )
        records.append(record.with_audio_info(probe(path)))
    return records


def test_ffprobe_matches_the_durations_typed_by_hand() -> None:
    if missing_tools():
        print("       (saltada: falta ffprobe)")
        return
    checked = 0
    for name, expected in CATALOG_DURATIONS.items():
        path = AUDIO / name
        if not path.is_file():
            continue
        measured = probe(path).duration
        # Un segundo de margen: el catálogo se escribió redondeando a mano.
        assert abs(measured - expected) <= 1, \
            f"{name}: catálogo dice {expected}s, ffprobe mide {measured}s"
        checked += 1
    assert checked >= 4, f"solo se pudieron comprobar {checked} pistas"
    print(f"       {checked} duraciones coinciden con el catálogo actual")


def test_the_whole_library_produces_a_valid_payload() -> None:
    """De los archivos reales al cuerpo de la petición, sin enviar nada."""
    if missing_tools():
        print("       (saltada: falta ffprobe)")
        return
    records = _records_from_library()
    assert records, f"no se encontraron MP3 en {AUDIO}"

    # Sin álbum ni año la API las deja en espera: es exactamente lo que la mesa
    # de revisión existe para arreglar. Los rellenamos como haría el usuario.
    for record in records:
        record.album = record.album or "Sin álbum"
        record.year = record.year or 2000

    for record in records:
        datos = _payload(record, catalog=None)
        assert datos["duration"] > 0, datos["title"]
        assert datos["slug"] and " " not in datos["slug"], datos["slug"]
        assert datos["artist"]["slug"], datos["title"]
        assert datos["album"]["slug"].startswith(datos["artist"]["slug"])
        assert record.codec == "MP3", f"{record.file_name} -> {record.codec}"

    slugs = [_payload(r, catalog=None)["slug"] for r in records]
    repetidos = {s for s in slugs if slugs.count(s) > 1}
    assert not repetidos, f"slugs repetidos: {sorted(repetidos)}"

    # El multipart tiene que llevar el audio además de los datos: es lo que
    # separa esta petición de un simple POST de JSON.
    muestra = records[0]
    cuerpo, tipo = _multipart(
        {"data": json.dumps(_payload(muestra, catalog=None), ensure_ascii=False)},
        {"audio": Path(muestra.file_path)},
    )
    assert tipo.startswith("multipart/form-data; boundary=")
    assert b'name="audio"; filename=' in cuerpo
    assert Path(muestra.file_path).read_bytes() in cuerpo

    print(f"       {len(records)} pistas producen un payload válido y sin colisiones")


def test_titles_from_real_files_mostly_resolve_the_artist() -> None:
    resolved = 0
    total = 0
    for path in sorted(AUDIO.glob("*.mp3")):
        total += 1
        if parse_title(path.stem).artist:
            resolved += 1
    assert total, "no hay archivos de muestra"
    # Los que no resuelven son los que carecen de guion; deben ser minoría.
    assert resolved / total >= 0.7, f"solo {resolved}/{total} resolvieron artista"
    print(f"       {resolved}/{total} archivos resolvieron artista automáticamente")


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
