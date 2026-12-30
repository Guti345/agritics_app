"""Crea las colecciones de Agritics con sus validadores $jsonSchema e índices.

Uso:    python -m back.init_db [--actualizar-validadores]
Desde código (datos_mongo.py):   from back.init_db import init_db;  await init_db()

También pone `anulado: false` a las ventas de café y pagos que no tengan el campo (sin él quedarían por fuera
del índice único) y cambia los índices únicos viejos por los que cuentan solo lo no anulado.

Si un índice único no se puede crear porque hay repetidos, termina con error (código 1).

IDEMPOTENTE: si una colección ya existe, se deja como está (no se recrea, no se
cambia su validador, no falla). Los índices sí se aseguran en todas: crear un
índice que ya existe igual no hace nada. Uno viejo se borra solo cuando el que lo
reemplaza ya quedó creado: en ningún momento la base queda sin esa regla.

Los validadores son la SEGUNDA línea de defensa. La primera es la API (schemas +
back/app/reglas), que falla antes con mensajes en español claros. Si Mongo rechaza
un documento, falta una regla en la API.

Convenciones del esquema:
- Todo campo listado es obligatorio salvo los marcados como opcionales.
- Fechas: tipo BSON date (en Python, datetime; un `date` se guarda como
  datetime a medianoche).
- Referencias: ObjectId. Valores pactados (tarifa, forma_pago) van copiados.
- No se usa additionalProperties: false, para poder agregar campos sin
  migrar (por ejemplo, marcas de corrección).
- En $jsonSchema de Mongo, exclusiveMinimum es booleano:
  {"minimum": 0, "exclusiveMinimum": True} significa "> 0".
"""

import asyncio
import sys
from datetime import datetime

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ASCENDING, DESCENDING
from pymongo.errors import CollectionInvalid, OperationFailure

from back.app import database as db
from back.app.reglas.anulacion import rellenar_anulado

# --- Piezas de esquema -------------------------------------------------------

FECHA = {"bsonType": "date"}
OID = {"bsonType": "objectId"}
BOOL = {"bsonType": "bool"}
TEXTO = {"bsonType": "string", "minLength": 1}  # texto no vacío
TEXTO_LIBRE = {"bsonType": "string"}            # puede ir vacío
ENTERO = {"bsonType": ["int", "long"]}


def num(minimo=None, *, exclusivo=False, maximo=None, multiplo=None) -> dict:
    s: dict = {"bsonType": "number"}
    if minimo is not None:
        s["minimum"] = minimo
        if exclusivo:
            s["exclusiveMinimum"] = True
    if maximo is not None:
        s["maximum"] = maximo
    if multiplo is not None:
        s["multipleOf"] = multiplo
    return s


POSITIVO = num(0, exclusivo=True)   # > 0
NO_NEGATIVO = num(0)                # >= 0
ENTERO_POSITIVO = {**ENTERO, "minimum": 1}
PORCENTAJE = num(0, maximo=100)


def enum(*valores) -> dict:
    return {"enum": list(valores)}


def arreglo(items: dict, *, min_items: int = 0, unicos: bool = False) -> dict:
    s = {"bsonType": "array", "items": items, "minItems": min_items}
    if unicos:
        s["uniqueItems"] = True
    return s


def objeto(propiedades: dict, requeridos: list[str] | None = None, **extra) -> dict:
    s = {"bsonType": "object", "properties": propiedades, **extra}
    if requeridos:
        s["required"] = requeridos
    return s


def documento(propiedades: dict, *, opcionales: tuple[str, ...] = (), **extra) -> dict:
    """Esquema de un documento: todo lo listado es obligatorio salvo `opcionales`."""
    requeridos = [k for k in propiedades if k not in opcionales]
    return objeto(propiedades, requeridos, **extra)


CULTIVOS = arreglo(enum("cafe", "platano", "bosque"), min_items=1, unicos=True)  # lotes y labores
CALIDAD_PLATANO = enum("primera", "segunda")
TIPO_META = enum("kilos", "horas", "completada")
AUDIT_CAPTURA = {"registrado_por": TEXTO, "fecha_captura": FECHA}
SEMANA_ISO = {"bsonType": "string", "pattern": r"^\d{4}-W(0[1-9]|[1-4]\d|5[0-3])$"}  # "2026-W48"

