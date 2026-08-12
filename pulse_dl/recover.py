"""Trae a pulse-dl las pistas que están publicadas y no tienes en local.

El caso que lo motiva: parte del catálogo entró por otra vía —un sembrado con
datos escritos a mano— y nunca pasó por aquí. El resultado es una biblioteca
local más pequeña que el catálogo, con la mitad de las pistas imposibles de
revisar, recuperar o volver a exportar.

No hace falta volver a descargarlas de la fuente original: **la API sirve el
audio**. Cada pista del catálogo trae su `streamUrl`, así que recuperarlas es
pedirlas y guardarlas con la convención de nombres de pulse-dl.

Todo lo demás sale de donde debe: los datos, del catálogo; la duración y el
bitrate, de ffprobe sobre el archivo recuperado.
"""

from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .catalog import Catalog, CatalogTrack
from .config import Settings
from .models import COVER_EXTENSIONS, TrackRecord, cover_path_for, find_cover
from .probe import probe
from .titles import safe_filename

Progress = Callable[[int, int, str], None]

# Lo que sirve la API es siempre MP3 (`Content-Type: audio/mpeg`).
EXTENSION = "mp3"


@dataclass
class Report:
    recovered: list[str] = field(default_factory=list)
    already: int = 0
    covers: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)

    @property
    def summary(self) -> str:
        partes = [f"{len(self.recovered)} recuperadas"]
        if self.already:
            partes.append(f"{self.already} ya estaban")
        if self.covers:
            partes.append(f"{self.covers} portadas")
        if self.failed:
            partes.append(f"{len(self.failed)} con error")
        return " · ".join(partes)


def covers(catalog: Catalog, settings: Settings) -> tuple[int, list[tuple[str, str]]]:
    """Baja las portadas publicadas que no estén ya en `covers/`.

    Sale casi gratis y evita la pregunta razonable de por qué un disco tiene
    carátula en la app y aquí no. Se guarda con la extensión real: la de
    Currents es `.webp`, y renombrarla a `.jpg` la haría servirse con el tipo
    equivocado.
    """
    traidas, fallos = 0, []

    for titulo, url in catalog.albums_with_cover():
        if find_cover(titulo, settings.covers_dir):
            continue

        extension = Path(urllib.parse.urlparse(url).path).suffix.lstrip(".").lower()
        destino = cover_path_for(
            titulo, settings.covers_dir,
            extension if extension in COVER_EXTENSIONS else "jpg",
        )
        if destino is None:
            continue

        try:
            _download(url, destino, timeout=30)
            traidas += 1
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            fallos.append((f"portada de {titulo}", str(error)))

    return traidas, fallos


def _target_name(pista: CatalogTrack) -> str:
    """Mismo criterio que al descargar: «Artista - Título.mp3»."""
    stem = f"{pista.artist} - {pista.title}" if pista.artist else pista.title
    return safe_filename(f"{stem}.{EXTENSION}")


def _download(url: str, destino: Path, *, timeout: int = 60) -> None:
    """Descarga a un temporal y mueve al final.

    Igual que en el motor: nada aparece en `audio/` hasta estar completo, para
    que una interrupción no deje un archivo a medias que luego parezca válido.
    """
    parcial = destino.with_suffix(destino.suffix + ".part")
    parcial.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(url, timeout=timeout) as respuesta:
            parcial.write_bytes(respuesta.read())
        parcial.replace(destino)
    finally:
        parcial.unlink(missing_ok=True)


def missing(catalog: Catalog, settings: Settings) -> list[CatalogTrack]:
    """Pistas de la API cuyo audio no está en la carpeta.

    Se pregunta al disco, no a un registro: el archivo o está o no está, y esa
    respuesta no puede quedarse vieja. Consultar un censo paralelo era lo que
    hacía «recuperar» pistas que ya estaban ahí con otro nombre.
    """
    if not settings.audio_dir.is_dir():
        return list(catalog.tracks)
    presentes = {p.name for p in settings.audio_dir.glob("*.*")}
    return [p for p in catalog.tracks if _target_name(p) not in presentes]


