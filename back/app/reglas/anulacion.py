"""Anular un recibo de la Cooperativa: no se borra, se marca con motivo, quién y cuándo, y deja de contar.

Toda consulta de ventas de café o de pagos que sume, liste o cruce lleva VIGENTE. Compara contra true y no contra
false: si algún documento viejo no tuviera el campo, sigue contando en vez de desaparecer de la caja en silencio.
Los índices únicos sí necesitan el campo escrito (parten de {anulado: false}); de eso se encarga `rellenar_anulado`."""

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from back.app.database import PAGOS_COOPERATIVA, VENTA_CAFE
from back.app.reglas.auditoria import registrar_correccion
from back.app.reglas.errores import conflicto
from back.app.reglas.mensajes import registro_anulado
from back.app.schemas.tiempo import ahora

ANULABLES = (VENTA_CAFE, PAGOS_COOPERATIVA)
VIGENTE = {"anulado": {"$ne": True}}
NUEVO = {"anulado": False}              # va en todo registro que se crea
INDICES_VIGENTES = {                    # únicos solo entre los no anulados; los crea back/init_db.py
    VENTA_CAFE: ("numero_pedido_unico_vigente", "id_comprobante_unico_vigente"),
    PAGOS_COOPERATIVA: ("numero_comprobante_unico_vigente", "pedido_en_un_solo_pago_vigente"),
}


def exigir_vigente(doc: dict) -> None:
    if doc.get("anulado"):
        raise conflicto(registro_anulado(doc.get("motivo_anulacion")))


async def anular(db: AsyncIOMotorDatabase, coleccion: str, doc: dict, motivo: str, usuario: dict) -> dict:
    """Marca el registro y lo deja en auditoría. Si otra persona lo anuló entre medio, 409."""
    actualizado = await db[coleccion].find_one_and_update(
        {"_id": doc["_id"], **VIGENTE},
        {"$set": {"anulado": True, "motivo_anulacion": motivo, "anulado_por": usuario["usuario"], "fecha_anulacion": ahora()}},
        return_document=ReturnDocument.AFTER)
    if actualizado is None:
        raise conflicto(registro_anulado(None))
    await registrar_correccion(db, usuario["usuario"], coleccion, doc["_id"],
                               [("anulado", False, True), ("motivo_anulacion", None, motivo)])
    return actualizado


async def motivos_de_anulacion(db: AsyncIOMotorDatabase, filas: list[dict]) -> dict:
    """{id del registro: motivo} de las filas de auditoría cuyo registro está anulado hoy."""
    motivos = {}
    for coleccion in ANULABLES:
        ids = list({f["documento_id"] for f in filas if f["coleccion"] == coleccion})
        async for d in db[coleccion].find({"_id": {"$in": ids}, "anulado": True}, {"motivo_anulacion": 1}):
            motivos[d["_id"]] = d.get("motivo_anulacion") or ""
    return motivos


async def rellenar_anulado(db: AsyncIOMotorDatabase) -> tuple[dict[str, int], list[str]]:
    """Pone anulado: false a lo que no lo tenga: sin el campo, un documento queda por fuera del índice único y su número
    se podría repetir. No toca nada más. Devuelve cuántos por colección y los que no se pudieron, porque su número ya
    está en otro registro vigente."""
    cuantos, choques = {}, []
    for coleccion in ANULABLES:
        cuantos[coleccion] = 0
        async for doc in db[coleccion].find({"anulado": {"$not": {"$type": "bool"}}}, {"_id": 1}):
            try:
                # Sin validador: un documento viejo con otra falla también debe quedar con el campo.
                await db[coleccion].update_one({"_id": doc["_id"]}, {"$set": NUEVO}, bypass_document_validation=True)
                cuantos[coleccion] += 1
            except DuplicateKeyError:
                choques.append(f"{coleccion} {doc['_id']}")
    return cuantos, choques


async def indices_que_faltan(db: AsyncIOMotorDatabase) -> list[str]:
    return [f"{c}.{i}" for c in ANULABLES for i in INDICES_VIGENTES[c] if i not in await db[c].index_information()]
