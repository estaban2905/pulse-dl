"""pulse-dl: descarga por lotes de audio y generación del manifiesto de catálogo.

El paquete se divide en un motor sin interfaz (este módulo y sus vecinos) y una
capa de presentación opcional en `ui/`. El motor nunca importa la UI: se comunica
hacia fuera emitiendo eventos, de modo que la misma lógica sirve al CLI y a la
mesa de trabajo.
"""

__version__ = "0.1.0"
