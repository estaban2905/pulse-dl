"""Ver solo una parte de la cola, sin tocar la cola.

Una tanda larga mezcla en la misma tabla lo que aún baja, lo que ya está y lo
que reventó, y las tres cosas se miran en momentos distintos: mientras descarga
interesa el progreso, al acabar interesa lo que falló, y para revisar metadata
interesa lo que llegó entero.

Va sobre un `QSortFilterProxyModel` a propósito. Filtrar quitando filas del
modelo perdería lo escondido y rompería los índices que usa el motor para
informar del progreso: aquí solo cambia lo que se enseña, y `mapToSource`
devuelve la fila real cuando hay que escribir en ella.
"""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, QSortFilterProxyModel, Qt

from pulse_dl.events import Stage
from ui.table import COL_ALBUM, COL_ARTIST, COL_TITLE

# Las fases que cuentan como «aún en marcha».
EN_CURSO = {
    Stage.QUEUED.value,
    Stage.FETCHING_INFO.value,
    Stage.DOWNLOADING.value,
    Stage.CONVERTING.value,
    Stage.PROBING.value,
}
CON_PROBLEMAS = {Stage.FAILED.value, Stage.SKIPPED.value}

TODAS = "todas"
DESCARGANDO = "descargando"
DESCARGADAS = "descargadas"
PROBLEMAS = "problemas"


class QueueFilter(QSortFilterProxyModel):
    """Filtra la cola por fase y por texto, a la vez."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.grupo = TODAS
        self.texto = ""
        self.setFilterCaseSensitivity(Qt.CaseInsensitive)

    def set_grupo(self, grupo: str) -> None:
        self.grupo = grupo
        self.invalidateFilter()

    def set_texto(self, texto: str) -> None:
        self.texto = texto.strip().lower()
        self.invalidateFilter()

    def filterAcceptsRow(self, fila: int, padre: QModelIndex) -> bool:
        modelo = self.sourceModel()
        if modelo is None or fila >= len(modelo.items):
            return False
        item = modelo.items[fila]

        if self.grupo == DESCARGANDO and item.stage not in EN_CURSO:
            return False
        if self.grupo == PROBLEMAS and item.stage not in CON_PROBLEMAS:
            return False
        # «Descargadas» es lo que llegó entero y se puede revisar: tiene ficha y
        # no está en curso ni rota. Preguntar solo por la fase dejaría fuera lo
        # que entró por la bandeja, que nunca pasó por el motor de descarga.
        if self.grupo == DESCARGADAS:
            if item.record is None or item.stage in EN_CURSO or item.stage in CON_PROBLEMAS:
                return False

        if not self.texto:
            return True

        campos = [modelo.data(modelo.index(fila, col), Qt.DisplayRole)
                  for col in (COL_TITLE, COL_ARTIST, COL_ALBUM)]
        return any(self.texto in str(valor).lower() for valor in campos if valor)


def contar(modelo, grupo: str) -> int:
    """Cuántas filas caerían en ese grupo. Para las etiquetas de las pestañas."""
    total = 0
    for item in modelo.items:
        if grupo == DESCARGANDO and item.stage in EN_CURSO:
            total += 1
        elif grupo == PROBLEMAS and item.stage in CON_PROBLEMAS:
            total += 1
        elif grupo == DESCARGADAS and item.record is not None \
                and item.stage not in EN_CURSO and item.stage not in CON_PROBLEMAS:
            total += 1
        elif grupo == TODAS:
            total += 1
    return total
