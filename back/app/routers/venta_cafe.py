from datetime import date

from fastapi import APIRouter, Depends, Query, status
from motor.motor_asyncio import AsyncIOMotorDatabase

from back.app.auth import ADMIN, FINANZAS_LECTURA
from back.app.reglas.mensajes import PEDIDO_O_RECIBO_REPETIDO, PEDIDO_REPETIDO, RECIBO_REPETIDO
from back.app.database import VENTA_CAFE, get_db
from back.app.reglas.anulacion import NUEVO, VIGENTE, anular, exigir_vigente
from back.app.reglas.catalogos import exigir_nombre_libre
from back.app.reglas.fotos import exigir_foto
from back.app.reglas.lecturas import insertar_con_lectura
from back.app.reglas.pagos_cooperativa import con_pago, exigir_venta_sin_pago, revisar_correccion_de_venta, ventas_sin_pagar
from back.app.reglas.semana import (
    auditar_escritura_en_periodo_cerrado,
    exigir_periodo_abierto,
    exigir_periodos_abiertos_en_correccion,
)
from back.app.schemas import AnularIn, TipoProductoCafe, VentaCafeCreate, VentaCafeResponse, VentaCafeUpdate
from back.app.utils import buscar_o_404, campos_captura, corregir, filtro_fechas, insertar

router = APIRouter(prefix="/ventas-cafe", tags=["Venta de café"])


@router.get("", response_model=list[VentaCafeResponse], summary="Listar ventas de café (recibos)")
async def listar(
    fecha: date | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    tipo_producto: TipoProductoCafe | None = None,
    anulados: bool = Query(False, description="true: solo los anulados. Sin él, solo los que cuentan"),
    db: AsyncIOMotorDatabase = Depends(get_db),
    _: dict = Depends(FINANZAS_LECTURA),
):
    filtro = {**filtro_fechas(fecha, desde, hasta), **({"anulado": True} if anulados else VIGENTE)}
    if tipo_producto:
        filtro["tipo_producto"] = tipo_producto.value
    docs = await db[VENTA_CAFE].find(filtro).sort([("fecha", -1), ("fecha_captura", -1)]).to_list(None)
    return [VentaCafeResponse.model_validate(d) for d in await con_pago(db, docs)]


@router.get("/pendientes-pago", response_model=list[VentaCafeResponse],
            summary="Ventas de café que la Cooperativa todavía no ha pagado")
async def pendientes_de_pago(
    caficultor_documento: str | None = None,
    db: AsyncIOMotorDatabase = Depends(get_db),
    _: dict = Depends(FINANZAS_LECTURA),
):
    """Las que no están en ningún comprobante de pago, de la más antigua a la más reciente."""
    filtro = {"caficultor_documento": caficultor_documento.strip()} if caficultor_documento else {}
    return [VentaCafeResponse.model_validate(d) for d in await ventas_sin_pagar(db, filtro)]


@router.get("/{id}", response_model=VentaCafeResponse, summary="Ver un recibo de venta de café")
async def ver(id: str, db: AsyncIOMotorDatabase = Depends(get_db), _: dict = Depends(FINANZAS_LECTURA)):
    return await _respuesta(db, await buscar_o_404(db[VENTA_CAFE], id, "la venta de café"))


async def _respuesta(db: AsyncIOMotorDatabase, venta: dict) -> VentaCafeResponse:
    return VentaCafeResponse.model_validate((await con_pago(db, [venta]))[0])


@router.post("", response_model=VentaCafeResponse, status_code=status.HTTP_201_CREATED,
             summary="Registrar recibo de la Cooperativa")
