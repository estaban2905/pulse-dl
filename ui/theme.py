"""Identidad visual de la mesa de trabajo. Tema oscuro.

Qt trae por defecto el aspecto del sistema, que en Windows mezcla bordes de tres
épocas distintas. Una hoja de estilo única evita eso y, sobre todo, evita lo que
había antes: colores sueltos escritos a mano en cada widget, que se iban
separando entre sí a cada cambio.

Sobre fondo oscuro no vale con invertir el claro: los verdes y ámbares de
formulario se apagan hasta desaparecer. Los tres colores de estado están
elegidos para leerse sobre `SURFACE`, y son los mismos que usan la tabla, el
panel de detalle y el resumen, de modo que una pista «incompleta» se ve igual en
los tres sitios.
"""

from __future__ import annotations

# --- paleta --------------------------------------------------------------

GROUND = "#14191F"        # fondo de la ventana
SURFACE = "#1B222A"       # tarjetas, tabla, campos
SURFACE_ALT = "#1F2831"   # filas alternas
BORDER = "#2A343E"
BORDER_STRONG = "#3A4653"

INK = "#E4EAF0"           # texto principal
INK_SOFT = "#C2CCD6"
MUTED = "#8A98A6"         # etiquetas, texto secundario

ACCENT = "#4FB3BD"        # acción principal
ACCENT_HOVER = "#63C4CD"
ACCENT_SOFT = "#1A323A"
ON_ACCENT = "#0D1418"     # texto sobre el acento relleno

OK = "#56C88A"            # lista para publicar
WARN = "#E0A458"          # entra incompleta
FAIL = "#E5766F"          # no entra

MONO = "Consolas, 'Cascadia Mono', monospace"


STYLESHEET = f"""
QWidget {{
    background: {GROUND};
    color: {INK};
    font-size: 13px;
}}

QLabel {{ background: transparent; }}

/* --- botones ---------------------------------------------------------- */
QPushButton {{
    background: {SURFACE};
    border: 1px solid {BORDER_STRONG};
    border-radius: 5px;
    padding: 6px 14px;
    color: {INK};
}}
QPushButton:hover   {{ border-color: {ACCENT}; color: {ACCENT}; }}
QPushButton:pressed {{ background: {ACCENT_SOFT}; }}
QPushButton:disabled {{ color: #5A6672; border-color: {BORDER}; background: {GROUND}; }}
QPushButton:checked {{ background: {ACCENT_SOFT}; border-color: {ACCENT}; color: {ACCENT}; }}

/* El botón que cierra el trabajo: uno solo, y se ve. */
QPushButton#primary {{
    background: {ACCENT};
    border: 1px solid {ACCENT};
    color: {ON_ACCENT};
    font-weight: 600;
    padding: 8px 18px;
}}
QPushButton#primary:hover    {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton#primary:disabled {{ background: #2F3B45; border-color: #2F3B45; color: #6B7885; }}

/* --- campos ----------------------------------------------------------- */
QPlainTextEdit, QComboBox, QSpinBox {{
    background: {SURFACE};
    border: 1px solid {BORDER_STRONG};
    border-radius: 5px;
    padding: 5px 8px;
    color: {INK};
    selection-background-color: {ACCENT};
    selection-color: {ON_ACCENT};
}}
QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{
    background: {SURFACE};
    border: 1px solid {BORDER_STRONG};
    selection-background-color: {ACCENT_SOFT};
    selection-color: {INK};
    outline: none;
}}

/* --- tabla ------------------------------------------------------------ */
QTableView {{
    background: {SURFACE};
    alternate-background-color: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    gridline-color: transparent;
    selection-background-color: {ACCENT_SOFT};
    selection-color: {INK};
}}
QTableView::item {{ padding: 5px 6px; border-bottom: 1px solid {BORDER}; }}
QHeaderView::section {{
    background: {GROUND};
    color: {MUTED};
    border: none;
    border-bottom: 1px solid {BORDER_STRONG};
    padding: 7px 6px;
    font-size: 11px;
    font-weight: 600;
}}
QTableView QLineEdit {{
    background: {GROUND};
    border: 1px solid {ACCENT};
    color: {INK};
    padding: 2px 4px;
}}

/* --- resto ------------------------------------------------------------ */
QSplitter::handle {{ background: transparent; width: 10px; }}
QStatusBar {{ background: {GROUND}; color: {MUTED}; border-top: 1px solid {BORDER}; }}
QStatusBar::item {{ border: none; }}
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #3D4956; border-radius: 5px; min-height: 28px; }}
QScrollBar::handle:vertical:hover {{ background: #4E5C6B; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: #3D4956; border-radius: 5px; min-width: 28px; }}
QToolTip {{
    background: #0E1318;
    color: {INK};
    border: 1px solid {BORDER_STRONG};
    padding: 5px 8px;
    border-radius: 4px;
}}
QMessageBox {{ background: {GROUND}; }}
QMessageBox QLabel {{ color: {INK}; }}
"""


# --- fragmentos reutilizables --------------------------------------------

CARD = f"""
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 6px;
"""

LABEL_SECTION = f"color: {MUTED}; font-size: 11px; font-weight: 600;"
