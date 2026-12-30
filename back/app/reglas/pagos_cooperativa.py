"""La unión entre las ventas de café y los pagos de la Cooperativa. La llave es el número de pedido; el enlace se
calcula al consultar, no se guarda: así no importa cuál de los dos se registró primero."""

from collections.abc import Iterable
from datetime import datetime, timedelta

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from back.app.database import PAGOS_COOPERATIVA, VENTA_CAFE
from back.app.reglas.anulacion import VIGENTE
from back.app.reglas.errores import conflicto
from back.app.reglas.mensajes import pedido_de_un_pago, pedido_ya_pagado, venta_en_un_pago, venta_no_cuadra_con_pago
from back.app.schemas.pago_cooperativa import TOLERANCIA_PESOS
from back.app.schemas.tiempo import texto_cuadre


async def pagos_de(db: AsyncIOMotorDatabase, pedidos: Iterable[str], excluir_id: ObjectId | None = None) -> dict[str, dict]:
    """{número de pedido: pago que lo liquidó}, solo con los pedidos que ya están en un pago. Uno anulado no cuenta."""
    buscados = set(pedidos)
    filtro = {"pedidos.numero_pedido": {"$in": sorted(buscados)}, **VIGENTE}
    if excluir_id is not None:
        filtro["_id"] = {"$ne": excluir_id}
    docs = await db[PAGOS_COOPERATIVA].find(filtro).to_list(None)
    return {p["numero_pedido"]: doc for doc in docs for p in doc["pedidos"] if p["numero_pedido"] in buscados}


async def exigir_pedidos_sin_pagar(db: AsyncIOMotorDatabase, pedidos: Iterable[str], excluir_id: ObjectId | None = None) -> None:
    """409 si alguno ya está en otro pago. Un pedido sin venta registrada sí se acepta: el pago puede llegar antes."""
    for numero, pago in sorted((await pagos_de(db, pedidos, excluir_id)).items()):
        raise conflicto(pedido_ya_pagado(numero, pago["numero_comprobante"]))


async def revisar_correccion_de_venta(db: AsyncIOMotorDatabase, venta: dict, cambios: dict, confirmado: bool) -> None:
    """Lo que una corrección no puede hacerle al enlace con el pago: cambiar el número de un pedido ya pagado (409
    siempre), ni dejar la venta por un valor distinto al que pagaron sin que la persona lo confirme (409)."""
    pedido, valor = venta.get("numero_pedido"), venta["valor_total"]
    nuevo, nuevo_valor = cambios.get("numero_pedido", pedido), cambios.get("valor_total", valor)
    if (nuevo, nuevo_valor) == (pedido, valor):
        return
    pagos = await pagos_de(db, [n for n in (pedido, nuevo) if n])
    if nuevo != pedido and pedido in pagos:
        raise conflicto(pedido_de_un_pago(pedido, pagos[pedido]["numero_comprobante"]))
    if confirmado or nuevo_valor is None or nuevo not in pagos:
        return
    cuadra, aviso = cuadre_con_pago(pagos[nuevo], nuevo, nuevo_valor)
    if not cuadra:
        raise conflicto(venta_no_cuadra_con_pago(aviso))


def cuadre_con_pago(pago: dict, pedido: str, valor: float) -> tuple[bool, str]:
    return texto_cuadre(f"lo que liquidó el pago {pago['numero_comprobante']} por el pedido {pedido}", valor_pagado(pago, pedido),
                        "la venta dice", valor, TOLERANCIA_PESOS)


async def exigir_venta_sin_pago(db: AsyncIOMotorDatabase, venta: dict) -> None:
    """Para anular una venta: si está liquidada, primero se anula el pago."""
    numero = venta.get("numero_pedido")
    if numero and (pago := (await pagos_de(db, [numero])).get(numero)):
        raise conflicto(venta_en_un_pago(numero, pago["numero_comprobante"]))


def valor_pagado(pago: dict, numero: str) -> float:
    return next(p["valor"] for p in pago["pedidos"] if p["numero_pedido"] == numero)


async def con_pago(db: AsyncIOMotorDatabase, ventas: list[dict]) -> list[dict]:
    """Las mismas ventas con el pago que las liquidó en `pago` (None si está pendiente). Una venta anulada no tiene
    pago: si su pedido se volvió a registrar, el pago es de la otra."""
    pagos = await pagos_de(db, [v["numero_pedido"] for v in ventas if v.get("numero_pedido") and not v.get("anulado")])
    return [{**v, "pago": None if v.get("anulado") else _resumen(pagos.get(v.get("numero_pedido")), v.get("numero_pedido"))}
            for v in ventas]


