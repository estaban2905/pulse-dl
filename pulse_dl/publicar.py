"""Envía a Pulse lo que falta por subir, desde la terminal.

    python -m pulse_dl.publicar --dry-run    # qué se subiría
    python -m pulse_dl.publicar              # subir y limpiar el local
    python -m pulse_dl.publicar --conservar  # subir sin borrar el MP3

Qué se sube no se lleva en ningún registro local: se pregunta a la API y se
compara con lo que hay en `audio/`. Si la API no responde, no se publica nada,
porque no saber qué está subido no es permiso para subirlo todo otra vez.

Necesita la credencial en el entorno, la misma que tiene pulse-api en su .env:

    $env:PULSE_ADMIN_TOKEN = "…"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import inbox, publish
from .catalog import Catalog, CatalogUnavailable
from .config import Settings


def main(argv: list[str] | None = None) -> int:
    # La consola de Windows llega en cp1252, donde no existen ni «⏳» ni «⊘»:
    # imprimir el informe la reventaba con UnicodeEncodeError después de haber
    # subido todo, que es el peor momento posible para perder el resultado.
    for flujo in (sys.stdout, sys.stderr):
        if hasattr(flujo, "reconfigure"):
            flujo.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        prog="pulse-dl publicar",
        description="Sube a Pulse las pistas que aún no tiene, con su audio y su portada.",
    )
    parser.add_argument("-o", "--out", type=Path, default=Path.cwd() / "salida",
                        help="carpeta de salida (por defecto ./salida)")
    parser.add_argument("--url", default=publish.ADMIN_TRACKS_ENDPOINT,
                        help="endpoint de la API")
    parser.add_argument("--dry-run", action="store_true",
                        help="enseñar qué se subiría sin subir nada")
    parser.add_argument("--conservar", action="store_true",
                        help="no borrar el MP3 local tras subirlo")
    args = parser.parse_args(argv)

    settings = Settings(out_dir=args.out)

    try:
        token = publish.token_from_env()
    except publish.MissingToken as error:
        print(f"{error}", file=sys.stderr)
        return 2

    # Mismo endpoint que para publicar: GET lista, POST sube.
    try:
        catalogo = Catalog.from_admin_payload(Catalog.fetch_admin(args.url, token=token))
    except CatalogUnavailable as error:
        print(f"{error}", file=sys.stderr)
        return 2

    borradores = inbox.Drafts(settings.drafts_path)
    pendientes = inbox.scan(settings, catalogo, drafts=borradores)
    print(inbox.summary(pendientes, catalogo))

    if not pendientes:
        print("\nNo hay nada que subir: la API ya tiene todo lo que está en la carpeta.")
        return 0

    if args.dry_run:
        print(f"\nSe subirían {len(pendientes)} pistas:")
        for record in pendientes:
            falta = ", ".join(record.missing_fields())
            print(f"  · {record.artist} — {record.title}" + (f"   (sin {falta})" if falta else ""))
        print("\nSimulación: nada se envió.")
        return 0

    def avisar(indice: int, total: int, etiqueta: str) -> None:
        print(f"  [{indice}/{total}] {etiqueta}", flush=True)

    try:
        informe = publish.publish(
            pendientes, settings, token=token, url=args.url, catalog=catalogo,
            # La bandeja ya trae solo lo que falta: volver a filtrar aquí sería
            # preguntar dos veces lo mismo.
            only_new=False,
            on_progress=avisar, drop_local=not args.conservar,
        )
    except (publish.MissingToken, CatalogUnavailable) as error:
        print(f"{error}", file=sys.stderr)
        return 2

    print(f"\n{informe.summary}")
    for etiqueta, falta in informe.pending:
        print(f"  ⏳ {etiqueta} — en espera, le falta {', '.join(falta)}")
    for etiqueta, motivo in informe.duplicates:
        print(f"  ⊘ {etiqueta} — {motivo}")
    for etiqueta, motivo in informe.failed:
        print(f"  ✗ {etiqueta} — {motivo}", file=sys.stderr)

    # Lo subido deja de necesitar borrador; lo que falló conserva el suyo.
    borradores.prune(p.name for p in settings.audio_dir.glob("*.*"))
    borradores.save()

    return 1 if informe.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
