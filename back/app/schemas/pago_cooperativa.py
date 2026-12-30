"""DTOs del comprobante de pago de la Cooperativa: liquida uno o varios pedidos (ventas de café) y paga el neto."""

from pydantic import BaseModel, Field, model_validator

from .base import Entrada, SalidaAnulable, modelo_parcial
from .campos import Fecha, FechaOut, NoNegativo, Positivo, Texto, foto_obligatoria
from .tiempo import fmt_num, texto_cuadre
from .venta_cafe import Descuento, DescuentoResponse

TOLERANCIA_PESOS = 1        # el papel imprime sin centavos


class PedidoPagado(Entrada):
    numero_pedido: Texto
    valor: Positivo


class PagoCooperativaCreate(Entrada):
    fecha: Fecha
    numero_comprobante: Texto
    consecutivo: str | None = None
    caficultor_documento: str | None = None
    caficultor_nombre: str | None = None
    forma_pago: str | None = None
    pedidos: list[PedidoPagado] = Field(min_length=1)
    descuentos: list[Descuento] = Field(default_factory=list)       # valor positivo: se resta
    valor_bruto: Positivo
    total_descuentos: NoNegativo
    valor_neto_pagado: NoNegativo
    foto_ruta: foto_obligatoria("Adjunta la foto del comprobante de pago") = None

    @model_validator(mode="after")
    def _pedidos_sin_repetir(self):
        numeros = [p.numero_pedido for p in self.pedidos]
        if repetidos := sorted({n for n in numeros if numeros.count(n) > 1}):
            raise ValueError(f"El pedido {', '.join(repetidos)} está repetido en este pago")
        return self

    @model_validator(mode="after")
    def _cuadra(self):
        """A diferencia de una compraventa, un pago que no cuadra no se guarda: su neto entra a caja."""
        cuentas = (
            ("la suma de los pedidos", sum(p.valor for p in self.pedidos), "el valor bruto dice", self.valor_bruto),
            ("la suma de los descuentos", sum(d.valor for d in self.descuentos), "el total de descuentos dice", self.total_descuentos),
            (f"{fmt_num(self.valor_bruto)} − {fmt_num(self.total_descuentos)}", self.valor_bruto - self.total_descuentos,
             "el neto pagado dice", self.valor_neto_pagado),
        )
        for cuenta, da, dice, impreso in cuentas:
            cuadra, aviso = texto_cuadre(cuenta, da, dice, impreso, TOLERANCIA_PESOS)
            if not cuadra:
                raise ValueError(aviso.removesuffix("."))
        return self


class PedidoPagadoResponse(BaseModel):
    numero_pedido: str
    valor: float


class PagoCooperativaResponse(SalidaAnulable):
    fecha: FechaOut
    numero_comprobante: str
    consecutivo: str | None = None
    caficultor_documento: str | None = None
    caficultor_nombre: str | None = None
    forma_pago: str | None = None
    pedidos: list[PedidoPagadoResponse]
    descuentos: list[DescuentoResponse] = Field(default_factory=list)
    valor_bruto: float
    total_descuentos: float
    valor_neto_pagado: float
    foto_ruta: str


PagoCooperativaUpdate = modelo_parcial(PagoCooperativaCreate)
