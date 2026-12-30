"""Lectura de recibos de la Cooperativa. Ninguno de estos endpoints guarda ventas ni pagos: devuelven un borrador
para revisarlo; se guarda con POST /ventas-cafe y POST /pagos-cooperativa cuando la persona confirma."""

import asyncio
import base64

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from motor.motor_asyncio import AsyncIOMotorDatabase
from pytesseract import TesseractError

from back.app.auth import ADMIN
from back.app.database import PAGOS_COOPERATIVA, VENTA_CAFE, get_db
from back.app.ocr.borrador import Borrador, leer_recibo
from back.app.ocr.clasificar import TIPOS
from back.app.ocr.cruce import como_respuesta, cruzar
from back.app.ocr.leer import Campo, TesseractNoDisponible, recorte_png
from back.app.ocr.normalizar import FotoIlegible, guardar
from back.app.reglas import lecturas
from back.app.reglas.anulacion import VIGENTE
from back.app.reglas.errores import conflicto, datos_invalidos
from back.app.reglas.fotos import RAIZ, exigir_foto
from back.app.schemas import BorradorResponse, CampoLeidoResponse, CruceIn, CruceResponse, LeerReciboIn

router = APIRouter(prefix="/ocr", tags=["Lectura de recibos"])

_UNO_A_LA_VEZ = asyncio.Semaphore(1)        # una lectura ya ocupa todos los núcleos


def _que_es(tipo: str) -> str:
    producto = TIPOS[tipo]["cuerpos"][tipo].get("tipo_producto")
    return f"{TIPOS[tipo]['documento'].lower()}" + (f" de café {producto}" if producto else "")


@router.post("/recibo", response_model=BorradorResponse, summary="Leer un recibo de la Cooperativa (no lo guarda)")
async def recibo(datos: LeerReciboIn, db: AsyncIOMotorDatabase = Depends(get_db), yo: dict = Depends(ADMIN)):
    """Endereza la foto, la lee en este mismo servidor y devuelve cada campo con su confianza. Lo que no se pudo leer
    va vacío y marcado. 409 si la foto es de otro documento; 503 si falta Tesseract."""
    exigir_foto(datos.foto_ruta)
    foto = RAIZ / datos.foto_ruta
    try:
        async with _UNO_A_LA_VEZ:
            b = await run_in_threadpool(leer_recibo, foto, datos.tipo_esperado)
    except FotoIlegible as e:
        raise datos_invalidos(str(e)) from None
    except TesseractNoDisponible as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    except (TesseractError, RuntimeError) as e:         # RuntimeError: pytesseract pasó de su tiempo máximo
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "El lector de recibos no terminó de leer la foto: intenta de nuevo o llena el recibo a mano") from e
    if datos.tipo_esperado and b.tipo != datos.tipo_esperado:
        raise conflicto(f"Esa foto es de un {_que_es(b.tipo)}, no de un {_que_es(datos.tipo_esperado)}: revisa en cuál casilla la pusiste")

    await _nombre_del_historial(db, b.campos)
    normalizada = await run_in_threadpool(guardar, b.imagen, foto)
    validaciones = [como_respuesta(v) for v in b.validaciones]
    referencia = lecturas.guardar(
        yo, b.tipo, datos.foto_ruta, f"fotos/{normalizada.name}", _crudo(b),
        [{"regla": v.regla, "resultado": v.resultado, "detalle": v.detalle} for v in validaciones])
    return BorradorResponse(
        lectura=referencia, tipo=b.tipo, foto_ruta=datos.foto_ruta, foto_normalizada_ruta=f"fotos/{normalizada.name}",
        vistos=b.vistos, aviso_codigo=b.aviso_codigo, campos=[_campo(c, b) for c in b.campos.values()], validaciones=validaciones)


@router.post("/cruce", response_model=CruceResponse, summary="Cruzar el pago con sus ventas (no guarda nada)")
async def cruce(datos: CruceIn, db: AsyncIOMotorDatabase = Depends(get_db), _: dict = Depends(ADMIN)):
    """Recibe de uno a tres documentos como están en pantalla; lo que falte lo busca en la base. Devuelve qué cuadra y
    qué no en cada uno, y de cuáles ventas sin pagar sale el valor bruto del pago."""
    if sum(d.tipo == "pago" for d in datos.documentos) > 1:
        raise datos_invalidos("Se cruza un solo comprobante de pago a la vez")
    return await cruzar(db, datos.documentos)


async def _nombre_del_historial(db: AsyncIOMotorDatabase, campos: dict[str, Campo]) -> None:
    """El nombre del caficultor no se lee: es el del último recibo con el mismo documento. Sin uno, queda vacío."""
    nombre, documento = campos.get("caficultor_nombre"), campos.get("caficultor_documento")
    if nombre is None or documento is None or not documento.valor:
        return
    filtro = {"caficultor_documento": documento.valor, "caficultor_nombre": {"$nin": [None, ""]}, **VIGENTE}
    for coleccion in (VENTA_CAFE, PAGOS_COOPERATIVA):
        if doc := await db[coleccion].find_one(filtro, {"caficultor_nombre": 1, "fecha": 1}, sort=[("fecha", -1)]):
            nombre.valor, nombre.estado = doc["caficultor_nombre"], "del_historial"
            nombre.motivo = f"Del recibo del {doc['fecha']:%d/%m/%Y} con el mismo documento"
            return


def _campo(c: Campo, b: Borrador) -> CampoLeidoResponse:
    con_recorte = c.caja and (c.dudoso or c.estado == "normalizado")
    recorte = base64.b64encode(recorte_png(b.imagen, c.caja)).decode() if con_recorte else None
    return CampoLeidoResponse(
        campo=c.campo, estado=c.estado, valor=c.valor, confianza=c.confianza, dudoso=c.dudoso, motivo=c.motivo,
        alternativas=c.alternativas, corregido_por_aritmetica=c.corregido_por_aritmetica,
        lectura_original=c.lectura_original, concepto=c.concepto, filas=c.filas, recorte=recorte)


def _crudo(b: Borrador) -> dict:
    """Lo que dijo la máquina, campo por campo. Mongo no admite bien puntos en los nombres: van con "/"."""
    return {c.campo.replace(".", "/"): {
        "valor": c.valor, "confianza": c.confianza, "estado": c.estado, "texto": c.texto,
        "corregido_por_aritmetica": c.corregido_por_aritmetica,
        **({"lectura_original": c.lectura_original} if c.corregido_por_aritmetica else {})} for c in b.campos.values()}