GEOJSON = objeto(
    {
        "type": enum("Polygon", "MultiPolygon"),
        "coordinates": {"bsonType": "array"},
    },
    ["type", "coordinates"],
)

# Único solo entre textos no vacíos: permite varios documentos sin el campo,
# con null o con "". (Un índice sparse NO sirve: "" y null sí entran al índice
# y chocarían entre ellos.)
SOLO_TEXTO_NO_VACIO = lambda campo: {campo: {"$type": "string", "$gt": ""}}  # noqa: E731

# Recibos de la Cooperativa: no se borran, se anulan (reglas/anulacion.py). `anulado` es obligatorio porque los índices
# únicos parten de {anulado: false}, y partialFilterExpression no admite $ne: sin el campo, el documento se escaparía.
ANULACION = {"anulado": BOOL, "motivo_anulacion": TEXTO, "anulado_por": TEXTO, "fecha_anulacion": FECHA}
SOLO_SI_ANULADO = ("motivo_anulacion", "anulado_por", "fecha_anulacion")


def unico_vigente(nombre: str, **ademas) -> dict:
    """Opciones de un índice único que solo cuenta los no anulados: anular libera el número."""
    return {"unique": True, "name": nombre, "partialFilterExpression": {"anulado": False, **ademas}}


# Los que había antes de poder anular: {colección: {viejo: el que lo reemplaza}}
INDICES_REEMPLAZADOS = {
    db.VENTA_CAFE: {"numero_pedido_unico": "numero_pedido_unico_vigente",
                    "id_comprobante_unico_no_vacio": "id_comprobante_unico_vigente"},
    db.PAGOS_COOPERATIVA: {"numero_comprobante_unico": "numero_comprobante_unico_vigente",
                           "pedido_en_un_solo_pago": "pedido_en_un_solo_pago_vigente"},
}

# --- Esquemas por colección -------------------------------------------------
# Cada entrada: nombre -> (validador o None, [(llaves, opciones_de_índice), ...])

COLECCIONES: dict[str, tuple[dict | None, list[tuple[list, dict]]]] = {}

# ---------- Catálogos ----------

COLECCIONES[db.LOTES] = (
    {"$jsonSchema": documento(
        {
            "nombre": TEXTO,
            "cultivos": CULTIVOS,
            "variedad": TEXTO_LIBRE,
            "area_ha": POSITIVO,
            "poligono": GEOJSON,
            "estado": enum("activo", "no_activo", "no_productivo"),
        },
        opcionales=("poligono",),
    )},
    [([("nombre", ASCENDING)], {"unique": True})],
)

COLECCIONES[db.LABORES] = (
    {"$jsonSchema": documento(
        {
            "nombre": TEXTO,
            "cultivos": CULTIVOS,
            "unidad_avance": enum("kg", "hectareas", "jornales", "racimos", "ninguna"),
            "admite_contrato": BOOL,
            "tipo_meta": TIPO_META,
            "activa": BOOL,
        },
        opcionales=("tipo_meta",),
    )},
    [([("nombre", ASCENDING)], {"unique": True})],
)

COLECCIONES[db.TRABAJADORES] = (
    {"$jsonSchema": documento(
        {
            "nombre": TEXTO,
            "documento": TEXTO_LIBRE,
            "telefono": TEXTO_LIBRE,
        },
        opcionales=("documento", "telefono"),
        # El tipo (recurrente/esporádico/de una vez) y el rendimiento se CALCULAN,
        # nunca se guardan.
        **{"not": {"anyOf": [{"required": ["tipo"]}, {"required": ["rendimiento"]}]}},
    )},
    [(
        [("documento", ASCENDING)],
        {"unique": True, "name": "documento_unico_no_vacio",
         "partialFilterExpression": SOLO_TEXTO_NO_VACIO("documento")},
    )],
)

COLECCIONES[db.INSUMOS] = (
    {"$jsonSchema": documento({
        "nombre": TEXTO,
        "unidad": TEXTO,
        "stock_actual": NO_NEGATIVO,
        "umbral_alerta": NO_NEGATIVO,
    })},
    [([("nombre", ASCENDING)], {"unique": True})],
)