async def crear(
    datos: VentaCafeCreate,
    lectura: str | None = Query(None, description="Referencia que devolvió POST /ocr/recibo, si se prellenó con la foto"),
    db: AsyncIOMotorDatabase = Depends(get_db),
    yo: dict = Depends(ADMIN),
):
    """El recibo va completo en un solo documento. La aritmética (netos = brutos - destare),
    lo que se exige según el producto y la foto obligatoria los valida el DTO. Si su pedido ya está
    en un pago de la Cooperativa, la respuesta trae ese pago."""
    exigir_foto(datos.foto_ruta)
    await exigir_nombre_libre(db[VENTA_CAFE], "numero_pedido", datos.numero_pedido, PEDIDO_REPETIDO, entre=VIGENTE)
    if datos.id_comprobante:
        await exigir_nombre_libre(db[VENTA_CAFE], "id_comprobante", datos.id_comprobante, RECIBO_REPETIDO, entre=VIGENTE)
    corte = await exigir_periodo_abierto(db, datos.fecha, yo["rol"])
    doc = {**datos.a_mongo(), **campos_captura(yo), **NUEVO}
    guardado = await insertar_con_lectura(
        db, VENTA_CAFE, doc, yo, lectura, f"compraventa_{datos.tipo_producto}",
        lambda d: insertar(db[VENTA_CAFE], d, PEDIDO_O_RECIBO_REPETIDO))
    await auditar_escritura_en_periodo_cerrado(db, corte, yo, VENTA_CAFE, guardado["_id"])
    return await _respuesta(db, guardado)


@router.patch("/{id}", response_model=VentaCafeResponse, summary="Corregir recibo de café (queda en auditoría)")
async def corregir_venta(
    id: str,
    cambios: VentaCafeUpdate,
    confirmar_diferencia: bool = Query(False, description="Guardar aunque el valor no sea el que liquidó el pago"),
    db: AsyncIOMotorDatabase = Depends(get_db),
    yo: dict = Depends(ADMIN),
):
    """El número de un pedido que ya está en un pago no se puede cambiar (409). Si el valor deja de cuadrar con lo que
    pagó la Cooperativa, responde 409 hasta que se mande `confirmar_diferencia=true`."""
    doc = await buscar_o_404(db[VENTA_CAFE], id, "la venta de café")
    exigir_vigente(doc)
    datos = cambios.model_dump(exclude_unset=True)
    await exigir_periodos_abiertos_en_correccion(db, doc["fecha"].date(), datos.get("fecha"), yo["rol"])
    if datos.get("foto_ruta"):
        exigir_foto(datos["foto_ruta"])
    if datos.get("numero_pedido"):
        await exigir_nombre_libre(
            db[VENTA_CAFE], "numero_pedido", datos["numero_pedido"], PEDIDO_REPETIDO, doc["_id"], VIGENTE
        )
    if datos.get("id_comprobante"):
        await exigir_nombre_libre(
            db[VENTA_CAFE], "id_comprobante", datos["id_comprobante"], RECIBO_REPETIDO, doc["_id"], VIGENTE
        )
    await revisar_correccion_de_venta(db, doc, datos, confirmar_diferencia)
    if {"kg_brutos", "destare", "kg_netos"} & datos.keys():
        datos["discrepancia_kg"] = None     # no viene del cliente: se recalcula con los kilos corregidos
    actualizado = await corregir(
        db, VENTA_CAFE, doc, VentaCafeCreate, datos, yo, PEDIDO_O_RECIBO_REPETIDO, condicion=VIGENTE
    )
    return await _respuesta(db, actualizado)


@router.post("/{id}/anular", response_model=VentaCafeResponse, summary="Anular un recibo de café (no se borra)")
async def anular_venta(id: str, datos: AnularIn, db: AsyncIOMotorDatabase = Depends(get_db), yo: dict = Depends(ADMIN)):
    """Deja de contar en todo y libera su número de pedido; el recibo y su foto se conservan. 409 si ya está anulada o
    si está liquidada en un pago: primero se anula el pago."""
    doc = await buscar_o_404(db[VENTA_CAFE], id, "la venta de café")
    exigir_vigente(doc)
    await exigir_periodo_abierto(db, doc["fecha"].date(), yo["rol"])
    await exigir_venta_sin_pago(db, doc)
    return await _respuesta(db, await anular(db, VENTA_CAFE, doc, datos.motivo, yo))
