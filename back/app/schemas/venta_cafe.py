"""DTOs de venta de café (comprobante de compraventa de la Cooperativa, un solo documento)."""

from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, model_validator

from .enums import TipoProductoCafe
from .tiempo import fmt_num, texto_cuadre
from .campos import (
    EnteroNoNegativo,
    Fecha,
    FechaOut,
    NoNegativo,
    Porcentaje,
    Positivo,
    Texto,
    foto_obligatoria,
)
from .base import Entrada, SalidaAnulable, modelo_parcial


class AnalisisCalidad(Entrada):
    almendra_sana: Porcentaje
    pasilla: Porcentaje
    broca: Porcentaje
    broca_compensada: Porcentaje | None = None


class Descuento(Entrada):
    concepto: Texto
    valor: NoNegativo


class Bonificacion(Entrada):
    """Con el signo del recibo: la de calidad suele venir negativa."""
    concepto: Texto
    valor: float


class PreciosRecibo(Entrada):
    """Los precios de compra que imprime el recibo, en pesos."""
    por_carga: Positivo | None = None
    por_arroba: Positivo | None = None
    por_kg: Positivo | None = None
    por_arroba_equivalente: Positivo | None = None
    valor_punto_arroba: Positivo | None = None      # solo pasilla: pesos por punto, por arroba


class PrecioPorUnidad(Entrada):
    por_carga: Positivo | None = None
    por_arroba: Positivo | None = None
    por_kg: Positivo | None = None


class AjustePorUnidad(Entrada):
    """Con el signo del recibo (el descuento de secado viene negativo)."""
    por_carga: float | None = None
    por_arroba: float | None = None
    por_kg: float | None = None


class ReferenciasCooperativa(Entrada):
    """Lo demás que trae el recibo; se guarda por trazabilidad, ningún reporte lo usa."""
    programa: str | None = None
    futuro: str | None = None
    futurito: str | None = None
    consignacion: str | None = None
    anticipo_cafe: str | None = None
    precio_base_factor_94: PrecioPorUnidad | None = None
    descuento_secado: AjustePorUnidad | None = None
    bonificacion_cafe_especial: AjustePorUnidad | None = None


def _factor_rendimiento(v: float) -> float:
    """Guarda contra errores de digitación (un 940 o un 9,4), no una regla de negocio:
    un recibo real nunca sale de 60-160."""
    if not 60 <= v <= 160:
        raise ValueError("El factor de rendimiento típico está entre 88 y ~110; revisa el dato del recibo")
    return v


FactorRendimiento = Annotated[float, AfterValidator(_factor_rendimiento), Field(json_schema_extra={"minimum": 60, "maximum": 160})]


# Obligatorios en mojado y pergamino; el comprobante de pasilla no los trae.
_SOLO_CON_FACTOR = {
    "kg_pergamino_equivalente": "kilos de pergamino equivalente",
    "analisis_calidad": "análisis de calidad",
    "factor_rendimiento": "factor de rendimiento",
    "precio_base": "precio base",
}


# La báscula redondea: el papel puede no cuadrar hasta por esto. Más es un error de lectura.
TOLERANCIA_KG = 0.5


def discrepancia_kg(kg_brutos: float, destare: float, kg_netos: float) -> float:
    """Kilos netos impresos menos (brutos - destare). 0 si el recibo cuadra."""
    return round(kg_netos - (kg_brutos - destare), 3)   # al gramo: ninguna diferencia se pierde por redondear


class VentaCafeCreate(Entrada):
    fecha: Fecha
    almacen: Texto
    tipo_producto: TipoProductoCafe
    sacos: EnteroNoNegativo
    kg_brutos: Positivo
    destare: NoNegativo = 0
    kg_netos: Positivo
    kg_pergamino_equivalente: NoNegativo | None = None
    analisis_calidad: AnalisisCalidad | None = None
    factor_rendimiento: FactorRendimiento | None = None
    precio_base: Positivo | None = None
    descuentos: list[Descuento] = Field(default_factory=list)
    valor_total: NoNegativo
    numero_pedido: Texto
    id_comprobante: str | None = None
    codigo_producto: str | None = None
    caficultor_documento: str | None = None
    caficultor_nombre: str | None = None
    estado_cooperativa: str | None = None
    finca: str | None = None
    vereda: str | None = None
    puntos: NoNegativo | None = None
    humedad: Porcentaje | None = None
    bonificaciones: list[Bonificacion] | None = None
    precios: PreciosRecibo | None = None
    referencias_cooperativa: ReferenciasCooperativa | None = None
    foto_ruta: foto_obligatoria("Adjunta la foto del recibo de la Cooperativa") = None

    @model_validator(mode="after")
    def _completo_segun_producto(self):
        if self.tipo_producto != "pasilla":
            faltan = [nombre for campo, nombre in _SOLO_CON_FACTOR.items() if getattr(self, campo) is None]
            if faltan:
                raise ValueError(f"El recibo de café {self.tipo_producto} necesita: {', '.join(faltan)}")
        return self

    @model_validator(mode="after")
    def _netos_cuadran(self):
        cuadra, aviso = texto_cuadre(f"{fmt_num(self.kg_brutos)} − {fmt_num(self.destare)}", self.kg_brutos - self.destare,
                                     "el recibo dice", self.kg_netos, TOLERANCIA_KG, "kg")
        if not cuadra:
            raise ValueError(aviso.removesuffix("."))
        return self

    def a_mongo(self) -> dict:
        """Si el papel no cuadra exacto, la diferencia queda guardada (la calcula el servidor)."""
        doc = super().a_mongo()
        if diferencia := discrepancia_kg(self.kg_brutos, self.destare, self.kg_netos):
            doc["discrepancia_kg"] = diferencia
        return doc


class DescuentoResponse(BaseModel):
    concepto: str
    valor: float


class AnalisisCalidadResponse(BaseModel):
    almendra_sana: float
    pasilla: float
    broca: float
    broca_compensada: float | None = None


class PagoDeVenta(BaseModel):
    """El pago de la Cooperativa que liquidó este pedido. No se guarda en la venta: se une por número de pedido."""
    id: str
    numero_comprobante: str
    fecha: FechaOut
    valor: float


class VentaCafeResponse(SalidaAnulable):
    fecha: FechaOut
    almacen: str
    tipo_producto: TipoProductoCafe
    sacos: int
    kg_brutos: float
    destare: float
    kg_netos: float
    discrepancia_kg: float | None = None               # solo si el papel no cuadra: netos - (brutos - destare)
    kg_pergamino_equivalente: float | None = None      # pasilla: no viene en el recibo
    analisis_calidad: AnalisisCalidadResponse | None = None
    factor_rendimiento: float | None = None
    precio_base: float | None = None
    descuentos: list[DescuentoResponse] = Field(default_factory=list)
    valor_total: float
    numero_pedido: str = ""
    id_comprobante: str | None = None
    codigo_producto: str | None = None
    caficultor_documento: str | None = None
    caficultor_nombre: str | None = None
    estado_cooperativa: str | None = None
    finca: str | None = None
    vereda: str | None = None
    puntos: float | None = None
    humedad: float | None = None
    bonificaciones: list[DescuentoResponse] | None = None
    precios: dict[str, float] | None = None
    referencias_cooperativa: dict[str, str | dict[str, float]] | None = None
    foto_ruta: str
    pago: PagoDeVenta | None = None                    # None: la Cooperativa todavía no lo ha pagado


VentaCafeUpdate = modelo_parcial(VentaCafeCreate)