COLECCIONES[db.UNIDADES] = (
    # equivalencias es informativo, p. ej. {"arroba": 12.5, "carga": 125, "bulto": 62.5} (kg)
    {"$jsonSchema": documento({
        "nombre": TEXTO,
        "equivalencias": objeto({}, additionalProperties=NO_NEGATIVO),
    })},
    [([("nombre", ASCENDING)], {"unique": True})],
)

COLECCIONES[db.USUARIOS] = (
    {"$jsonSchema": documento({
        "nombre": TEXTO,
        "usuario": TEXTO,
        "clave": TEXTO,  # hash de la clave, nunca la clave en claro
        "rol": enum("administrador", "mayordomo", "junta", "superusuario"),
        "activo": BOOL,
    })},
    [([("usuario", ASCENDING)], {"unique": True})],
)

# ---------- Operación ----------

COLECCIONES[db.LABOR_DIARIA] = (
    {"$jsonSchema": documento(
        {
            "fecha": FECHA,
            "trabajador_id": OID,
            "lote_id": OID,
            "labor_id": OID,
            # Copias congeladas de lo pactado (no referencias):
            "forma_pago": enum("jornal", "contrato"),
            "tarifa": POSITIVO,
            "tipo_meta": TIPO_META,
            "jornales": num(0, exclusivo=True, multiplo=0.5),
            "avance": NO_NEGATIVO,
            "completada": BOOL,
            "insumo_consumido": objeto(
                {"insumo_id": OID, "cantidad": POSITIVO}, ["insumo_id", "cantidad"]
            ),
            **AUDIT_CAPTURA,
            "fecha_cierre": {"bsonType": ["date", "null"]},
            # Anticipos de un corte sobre una labor a contrato ABIERTA (plata adelantada
            # sin cerrar la labor); al completarla se paga lo pactado menos lo adelantado.
            "anticipos": arreglo(objeto(
                {"corte": ENTERO_POSITIVO, "valor": POSITIVO, "fecha": FECHA, "semana": SEMANA_ISO},
                ["corte", "valor", "fecha"],
            )),
            # Marca del corte que la pagó (el número se reinicia cada semana: va con su semana).
            "corte": ENTERO_POSITIVO,
            "corte_semana": SEMANA_ISO,
        },
        opcionales=("tipo_meta", "insumo_consumido", "fecha_cierre", "anticipos", "corte", "corte_semana"),
        # A contrato, tipo_meta es obligatorio.
        anyOf=[
            {"properties": {"forma_pago": enum("jornal")}},
            {"properties": {"forma_pago": enum("contrato")}, "required": ["tipo_meta"]},
        ],
    )},
    [
        ([("fecha", DESCENDING)], {}),
        ([("trabajador_id", ASCENDING), ("fecha", DESCENDING)], {}),
        ([("lote_id", ASCENDING), ("fecha", DESCENDING)], {}),
        # Regla estrella también en la base: un trabajador no puede tener dos labores
        # abiertas, ni por condición de carrera (dos capturas al mismo tiempo).
        (
            [("trabajador_id", ASCENDING)],
            {"unique": True, "name": "unica_labor_abierta",
             "partialFilterExpression": {"completada": False}},
        ),
    ],
)

COLECCIONES[db.POOL_SEMANA] = (
    {"$jsonSchema": documento(
        {
            "trabajador_id": OID,
            "semana": SEMANA_ISO,
            "activo": BOOL,
            "preasignacion": arreglo(objeto(
                {"dia": FECHA, "lote_id": OID, "labor_id": OID},
                ["dia", "lote_id", "labor_id"],
            )),
            "fecha_activacion": FECHA,
        },
        opcionales=("preasignacion",),
    )},
    [
        ([("trabajador_id", ASCENDING), ("semana", ASCENDING)], {"unique": True}),
        ([("semana", ASCENDING)], {}),
    ],
)

