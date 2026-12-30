"""Agritics API.

Correr desde la raíz del repo:
    uvicorn back.main:app --reload
Swagger en http://localhost:8000/docs

Regla transversal: ninguna validación de negocio llega a Mongo como error
interno. Toda regla se valida antes (schemas + back/app/reglas) y falla con
HTTPException y detail en español claro (ver back/app/reglas/errores.py):
201 al crear, 404 si no existe, 409 si se incumple una regla de estado,
422 si los datos son inválidos.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pymongo.errors import PyMongoError

from back.app import database as db
from back.app.reglas.anulacion import indices_que_faltan, rellenar_anulado
from back.app.reglas.manejadores import registrar_manejadores
from back.app.routers import (
    auditoria,
    auth,
    caja,
    compra_insumo,
    cortes,
    cosecha_platano,
    gasto,
    health,
    insumos,
    labor_diaria,
    labores,
    lluvia,
    lotes,
    ocr,
    pago_cooperativa,
    pool_semana,
    reportes,
    trabajadores,
    unidades,
    uploads,
    usuarios,
    venta_cafe,
    venta_platano,
)

API_PREFIX = "/api/v1"

log = logging.getLogger("uvicorn.error")  # sale en la consola de uvicorn


async def _revisar_anulados() -> None:
    """Una venta o un pago sin el campo `anulado` queda por fuera del índice único: se rellena al arrancar. No crea
    índices: eso es de `python -m back.init_db --actualizar-validadores`."""
    try:
        rellenados, choques = await rellenar_anulado(db.get_db())
        faltan = await indices_que_faltan(db.get_db())
    except PyMongoError as e:
        log.error("No se pudo revisar el campo `anulado`: %s", e)
        return
    for coleccion, cuantos in rellenados.items():
        if cuantos:
            log.warning("%s: se puso anulado: false en %s registro(s) que no tenían el campo", coleccion, cuantos)
    if choques:
        log.error("Registros sin el campo `anulado` y con un número que ya está en otro: %s", ", ".join(choques))
    if faltan:
        log.error("Faltan índices (%s): anular un recibo no liberará su número. Corre: "
                  "python -m back.init_db --actualizar-validadores", ", ".join(faltan))


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Solo el host: la URI puede traer usuario y contraseña y no debe ir al log.
    host = db.MONGO_URI.rsplit("@", 1)[-1].split("://", 1)[-1].split("/", 1)[0]
    if await db.ping():
        log.info("MongoDB conectado: %s / base '%s'", host, db.MONGO_DB)
        await _revisar_anulados()
    else:
        log.warning(
            "MongoDB no responde en %s. La API arranca, pero las operaciones con datos "
            "fallarán hasta que Mongo esté encendido.", host,
        )
    yield
    db.close_client()


app = FastAPI(
    title="Agritics API",
    version="1.0",
    description="Mi finca en datos - API del sistema de información de la Finca Portugal.",
    docs_url="/docs",
    lifespan=lifespan,
)

registrar_manejadores(app)

# Todos los routers se montan con el mismo prefijo. No hay DELETE en ningún router:
# nada se borra; las correcciones son PATCH y quedan en auditoría.
for modulo in (
    health, auth, usuarios, lotes, labores, trabajadores, insumos, unidades,
    pool_semana, labor_diaria, cosecha_platano, venta_platano, venta_cafe, pago_cooperativa, ocr, compra_insumo,
    gasto, caja, lluvia, uploads, cortes, reportes, auditoria,
):
    app.include_router(modulo.router, prefix=API_PREFIX)
