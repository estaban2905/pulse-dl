"""Saca de la espera las pistas que subieron sin álbum.

    python -m pulse_dl.rescatar --dry-run   # qué se cambiaría
    python -m pulse_dl.rescatar             # cambiarlo

El problema que resuelve: publicar no exige álbum —la compuerta la aplica la
API—, así que una tanda cuya fase de metadata falló sube igual. La API, que
necesita un álbum para toda pista, le fabrica un lanzamiento SINGLE con el
título de la canción y año 0. El resultado es una pista en espera dentro de un
«álbum» que no existe, y por eso su año no se puede averiguar: no hay disco al
que preguntárselo.

La reparación no vuelve a subir nada. El audio ya está en la API y el MP3 local
se borró al publicarlo; reenviarlo serían gigabytes para corregir un campo de
texto. Se trabaja solo con los dos PATCH que la API ya expone:

  · `PATCH /v1/admin/tracks/:id`  {albumId}       mueve la pista a su disco real
  · `PATCH /v1/admin/albums/:id`  {title, year}   pone el dato y, al hacerlo,
                                                  publica lo que esperaba

El orden importa: primero se mueven todas las pistas del grupo, y solo después
se le pone el año al destino. Así el segundo PATCH las saca de la espera de
golpe, que es lo que `updateAlbum` hace con `isPublished: false`.

Qué disco es el correcto lo dice MusicBrainz, la misma fuente que habría
respondido durante la descarga si la red no hubiera fallado.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from .catalog import INEDITOS, Catalog, CatalogUnavailable
from .musicbrainz import Client, LookupUnavailable
from .publish import ADMIN_TRACKS_ENDPOINT, TOKEN_HEADER, MissingToken, token_from_env
from .titles import slugify

ADMIN_ALBUMS_ENDPOINT = ADMIN_TRACKS_ENDPOINT.replace("/tracks", "/albums")

Progress = Callable[[int, int, str], None]

# Un año de cuatro cifras suelto en el texto. Las rarezas suelen llevarlo escrito
# —«Live At The Rainbow Theatre, London 1977»— y cuando MusicBrainz no reconoce
# la versión es el único dato de fecha que existe.
_YEAR = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")


def year_from_title(title: str | None) -> int | None:
    """El año que la propia pista lleva escrito en el título, si lo lleva.

    Se queda con el más antiguo: un título puede citar a la vez la grabación y
    la reedición que la publicó, y la fecha que describe a la pista es la
    primera de las dos.
    """
    if not title:
        return None
    encontrados = [int(a) for a in _YEAR.findall(title)]
    return min(encontrados) if encontrados else None


def _key(text: str | None) -> str:
    """Misma comparación laxa que usa el catálogo: sin acentos ni mayúsculas."""
    return slugify(text, fallback="") if text else ""


@dataclass
class Group:
    """Las pistas en espera que pertenecen a un mismo disco real."""

    artist_id: str
    artist_name: str
    album_title: str
    year: int | None
    tracks: list[dict] = field(default_factory=list)
    # El álbum que recibirá las pistas. Si ya existe uno con ese título es ese;
    # si no, se reaprovecha el single sintético de una de ellas renombrándolo,
    # porque la API no tiene endpoint para crear un álbum suelto.
    target_id: str | None = None
    target_title: str | None = None
    target_existed: bool = False
    # Portada a poner al destino. Solo la llevan los cajones de sueltas: un
    # disco de verdad ya tiene la suya, y pisarla sería destruir arte curado.
    cover_url: str | None = None


@dataclass
class Report:
    published: list[str] = field(default_factory=list)
    moved: int = 0
    renamed: int = 0
    unresolved: list[tuple[str, str]] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)

    @property
    def summary(self) -> str:
        partes = [f"{len(self.published)} rescatadas"]
        if self.moved:
            partes.append(f"{self.moved} movidas de álbum")
        if self.renamed:
            partes.append(f"{self.renamed} singles reconvertidos")
        if self.unresolved:
            partes.append(f"{len(self.unresolved)} sin resolver")
        if self.failed:
            partes.append(f"{len(self.failed)} con error")
        return " · ".join(partes)


def _patch(url: str, body: dict, *, token: str, timeout: int = 30) -> dict:
    peticion = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="PATCH",
        headers={"Content-Type": "application/json", TOKEN_HEADER: token},
    )
    try:
        with urllib.request.urlopen(peticion, timeout=timeout) as respuesta:
            return json.loads(respuesta.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detalle = error.read().decode("utf-8", "replace")[:300]
        try:
            detalle = json.loads(detalle).get("message", detalle)
        except json.JSONDecodeError:
            pass
        raise RuntimeError(f"HTTP {error.code}: {detalle}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise RuntimeError(str(error)) from error


def waiting(payload: dict) -> list[dict]:
    """Las pistas que la API aceptó pero dejó fuera del catálogo."""
    return [t for t in (payload.get("tracks") or []) if not t.get("isPublished")]


def is_synthetic(track: dict, albums: dict[str, dict]) -> bool:
    """¿Su «álbum» es el single que fabricó la API por no venir uno?

    Se reconoce por el slug —`single-<slug de la pista>`, que es como lo nombra
    `publishTrack`— y no por que el título coincida con el de la canción: hay
    discos que se llaman igual que su tema principal, y confundirlos movería una
    pista legítima fuera de su álbum.
    """
    album = albums.get(track.get("albumId") or "")
    if not album:
        return False

    # Hacen falta las dos señales, y ninguna vale sola:
    #
    #   · El slug dice cómo **nació** el álbum, no cómo está hoy. `updateAlbum`
    #     cambia el título pero nunca el slug, así que un single reconvertido en
    #     disco de verdad —«Harry's House», con su año— conserva para siempre su
    #     `single-…`. Fiarse solo del slug sacaba pistas legítimas de su álbum.
    #   · El título dice cómo está hoy, pero no basta: hay discos que se llaman
    #     igual que su tema principal, y fiarse solo del título los confundiría
    #     con un single fabricado.
    #
    # Juntas responden lo que de verdad importa: nació como single **y** nadie
    # lo ha arreglado todavía.
    nacio_single = (album.get("slug") or "") == f"single-{track.get('slug')}"
    sigue_sin_bautizar = _key(album.get("title")) == _key(track.get("title"))
    return nacio_single and sigue_sin_bautizar


def sueltas(payload: dict, *, incluir_publicadas: bool = False) -> list[dict]:
    """Las pistas que no pertenecen a ningún disco de verdad.

    `waiting` solo devuelve las que están fuera del catálogo, y eso deja fuera
    justo a las más viejas: las que se subieron antes de que existiera el
    estante y acabaron **publicadas** dentro de un álbum falso de una sola
    canción. Están en el catálogo, así que nada las señalaba, pero siguen tan
    sueltas como el primer día.
    """
    albums = {a["id"]: a for a in (payload.get("albums") or []) if a.get("id")}
    return [
        t for t in (payload.get("tracks") or [])
        if (incluir_publicadas or not t.get("isPublished")) and is_synthetic(t, albums)
    ]


def _placeholder(url: str | None) -> bool:
    """La carátula de relleno que la API pone cuando no hay ninguna."""
    return not url or "placeholder" in url


def portada_de_artista(payload: dict, artist_id: str) -> str | None:
    """La imagen con la que vestir el cajón de sueltas de un artista.

    Dos sitios, en este orden: su retrato, que es lo que se pidió, y si no lo
    tiene, la carátula de alguno de sus discos ya publicados. Lo segundo no es
    un capricho —evita salir a buscar una imagen a un servicio nuevo, que
    MusicBrainz no sirve retratos— y da un resultado coherente: el cajón se
    parece al resto de la obra del artista en vez de quedarse con el relleno
    gris que llevan todos los discos sin portada.
    """
    for artista in payload.get("artists") or []:
        if artista.get("id") == artist_id and not _placeholder(artista.get("photoUrl")):
            return artista["photoUrl"]

    for album in payload.get("albums") or []:
        if album.get("artistId") == artist_id and not _placeholder(album.get("coverUrl")):
            return album["coverUrl"]

    return None


def ineditos(
    payload: dict,
    tracks: list[dict],
    *,
    hoy: int | None = None,
) -> tuple[list[Group], list[tuple[str, str]]]:
    """Agrupa por artista las sueltas que nadie supo colocar.

    Es el plan B de `plan`. Hay pistas que MusicBrainz no va a reconocer nunca
    —remixes, directos, versiones alternativas—, y sin disco al que pertenecer
    se quedan en espera para siempre. Reunirlas en un «Inéditos» del artista las
    devuelve al catálogo y deja de haber canciones huérfanas.

    Solo toca las que están **de verdad** sueltas, es decir, las que cuelgan del
    single que fabricó la API. Una pista que ya está en un disco real al que
    solo le falta el año se queda donde está: sacarla de «Catch a Fire» para
    meterla en un cajón de sastre sería romper un dato que estaba bien, y su
    arreglo es otro —ponerle el año a ese disco.

    El año sale del propio título cuando lo lleva escrito. Cuando no, se usa el
    del recopilatorio, que es el año en que se agrupa: es lo que un disco de
    rarezas dice de sí mismo, y el esquema exige un año para publicar.
    """
    albums = {a["id"]: a for a in (payload.get("albums") or []) if a.get("id")}
    por_artista: dict[str, list[dict]] = {}
    sin_sitio: list[tuple[str, str]] = []

    for track in tracks:
        etiqueta = f"{track.get('artistName')} — {track.get('title')}"
        if not is_synthetic(track, albums):
            sin_sitio.append((etiqueta, "ya está en un disco real: solo le falta el año"))
            continue
        if not track.get("artistId") or not track.get("albumId"):
            sin_sitio.append((etiqueta, "sin artista o sin álbum al que agarrarse"))
            continue
        por_artista.setdefault(track["artistId"], []).append(track)

    grupos: list[Group] = []
    for artist_id, pistas in por_artista.items():
        años = [a for a in (year_from_title(t.get("title")) for t in pistas) if a]
        primera = pistas[0]

        # Si el artista ya tiene su estante, se le añaden dentro. Montar otro
        # dejaría dos «Inéditos» del mismo artista, que es exactamente el
        # desorden que esto viene a deshacer.
        estante = next(
            (a for a in albums.values()
             if a.get("artistId") == artist_id and _key(a.get("title")) == _key(INEDITOS)),
            None,
        )

        grupo = Group(
            artist_id=artist_id,
            artist_name=primera.get("artistName") or "",
            album_title=INEDITOS,
            # El año del estante que ya existe manda: cambiárselo porque una
            # recién llegada cite otra fecha movería de sitio a todas las que
            # ya estaban dentro.
            year=(estante or {}).get("year")
            or (min(años) if años else (hoy or date.today().year)),
            tracks=pistas,
        )

        if estante:
            grupo.target_id = estante["id"]
            grupo.target_title = estante.get("title")
            grupo.target_existed = True
            # Sin portada: la suya ya la tiene, y `apply` no pisa la de un disco
            # que ya existía.
        else:
            # Se reaprovecha el single fabricado de una de ellas. La API no
            # tiene endpoint para crear un álbum suelto, así que renombrar uno
            # de los que ya existen es la única forma de que el disco llegue a
            # existir; es el mismo recurso que usa el camino principal.
            grupo.target_id = primera["albumId"]
            grupo.target_title = (albums.get(primera["albumId"]) or {}).get("title")
            grupo.cover_url = portada_de_artista(payload, artist_id)

        grupos.append(grupo)

    return grupos, sin_sitio


def plan(
    payload: dict,
    *,
    client: Client | None = None,
    on_progress: Progress | None = None,
    agrupar_sueltas: bool = False,
) -> tuple[list[Group], list[tuple[str, str]]]:
    """Averigua a qué disco pertenece cada pista en espera.

    Devuelve los grupos a reparar y las que no se pudieron resolver. No toca
    nada: es la mitad que el `--dry-run` enseña.

    Con `agrupar_sueltas`, las que MusicBrainz no reconoce no se dan por
    perdidas: van a un «Inéditos» del artista. Un fallo de red nunca cuenta como
    «no reconocida» —no se sabe nada de esa pista, y meterla en el cajón por no
    haber podido preguntar sería decidir sobre lo que no se ha mirado.
    """
    client = client or Client()
    albums = {a["id"]: a for a in (payload.get("albums") or []) if a.get("id")}

    # Índice de los discos que ya existen, por artista y título laxo. Un álbum
    # real es siempre mejor destino que reconvertir un single: conserva su slug,
    # su portada y su año.
    reales: dict[tuple[str, str], dict] = {}
    for album in albums.values():
        if not album.get("artistId"):
            continue
        reales.setdefault((album["artistId"], _key(album.get("title"))), album)

    pendientes = waiting(payload)
    grupos: dict[tuple[str, str], Group] = {}
    sin_resolver: list[tuple[str, str]] = []
    # Las que MusicBrainz no reconoció, con la ficha entera: para agruparlas
    # después hace falta el track, no solo su etiqueta.
    desconocidas: list[dict] = []

    for indice, track in enumerate(pendientes, start=1):
        etiqueta = f"{track.get('artistName')} — {track.get('title')}"
        if on_progress:
            on_progress(indice, len(pendientes), etiqueta)

        try:
            match = client.search(track.get("artistName"), track.get("title"))
        except LookupUnavailable as error:
            sin_resolver.append((etiqueta, f"no se pudo consultar: {error}"))
            continue

        if match is None or not match.album:
            sin_resolver.append((etiqueta, "sin coincidencia en MusicBrainz"))
            desconocidas.append(track)
            continue

        clave = (track["artistId"], _key(match.album))
        grupo = grupos.get(clave)
        if grupo is None:
            grupo = Group(
                artist_id=track["artistId"],
                artist_name=track.get("artistName") or "",
                album_title=match.album,
                year=match.year,
            )
            existente = reales.get(clave)
            # Un single sintético no vale como «álbum ya existente»: es
            # justamente lo que hay que deshacer.
            if existente and not (existente.get("slug") or "").startswith("single-"):
                grupo.target_id = existente["id"]
                grupo.target_title = existente.get("title")
                grupo.target_existed = True
            grupos[clave] = grupo

        # El año lo aporta la primera consulta que lo traiga: dos pistas del
        # mismo disco pueden resolver a ediciones distintas y una venir sin él.
        if grupo.year is None and match.year:
            grupo.year = match.year
        grupo.tracks.append(track)

    # A los grupos sin destino se les cede el single sintético de una de sus
    # pistas. Si ninguna lo tiene —porque su álbum es real pero le falta el
    # año—, el destino es ese mismo álbum.
    for grupo in grupos.values():
        if grupo.target_id:
            continue
        for track in grupo.tracks:
            if is_synthetic(track, albums):
                grupo.target_id = track["albumId"]
                grupo.target_title = (albums.get(track["albumId"]) or {}).get("title")
                break
        else:
            primera = grupo.tracks[0]
            grupo.target_id = primera.get("albumId")
            grupo.target_title = (albums.get(primera.get("albumId") or "") or {}).get("title")
            grupo.target_existed = True

    resultado = list(grupos.values())
    if not agrupar_sueltas:
        return resultado, sin_resolver

    # `ineditos` responde por todas las desconocidas —o las agrupa, o explica
    # por qué no puede—, así que su veredicto sustituye al «sin coincidencia»
    # genérico en vez de sumarse a él y contar la misma pista dos veces.
    cajones, sin_sitio = ineditos(payload, desconocidas)
    tratadas = {f"{t.get('artistName')} — {t.get('title')}" for t in desconocidas}
    sin_resolver = [par for par in sin_resolver if par[0] not in tratadas]
    return resultado + cajones, sin_resolver + sin_sitio


def apply(
    grupos: list[Group],
    *,
    token: str,
    tracks_url: str = ADMIN_TRACKS_ENDPOINT,
    albums_url: str = ADMIN_ALBUMS_ENDPOINT,
    dry_run: bool = False,
) -> Report:
    """Mueve las pistas a su disco y le pone el año. Un fallo no detiene el resto."""
    report = Report()

    for grupo in grupos:
        if not grupo.target_id:
            report.failed.append((grupo.album_title, "sin álbum de destino"))
            continue

        etiquetas = [f"{grupo.artist_name} — {t.get('title')}" for t in grupo.tracks]

        if dry_run:
            report.published.extend(etiquetas)
            report.moved += sum(1 for t in grupo.tracks if t.get("albumId") != grupo.target_id)
            if not grupo.target_existed:
                report.renamed += 1
            continue

        # 1 · mover. Solo las que no estén ya en el destino.
        movidas = 0
        for track in grupo.tracks:
            if track.get("albumId") == grupo.target_id:
                continue
            try:
                _patch(f"{tracks_url}/{track['id']}", {"albumId": grupo.target_id}, token=token)
                movidas += 1
            except RuntimeError as error:
                report.failed.append((f"{grupo.artist_name} — {track.get('title')}", str(error)))
        report.moved += movidas

        # 2 · titular y fechar el destino. Este PATCH es el que las publica.
        cuerpo: dict = {}
        if grupo.year:
            cuerpo["year"] = grupo.year
        if _key(grupo.target_title) != _key(grupo.album_title):
            cuerpo["title"] = grupo.album_title
        # Nunca sobre un disco que ya existía: su portada es arte curado y este
        # PATCH la sustituiría sin preguntar. Solo se viste lo que se acaba de
        # fabricar, que hasta ahora llevaba el relleno gris.
        if grupo.cover_url and not grupo.target_existed:
            cuerpo["coverUrl"] = grupo.cover_url
        if not cuerpo:
            report.failed.append((grupo.album_title, "MusicBrainz no dio año para este disco"))
            continue

        try:
            respuesta = _patch(f"{albums_url}/{grupo.target_id}", cuerpo, token=token)
        except RuntimeError as error:
            report.failed.append((grupo.album_title, str(error)))
            continue

        if "title" in cuerpo and not grupo.target_existed:
            report.renamed += 1
        publicadas = int(respuesta.get("published") or 0)
        report.published.extend(etiquetas[:publicadas] if publicadas else [])
        if publicadas < len(etiquetas):
            # El álbum ya tenía año y las pistas siguen esperando otra cosa.
            for etiqueta in etiquetas[publicadas:]:
                report.failed.append((etiqueta, "sigue en espera tras el cambio"))

    return report


def main(argv: list[str] | None = None) -> int:
    for flujo in (sys.stdout, sys.stderr):
        if hasattr(flujo, "reconfigure"):
            flujo.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        prog="pulse-dl rescatar",
        description="Devuelve al catálogo las pistas que subieron sin álbum.",
    )
    parser.add_argument("--url", default=ADMIN_TRACKS_ENDPOINT, help="endpoint de la API")
    parser.add_argument("--dry-run", action="store_true",
                        help="enseñar qué se cambiaría sin cambiar nada")
    parser.add_argument("--agrupar-sueltas", action="store_true",
                        help=f"las que MusicBrainz no reconozca van a un «{INEDITOS}» "
                             "del artista en vez de quedarse en espera")
    args = parser.parse_args(argv)

    try:
        token = token_from_env()
        payload = Catalog.fetch_admin(args.url, token=token)
    except (MissingToken, CatalogUnavailable) as error:
        print(f"{error}", file=sys.stderr)
        return 2

    pendientes = waiting(payload)
    print(f"{len(pendientes)} pistas en espera de {len(payload.get('tracks') or [])}")
    if not pendientes:
        print("\nNo hay nada que rescatar.")
        return 0

    print("\nPreguntando a MusicBrainz a qué disco pertenecen (1 consulta/segundo)…")

    def avisar(indice: int, total: int, etiqueta: str) -> None:
        print(f"  [{indice}/{total}] {etiqueta}", flush=True)

    grupos, sin_resolver = plan(payload, on_progress=avisar,
                                agrupar_sueltas=args.agrupar_sueltas)

    print(f"\n{len(grupos)} discos para {sum(len(g.tracks) for g in grupos)} pistas:")
    for grupo in sorted(grupos, key=lambda g: (g.artist_name, g.album_title)):
        if grupo.album_title == INEDITOS:
            destino = "cajón de sueltas"
        else:
            destino = "álbum existente" if grupo.target_existed else "single reconvertido"
        print(f"\n  {grupo.artist_name} · {grupo.album_title} ({grupo.year or 'sin año'})  [{destino}]")
        if grupo.cover_url and not grupo.target_existed:
            print(f"      portada: {grupo.cover_url}")
        elif grupo.album_title == INEDITOS:
            print("      portada: ninguna — el artista no tiene foto ni discos con carátula")
        for track in grupo.tracks:
            print(f"      {track.get('title')}")

    if sin_resolver:
        print(f"\n{len(sin_resolver)} sin resolver, se quedan como están:")
        for etiqueta, motivo in sin_resolver:
            print(f"  · {etiqueta} — {motivo}")

    informe = apply(grupos, token=token, tracks_url=args.url, dry_run=args.dry_run)

    if args.dry_run:
        print(f"\nSe rescatarían {len(informe.published)} pistas "
              f"({informe.moved} cambiarían de álbum, {informe.renamed} singles se reconvertirían).")
        print("Simulación: nada se envió.")
        return 0

    print(f"\n{informe.summary}")
    for etiqueta, motivo in informe.failed:
        print(f"  ✗ {etiqueta} — {motivo}", file=sys.stderr)

    return 1 if informe.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