COLECCIONES[db.COSECHA_PLATANO] = (
    {"$jsonSchema": documento({
        "fecha": FECHA,
        "lote_id": OID,
        "kg": POSITIVO,
        "racimos": ENTERO_POSITIVO,
        "calidad": CALIDAD_PLATANO,
        **AUDIT_CAPTURA,
    })},
    [([("fecha", DESCENDING)], {}), ([("lote_id", ASCENDING), ("fecha", DESCENDING)], {})],
)

COLECCIONES[db.VENTA_PLATANO] = (
    {"$jsonSchema": documento(
        {
            "fecha": FECHA,
            "comprador": TEXTO,
            "kg": POSITIVO,
            "racimos": ENTERO_POSITIVO,
            "calidad": CALIDAD_PLATANO,
            "precio_kg": POSITIVO,
            "valor_total": NO_NEGATIVO,
            "cosecha_id": OID,
            **AUDIT_CAPTURA,
        },
        opcionales=("cosecha_id",),
    )},
    [([("fecha", DESCENDING)], {})],
)

# Obligatorios en mojado y pergamino; el comprobante de pasilla no los trae.
_SOLO_CON_FACTOR = ("kg_pergamino_equivalente", "analisis_calidad", "factor_rendimiento", "precio_base")
# El recibo imprime cada precio de referencia por carga, por arroba y por kg.
_POR_UNIDAD = lambda valor: objeto({"por_carga": valor, "por_arroba": valor, "por_kg": valor})  # noqa: E731

COLECCIONES[db.VENTA_CAFE] = (
    {
        # Comprobante de compraventa de la Cooperativa, un solo documento con todo embebido.
        # Lo que se exige depende del producto: el de pasilla no trae factor, calidades,
        # pergamino equivalente ni precio base (trae puntos y humedad).
        "$jsonSchema": documento(
            {
                "fecha": FECHA,
                "almacen": TEXTO,
                "tipo_producto": enum("mojado", "pasilla", "pergamino"),
                "sacos": {**ENTERO, "minimum": 0},
                "kg_brutos": POSITIVO,
                "destare": NO_NEGATIVO,
                "kg_netos": POSITIVO,
                "discrepancia_kg": num(-0.5, maximo=0.5),  # solo si el papel no cuadra exacto
                "kg_pergamino_equivalente": NO_NEGATIVO,
                "analisis_calidad": objeto(
                    {"almendra_sana": PORCENTAJE, "pasilla": PORCENTAJE, "broca": PORCENTAJE,
                     "broca_compensada": PORCENTAJE},
                    ["almendra_sana", "pasilla", "broca"],
                ),
                "factor_rendimiento": POSITIVO,
                "precio_base": POSITIVO,
                "descuentos": arreglo(objeto(
                    {"concepto": TEXTO, "valor": NO_NEGATIVO}, ["concepto", "valor"]
                )),
                "valor_total": NO_NEGATIVO,
                "numero_pedido": TEXTO,             # la llave que une la venta con su pago
                "id_comprobante": TEXTO_LIBRE,
                "codigo_producto": TEXTO_LIBRE,
                "caficultor_documento": TEXTO_LIBRE,
                "caficultor_nombre": TEXTO_LIBRE,
                "estado_cooperativa": TEXTO_LIBRE,
                "finca": TEXTO_LIBRE,
                "vereda": TEXTO_LIBRE,
                "puntos": NO_NEGATIVO,              # solo pasilla
                "humedad": PORCENTAJE,              # solo pasilla
                "bonificaciones": arreglo(objeto(   # con signo: la de calidad suele venir negativa
                    {"concepto": TEXTO, "valor": num()}, ["concepto", "valor"]
                )),
                "precios": objeto({
                    "por_carga": POSITIVO, "por_arroba": POSITIVO, "por_kg": POSITIVO,
                    "por_arroba_equivalente": POSITIVO,
                    "valor_punto_arroba": POSITIVO,  # solo pasilla
                }),
                "referencias_cooperativa": objeto({
                    "programa": TEXTO_LIBRE, "futuro": TEXTO_LIBRE, "futurito": TEXTO_LIBRE,
                    "consignacion": TEXTO_LIBRE, "anticipo_cafe": TEXTO_LIBRE,
                    "precio_base_factor_94": _POR_UNIDAD(POSITIVO),
                    "descuento_secado": _POR_UNIDAD(num()),            # con el signo del recibo
                    "bonificacion_cafe_especial": _POR_UNIDAD(num()),
                }),
                "foto_ruta": TEXTO,
                **ANULACION,
                **AUDIT_CAPTURA,
            },
            opcionales=(
                "id_comprobante", "codigo_producto", "caficultor_documento", "caficultor_nombre",
                "estado_cooperativa", "finca", "vereda", "puntos", "humedad", "bonificaciones",
                "precios", "referencias_cooperativa", "discrepancia_kg",
                *_SOLO_CON_FACTOR, *SOLO_SI_ANULADO,
            ),
            anyOf=[
                {"properties": {"tipo_producto": enum("pasilla")}},
                {"properties": {"tipo_producto": enum("mojado", "pergamino")}, "required": list(_SOLO_CON_FACTOR)},
            ],
        ),
        # Aritmética del recibo: kg_netos = kg_brutos - destare, con 0,5 kg de tolerancia: es el
        # redondeo de la báscula, que viene impreso. El $round evita que la coma flotante mueva el límite.
        "$expr": {"$lte": [
            {"$round": [{"$abs": {"$subtract": ["$kg_netos", {"$subtract": ["$kg_brutos", "$destare"]}]}}, 2]},
            0.5,
        ]},
    },
    [
        ([("numero_pedido", ASCENDING)], unico_vigente("numero_pedido_unico_vigente")),
        (
            [("id_comprobante", ASCENDING)],
            unico_vigente("id_comprobante_unico_vigente", **SOLO_TEXTO_NO_VACIO("id_comprobante")),
        ),
        ([("fecha", DESCENDING)], {}),
    ],
)

