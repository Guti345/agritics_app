"""Todo el recorrido de una foto: normalizar, clasificar, leer y validar. Devuelve un borrador para que la
persona lo revise; no escribe en Mongo ni guarda el documento."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytesseract

from .clasificar import PLANTILLAS, TIPOS, Clase, clasificar, contradiccion_de_codigo
from .leer import Campo, comprobar_tesseract, leer_campos, palabras_de
from .normalizar import FotoIlegible, normalizar, preparar
from .validar import Validacion, validar


@dataclass
class Borrador:
    tipo: str
    vistos: list[str]                   # los textos con que se reconoció el documento
    campos: dict[str, Campo]
    validaciones: list[Validacion]
    aviso_codigo: str | None            # el código de producto contradice al tipo
    imagen: np.ndarray                  # hoja enderezada, para guardarla y sacar los recortes


def _reconocer(color: np.ndarray, esperado: str | None):
    """Prueba con la preparación del tipo esperado y, si no se reconoce, con la otra."""
    primero = TIPOS[esperado]["impresion"] == "matricial" if esperado in TIPOS else False
    for matricial in (primero, not primero):
        pagina = preparar(color, matricial)
        pasadas = palabras_de(pagina)
        clase = clasificar(pasadas)
        if clase.tipo and (TIPOS[clase.tipo]["impresion"] == "matricial") == matricial:
            return pagina, pasadas, clase
        if clase.tipo:                  # se reconoció con la preparación del otro papel: se repite con la suya
            pagina = preparar(color, not matricial)
            return pagina, palabras_de(pagina), clase
    return None, None, Clase(None, [])


def _giro(color: np.ndarray) -> int:
    """Cuartos de vuelta que le faltan a una foto acostada o al revés, según Tesseract."""
    try:
        return int(pytesseract.image_to_osd(color, output_type=pytesseract.Output.DICT)["rotate"]) // 90
    except (pytesseract.TesseractError, KeyError, ValueError):
        return 0


def leer_recibo(foto: Path, esperado: str | None = None) -> Borrador:
    comprobar_tesseract()
    color = normalizar(foto)
    pagina, pasadas, clase = _reconocer(color, esperado)
    if clase.tipo is None and (cuartos := _giro(color)):
        color = normalizar(foto, cuartos)
        pagina, pasadas, clase = _reconocer(color, esperado)
    if clase.tipo is None:
        nombres = " ni ".join(p["documento"].lower() for p in PLANTILLAS.values())
        raise FotoIlegible(f"No se reconoce el recibo: no parece {nombres}. Toma la foto de frente, "
                           "con la hoja completa y buena luz")
    campos = leer_campos(pagina, TIPOS[clase.tipo], clase.tipo, pasadas)
    codigo = campos.get("codigo_producto")
    return Borrador(clase.tipo, clase.vistos, campos, validar(clase.tipo, campos),
                    contradiccion_de_codigo(clase.tipo, codigo.valor if codigo else None), pagina.color)
