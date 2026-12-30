"""Un solo texto por regla. Las reglas que se revisan en más de un sitio (la revisión en la
API antes de escribir y la traducción del DuplicateKeyError cuando un índice de la base la
frena) toman su mensaje de aquí, para que digan siempre EXACTAMENTE lo mismo.
"""

from datetime import date, datetime

# ── Regla estrella: una labor abierta a la vez (API + índice unica_labor_abierta) ──
LABOR_ABIERTA = "Este trabajador ya tiene una labor abierta; complétala antes de abrir otra"


# ── Periodo cerrado (cortes de nómina) ──
def periodo_cerrado(corte: int, semana: str) -> str:
    return f"Esa fecha ya quedó dentro del corte {corte} de la semana {semana}; solo el administrador puede corregirla"


# ── Duplicados de catálogo: "Ya hay <un/una> <cosa> con ese <campo>" (API + índice único) ──
LOTE_REPETIDO = "Ya hay un lote con ese nombre"
LABOR_REPETIDA = "Ya hay una labor con ese nombre"
INSUMO_REPETIDO = "Ya hay un insumo con ese nombre"
UNIDAD_REPETIDA = "Ya hay una unidad con ese nombre"
USUARIO_REPETIDO = "Ya hay un usuario con ese nombre de usuario"
TRABAJADOR_REPETIDO = "Ya hay un trabajador con ese documento"
RECIBO_REPETIDO = "Ya hay un recibo con ese comprobante"
PEDIDO_REPETIDO = "Ya hay una venta de café con ese número de pedido"
# Carrera entre dos capturas: la frena un índice y no se sabe cuál de los dos datos chocó.
PEDIDO_O_RECIBO_REPETIDO = "Ya hay una venta de café con ese número de pedido o ese comprobante"
PAGO_REPETIDO = "Ya hay un pago de la Cooperativa con ese número de comprobante"
PAGO_O_PEDIDO_REPETIDO = "Ya hay un pago de la Cooperativa con ese número de comprobante o con alguno de esos pedidos"


def pedido_ya_pagado(pedido: str, comprobante: str) -> str:
    return f"El pedido {pedido} ya está en el pago {comprobante}: un pedido se paga una sola vez"


def pedido_de_un_pago(pedido: str, comprobante: str) -> str:
    return (f"El número de pedido no se puede cambiar: el {pedido} ya está en el pago {comprobante}. "
            "Primero corrige o anula ese pago")


def venta_no_cuadra_con_pago(cuadre: str) -> str:
    return f"{cuadre} Revisa el papel; si aun así es correcto, confirma la diferencia para guardar"


# ── Anular (reglas/anulacion.py) ──
def registro_anulado(motivo: str | None) -> str:
    return "Este registro ya está anulado" + (f" (motivo: {motivo})" if motivo else "") + ": no se puede corregir ni volver a anular"


def venta_en_un_pago(pedido: str, comprobante: str) -> str:
    return f"El pedido {pedido} está liquidado en el pago {comprobante}: primero anula ese pago y después la venta"


# ── Usuarios: nunca se borran, solo se inactivan ──
AUTO_INACTIVAR = "No puede inactivar su propio usuario"
ULTIMO_SUPERUSUARIO = "Debe quedar al menos un usuario superusuario activo: es quien crea y define los accesos"


# ── Lectura de lluvia repetida a la misma hora (API + índice único fecha_hora) ──
def lectura_lluvia_repetida(hora: datetime, dia: date) -> str:
    return f"Ya hay una lectura de lluvia a las {hora:%H:%M} del {dia:%Y-%m-%d}"