# Comprobante de pago de la Cooperativa: liquida uno o varios pedidos y paga el neto. El
# neto, en la fecha del pago, es lo que entra a caja. La aritmética la exige el DTO.
COLECCIONES[db.PAGOS_COOPERATIVA] = (
    {
        "$jsonSchema": documento(
            {
                "fecha": FECHA,
                "numero_comprobante": TEXTO,
                "consecutivo": TEXTO_LIBRE,
                "caficultor_documento": TEXTO_LIBRE,
                "caficultor_nombre": TEXTO_LIBRE,
                "forma_pago": TEXTO_LIBRE,
                "pedidos": arreglo(objeto(
                    {"numero_pedido": TEXTO, "valor": POSITIVO}, ["numero_pedido", "valor"]
                ), min_items=1),
                "descuentos": arreglo(objeto(       # valor positivo: se resta
                    {"concepto": TEXTO, "valor": NO_NEGATIVO}, ["concepto", "valor"]
                )),
                "valor_bruto": POSITIVO,
                "total_descuentos": NO_NEGATIVO,
                "valor_neto_pagado": NO_NEGATIVO,
                "foto_ruta": TEXTO,
                **ANULACION,
                **AUDIT_CAPTURA,
            },
            opcionales=("consecutivo", "caficultor_documento", "caficultor_nombre", "forma_pago", *SOLO_SI_ANULADO),
        ),
        # El índice único frena el mismo pedido en DOS pagos, no repetido dentro de uno.
        "$expr": {"$eq": [{"$size": "$pedidos"}, {"$size": {"$setUnion": ["$pedidos.numero_pedido", []]}}]},
    },
    [
        ([("numero_comprobante", ASCENDING)], unico_vigente("numero_comprobante_unico_vigente")),
        ([("fecha", DESCENDING)], {}),
        ([("pedidos.numero_pedido", ASCENDING)], unico_vigente("pedido_en_un_solo_pago_vigente")),
    ],
)

COLECCIONES[db.COMPRA_INSUMO] = (
    {"$jsonSchema": documento(
        {
            "fecha": FECHA,
            "insumo_id": OID,
            "cantidad": POSITIVO,
            "valor": POSITIVO,
            "comprobante_ruta": TEXTO,
            **AUDIT_CAPTURA,
        },
        opcionales=("comprobante_ruta",),
    )},
    [([("fecha", DESCENDING)], {}), ([("insumo_id", ASCENDING), ("fecha", DESCENDING)], {})],
)

