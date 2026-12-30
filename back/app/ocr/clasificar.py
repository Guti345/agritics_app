"""Qué documento es, por su título y sus bloques característicos; el código de producto lo confirma."""

import json
from dataclasses import dataclass
from pathlib import Path

from .leer import Palabra, _candidatas

CARPETA = Path(__file__).parent / "plantillas"
PLANTILLAS: dict[str, dict] = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(CARPETA.glob("*.json"))}
TIPOS = {tipo: plantilla for plantilla in PLANTILLAS.values() for tipo in plantilla["cuerpos"]}


@dataclass
class Clase:
    tipo: str | None             # compraventa_mojado | compraventa_pasilla | pago | None si no se reconoce
    vistos: list[str]            # los textos que lo identificaron


def clasificar(pasadas: list[list[Palabra]]) -> Clase:
    """Hacen falta dos señas, y al menos una tiene que ser un bloque propio de ese documento."""
    mejor, puntos = Clase(None, []), 0.0
    for tipo, plantilla in TIPOS.items():
        bloques = [t for t in plantilla["cuerpos"][tipo]["bloques"] if _candidatas(t, pasadas)]
        titulo = [plantilla["titulo"]] if _candidatas(plantilla["titulo"], pasadas) else []
        total = len(bloques) + 0.5 * len(titulo)
        if bloques and len(bloques) + len(titulo) >= 2 and total > puntos:
            mejor, puntos = Clase(tipo, titulo + bloques), total
    return mejor


def contradiccion_de_codigo(tipo: str, codigo: str | None) -> str | None:
    """Si el código impreso es de otro producto (o desconocido), el motivo; None si confirma o no se leyó."""
    cuerpos = TIPOS[tipo]["cuerpos"]
    if codigo is None or codigo in cuerpos[tipo].get("codigos", ()):
        return None
    otro = next((t for t, c in cuerpos.items() if codigo in c.get("codigos", ())), None)
    return (f"El código {codigo} es de {cuerpos[otro]['tipo_producto']}, pero el recibo parece de "
            f"{cuerpos[tipo]['tipo_producto']}") if otro else f"El código de producto {codigo} no es conocido"
