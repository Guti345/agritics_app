from datetime import date

from fastapi import APIRouter, Depends, Query, status
from motor.motor_asyncio import AsyncIOMotorDatabase

from back.app.auth import ADMIN, FINANZAS_LECTURA
from back.app.database import PAGOS_COOPERATIVA, get_db
from back.app.reglas.anulacion import NUEVO, VIGENTE, anular, exigir_vigente
from back.app.reglas.catalogos import exigir_nombre_libre
from back.app.reglas.fotos import exigir_foto
from back.app.reglas.lecturas import insertar_con_lectura
from back.app.reglas.mensajes import PAGO_O_PEDIDO_REPETIDO, PAGO_REPETIDO
from back.app.reglas.pagos_cooperativa import exigir_pedidos_sin_pagar
from back.app.reglas.semana import (
    auditar_escritura_en_periodo_cerrado,
    exigir_periodo_abierto,
    exigir_periodos_abiertos_en_correccion,
)
from back.app.schemas import AnularIn, PagoCooperativaCreate, PagoCooperativaResponse, PagoCooperativaUpdate
from back.app.utils import buscar_o_404, campos_captura, corregir, filtro_fechas, insertar

router = APIRouter(prefix="/pagos-cooperativa", tags=["Pagos de la Cooperativa"])


@router.get("", response_model=list[PagoCooperativaResponse], summary="Listar pagos de la Cooperativa")
async def listar(
    fecha: date | None = None,
    desde: date | None = None,
    hasta: date | None = None,
    anulados: bool = Query(False, description="true: solo los anulados. Sin él, solo los que cuentan"),
    db: AsyncIOMotorDatabase = Depends(get_db),
    _: dict = Depends(FINANZAS_LECTURA),
):
    docs = await db[PAGOS_COOPERATIVA].find(
        {**filtro_fechas(fecha, desde, hasta), **({"anulado": True} if anulados else VIGENTE)}).sort(
        [("fecha", -1), ("fecha_captura", -1)]).to_list(None)
    return [PagoCooperativaResponse.model_validate(d) for d in docs]


@router.get("/{id}", response_model=PagoCooperativaResponse, summary="Ver un pago de la Cooperativa")
async def ver(id: str, db: AsyncIOMotorDatabase = Depends(get_db), _: dict = Depends(FINANZAS_LECTURA)):
    return PagoCooperativaResponse.model_validate(await buscar_o_404(db[PAGOS_COOPERATIVA], id, "el pago de la Cooperativa"))


@router.post("", response_model=PagoCooperativaResponse, status_code=status.HTTP_201_CREATED,
             summary="Registrar comprobante de pago de la Cooperativa")
async def crear(
    datos: PagoCooperativaCreate,
    lectura: str | None = Query(None, description="Referencia que devolvió POST /ocr/recibo, si se prellenó con la foto"),
    db: AsyncIOMotorDatabase = Depends(get_db),
    yo: dict = Depends(ADMIN),
):
    """Liquida uno o varios pedidos. Cada pedido se paga una sola vez; su venta puede registrarse antes o después.
    Que el pago cuadre (pedidos, descuentos y neto) lo valida el DTO."""
    exigir_foto(datos.foto_ruta)
    await exigir_nombre_libre(db[PAGOS_COOPERATIVA], "numero_comprobante", datos.numero_comprobante, PAGO_REPETIDO, entre=VIGENTE)
    await exigir_pedidos_sin_pagar(db, [p.numero_pedido for p in datos.pedidos])
    corte = await exigir_periodo_abierto(db, datos.fecha, yo["rol"])
    doc = {**datos.a_mongo(), **campos_captura(yo), **NUEVO}
    guardado = await insertar_con_lectura(
        db, PAGOS_COOPERATIVA, doc, yo, lectura, "pago",
        lambda d: insertar(db[PAGOS_COOPERATIVA], d, PAGO_O_PEDIDO_REPETIDO))
    await auditar_escritura_en_periodo_cerrado(db, corte, yo, PAGOS_COOPERATIVA, guardado["_id"])
    return PagoCooperativaResponse.model_validate(guardado)


@router.patch("/{id}", response_model=PagoCooperativaResponse, summary="Corregir un pago (queda en auditoría)")
async def corregir_pago(
    id: str, cambios: PagoCooperativaUpdate, db: AsyncIOMotorDatabase = Depends(get_db), yo: dict = Depends(ADMIN)
):
    doc = await buscar_o_404(db[PAGOS_COOPERATIVA], id, "el pago de la Cooperativa")
    exigir_vigente(doc)
    datos = cambios.model_dump(exclude_unset=True)
    await exigir_periodos_abiertos_en_correccion(db, doc["fecha"].date(), datos.get("fecha"), yo["rol"])
    if datos.get("foto_ruta"):
        exigir_foto(datos["foto_ruta"])
    if datos.get("numero_comprobante"):
        await exigir_nombre_libre(
            db[PAGOS_COOPERATIVA], "numero_comprobante", datos["numero_comprobante"], PAGO_REPETIDO, doc["_id"], VIGENTE)
    if datos.get("pedidos"):
        await exigir_pedidos_sin_pagar(db, [p["numero_pedido"] for p in datos["pedidos"]], doc["_id"])
    actualizado = await corregir(
        db, PAGOS_COOPERATIVA, doc, PagoCooperativaCreate, datos, yo, PAGO_O_PEDIDO_REPETIDO, condicion=VIGENTE)
    return PagoCooperativaResponse.model_validate(actualizado)


@router.post("/{id}/anular", response_model=PagoCooperativaResponse, summary="Anular un pago (no se borra)")
async def anular_pago(id: str, datos: AnularIn, db: AsyncIOMotorDatabase = Depends(get_db), yo: dict = Depends(ADMIN)):
    """Su neto sale de caja y sus pedidos vuelven a quedar por cobrar; el comprobante y su foto se conservan."""
    doc = await buscar_o_404(db[PAGOS_COOPERATIVA], id, "el pago de la Cooperativa")
    exigir_vigente(doc)
    await exigir_periodo_abierto(db, doc["fecha"].date(), yo["rol"])
    return PagoCooperativaResponse.model_validate(await anular(db, PAGOS_COOPERATIVA, doc, datos.motivo, yo))