_CATEGORIAS_GASTO = ("nomina", "insumos", "servicios", "transporte", "casa", "otros")
COLECCIONES[db.GASTO] = (
    {"$jsonSchema": documento(
        {
            "fecha": FECHA,
            "categoria": enum(*_CATEGORIAS_GASTO),
            "descripcion": TEXTO_LIBRE,
            "valor": POSITIVO,
            **AUDIT_CAPTURA,
        },
        opcionales=("descripcion",),
        # Si la categoría es "otros", la descripción es obligatoria y no vacía.
        anyOf=[
            {"properties": {"categoria": enum(*[c for c in _CATEGORIAS_GASTO if c != "otros"])}},
            {"required": ["descripcion"], "properties": {"descripcion": TEXTO}},
        ],
    )},
    [([("fecha", DESCENDING)], {}), ([("categoria", ASCENDING), ("fecha", DESCENDING)], {})],
)

COLECCIONES[db.MOVIMIENTO_CAJA] = (
    # Capital (aportes, retiros, ajustes) y deuda (préstamos recibidos, abonos, intereses):
    # alimentan el flujo de caja, NUNCA el margen.
    {"$jsonSchema": documento({
        "fecha": FECHA,
        "tipo": enum("aporte_capital", "retiro", "ajuste", "prestamo_recibido", "abono_deuda", "pago_intereses"),
        "valor": num(),
        "nota": TEXTO_LIBRE,
        **AUDIT_CAPTURA,
    })},
    [([("fecha", DESCENDING)], {})],
)

COLECCIONES[db.LLUVIA] = (
    # 1 o 2 lecturas por día; los mm del día son la suma.
    {"$jsonSchema": documento({
        "fecha_hora": FECHA,  # hora real de la lectura
        "mm": num(0, maximo=500),
        "foto_ruta": TEXTO,
        "leida_por": TEXTO,
        "fecha_captura": FECHA,
    })},
    [([("fecha_hora", ASCENDING)], {"unique": True})],
)

# ---------- Lecturas de OCR ----------
# Lo que leyó la máquina en cada recibo confirmado; lo que quedó guardado está en `documento_id`.
COLECCIONES[db.OCR_LECTURAS] = (
    {"$jsonSchema": documento({
        "tipo_documento": enum("compraventa_mojado", "compraventa_pasilla", "pago"),
        "foto_ruta": TEXTO,
        "foto_normalizada_ruta": TEXTO,
        "texto_crudo": objeto({}),              # campo -> {valor, confianza, corregido_por_aritmetica}
        "validaciones": arreglo(objeto(
            {"regla": TEXTO, "resultado": enum("cuadra", "con_diferencia", "sospechoso", "no_cuadra", "sin_datos"), "detalle": TEXTO_LIBRE},
            ["regla", "resultado", "detalle"],
        )),
        "coleccion": enum(db.VENTA_CAFE, db.PAGOS_COOPERATIVA),
        "documento_id": OID,
        **AUDIT_CAPTURA,
    })},
    [([("coleccion", ASCENDING), ("documento_id", ASCENDING)], {})],
)

# ---------- Cortes de nómina ----------
# La semana ISO (lunes-domingo) es solo el contenedor: dentro puede haber varios cortes
# ("hasta aquí se paga"); lo que se cierra son PERIODOS [desde, hasta], apilados.
COLECCIONES[db.CIERRES] = (
    {"$jsonSchema": documento({
        "semana": SEMANA_ISO,
        "corte": ENTERO_POSITIVO,           # consecutivo dentro de la semana: 1, 2, 3...
        "desde": FECHA,
        "hasta": FECHA,
        "cerrada_por": TEXTO,
        "fecha": FECHA,                     # momento real del corte
        "anticipos": arreglo(objeto(        # puede ir vacía
            {"labor_diaria_id": OID, "trabajador_id": OID, "valor": POSITIVO},
            ["labor_diaria_id", "trabajador_id", "valor"],
        )),
    })},
    [([("semana", ASCENDING), ("corte", ASCENDING)], {"unique": True})],
)