def _resumen(pago: dict | None, numero: str | None) -> dict | None:
    return pago and {"id": str(pago["_id"]), "numero_comprobante": pago["numero_comprobante"], "fecha": pago["fecha"],
                     "valor": valor_pagado(pago, numero)}


async def ventas_sin_pagar(db: AsyncIOMotorDatabase, filtro: dict, al: datetime | None = None) -> list[dict]:
    """Las ventas cuyo pedido no está en ningún pago, de la más antigua a la más reciente. Con `al`, las que ese día
    seguían sin pagar, aunque después las hayan pagado."""
    sin_pago = {"_pagos": {"$not": {"$elemMatch": {"fecha": {"$lte": al}}}} if al else []}
    return await db[VENTA_CAFE].aggregate([
        {"$match": {**filtro, **VIGENTE}},
        {"$lookup": {"from": PAGOS_COOPERATIVA, "localField": "numero_pedido", "foreignField": "pedidos.numero_pedido",
                     "pipeline": [{"$match": VIGENTE}], "as": "_pagos"}},
        {"$match": sin_pago},
        {"$project": {"_pagos": 0}},
        {"$sort": {"fecha": 1, "fecha_captura": 1}},
    ]).to_list(None)


async def cuentas_cafe(db: AsyncIOMotorDatabase, desde: datetime, hasta: datetime) -> dict:
    """La cuenta del café del periodo, que cierra en cualquier rango:

        por cobrar al empezar + ventas registradas = pagos recibidos (netos) + descuentos aplicados + pendiente

    Lo por cobrar va al valor de la venta: lo que descuente la Cooperativa solo se sabe cuando paga. `diferencia` es lo
    que le falta a la cuenta para cerrar: pagos de pedidos sin venta registrada, o por un valor distinto al de su venta."""
    async def total(coleccion: str, *campos: str) -> dict:
        r = await db[coleccion].aggregate([
            {"$match": {"fecha": {"$gte": desde, "$lte": hasta}, **VIGENTE}},
            {"$group": {"_id": None, "registros": {"$sum": 1}, **{c: {"$sum": f"${c}"} for c in campos}}},
        ]).to_list(1)
        return r[0] if r else dict.fromkeys(("registros", *campos), 0)

    ventas = await total(VENTA_CAFE, "valor_total")
    pagos = await total(PAGOS_COOPERATIVA, "valor_neto_pagado", "valor_bruto", "total_descuentos")
    antes = desde - timedelta(days=1)
    al_empezar = _suma(await ventas_sin_pagar(db, {"fecha": {"$lte": antes}}, al=antes))
    sin_pagar = await ventas_sin_pagar(db, {"fecha": {"$lte": hasta}}, al=hasta)
    pendiente = _suma(sin_pagar)
    neto, descuentos = pagos["valor_neto_pagado"], pagos["total_descuentos"]
    return {
        "por_cobrar_al_empezar": al_empezar,
        "ventas_registradas": {"registros": ventas["registros"], "valor": ventas["valor_total"]},
        "pagos_recibidos": {"registros": pagos["registros"], "valor": neto},
        "descuentos_aplicados": descuentos,
        "pendiente": pendiente,
        "pendiente_anterior": _suma([v for v in sin_pagar if v["fecha"] < desde]),
        "diferencia": round(neto + descuentos + pendiente["valor"] - al_empezar["valor"] - ventas["valor_total"], 2),
        "pedidos_sin_venta": await _pedidos_sin_venta(db, desde, hasta),
    }


def _suma(ventas: list[dict]) -> dict:
    return {"registros": len(ventas), "valor": sum(v["valor_total"] for v in ventas)}


async def _pedidos_sin_venta(db: AsyncIOMotorDatabase, desde: datetime, hasta: datetime) -> list[str]:
    """Los pedidos de los pagos del periodo que no tienen su venta registrada."""
    pagados = await db[PAGOS_COOPERATIVA].distinct("pedidos.numero_pedido", {"fecha": {"$gte": desde, "$lte": hasta}, **VIGENTE})
    con_venta = await db[VENTA_CAFE].distinct(
        "numero_pedido", {"numero_pedido": {"$in": pagados}, "fecha": {"$lte": hasta}, **VIGENTE})
    return sorted(set(pagados) - set(con_venta))
