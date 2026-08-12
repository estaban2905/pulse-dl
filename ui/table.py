"""Modelo y pintado de la tabla de revisión."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRect, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QStyledItemDelegate, QStyleOptionViewItem

from pulse_dl.models import QueueItem
from ui import theme

# (título de columna, ancho sugerido, editable)
COLUMNS: list[tuple[str, int, bool]] = [
    ("", 30, False),          # casilla de selección
    ("Estado", 150, False),
    ("Título", 260, True),
    ("Artista", 170, True),
    ("Álbum", 170, True),
    ("Año", 60, True),
    ("Dur.", 60, False),
    ("kbps", 55, False),
    ("", 26, False),          # aviso de revisión
]

COL_CHECK, COL_STATE, COL_TITLE, COL_ARTIST, COL_ALBUM, COL_YEAR, COL_DUR, COL_RATE, COL_WARN = range(9)

# Del tema, no escritos aquí: sobre fondo oscuro los verdes y ámbares de
# formulario se apagan hasta desaparecer, y tenerlos duplicados hacía que la
# tabla y el panel de detalle se fueran separando a cada cambio.
_MISSING = QColor(theme.WARN)
_OK = QColor(theme.OK)
_FAIL = QColor(theme.FAIL)


def _format_duration(seconds: int) -> str:
    if not seconds:
        return "—"
    return f"{seconds // 60}:{seconds % 60:02d}"


class QueueModel(QAbstractTableModel):
    """Expone la cola como tabla editable.

    Las columnas de metadata escriben directamente sobre el TrackRecord, así que
    lo que el usuario corrige aquí es exactamente lo que se exporta después.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.items: list[QueueItem] = []

    # --- lectura -----------------------------------------------------------

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[section][0]
        return None

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        item = self.items[index.row()]
        record = item.record
        column = index.column()

        if role == Qt.CheckStateRole and column == COL_CHECK:
            if record is None:
                return None
            return Qt.Checked if record.selected else Qt.Unchecked

        if role == Qt.UserRole and column == COL_STATE:
            return item  # el delegate necesita el objeto entero

        if role in (Qt.DisplayRole, Qt.EditRole):
            if column == COL_STATE:
                return item.stage
            if record is None:
                if column != COL_TITLE:
                    return "—"
                # Sin ficha todavía: el motivo del fallo importa más que la URL,
                # y esconderlo en un tooltip deja al usuario sin saber qué pasó.
                return item.error or item.url
            if column == COL_TITLE:
                return record.title
            if column == COL_ARTIST:
                return record.artist or ""
            if column == COL_ALBUM:
                return record.album or ""
            if column == COL_YEAR:
                return str(record.year) if record.year else ""
            if column == COL_DUR:
                return _format_duration(record.duration)
            if column == COL_RATE:
                return str(record.bitrate) if record.bitrate else "—"
            if column == COL_WARN:
                return "⚠" if record.needs_review else ""

        if role == Qt.ForegroundRole and record is None and column == COL_TITLE and item.error:
            return _FAIL

        if role == Qt.ForegroundRole and record is not None:
            if column in (COL_ARTIST, COL_ALBUM, COL_YEAR):
                value = {
                    COL_ARTIST: record.artist,
                    COL_ALBUM: record.album,
                    COL_YEAR: record.year,
                }[column]
                if not value:
                    return _MISSING
            if column == COL_WARN and record.needs_review:
                return _MISSING

        if role == Qt.ToolTipRole:
            if item.error:
                return item.error
            if record and record.notes:
                return "\n".join(record.notes)
            if record:
                missing = record.missing_fields()
                if missing:
                    return "Falta: " + ", ".join(missing)
            return item.url

        if role == Qt.TextAlignmentRole and column in (COL_DUR, COL_RATE, COL_YEAR, COL_WARN):
            return int(Qt.AlignCenter)

        return None

    # --- escritura ---------------------------------------------------------

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.NoItemFlags
        base = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        record = self.items[index.row()].record
        if record is None:
            return base
        column = index.column()
        if column == COL_CHECK:
            return base | Qt.ItemIsUserCheckable
        if COLUMNS[column][2]:
            return base | Qt.ItemIsEditable
        return base

    def setData(self, index: QModelIndex, value, role=Qt.EditRole) -> bool:
        if not index.isValid():
            return False
        record = self.items[index.row()].record
        if record is None:
            return False
        column = index.column()

        if role == Qt.CheckStateRole and column == COL_CHECK:
            record.selected = Qt.CheckState(value) == Qt.Checked
        elif role == Qt.EditRole:
            text = str(value).strip()
            if column == COL_TITLE:
                if not text:
                    return False
                record.title = text
            elif column == COL_ARTIST:
                record.artist = text or None
            elif column == COL_ALBUM:
                record.album = text or None
            elif column == COL_YEAR:
                if not text:
                    record.year = None
                elif text.isdigit() and 1900 <= int(text) <= 2100:
                    record.year = int(text)
                else:
                    return False
            else:
                return False
            # Corregir a mano es justo lo que retira el aviso de revisión.
            record.needs_review = bool(record.missing_fields())
        else:
            return False

        self.dataChanged.emit(index.sibling(index.row(), 0),
                              index.sibling(index.row(), len(COLUMNS) - 1))
        return True

    # --- mutación desde el motor ------------------------------------------

    def reset_items(self, items: list[QueueItem]) -> None:
        self.beginResetModel()
        self.items = items
        self.endResetModel()

    def touch_row(self, row: int) -> None:
        if 0 <= row < len(self.items):
            self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))

    def records(self):
        return [item.record for item in self.items if item.record is not None]

    def pending_review(self) -> int:
        return sum(
            1 for item in self.items
            if item.record is not None and item.record.needs_review and item.record.selected
        )


class StateDelegate(QStyledItemDelegate):
    """Dibuja una barra de progreso mientras la fila está descargando."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        item = index.data(Qt.UserRole)
        if item is None or item.percent is None or item.stage not in ("descargando", "convirtiendo"):
            colour = None
            if item is not None and item.stage == "completado":
                colour = _OK
            elif item is not None and item.stage == "error":
                colour = _FAIL
            if colour is not None:
                painter.save()
                painter.setPen(colour)
                painter.drawText(option.rect.adjusted(6, 0, -6, 0),
                                 int(Qt.AlignVCenter | Qt.AlignLeft), item.stage)
                painter.restore()
                return
            super().paint(painter, option, index)
            return

        painter.save()
        rect = option.rect.adjusted(6, 6, -6, -6)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(theme.GROUND))
        painter.drawRoundedRect(rect, 3, 3)

        filled = QRect(rect)
        filled.setWidth(int(rect.width() * min(100.0, item.percent) / 100))
        painter.setBrush(QColor(theme.ACCENT))
        painter.drawRoundedRect(filled, 3, 3)

        # El porcentaje va encima de las dos zonas, así que se pinta en el tono
        # de texto normal: sobre la parte rellena el acento es claro y aguanta.
        painter.setPen(QColor(theme.INK))
        painter.drawText(rect, int(Qt.AlignCenter), f"{item.percent:.0f}%")
        painter.restore()