# ---------- Auditoría (sin validador estricto) ----------
# Campos: fecha, usuario, coleccion, documento_id, campo, valor_anterior, valor_nuevo.
COLECCIONES[db.AUDITORIA] = (
    None,
    [
        ([("coleccion", ASCENDING), ("documento_id", ASCENDING), ("fecha", DESCENDING)], {}),
        ([("fecha", DESCENDING)], {}),
    ],
)

assert set(COLECCIONES) == set(db.COLECCIONES), "init_db y db.COLECCIONES no coinciden"


# --- Ejecución ---------------------------------------------------------------

SIN_INDICE_UNICO = "SIN ÍNDICE ÚNICO"


async def _avisar_repetidos(coleccion, llaves: list, opciones: dict, error: OperationFailure) -> None:
    """Dice cuáles registros están repetidos y cómo corregirlos. Se lee en el registro de arranque de Render,
    cuando la app todavía no abre: por eso trae los comandos para corregirlo directo en la base."""
    campos = [c for c, _ in llaves]
    nombre, que = coleccion.name, " + ".join(campos)
    raya = "=" * 78
    lineas = ["", raya, "ERROR: LA APP NO ARRANCÓ PORQUE HAY REGISTROS REPETIDOS EN LA BASE",
              f"Colección '{nombre}', campo '{que}': no puede repetirse ni ir vacío.", "", "CUÁLES SON:"]
    grupos = await coleccion.aggregate([
        {"$match": opciones.get("partialFilterExpression", {})},
        *({"$unwind": "$" + c.split(".")[0]} for c in campos if "." in c),
        {"$group": {"_id": ["$" + c for c in campos], "n": {"$sum": 1}, "docs": {"$push": {
            "_id": "$_id", "fecha": "$fecha", "valor": {"$ifNull": ["$valor_total", "$valor_neto_pagado"]},
            "por": "$registrado_por"}}}},
        {"$match": {"n": {"$gt": 1}}},
        {"$sort": {"n": -1}},
        {"$limit": 20},
    ]).to_list(None)
    for g in grupos:
        valor = " + ".join(str(v) if v not in (None, "") else "(vacío)" for v in g["_id"])
        lineas.append(f"  {valor} está en {g['n']} registros:")
        for d in g["docs"][:10]:
            datos = [f"fecha {d['fecha']:%d/%m/%Y}" if isinstance(d.get("fecha"), datetime) else "",
                     f"valor {d['valor']:,.0f}".replace(",", ".") if isinstance(d.get("valor"), (int, float)) else "",
                     f"registró {d['por']}" if d.get("por") else ""]
            lineas.append(f"    - id {d['_id']}  " + " · ".join(x for x in datos if x))
        if g["n"] > 10:
            lineas.append(f"    - y {g['n'] - 10} más")
    if not grupos:
        lineas.append(f"  {error}")
    ejemplo = grupos[0]["docs"][-1]["_id"] if grupos else "ID"
    lineas += ["", "CÓMO RESOLVERLO:",
               "  1. Compara cada registro con el recibo de papel y decide cuál está mal.",
               f"  2. Abre la base '{coleccion.database.name}' en MongoDB Compass o Atlas y corrige el que está mal"
               + (" (mongosh):" if len(campos) == 1 and "." not in campos[0] else ".")]
    if len(campos) == 1 and "." not in campos[0]:
        lineas += ["     Si es otro recibo con el número mal escrito, ponle el suyo:",
                   f"       db.{nombre}.updateOne({{_id: ObjectId(\"{ejemplo}\")}}, {{$set: {{{campos[0]}: \"NÚMERO CORRECTO\"}}}})",
                   "     Si es el mismo recibo registrado dos veces, borra el que sobra (guarda antes una copia):",
                   f"       db.{nombre}.deleteOne({{_id: ObjectId(\"{ejemplo}\")}})"]
    lineas += ["  3. Vuelve a arrancar: en Render, Manual Deploy > Deploy latest commit; en tu equipo,",
               "     python -m back.init_db --actualizar-validadores", "Tus registros no se tocaron.", raya, ""]
    print("\n".join(lineas), file=sys.stderr, flush=True)


