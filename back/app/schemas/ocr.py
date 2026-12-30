"""DTOs de la lectura de recibos: el borrador que se revisa en pantalla y el cruce entre documentos. Nada de esto
se guarda en ventas ni en pagos: eso solo pasa cuando la persona confirma, por los endpoints de siempre."""

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from .base import Entrada
from .campos import FechaOut, Texto
from .enums import TipoProductoCafe


class TipoRecibo(str, Enum):
    compraventa_mojado = "compraventa_mojado"
    compraventa_pasilla = "compraventa_pasilla"
    pago = "pago"


class LeerReciboIn(Entrada):
    foto_ruta: Texto = Field(description="La que devuelve POST /uploads/foto")
    tipo_esperado: TipoRecibo | None = None


class CampoLeidoResponse(BaseModel):
    campo: str
    estado: str                         # leido | normalizado | vacio | ilegible | sin_ancla | a_mano | derivado | del_historial
    valor: Any = None                   # None si no se pudo leer: nunca 0
    confianza: float | None = None
    dudoso: bool                        # para resaltar en pantalla
    motivo: str = ""
    alternativas: list = Field(default_factory=list)
    corregido_por_aritmetica: bool = False
    lectura_original: Any = None
    concepto: str | None = None
    filas: int | None = None
    recorte: str | None = None          # PNG en base64: el pedazo de la foto de donde sale el campo


class ValidacionResponse(BaseModel):
    regla: str
    resultado: str                      # cuadra | con_diferencia | sospechoso | no_cuadra | sin_datos
    detalle: str
    campos: list[str] = Field(default_factory=list)
    alerta: bool


class BorradorResponse(BaseModel):
    lectura: str = Field(description="Referencia de esta lectura: va en ?lectura= al confirmar")
    tipo: TipoRecibo
    foto_ruta: str
    foto_normalizada_ruta: str
    vistos: list[str]
    aviso_codigo: str | None = None
    campos: list[CampoLeidoResponse]
    validaciones: list[ValidacionResponse]


# ── Cruce ──

class PedidoCruce(Entrada):
    numero_pedido: str | None = None
    valor: float | None = None


class DescuentoCruce(Entrada):
    concepto: str | None = None
    valor: float | None = None


class DocumentoCruce(Entrada):
    """Un documento como está en pantalla, ya corregido por la persona."""
    tipo: TipoRecibo
    valores: dict[str, str | float | None] = Field(description="campo -> valor, con los nombres del borrador")
    pedidos: list[PedidoCruce] = Field(default_factory=list, description="Solo en el pago. Vacío: se deducen")
    descuentos: list[DescuentoCruce] = Field(default_factory=list, description="Solo en el pago")
    filas_pedidos: int | None = Field(None, description="Cuántas filas de pedidos se ven en la foto")
    corrige: str | None = Field(None, description="Id de la venta o del pago ya guardado que se está corrigiendo")


class CruceIn(Entrada):
    documentos: list[DocumentoCruce] = Field(min_length=1, max_length=3)


class DocumentoCruceResponse(BaseModel):
    tipo: TipoRecibo
    validaciones: list[ValidacionResponse]


class VentaPorPagar(BaseModel):
    numero_pedido: str
    valor: float
    de_esta_tanda: bool                 # está en los recibos que se están revisando
    guardada: bool
    tipo_producto: TipoProductoCafe | None = None
    fecha: FechaOut | None = None


class DeduccionResponse(BaseModel):
    """Qué ventas sin pagar del caficultor suman exactamente el valor bruto del pago."""
    resultado: str                      # unica | varias | ninguna | sin_datos | a_mano
    detalle: str
    pedidos: list[VentaPorPagar] = Field(default_factory=list, description="Solo si la combinación es única")
    por_pagar: list[VentaPorPagar] = Field(default_factory=list, description="Para escoger a mano")


class CruceResponse(BaseModel):
    documentos: list[DocumentoCruceResponse]
    deduccion: DeduccionResponse | None = None
