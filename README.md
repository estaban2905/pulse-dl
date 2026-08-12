<div align="center">

# pulse-dl

**De una URL a una fila de catálogo, sin teclear nada.**

Descarga audio por lotes, completa sus datos y los sube al catálogo
de Pulse Music.

<br>

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://python.org)
[![yt-dlp](https://img.shields.io/badge/yt--dlp-2026.7-FF0000?style=for-the-badge&logo=youtube&logoColor=white)](https://github.com/yt-dlp/yt-dlp)
[![FFmpeg](https://img.shields.io/badge/FFmpeg-required-007808?style=for-the-badge&logo=ffmpeg&logoColor=white)](https://ffmpeg.org)
[![Qt](https://img.shields.io/badge/PySide6-Qt_6.11-41CD52?style=for-the-badge&logo=qt&logoColor=white)](https://doc.qt.io/qtforpython/)

[![MusicBrainz](https://img.shields.io/badge/MusicBrainz-metadata-BA478F?style=flat-square&logo=musicbrainz&logoColor=white)](https://musicbrainz.org)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?style=flat-square&logo=postgresql&logoColor=white)](https://postgresql.org)
[![Tests](https://img.shields.io/badge/tests-15_suites_pasando-2EA043?style=flat-square&logo=pytest&logoColor=white)](#pruebas)
[![Sin red](https://img.shields.io/badge/pruebas-sin_red-0969DA?style=flat-square)](#pruebas)
[![Álbum](https://img.shields.io/badge/acierto_de_álbum-10%2F10-2EA043?style=flat-square)](#elegir-el-lanzamiento-correcto)

</div>

<br>

> Descargar es la parte fácil. Lo caro es que la pista acabe en la base de datos
> con **artista, álbum, año, portada y duración correctos**. Eso es lo que
> automatiza esta herramienta.

Es un proyecto **independiente**: no importa código de `pulse-api`, `pulse-web`
ni `pulse-mobile`, ni ellos el suyo. La única unión es la API HTTP de Pulse,
que además es **la única fuente de verdad**: aquí no se lleva ningún censo
paralelo de la biblioteca, así que no hay dos listas que puedan contradecirse.

<br>

<table>
<tr>
<td width="33%" valign="top">

### Descarga

Mejor stream disponible, siempre. Conversión posterior con FFmpeg. Escritura
atómica: nada llega a medias.

</td>
<td width="33%" valign="top">

### Completa

Metadata de la fuente, MusicBrainz para lo que falte, y una tabla editable para
la última palabra.

</td>
<td width="33%" valign="top">

### Integra

El audio, la portada y los datos suben en una sola petición. La base de datos de
Pulse queda poblada sin tocar nada a mano.

</td>
</tr>
</table>

<br>

---

## Índice

<table>
<tr>
<td valign="top">

**Empezar**
- [Requisitos](#requisitos)
- [Instalación](#instalación)
- [Uso en 30 segundos](#uso-en-30-segundos)

</td>
<td valign="top">

**Entender**
- [El flujo completo](#el-flujo-completo)
- [Arquitectura](#arquitectura)
- [Tecnologías](#tecnologías)

</td>
<td valign="top">

**Manejar**
- [La mesa de trabajo](#la-mesa-de-trabajo)
- [Línea de comandos](#línea-de-comandos)
- [Integración con pulse-api](#integración-con-pulse-api)
- [Sincronizar con Pulse](#traer-de-vuelta-lo-que-se-curó-en-pulse)

</td>
<td valign="top">

**Profundizar**
- [Decisiones de diseño](#decisiones-de-diseño)
- [Elegir el lanzamiento](#elegir-el-lanzamiento-correcto)
- [Cuando YouTube bloquea](#cuando-youtube-bloquea)
- [Pruebas](#pruebas)
- [Limitaciones](#lo-que-no-está-resuelto)

</td>
</tr>
</table>

---

## Requisitos

<table>
<tr><th>Componente</th><th>Versión</th><th>Para qué</th><th></th></tr>
<tr>
  <td><img src="https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white" alt="Python"></td>
  <td><code>3.12+</code></td><td>todo el motor</td>
  <td><b>obligatorio</b></td>
</tr>
<tr>
  <td><img src="https://img.shields.io/badge/FFmpeg-007808?logo=ffmpeg&logoColor=white" alt="FFmpeg"></td>
  <td>reciente</td><td>convertir y medir el audio</td>
  <td><b>obligatorio</b></td>
</tr>
<tr>
  <td><img src="https://img.shields.io/badge/yt--dlp-FF0000?logo=youtube&logoColor=white" alt="yt-dlp"></td>
  <td><code>≥2026.7.4</code></td><td>obtener el audio</td>
  <td>vía pip</td>
</tr>
<tr>
  <td><img src="https://img.shields.io/badge/PySide6-41CD52?logo=qt&logoColor=white" alt="Qt"></td>
  <td><code>≥6.11</code></td><td>la ventana</td>
  <td>solo para la UI</td>
</tr>
</table>

FFmpeg no se instala con pip:

```powershell
winget install Gyan.FFmpeg
```

No hace falta reiniciar la terminal ni tocar el `PATH`. Si los binarios no
aparecen ahí, [`tools.py`](pulse_dl/tools.py) los busca donde los dejó winget. Y
si aun así faltan, tanto el CLI como la ventana **lo dicen antes de empezar**,
en vez de fallar a mitad de la tanda.

<br>

**Conexión**: necesaria para descargar, consultar MusicBrainz y publicar. La
conversión y la medición funcionan sin red; saber qué falta por subir, no, porque
esa respuesta solo la tiene la API.

---

## Instalación

```powershell
cd C:\ruta\al\workspace\pulse-dl
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

> [!IMPORTANT]
> **yt-dlp se rompe cada pocas semanas** porque las plataformas cambian. Es la
> causa número uno de que estas herramientas dejen de funcionar. Antes de dar
> por perdida una descarga:
>
> ```powershell
> .venv\Scripts\python -m pip install -U yt-dlp
> ```

---

## Uso en 30 segundos

```powershell
# 1 · descargar, revisar y publicar, todo desde la ventana
.venv\Scripts\python ui\main.py
```

Un comando. La ventana enseña **solo lo que la API todavía no tiene**, y el botón
«Publicar» lo sube. Nada manual entre medias, y nada de copiar carpetas.

Para lotes desatendidos, sin ventana:

```powershell
.venv\Scripts\python -m pulse_dl.cli urls.txt -o C:\Musica
```

---

## El flujo completo

```text
   TÚ                pulse-dl                   contrato              pulse-api
   │                    │                          │                     │
 pegas URL ──────────►  │                          │                     │
                        │                          │                     │
                   ┌────┴────┐                     │                     │
                   │ 1 URLs  │ valida, deduplica   │                     │
                   │ 2 yt-dlp│ mejor audio         │                     │
                   │ 3 ffmpeg│ → MP3 V2            │                     │
                   │ 4 probe │ duración real       │                     │
                   │ 5 meta  │ álbum, año, portada │                     │
                   └────┬────┘                     │                     │
                        │                          │                     │
 revisas la tabla ◄─────┤                          │                     │
 corriges lo ámbar ─────►                          │                     │
                        │                          │                     │
                   Publicar ─────────────►  POST /v1/admin/tracks ──────►│
                                            audio + portada + datos       │
                                            en una sola petición          │
                                                                          ▼
                                                                  ┌──────────────┐
                                                                  │ guarda audio │
                                                                  │ upsert x slug│
                                                                  └──────┬───────┘
                                                                         ▼
                                                                    PostgreSQL
                                                                         │
                        GET /v1/admin/tracks ◄────────────────────────────┤
                        (qué falta por subir)            /v1/catalog ─────┤
                                                    /v1/tracks/:id/stream
```

La flecha de vuelta es la que importa: **qué falta por subir se pregunta a la
API**, no a un registro local. Por eso no hay dos listas que puedan
desincronizarse, y por eso una API caída detiene la publicación en vez de
reenviar la biblioteca entera.

<details>
<summary><b>Fase 1 · Adquisición</b> — de la URL al MP3 medido</summary>

<br>

[`urls.py`](pulse_dl/urls.py) valida lo que pegaste, elimina duplicados
comparando el **identificador** (no el texto literal) y avisa de las URLs que
parecen cortadas al copiar.

[`download.py`](pulse_dl/download.py) pide siempre `bestaudio/best` y va
probando clientes de YouTube hasta que uno responde. La descarga cae en
`salida/.parcial/`, FFmpeg convierte, y **solo entonces** el archivo se mueve a
`salida/audio/`. Interrumpir el proceso no deja restos en la biblioteca.

[`probe.py`](pulse_dl/probe.py) mide con ffprobe el archivo que realmente quedó
en disco: duración, bitrate, codec y tamaño.

</details>

<details>
<summary><b>Fase 2 · Metadata</b> — cuatro capas, de más fiable a menos</summary>

<br>

| Capa | Origen | Fiabilidad |
| :--: | --- | --- |
| **0** | Campos musicales de la plataforma | exacta cuando existe |
| **1** | Título limpio del vídeo | deducción |
| **2** | MusicBrainz + Cover Art Archive | verificable por MBID |
| **3** | Tú, en la mesa de revisión | la última palabra |

Un dato existente **nunca** se sobrescribe con uno consultado: lo que afirma la
plataforma sobre su propio contenido es más específico que una búsqueda por
nombre.

</details>

<details>
<summary><b>Fase 3 · El contrato</b> — donde terminan las responsabilidades</summary>

<br>

```text
salida/
├── audio/           los MP3 con nombre legible
├── covers/          las portadas encontradas
└── borradores.json  lo tecleado a mano sobre lo aún no subido
```

`borradores.json` **no es un censo de la biblioteca**: solo guarda las
correcciones de las pistas que todavía no están en la API, para que cerrar la
app no obligue a volver a escribirlas. En cuanto una pista sube, su borrador se
descarta. Qué existe lo dice la API y solo la API.

</details>

<details>
<summary><b>Fases 4 y 5 · Importación y servicio</b></summary>

<br>

`POST /v1/admin/tracks`, del lado de pulse-api, guarda el audio en `storage/`
con el nombre del slug y hace *upsert* de artista, álbum y pista. No hay paso
intermedio: la misma petición que trae el MP3 es la que puebla la base.

La API sirve `/v1/catalog` desde PostgreSQL y `/v1/tracks/:id/stream` con
soporte de rangos (`206 Partial Content`), que es lo que permite hacer *seek*
sin descargar el archivo entero.

</details>

---

## Arquitectura

```text
pulse-dl/
│
├── pulse_dl/            ░ motor, sin interfaz
│   ├── config.py          ajustes del lote y sus validaciones
│   ├── urls.py            validar, deduplicar, detectar URLs cortadas
│   ├── titles.py          limpiar título y separar artista de canción
│   ├── download.py        yt-dlp: mejor stream, clientes alternativos
│   ├── metadata.py        capa 0 · metadata que ya trae la fuente
│   ├── musicbrainz.py     capa 2 · álbum, año y portada consultados
│   ├── enrich.py          orquesta las capas, rellena solo lo que falta
│   ├── probe.py           ffprobe · duración y bitrate reales
│   ├── catalog.py         lo que la API ya tiene: la fuente de verdad
│   ├── inbox.py           qué hay en audio/ que la API no tenga
│   ├── publish.py         sube audio + portada + datos en una petición
│   ├── publicar.py        ese envío, desde la terminal
│   ├── recover.py         trae de la API el audio que falte en local
│   ├── discard.py         tira lo descargado que no vas a publicar
│   ├── readiness.py       qué entraría y qué no, antes de enviar
│   ├── pipeline.py        cola, concurrencia, aislamiento de errores
│   ├── models.py          entidades compartidas
│   ├── events.py          vocabulario de eventos
│   ├── tools.py           localización de ffmpeg y ffprobe
│   └── cli.py             línea de comandos y eventos JSON
│
├── ui/                  ░ mesa de trabajo en PySide6
│   ├── table.py           tabla editable y barra de progreso
│   ├── detail.py          panel con portada y ficha de la pista
│   ├── library_view.py    el catálogo de Pulse, incluida la espera
│   ├── player.py          escuchar por streamUrl, sin bajar el archivo
│   └── main.py            ventana y hilos de ejecución
│
└── tests/               ░ 14 suites, ninguna usa la red
```

Dos reglas sostienen el diseño:

> **El motor nunca importa la UI.**
> Se comunica emitiendo eventos, y tanto el CLI como la ventana consumen esa
> misma corriente. Añadir otra interfaz no obliga a tocar la lógica, y el CLI
> sirve por sí solo desde el primer día.

> **Lo que puede equivocarse en silencio se separa de lo que habla por red.**
> `choose_release` decide qué disco es el correcto: es una función pura, cubierta
> por pruebas sin conexión. `Client` solo hace HTTP. Un error de criterio se
> detecta en un test, no en producción.

---

## Tecnologías

| Pieza | Elección | Por qué |
| --- | --- | --- |
| **Lenguaje** | Python 3.12 | yt-dlp es Python nativo; usarlo como biblioteca da progreso real y metadata estructurada, no texto que parsear |
| **Descarga** | yt-dlp | no hay alternativa seria; en proceso, sin parsear su salida |
| **Audio** | FFmpeg | estándar de facto para transcodificar |
| **Medición** | ffprobe | única fuente honesta de duración y bitrate |
| **Metadata** | MusicBrainz + Cover Art Archive | gratis, sin clave, cada dato trazable a un MBID |
| **Interfaz** | PySide6 | `QTableView` da tabla editable, orden y selección sin escribir nada |
| **Contrato** | JSON | desacopla los proyectos sin obligarles a compartir código |
| **Pruebas** | stdlib | corren con `python tests/run_all.py`, sin instalar nada |

> [!NOTE]
> **No se usa un modelo de lenguaje para obtener estos datos.** Un LLM responde
> con la misma seguridad cuando acierta que cuando inventa un año, y ese error
> entraría en la base sin nada que lo distinga de un dato bueno. MusicBrainz
> devuelve hechos verificables.
>
> Donde sí aportaría un modelo es en *elegir entre candidatos reales*, que es un
> juicio y no un dato. Ver [Lo que no está resuelto](#lo-que-no-está-resuelto).

---

## La mesa de trabajo

```text
┌ Resumen ─────────────────────────────────────────────────────────┐
│  41         33        8            0        catálogo · 57 pistas │
│  en tanda   listas    incompletas  no entran                     │
└──────────────────────────────────────────────────────────────────┘
┌ Tabla ──────────────────────────────┐┌ Detalle ───────────┐
│ ☑ completado  Bulletproof Cupid  …  ││   ┌───────────┐    │
│ ☑ completado  This Picture       …  ││   │  PORTADA  │    │
│ ░ ███░░ 64%   descargando…          ││   └───────────┘    │
│                                     ││ Bulletproof Cupid  │
│                                     ││ Placebo            │
│                                     ││ Álbum  Sleeping…   │
│                                     ││ Año    2003        │
│                                     ││ Calid. 195 (or.142)│
│                                     ││ [ Abrir carpeta ]  │
└─────────────────────────────────────┘└────────────────────┘
 [← URLs] [Buscar datos] [Biblioteca] [Comprobar] [Registro]  [Publicar]
```

La barra de arriba responde de un vistazo a lo único que importa antes de
exportar: **cuántas entrarían bien, cuántas degradadas y cuántas no entrarían**.
Se recalcula con cada edición, así que corriges un año y la cifra baja al
momento. Un cero se apaga en gris, para que solo destaque lo que sí es un aviso.

**El recorrido**

| | Paso | Detalle |
| :--: | --- | --- |
| 1 | Pega las URLs | una por línea; el contador marca válidas, duplicadas e inválidas |
| 2 | Ajusta formato y calidad | deja `v2` salvo que la fuente lo merezca |
| 3 | Elige carpeta | por defecto `pulse-dl\salida` |
| 4 | **Iniciar descargas** | salta a la tabla, cada fila con su progreso |
| 5 | **Buscar datos que faltan** | MusicBrainz, a 1 petición/segundo |
| 6 | Corrige lo ámbar | doble clic en la celda |
| 7 | **Comprobar** | qué entraría y qué no, sin escribir nada |
| 8 | **Publicar** | sube a la API lo que falta |

**Los dos botones que sustituyen a la terminal**

| Botón | Equivale a | Qué hace |
| --- | --- | --- |
| **Biblioteca** | — | Abre el catálogo de Pulse desde la primera pantalla, sin necesidad de tener nada pendiente. Enseña también lo que quedó en espera, que no se ve en ningún cliente. |
| **Sincronizar con Pulse** | — | Relee la API y, si hay pistas publicadas cuyo audio no tienes aquí, ofrece bajarlas. Va en su propio hilo: consultar por red no debe congelar la ventana. |
| **Comprobar** | `python -m pulse_dl.publicar --dry-run` | Enseña qué se subiría, con el mismo criterio que aplica la API: álbum y año. No envía nada. |

> [!NOTE]
> **La biblioteca no cuelga de tener trabajo pendiente.** Antes solo se llegaba
> a ella desde la mesa de revisión, y sin nada por subir esa mesa no se abre:
> aparecía un aviso de «nada pendiente» que devolvía a la pantalla de pegar
> URLs, dejando el catálogo inalcanzable justo cuando ya no hay otra cosa que
> mirar. Ahora se entra desde el principio, y volver lleva a donde haya algo que
> hacer en vez de a una tabla vacía.

**Dentro de la biblioteca**

```text
┌ Biblioteca ─────────────────────────────┐┌ Ficha ─────────────┐
│ Adore You         Harry Styles  Fine …  ││   ┌───────────┐    │
│ Golden            Harry Styles  Fine …  ││   │  CARÁTULA │    │
│ As It Was         Harry Styles  Harry…  ││   └───────────┘    │
│ Watermelon Sugar  Harry Styles  Fine …  ││ Adore You          │
│                                         ││ Harry Styles       │
│                                         ││ Álbum  Fine Line   │
│                                         ││ Año    2019        │
│                                         ││ Estado publicada   │
└─────────────────────────────────────────┘└────────────────────┘
 468 pistas en Pulse    [Ver el disco] [Escuchar] [Quitar filtros]
```

La ficha de la derecha es la misma idea que en la mesa de revisión, con una
diferencia que importa: **aquí la carátula la sirve la API**, así que se ve
aunque el MP3 no esté en esta máquina —que es lo normal, porque el audio local
se borra al publicarlo.

Bajarla no puede bloquear la ventana: recorrer una lista de cientos de títulos
con el teclado lanzaría una petición por fila. Va en un hilo del pool y se
cachea por URL, de modo que las demás pistas del mismo disco salen instantáneas.
Si una respuesta llega tarde y ya cambiaste de fila, se descarta: pintar la
portada del disco anterior sobre la ficha del actual es peor que no pintar nada.

| Opción | Qué hace |
| --- | --- |
| **Ver el disco** | Filtra por el álbum de la pista seleccionada, y quita el filtro de estado para que no salga a medias. |
| **Escuchar** | Reproduce desde Pulse, sin bajar el archivo. También con doble clic. |
| **Quitar filtros** | Devuelve el catálogo entero a la vista. |
| **Poner año…** | Solo sobre lo que está en espera: publica de golpe todas las pistas de ese disco. |

**Detalles que ahorran tiempo**

- El panel derecho muestra la portada, qué falta, y **la calidad frente al
  origen** (`195 kbps (origen 142)`), que de un vistazo dice si convertir sirvió.
- El botón **Registro** abre el historial y **se abre solo cuando algo falla**,
  con el motivo traducido a una instrucción concreta.
- Las filas con error muestran la causa **en rojo, en la propia tabla**.
- Desmarcar la casilla excluye la pista de la subida sin borrar el archivo.

---

## Línea de comandos

```powershell
.venv\Scripts\python -m pulse_dl.cli [archivo] [opciones]
```

Sin archivo, lee de la entrada estándar (termina con `Ctrl+Z`). Acepta `.txt`
(una URL por línea) y `.csv` (primera columna con URL).

| Opción | Por defecto | Qué hace |
| --- | :--: | --- |
| `-o, --out` | `./salida` | carpeta de destino |
| `-f, --format` | `mp3` | `mp3`, `m4a`, `opus`, `original` |
| `-q, --quality` | `v2` | `v0` `v2` `128` `192` `256` `320` |
| `-c, --concurrency` | `1` | simultáneas (máximo útil: 2–3) |
| `--playlists` | off | expande listas en sus elementos |
| `--on-duplicate` | `omitir` | `omitir`, `sobrescribir`, `copia` |
| `--cookies-from-browser` | — | `firefox`, `chrome`, `edge`… |
| `--cookies` | — | archivo en formato Netscape |
| `--thumbnail` | off | incrusta la miniatura |
| `--no-metadata` | off | no consulta MusicBrainz |
| `--no-catalog` | off | no contrasta con lo ya publicado en Pulse |
| `--json` | off | un evento JSON por línea |

`--json` es la superficie que consume la ventana: motor e interfaz hablan el
mismo idioma.

Lo que se descarga por terminal aparece luego en la mesa de revisión **sin que
haya que registrarlo en ninguna parte**: el archivo en `audio/` es la anotación,
y la bandeja lo encuentra al escanear la carpeta y contrastarla con la API.

---

## Publicar en Pulse

El camino normal es el botón **Publicar en Pulse**, o desde la terminal:

```powershell
$env:PULSE_ADMIN_TOKEN = "…"                 # el mismo del .env de pulse-api
python -m pulse_dl.publicar --dry-run        # qué se subiría
python -m pulse_dl.publicar                  # solo lo que falte
python -m pulse_dl.publicar --conservar      # subir sin borrar el MP3 local
python -m pulse_dl.publicar --todo           # reenvía la biblioteca entera
```

El audio, la portada y los datos viajan **en la misma petición** contra
`POST /v1/admin/tracks`, así que los dos proyectos dejan de necesitar el mismo
disco y esto sigue funcionando con la API desplegada en cualquier sitio.

**Una sola fuente de verdad.** Qué existe lo dice la API, no un archivo local.
Antes de subir nada se consulta `GET /v1/admin/tracks` —el mismo endpoint, en
lectura—, que devuelve la lista **completa**: publicadas y en espera. El
catálogo público solo enseña las publicadas, y esa media verdad hacía resubir
una y otra vez todo lo que estaba esperando álbum o año.

**Si la API no responde, no se publica.** No saber qué hay subido no es permiso
para subirlo todo otra vez: antes, una API caída dejaba a `pending_upload` sin
nada con que comparar y respondía «entonces todas son nuevas», que con una
biblioteca de gigabytes es exactamente el peor error posible. Ahora corta.

**El MP3 local se borra al subirlo.** El almacén de audio es el de la API; la
carpeta `audio/` es zona de paso. Solo se borra tras confirmar la respuesta —una
subida fallida conserva su archivo—, y siempre se puede traer de vuelta con
`python -m pulse_dl.recover`, porque la API sirve el audio. Con
`--conservar` se queda la copia.

**Qué se sube.** Por defecto solo lo que la API aún no tiene. Reenviar es
idempotente por slug, así que `--todo` no duplica: actualiza. Pero **reenvía el
MP3 entero de cada pista**, así que sobre una biblioteca grande son gigabytes de
subida; no es el camino normal.

> [!IMPORTANT]
> Artista y álbum viajan con el slug **con el que ya están publicados** cuando el
> catálogo los conoce, y solo con el derivado si son nuevos. Enviar el derivado
> a secas creaba una entidad paralela —un `coldplay-parachutes` al lado del
> `parachutes` que ya existía— dejando el original sin pistas y fuera del
> catálogo.

**La compuerta la aplica la API, no esto.** Devuelve `isPublished: false` y un
`pending` con lo que falta, y aquí solo se informa: tener dos criterios de
«completa» en dos sitios distintos acabaría con los dos separándose.

### Rescatar lo que se quedó en espera

```powershell
python -m pulse_dl.rescatar --dry-run   # a qué disco pertenece cada una
python -m pulse_dl.rescatar             # moverlas y fecharlas
```

Publicar no exige álbum, así que una tanda cuya fase de metadata falló —basta un
corte de red— sube igual. La API, que necesita un álbum para toda pista, le
fabrica un **single con el título de la canción** y año 0. Ahí la pista queda en
espera dentro de un disco que no existe, y por eso su año no se puede averiguar:
no hay a quién preguntárselo. Se reconoce a simple vista en la biblioteca,
porque la columna Álbum repite el nombre de la canción.

`rescatar` pregunta a MusicBrainz a qué disco pertenece cada una —la misma
fuente que habría respondido durante la descarga—, las agrupa y las mueve. **No
vuelve a subir el audio**: usa los dos PATCH que la API ya expone, así que
corregir 45 pistas cuesta 47 peticiones de texto en vez de gigabytes de MP3.

El orden es lo que lo hace funcionar: primero se mueven todas las pistas del
grupo y solo después se fecha el destino, porque es ese segundo PATCH el que las
saca de la espera de golpe. Al revés publicaría solo lo que ya estaba dentro.

> [!NOTE]
> Prefiere siempre un álbum que ya exista. Solo cuando el disco no está en la
> base reaprovecha uno de los singles fabricados, renombrándolo: la API no tiene
> endpoint para crear un álbum suelto. Ese álbum conserva el slug `single-…`,
> que es feo pero no se ve desde la app.

---

## Traer de vuelta lo que se curó en Pulse

Las correcciones no siempre nacen aquí: un disco al que le pusiste el acento a
mano en la base, un artista al que le uniste dos variantes. Como la API es la
fuente de verdad, esas correcciones **no hay que traerlas a ningún sitio**: la
bandeja las lee en cada escaneo y `canonicalise` las aplica antes de publicar,
así que una pista que ya está en Pulse conserva el nombre y el slug con los que
entró.

Lo que sí puede faltar en local es el audio.

### Recuperar lo que está publicado y aquí no

Parte del catálogo puede haber entrado por otra vía y no haber pasado nunca por
pulse-dl. El resultado es una biblioteca local más pequeña que el catálogo, con
esas pistas imposibles de revisar, completar o volver a exportar.

```powershell
python -m pulse_dl.recover --dry-run   # cuántas y cuáles
python -m pulse_dl.recover             # tráelas
```

**No vuelve a la fuente original: el audio lo sirve la propia API.** Cada pista
del catálogo trae su `streamUrl`, así que recuperarlas es pedirlas y guardarlas
con la convención de nombres de aquí. Los datos salen del catálogo; la duración
y el bitrate, de ffprobe sobre el archivo recuperado; el slug es el publicado,
de modo que reimportarlas actualiza en vez de duplicar.

Se descarga a un `.part` y se mueve al final, igual que en el motor: una
interrupción no deja un archivo a medias que luego parezca válido. Y es
repetible — la segunda pasada no encuentra nada que traer.

En la ventana no hay que acordarse: **Sincronizar con Pulse** detecta si faltan
pistas y pregunta antes de traerlas.

### Lo que el catálogo ahorra en cada descarga

El motor consulta el catálogo al empezar cada tanda. No es solo para
sincronizar: es lo que evita repetir trabajo ya hecho.

| Sin catálogo | Con catálogo |
|---|---|
| Se consulta MusicBrainz para toda pista sin portada | Si el disco ya tiene portada publicada, no se consulta ni se descarga |
| `MIRANDA! - EXTRAÑO.mp3` crea un segundo artista al importar | El nombre se canoniza **antes** de nombrar el archivo: `Miranda! - EXTRAÑO.mp3` |
| `Pelo Music Group - Miranda! Don.mp3` | `Miranda! - Don.mp3` |
| Una pista ya publicada se vuelve a bajar entera | Se omite tras leer la info, sin gastar ancho de banda |
| `genres: []` → todo entra como «Sin clasificar» | Los géneros ya curados viajan en la petición |

Se desactiva con `--no-catalog`, y se consulta con el mismo
`PULSE_ADMIN_TOKEN` que usa publicar. Que no esté disponible **nunca** impide
descargar: se avisa y la tanda sigue sin él, solo que sin canonizar nombres ni
omitir lo ya subido. Publicar sí corta, porque allí no saber qué hay subido
significaría reenviar la biblioteca entera.

> [!NOTE]
> Omitir lo ya publicado respeta `--on-duplicate`: solo ocurre con `omitir`, que
> es el valor por defecto. Con `sobrescribir` o `copia` estás pidiendo la pista
> otra vez a propósito, y se baja.

---

## Decisiones de diseño

**Se pide siempre `bestaudio` y se convierte después.** Elegir de entrada un
stream de menor calidad no se puede revertir.

**El predeterminado es V2, no 320 kbps.** El material de estas plataformas nace
en Opus ~130 kbps o AAC 128. Convertirlo a MP3 320 multiplica el tamaño por ~2,5
sin recuperar nada: la información que no está en la fuente no la inventa el
codificador. V2 ronda los 190 kbps con mejor reparto de bits que un CBR
equivalente. 320 sigue disponible para cuando la fuente lo merezca.

**La duración y el bitrate salen de ffprobe.** Son los del archivo que quedó en
disco, no los que declaró la fuente. Medidos contra el catálogo escrito a mano,
coinciden exactamente en las seis pistas comprobadas.

**Nada llega a `audio/` a medias.** La descarga ocurre en `.parcial/` y el
archivo se mueve solo cuando está completo.

**Los paréntesis no se borran en bloque.** Se elimina `(Official Music Video)`
pero sobrevive `The Kill (Bury Me)`: un grupo cae solo si **todos** sus tokens
son ruido de plataforma. Los casos están fijados en `tests/test_titles.py` con
los títulos reales de los MP3 descargados a mano.

**Una URL rota no detiene la lista.** Cada elemento vive su propio ciclo y su
fallo se registra como resultado, no como excepción que se propaga.

**Omitir y fallar son cosas distintas.** Un duplicado saltado no es un error, y
un corte de red no prueba que un dato no exista. Confundirlos hace que los
resúmenes mientan.

---

## Elegir el lanzamiento correcto

Una canción conocida aparece en decenas de lanzamientos: el single, el álbum,
recopilatorios, directos, reediciones y samplers promocionales. `choose_release`
penaliza cada desviación respecto del álbum de estudio original.

**Dos señales resultaron decisivas** al probar contra datos reales:

- **El artista acreditado en el disco.** Un sampler de varios artistas rara vez
  se etiqueta como recopilatorio, pero se acredita a otro nombre.
- **El estado del lanzamiento.** Promos y bootlegs no son la edición de referencia.

> [!WARNING]
> **Pedir pocos candidatos falsea el resultado.** Con `limit=8`, «OK Computer»
> ni siquiera aparecía entre los lanzamientos de «No Surprises», copados por
> directos y bootlegs. El límite es **25** por eso.

Medido contra las pistas que ya estaban en `catalog.data.ts`, la elección de
álbum acierta en **10 de 10**.

---

## Cuando YouTube bloquea

**Primero se intenta sin cookies, cambiando de cliente.** YouTube atiende cada
cliente de su API de forma distinta y dispara la verificación anti-bot de manera
intermitente: en una misma tanda, la primera descarga puede completarse y la
segunda bloquearse. `FALLBACK_CLIENTS` recorre varios hasta que uno responde.

El orden no es arbitrario. Se midió contra un vídeo realmente bloqueado:

| Cliente | Resultado |
| --- | --- |
| `android` | **funciona** |
| `tv` | «The page needs to be reloaded» |
| `android_vr`, `tv_simply` | vuelve a pedir verificación |
| `ios`, `web_safari`, `mweb` | no ofrecen formato utilizable |

Solo se cambia de cliente ante fallos que lo justifican. Un vídeo privado,
eliminado o con la URL cortada falla a la primera: insistir siete veces no lo
haría aparecer y solo te haría esperar.

<details>
<summary><b>Si aun así hace falta usar cookies</b></summary>

<br>

En la ventana se eligen en **«Cookies de:»**; en el CLI,
`--cookies-from-browser`. En Windows hay dos obstáculos conocidos:

- **El navegador debe estar cerrado.** Mientras está abierto mantiene bloqueada
  su base de datos de cookies (`Could not copy ... cookie database`).
- **Chrome y Edge cifran las cookies** con App-Bound Encryption desde Chrome 127,
  y yt-dlp a menudo no puede descifrarlas (`Failed to decrypt with DPAPI`).

Por eso **Firefox es la opción fiable en Windows**. La alternativa que siempre
funciona es exportar las cookies a un archivo con una extensión del navegador y
pasarlo con `--cookies cookies.txt`.

Los mensajes de yt-dlp describen el síntoma pero no la solución, así que
`clean_error` les añade la instrucción concreta antes de mostrarlos.

</details>

---

## Pruebas

```powershell
.venv\Scripts\python tests\run_all.py
```

Quince suites, **ninguna usa la red**: corren en segundos y no fallan por
causas ajenas.

| Suite | Cubre |
| --- | --- |
| `test_titles.py` | limpieza de títulos, con los nombres reales de tus MP3 |
| `test_urls.py` | distinguir una lista de un vídeo copiado desde dentro de una |
| `test_engine.py` | URLs, derivación de slugs y ffprobe sobre archivos reales |
| `test_download.py` | nombres, colisiones, opciones de yt-dlp, clientes |
| `test_metadata.py` | prioridad entre capas de metadata |
| `test_musicbrainz.py` | elección de lanzamiento: recopilatorios, promos, reediciones |
| `test_enrich.py` | orquestación, con cliente simulado |
| `test_catalog.py` | canonización de nombres y reconocer lo ya publicado |
| `test_readiness.py` | qué entra, qué entra degradado y qué no entra |
| `test_recover.py` | traer de la API el audio que falta en local |
| `test_publish.py` | el envío: slugs, duplicados, borrado local, API caída |
| `test_rescatar.py` | sacar de la espera lo que subió sin álbum, sin resubir |
| `test_discard.py` | descartar sin tocar lo publicado, portadas compartidas |
| `test_integration.py` | del archivo real al payload de la API |
| `test_ui.py` | modelo de tabla, edición y panel de detalle |

Varias pruebas comparan contra el catálogo escrito a mano en `pulse-api`, de
modo que **una regresión en la calidad de los datos se detecta sola**.

---

## Lo que no está resuelto

| Limitación | Estado |
| --- | --- |
| **Los años son aproximados** | El álbum acierta 10/10, el año exacto solo 7/10. MusicBrainz fecha ediciones concretas y a veces gana una reedición. |
| **Títulos sin guion** | No permiten deducir el artista. Se marcan en ámbar. En la muestra real: 3 de 16. |
| **El género** | Ninguna fuente lo aporta. Entra como `"Sin clasificar"`. |

**El punto donde un modelo de lenguaje sí aportaría.** Casos como «The Kill»,
que acaba en un recopilatorio llamado *Essentials*, o «Fake Plastic Trees» en un
bootleg en directo, no se arreglan con más reglas: requieren saber que *A
Beautiful Lie* y *The Bends* son los discos de referencia. Es una decisión con
criterio sobre una lista corta de opciones verificadas, no un dato que inventar,
y es la única parte donde tiene sentido añadir esa capa.

---

## Nota legal

La herramienta procesa las URLs que se le indiquen. Aplica el límite descrito
en la sección [Seguridad y licencias](../README.md#seguridad-y-licencias): el
material descargado se queda en desarrollo privado y no se publica ni se sube
a un bucket público sin las licencias correspondientes.

<div align="center">
<br>
<sub>Parte del espacio de trabajo <b>Pulse Music</b> · <code>pulse-api</code> · <code>pulse-web</code> · <code>pulse-mobile</code></sub>
</div>