async def init_db(base: AsyncIOMotorDatabase | None = None, actualizar_validadores: bool = False) -> dict[str, str]:
    """Crea lo que falte. Devuelve {colección: "creada" | "ya existía" | "validador actualizado"}.

    Con `actualizar_validadores=True` (python -m back.init_db --actualizar-validadores)
    reaplica con collMod el validador de las colecciones que ya existían, para que un
    cambio de esquema llegue a una base ya creada. Sin la opción, no las toca."""
    base = base if base is not None else db.get_db()
    existentes = set(await base.list_collection_names())
    resultado: dict[str, str] = {}

    for nombre, (validador, indices) in COLECCIONES.items():
        if nombre in existentes:
            resultado[nombre] = "ya existía"
            if actualizar_validadores and validador:
                await base.command("collMod", nombre, validator=validador)
                resultado[nombre] = "validador actualizado"
        else:
            opciones = {"validator": validador} if validador else {}
            try:
                await base.create_collection(nombre, **opciones)
                resultado[nombre] = "creada"
            except CollectionInvalid:  # la creó otro proceso entre medio
                resultado[nombre] = "ya existía"

    # Antes de crear los índices parciales: un documento sin el campo no entraría en ellos.
    rellenados, choques = await rellenar_anulado(base)
    for nombre, cuantos in rellenados.items():
        if cuantos:
            print(f"  {nombre}: se puso anulado: false en {cuantos} registro(s) que no tenían el campo")

    for nombre, (_, indices) in COLECCIONES.items():
        for llaves, opciones_indice in indices:
            try:
                await base[nombre].create_index(llaves, **opciones_indice)
            except OperationFailure as e:
                if e.code == 11000:  # hay repetidos: sin este índice la base los sigue dejando entrar
                    await _avisar_repetidos(base[nombre], llaves, opciones_indice, e)
                    resultado[nombre] = SIN_INDICE_UNICO
                    continue
                # Existe un índice con el mismo nombre/llaves pero otras opciones: se deja.
                print(f"  aviso: índice {llaves} de '{nombre}' no se cambió ({e.code}: {e.details.get('errmsg') if e.details else e})")

    for nombre, cambios in INDICES_REEMPLAZADOS.items():
        hay = await base[nombre].index_information()
        for viejo, nuevo in cambios.items():
            if viejo in hay and nuevo in hay:
                await base[nombre].drop_index(viejo)
                print(f"  {nombre}: índice {viejo} reemplazado por {nuevo}")
    if choques:     # solo si alguien metió, por fuera de la app, un registro sin el campo y con un número repetido
        print("ERROR: estos registros no tienen el campo `anulado` y su número ya está en otro: " + ", ".join(choques),
              file=sys.stderr, flush=True)
        for c in {x.split()[0] for x in choques}:
            resultado[c] = SIN_INDICE_UNICO

    return resultado


async def _main() -> None:
    resultado = await init_db(actualizar_validadores="--actualizar-validadores" in sys.argv)
    base = db.get_db()
    print(f"Base '{db.MONGO_DB}':")
    for nombre, estado in resultado.items():
        info = await (await base.list_collections(filter={"name": nombre})).to_list(1)
        con_validador = "con validador" if info and info[0].get("options", {}).get("validator") else "sin validador"
        n_indices = len(await base[nombre].index_information()) - 1  # sin contar _id
        print(f"  {nombre:<17} {estado:<21} {con_validador:<14} {n_indices} índice(s)")
    creadas = sum(1 for e in resultado.values() if e == "creada")
    actualizadas = sum(1 for e in resultado.values() if e == "validador actualizado")
    print(f"{creadas} creada(s), {len(resultado) - creadas} ya existía(n)"
          + (f" ({actualizadas} con validador actualizado)" if actualizadas else "") + f". Total: {len(resultado)}.")
    db.close_client()
    sin_indice = [n for n, e in resultado.items() if e == SIN_INDICE_UNICO]
    if sin_indice:  # código de salida 1: deploy/start.sh se detiene aquí
        raise SystemExit(f"ERROR: falta el índice único de {', '.join(sin_indice)}. No se sigue: ver arriba los repetidos.")


if __name__ == "__main__":
    asyncio.run(_main())