def run(
    catalog: Catalog,
    settings: Settings,
    *,
    on_progress: Progress | None = None,
    dry_run: bool = False,
) -> Report:
    """Recupera el audio de lo publicado que falte en local."""
    settings.ensure_dirs()
    report = Report()

    pendientes = missing(catalog, settings)
    if dry_run:
        report.recovered = [f"{p.artist} — {p.title}" for p in pendientes]
        return report

    # Las portadas primero: así las fichas que se creen abajo ya las encuentran.
    report.covers, fallos = covers(catalog, settings)
    report.failed.extend(fallos)

    for indice, pista in enumerate(pendientes, start=1):
        etiqueta = f"{pista.artist} — {pista.title}"
        if on_progress:
            on_progress(indice, len(pendientes), etiqueta)

        if not pista.stream_url:
            report.failed.append((etiqueta, "el catálogo no trae streamUrl"))
            continue

        destino = settings.audio_dir / _target_name(pista)
        try:
            if destino.is_file():
                report.already += 1
            else:
                _download(pista.stream_url, destino)
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            report.failed.append((etiqueta, str(error)))
            continue

        registro = TrackRecord(
            # No hay URL de origen: esta pista no vino de una fuente externa
            # sino del propio catálogo, y conviene que se note.
            url=f"pulse://{pista.slug}",
            title=pista.title,
            artist=pista.artist,
            album=pista.album,
            year=pista.year,
            file_name=destino.name,
            file_path=destino,
            catalog_slug=pista.slug,
            notes=["recuperada del catálogo de Pulse"],
        )

        registro.cover_path = find_cover(registro.album, settings.covers_dir)

        try:
            # Devuelve una copia con los datos medidos; el resto de campos
            # —slug adoptado, portada, notas— viajan con ella.
            registro = registro.with_audio_info(probe(destino))
        except (RuntimeError, OSError) as error:
            registro.notes.append(f"no se pudo medir: {error}")

        # No se guarda en ningún registro: el archivo recién escrito ya es la
        # anotación. La bandeja lo encontrará al escanear la carpeta, y como la
        # API ya lo tiene, no lo propondrá para subir.
        registro.needs_review = bool(registro.missing_fields())
        report.recovered.append(etiqueta)

    return report


def main(argv: list[str] | None = None) -> int:
    """Trae el audio de lo publicado que no esté en la carpeta.

        python -m pulse_dl.recover --dry-run   # cuántas y cuáles
        python -m pulse_dl.recover             # tráelas
    """
    import argparse
    import sys

    from . import publish
    from .catalog import CatalogUnavailable

    parser = argparse.ArgumentParser(
        prog="pulse-dl recover",
        description="Descarga de la API el audio de las pistas publicadas que falten en local.",
    )
    parser.add_argument("-o", "--out", type=Path, default=Path.cwd() / "salida",
                        help="carpeta de salida (por defecto ./salida)")
    parser.add_argument("--dry-run", action="store_true",
                        help="enseñar qué se traería sin descargar nada")
    args = parser.parse_args(argv)

    settings = Settings(out_dir=args.out)
    try:
        token = publish.token_from_env()
        catalogo = Catalog.from_admin_payload(
            Catalog.fetch_admin(publish.ADMIN_TRACKS_ENDPOINT, token=token)
        )
    except (CatalogUnavailable, publish.MissingToken) as error:
        print(f"{error}", file=sys.stderr)
        return 2

    print(f"API: {catalogo.summary}")
    pendientes = missing(catalogo, settings)
    if not pendientes:
        print("\nNo falta nada en local: la carpeta tiene todo lo publicado.")
        return 0

    def avisar(indice: int, total: int, etiqueta: str) -> None:
        print(f"  [{indice}/{total}] {etiqueta}", flush=True)

    print(f"\n{len(pendientes)} pistas publicadas no están en {settings.audio_dir}")
    informe = run(catalogo, settings, on_progress=None if args.dry_run else avisar,
                  dry_run=args.dry_run)

    if args.dry_run:
        for etiqueta in informe.recovered:
            print(f"  · {etiqueta}")
        print("\nSimulación: nada se descargó.")
        return 0

    print(f"\n{informe.summary}")
    for etiqueta, motivo in informe.failed:
        print(f"  ! {etiqueta}: {motivo}", file=sys.stderr)
    return 1 if informe.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
