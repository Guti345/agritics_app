"""Las lecturas de OCR entre leer un recibo y confirmarlo.

Leer no escribe en Mongo: la lectura queda en fotos/lectura_<referencia>.json y el cliente solo recibe la referencia,
que no se puede adivinar. Al confirmar, lo que dijo la máquina sale de ese archivo, nunca de la petición."""

import json
import re
import secrets
from datetime import datetime, timezone

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from back.app.database import OCR_LECTURAS
from back.app.reglas import fotos
from back.app.reglas.errores import conflicto, datos_invalidos
from back.app.utils import campos_captura

_REFERENCIA = re.compile(r"[A-Za-z0-9_-]{32}")
NO_SIRVE = "Esa lectura del recibo no existe o ya se usó: vuelve a leer la foto"


def _archivo(referencia: str):
    if not _REFERENCIA.fullmatch(referencia):          # también impide salirse de la carpeta
        raise datos_invalidos(NO_SIRVE)
    return fotos.FOTOS_DIR / f"lectura_{referencia}.json"


def guardar(usuario: dict, tipo: str, foto_ruta: str, normalizada: str, texto_crudo: dict, validaciones: list[dict]) -> str:
    referencia = secrets.token_urlsafe(24)
    with open(_archivo(referencia), "x", encoding="utf-8") as f:
        json.dump({"usuario": usuario["usuario"], "leido": datetime.now(timezone.utc).isoformat(), "tipo_documento": tipo,
                   "foto_ruta": foto_ruta, "foto_normalizada_ruta": normalizada, "texto_crudo": texto_crudo,
                   "validaciones": validaciones}, f, ensure_ascii=False)
    return referencia


def abrir(referencia: str, usuario: dict, foto_ruta: str, tipo: str) -> dict:
    """La lectura, solo si es de este usuario, de esta foto y de esta clase de documento."""
    try:
        lectura = json.loads(_archivo(referencia).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise datos_invalidos(NO_SIRVE) from None
    if lectura["usuario"] != usuario["usuario"]:
        raise datos_invalidos(NO_SIRVE)                 # igual que si no existiera: no se dice que es de otro
    if lectura["foto_ruta"] != foto_ruta:
        raise conflicto("La foto del registro no es la que se leyó: vuelve a leer el recibo")
    if lectura["tipo_documento"] != tipo:
        raise conflicto("La lectura es de otra clase de recibo: vuelve a leer la foto")
    return lectura


async def registrar(db: AsyncIOMotorDatabase, lectura: dict, coleccion: str, documento_id: ObjectId, usuario: dict) -> ObjectId:
    """Deja en ocr_lecturas lo que leyó la máquina en ese documento, para compararlo con lo que se guardó."""
    r = await db[OCR_LECTURAS].insert_one({
        **{k: lectura[k] for k in ("tipo_documento", "foto_ruta", "foto_normalizada_ruta", "texto_crudo", "validaciones")},
        "coleccion": coleccion, "documento_id": documento_id, **campos_captura(usuario)})
    return r.inserted_id


async def insertar_con_lectura(db: AsyncIOMotorDatabase, coleccion: str, doc: dict, usuario: dict, referencia: str | None,
                               tipo: str, insertar) -> dict:
    """`insertar(doc)` guarda el registro confirmado. Con `referencia`, primero queda su lectura: si el registro no
    entra, la lectura se retira y el archivo sigue ahí para volver a intentar. Nunca queda un registro sin su lectura."""
    if referencia is None:
        return await insertar(doc)
    lectura = abrir(referencia, usuario, doc["foto_ruta"], tipo)
    doc = {"_id": ObjectId(), **doc}
    fila = await registrar(db, lectura, coleccion, doc["_id"], usuario)
    try:
        guardado = await insertar(doc)
    except BaseException:
        await db[OCR_LECTURAS].delete_one({"_id": fila})
        raise
    _archivo(referencia).unlink(missing_ok=True)        # una lectura, un registro
    return guardado
