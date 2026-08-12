"""Lo que Pulse ya tiene publicado, visto desde pulse-dl.

La fuente es la API, consultada en el momento: `GET /v1/admin/tracks` cuando hay
token —la lista completa, publicadas y en espera— y `GET /v1/catalog` para el
payload público. No se guarda copia en disco: un snapshot envejece en cuanto
alguien publica algo, y creerle es lo que hacía resubir lo ya subido.

Sigue sin haber dependencia de código entre los dos proyectos: solo JSON sobre
HTTP.

Para qué sirve: el catálogo es la autoridad sobre nombres de artista, títulos de
álbum, años y géneros ya curados a mano. Consultarlo antes de inventar evita las
tres formas de duplicado que más ensucian la biblioteca:

  · el mismo artista escrito de dos maneras   ("MIRANDA!" y "Miranda!")
  · el mismo disco con y sin acento           ("El disco de tu corazon")
  · volver a bajar una portada que ya existe
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .models import TrackRecord
from .titles import slugify

CATALOG_ENDPOINT = "http://localhost:4000/v1/catalog"
# La lista completa: publicadas **y en espera**. `/v1/catalog` solo enseña las
# publicadas, y esa media verdad es la que hacía re-subir por duplicado todo lo
# que estaba esperando álbum o año.
ADMIN_TRACKS_ENDPOINT = "http://localhost:4000/v1/admin/tracks"

# El disco donde acaban las canciones sueltas de un artista. Vive aquí, y no en
# `rescatar`, porque quien decide si una pista está suelta es esta clase y quien
# monta el estante es aquel módulo: si cada uno tuviera su propio nombre, el
# agrupado dejaría de reconocer lo que él mismo creó.
INEDITOS = "Inéditos"


class CatalogUnavailable(RuntimeError):
    """No se pudo obtener el catálogo. Nunca debe detener una descarga."""


def _key(text: str | None) -> str:
    """Clave de comparación laxa: sin acentos, sin mayúsculas, sin puntuación."""
    return slugify(text, fallback="") if text else ""


@dataclass(frozen=True)
class CatalogTrack:
    slug: str
    title: str
    artist: str
    album: str | None
    year: int | None
    has_cover: bool
    # De dónde sacar la carátula para enseñarla. `has_cover` solo dice si la
    # hay; para pintarla hace falta la URL, y la API ya la sirve absoluta.
    cover_url: str | None = None
    # De dónde bajar el audio si en local no lo tenemos. La API lo sirve, así
    # que recuperar una pista publicada no obliga a volver a la fuente original.
    stream_url: str | None = None
    duration: int = 0
    # El disco al que pertenece. Hace falta para corregir su año, que es el
    # dato que retiene pistas fuera del catálogo.
    album_id: str | None = None
    # El slug de ese disco. Es lo único que distingue un álbum de verdad del
    # single que la API fabrica cuando una pista sube sin disco, y de esa
    # distinción dependen dos arreglos que no se parecen en nada.
    album_slug: str | None = None
    # Falso cuando la API la aceptó pero la dejó esperando álbum o año. El audio
    # ya está subido igualmente: para «¿hay que subir esto?» cuenta como que sí
    # existe, y por eso esta clase deja de hablar solo de lo publicado.
    is_published: bool = True

    @property
    def sin_disco(self) -> bool:
        """¿Su «álbum» es el single que fabricó la API por no venir uno?

        Se reconoce por el slug —`single-<slug de la pista>`, que es como lo
        nombra `publishTrack`— y no porque el álbum se llame igual que la
        canción: hay discos homónimos de su tema principal, y confundirlos
        sacaría una pista legítima de su sitio.

        Importa porque parte en dos el montón de «en espera». A una pista con
        disco real solo le falta el año de ese disco. A esta le falta el disco
        entero, y ponerle año a un single inventado no arregla nada.
        """
        # Hacen falta las dos señales, y ninguna vale sola. El slug dice cómo
        # **nació** el álbum, no cómo está hoy: renombrarlo nunca lo cambia, así
        # que un single ya reconvertido en disco de verdad —«Harry's House», con
        # su año— conserva su `single-…` para siempre y se contaría como suelta.
        # Y el título solo tampoco basta: hay discos que se llaman igual que su
        # tema principal. Juntas dicen lo que importa: nació como single y nadie
        # lo ha arreglado todavía. De paso cubre el estante «Inéditos», que
        # tampoco se llama como ninguna de sus canciones.
        nacio_single = bool(self.album_slug) and self.album_slug == f"single-{self.slug}"
        return nacio_single and _key(self.album) == _key(self.title)

    @property
    def espera_por(self) -> str | None:
        """Qué le falta para entrar al catálogo, o None si ya está dentro."""
        if self.is_published:
            return None
        return "sin disco" if self.sin_disco else "falta año"


@dataclass
class Catalog:
    """Índice de solo lectura sobre el catálogo publicado."""

    artists: dict[str, dict] = field(default_factory=dict)   # slug -> artista
    albums: dict[str, dict] = field(default_factory=dict)    # slug -> álbum
    tracks: list[CatalogTrack] = field(default_factory=list)

    # Índices derivados, todos por clave laxa.
    _artist_by_key: dict[str, str] = field(default_factory=dict, repr=False)
    _album_by_key: dict[str, dict] = field(default_factory=dict, repr=False)
    _track_by_slug: dict[str, CatalogTrack] = field(default_factory=dict, repr=False)
    _track_by_pair: dict[tuple[str, str], CatalogTrack] = field(default_factory=dict, repr=False)
    _track_by_title: dict[str, list[CatalogTrack]] = field(default_factory=dict, repr=False)

    # --- construcción ------------------------------------------------------

    @classmethod
    def empty(cls) -> "Catalog":
        """Catálogo vacío: todo lo que se le pregunte responde «no lo conozco».

        Permite llamar a los métodos sin comprobar antes si hay catálogo.
        """
        return cls()

    @classmethod
    def from_payload(cls, payload: dict) -> "Catalog":
        artistas = {a["slug"]: a for a in payload.get("artists") or []}
        albumes = {a["slug"]: a for a in payload.get("albums") or []}
        # El catálogo relaciona por id; aquí solo interesa el slug del artista.
        artista_por_id = {a["id"]: a for a in artistas.values()}
        album_por_id = {a["id"]: a for a in albumes.values()}

        catalogo = cls(artists=artistas, albums=albumes)

        for artista in artistas.values():
            catalogo._artist_by_key[_key(artista["name"])] = artista["slug"]

        for album in albumes.values():
            artista = artista_por_id.get(album.get("artistId"))
            if not artista:
                continue
            album["artistSlug"] = artista["slug"]
            catalogo._album_by_key[f"{artista['slug']}/{_key(album['title'])}"] = album

        for pista in payload.get("tracks") or []:
            artista = artista_por_id.get(pista.get("artistId"))
            if not artista:
                continue
            album = album_por_id.get(pista.get("albumId"))

            entrada = CatalogTrack(
                slug=pista["slug"],
                title=pista["title"],
                artist=artista["name"],
                album=album["title"] if album else None,
                # El importador escribe 0 cuando no sabe el año; aquí es vacío.
                year=(album.get("year") or None) if album else None,
                has_cover=bool(album and "placeholder" not in (album.get("coverUrl") or "")),
                cover_url=pista.get("coverUrl") or (album or {}).get("coverUrl"),
                stream_url=pista.get("streamUrl"),
            )
            catalogo.tracks.append(entrada)
            catalogo._track_by_slug[entrada.slug] = entrada
            catalogo._track_by_pair[(_key(artista["name"]), _key(entrada.title))] = entrada
            catalogo._track_by_title.setdefault(_key(entrada.title), []).append(entrada)

        return catalogo

    @classmethod
    def from_admin_payload(cls, payload: dict) -> "Catalog":
        """Índice desde `GET /v1/admin/tracks`: la lista entera de la base.

        Mismo índice que `from_payload`, con dos diferencias que importan:

          · entran también las pistas en espera, que son las que el catálogo
            público oculta y por las que se volvía a subir lo ya subido;
          · el artista viene desnormalizado en cada fila (`artistName`), no en
            una lista aparte, así que se reconstruye desde ahí.

        Lo único que se pierde son los géneros curados del artista, que este
        endpoint no expone. `genres()` responderá vacío, que es lo que ya hacía
        para un artista desconocido.
        """
        albumes: dict[str, dict] = {}
        for album in payload.get("albums") or []:
            if album.get("slug"):
                albumes[album["slug"]] = dict(album)

        artistas: dict[str, dict] = {}
        for fila in [*(payload.get("tracks") or []), *(payload.get("albums") or [])]:
            nombre, artista_id = fila.get("artistName"), fila.get("artistId")
            if not nombre or not artista_id:
                continue
            slug = slugify(nombre)
            artistas.setdefault(slug, {"id": artista_id, "slug": slug, "name": nombre, "genres": []})

        artista_por_id = {a["id"]: a for a in artistas.values()}
        album_por_id = {a["id"]: a for a in albumes.values() if a.get("id")}

        catalogo = cls(artists=artistas, albums=albumes)

        for artista in artistas.values():
            catalogo._artist_by_key[_key(artista["name"])] = artista["slug"]

        for album in albumes.values():
            artista = artista_por_id.get(album.get("artistId"))
            if not artista:
                continue
            album["artistSlug"] = artista["slug"]
            catalogo._album_by_key[f"{artista['slug']}/{_key(album['title'])}"] = album

        for pista in payload.get("tracks") or []:
            nombre = pista.get("artistName")
            if not pista.get("slug") or not nombre:
                continue
            album = album_por_id.get(pista.get("albumId"))

            entrada = CatalogTrack(
                slug=pista["slug"],
                title=pista["title"],
                artist=nombre,
                album=(album or {}).get("title") or pista.get("albumTitle"),
                # La API escribe 0 cuando no sabe el año; aquí es vacío.
                year=((album or {}).get("year") or None),
                has_cover="placeholder" not in (pista.get("coverUrl") or "placeholder"),
                cover_url=pista.get("coverUrl") or (album or {}).get("coverUrl"),
                stream_url=pista.get("streamUrl"),
                duration=int(pista.get("duration") or 0),
                album_id=pista.get("albumId"),
                album_slug=(album or {}).get("slug"),
                is_published=bool(pista.get("isPublished")),
            )
            catalogo.tracks.append(entrada)
            catalogo._track_by_slug[entrada.slug] = entrada
            catalogo._track_by_pair[(_key(nombre), _key(entrada.title))] = entrada
            catalogo._track_by_title.setdefault(_key(entrada.title), []).append(entrada)

        return catalogo

    @classmethod
    def fetch(cls, url: str = CATALOG_ENDPOINT, *, timeout: int = 10) -> dict:
        """Descarga el catálogo de la API y devuelve el payload crudo."""
        try:
            with urllib.request.urlopen(url, timeout=timeout) as respuesta:
                return json.loads(respuesta.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
            raise CatalogUnavailable(
                f"no se pudo consultar {url}: {error}. ¿Está levantada pulse-api?"
            ) from error

    @classmethod
    def fetch_admin(
        cls,
        url: str = ADMIN_TRACKS_ENDPOINT,
        *,
        token: str,
        timeout: int = 30,
    ) -> dict:
        """Descarga la lista completa de la base. Requiere el token de admin.

        Es la fuente de verdad para «¿esto ya está subido?». Si falla, lanza:
        quien pregunte tiene que enterarse, porque seguir con una copia vieja es
        exactamente lo que provocaba subir dos veces la misma pista.
        """
        peticion = urllib.request.Request(url, headers={"x-pulse-admin-token": token})
        try:
            with urllib.request.urlopen(peticion, timeout=timeout) as respuesta:
                return json.loads(respuesta.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detalle = "token de admin rechazado" if error.code in (401, 403) else f"HTTP {error.code}"
            raise CatalogUnavailable(f"no se pudo consultar {url}: {detalle}") from error
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
            raise CatalogUnavailable(
                f"no se pudo consultar {url}: {error}. ¿Está levantada pulse-api?"
            ) from error

    # --- consultas ---------------------------------------------------------

    def __bool__(self) -> bool:
        return bool(self.tracks or self.artists)

    @property
    def summary(self) -> str:
        publicadas = sum(1 for t in self.tracks if t.is_published)
        en_espera = len(self.tracks) - publicadas
        cola = f"{publicadas} pistas publicadas"
        if en_espera:
            cola += f" · {en_espera} en espera"
        return f"{len(self.artists)} artistas · {len(self.albums)} álbumes · {cola}"

    def artist_name(self, name: str | None) -> str | None:
        """Nombre canónico del artista, si el catálogo ya lo conoce.

        Devuelve "Miranda!" tanto para "MIRANDA!" como para "miranda". Sin esto
        cada variante crea un artista nuevo al importar.
        """
        if not name:
            return None
        slug = self._artist_by_key.get(_key(name))
        return self.artists[slug]["name"] if slug else None

    def album_title(self, artist: str | None, album: str | None) -> str | None:
        """Título canónico del álbum dentro de ese artista, si ya existe."""
        if not artist or not album:
            return None
        slug = self._artist_by_key.get(_key(artist))
        if not slug:
            return None
        encontrado = self._album_by_key.get(f"{slug}/{_key(album)}")
        return encontrado["title"] if encontrado else None

    def artist_slug(self, artist: str | None) -> str | None:
        """Slug con el que ese artista ya está publicado, si lo está.

        Igual que con pistas y álbumes: una vez publicado, el slug es su
        identidad, y enviar el derivado crearía un artista paralelo.
        """
        return self._artist_by_key.get(_key(artist)) if artist else None

    def album_slug(self, artist: str | None, album: str | None) -> str | None:
        """Slug con el que ese disco ya está publicado, si lo está.

        Igual que con las pistas: una vez publicado, el slug es su identidad.
        Cambiar la convención no debe partir en dos un álbum que ya existe.
        """
        if not artist or not album:
            return None
        slug = self._artist_by_key.get(_key(artist))
        if not slug:
            return None
        encontrado = self._album_by_key.get(f"{slug}/{_key(album)}")
        return encontrado["slug"] if encontrado else None

    def album_year(self, artist: str | None, album: str | None) -> int | None:
        if not artist or not album:
            return None
        slug = self._artist_by_key.get(_key(artist))
        if not slug:
            return None
        encontrado = self._album_by_key.get(f"{slug}/{_key(album)}")
        año = encontrado.get("year") if encontrado else None
        # El importador escribe 0 cuando no sabe el año; para nosotros es vacío.
        return año or None

    def genres(self, artist: str | None) -> list[str]:
        """Géneros ya curados del artista. Lista vacía si no se sabe."""
        if not artist:
            return []
        slug = self._artist_by_key.get(_key(artist))
        return list(self.artists[slug].get("genres") or []) if slug else []

    def cover_url(self, artist: str | None, album: str | None) -> str | None:
        """De dónde bajar la portada publicada de ese disco, si la tiene.

        None cuando el disco quedó con la de relleno: esa no vale la pena
        traerla, y confundirla con una buena impediría volver a buscarla.
        """
        if not artist or not album:
            return None
        slug = self._artist_by_key.get(_key(artist))
        if not slug:
            return None
        encontrado = self._album_by_key.get(f"{slug}/{_key(album)}")
        url = encontrado.get("coverUrl") if encontrado else None
        return url if url and "placeholder" not in url else None

    def albums_with_cover(self) -> list[tuple[str, str]]:
        """(título de álbum, url de portada) de todo lo publicado con carátula."""
        salida = []
        for album in self.albums.values():
            url = album.get("coverUrl") or ""
            if url and "placeholder" not in url:
                salida.append((album["title"], url))
        return salida

    def has_cover(self, artist: str | None, album: str | None) -> bool:
        """True si ese disco ya tiene portada publicada (no la de relleno)."""
        if not artist or not album:
            return False
        slug = self._artist_by_key.get(_key(artist))
        if not slug:
            return False
        encontrado = self._album_by_key.get(f"{slug}/{_key(album)}")
        if not encontrado:
            return False
        return "placeholder" not in (encontrado.get("coverUrl") or "")

    def find(
        self,
        *,
        artist: str | None = None,
        title: str | None = None,
        slug: str | None = None,
        loose: bool = True,
    ) -> CatalogTrack | None:
        """Busca una pista publicada, de la coincidencia más fiable a la más laxa.

        El orden importa: el slug es exacto, el par artista+título tolera
        acentos y mayúsculas, y el cruce rescata los archivos cuyo nombre quedó
        al revés ("Traición - Miranda!.mp3", donde el artista acabó en el
        título).

        `loose` habilita el último recurso: un título que es único en todo el
        catálogo. Basta para reconciliar lo que ya se sabe publicado, pero al
        descargar hay que apagarlo —dos grupos distintos pueden tener una
        canción con el mismo nombre— y dejar que `resolve` lo corrobore.
        """
        if slug and slug in self._track_by_slug:
            return self._track_by_slug[slug]

        clave_artista, clave_titulo = _key(artist), _key(title)

        directo = self._track_by_pair.get((clave_artista, clave_titulo))
        if directo:
            return directo

        cruzado = self._track_by_pair.get((clave_titulo, clave_artista))
        if cruzado:
            return cruzado

        candidatos = self._track_by_title.get(clave_titulo) or []
        if loose and len(candidatos) == 1:
            return candidatos[0]

        return None

def _mentions(record: TrackRecord, artist: str | None) -> bool:
    """¿Aparece ese artista en algún sitio de lo que trajo la fuente?

    Corrobora una coincidencia hallada solo por slug. Sin esto, una canción
    nueva cuyo título derive en un slug ya publicado —dos «Yellow» de grupos
    distintos— se tomaría por la que ya está y acabaría sustituyéndola.
    """
    if not artist:
        return False
    partes = [record.artist, record.title, record.source_title, record.source_uploader]
    texto = f"-{_key(' '.join(p for p in partes if p))}-"
    return f"-{_key(artist)}-" in texto


def resolve(record: TrackRecord, catalog: "Catalog | None") -> CatalogTrack | None:
    """La pista publicada que corresponde a esta ficha, o None.

    Tres grados de evidencia, de más firme a menos:

    1. El slug ya adoptado: es su identidad, no hay nada que corroborar.
    2. Artista y título, tolerando acentos, mayúsculas y el orden cruzado.
    3. El slug derivado del título, o un título único en todo el catálogo,
       **solo si** el artista publicado aparece en lo que trajo la fuente. Es lo
       que reconoce los vídeos subidos por un canal con otro nombre ("Pelo Music
       Group — Miranda! Don") sin abrir la puerta a confundir dos canciones que
       se llaman igual.
    """
    if not catalog:
        return None

    if record.catalog_slug:
        adoptada = catalog.find(slug=record.catalog_slug)
        if adoptada is not None:
            return adoptada

    firme = catalog.find(artist=record.artist, title=record.title, loose=False)
    if firme is not None:
        return firme

    posibles = (
        catalog.find(slug=slugify(record.title)),
        catalog.find(artist=record.artist, title=record.title),
    )
    for probable in posibles:
        if probable is not None and _mentions(record, probable.artist):
            return probable

    return None


def canonicalise(record: TrackRecord, catalog: "Catalog | None") -> list[str]:
    """Alinea la ficha con lo que Pulse ya publicó. Devuelve qué se ajustó.

    Se aplica antes de consultar MusicBrainz y antes de decidir el nombre del
    archivo, que es lo que evita el duplicado en origen: si el artista ya existe
    como "Miranda!", esta descarga no debe crear otro llamado "MIRANDA!".

    Solo canoniza formas y rellena huecos. Nunca sustituye un álbum por otro
    distinto: si la fuente dijo un disco y el catálogo dice otro, gana la fuente
    y la discrepancia se resuelve en la mesa de revisión.
    """
    if not catalog:
        return []

    ajustes: list[str] = []

    canonico = catalog.artist_name(record.artist)
    if canonico and canonico != record.artist:
        record.artist = canonico
        ajustes.append("artista")

    if record.album:
        titulo = catalog.album_title(record.artist, record.album)
        if titulo and titulo != record.album:
            record.album = titulo
            ajustes.append("álbum")

    # Una pista ya publicada aporta su disco, su año y —sobre todo— el slug con
    # el que entró, para que al reimportarla se actualice en vez de duplicarse.
    publicada = resolve(record, catalog)
    if publicada is not None:
        if publicada.artist and publicada.artist != record.artist:
            record.artist = publicada.artist
            ajustes.append("artista")
        if publicada.title and publicada.title != record.title:
            record.title = publicada.title
            ajustes.append("título")
        if record.catalog_slug != publicada.slug:
            record.catalog_slug = publicada.slug
            ajustes.append("slug")
        if not record.album and publicada.album:
            record.album = publicada.album
            ajustes.append("álbum")
        if not record.year and publicada.year:
            record.year = publicada.year
            ajustes.append("año")

    if record.album and not record.year:
        año = catalog.album_year(record.artist, record.album)
        if año:
            record.year = año
            ajustes.append("año")

    if ajustes:
        record.notes.append(f"catálogo de Pulse aportó: {', '.join(dict.fromkeys(ajustes))}")

    return ajustes