"""El cruce entre los documentos que se están revisando y lo que ya está guardado. No escribe nada.

Los pedidos del pago no se leen de la foto (la impresora de aguja los deja ilegibles): se deducen. Son las ventas
sin pagar de ese caficultor que suman EXACTAMENTE el valor bruto; primero entre los recibos de la misma tanda y, si
ahí no hay, también entre las guardadas. Si hay más de una combinación, o ninguna, no se escoge: se pide a mano."""

from dataclasses import dataclass

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from back.app.database import PAGOS_COOPERATIVA, VENTA_CAFE
from back.app.reglas.anulacion import VIGENTE, exigir_vigente
from back.app.reglas.mensajes import pedido_de_un_pago
from back.app.reglas.pagos_cooperativa import cuadre_con_pago, pagos_de
from back.app.schemas import (
    CruceResponse,
    DeduccionResponse,
    DocumentoCruce,
    DocumentoCruceResponse,
    ValidacionResponse,
    VentaPorPagar,
)
from back.app.utils import buscar_o_404

from .clasificar import TIPOS
from .leer import Campo
from .validar import CUADRA, NO_CUADRA, SIN_DATOS, SOSPECHOSO, Validacion, _comparar, _p, comprobar

MAX_PASOS = 200_000         # con más ventas por pagar que esto, buscar combinaciones no termina: se pide a mano


@dataclass
class Venta:
    numero_pedido: str
    valor: float | None
    documento: str | None
    tipo_producto: str | None = None
    fecha: object = None
    guardada: bool = True
    de_esta_tanda: bool = False
    pagada_en: str | None = None        # número del comprobante que ya la pagó


def combinaciones(total: float, valores: list[float]) -> list[tuple[int, ...]] | None:
    """Las combinaciones de `valores` (sus posiciones) que suman exactamente `total`: para en la segunda, porque ya
    no es única. None si son demasiadas para revisarlas todas."""
    orden = sorted(range(len(valores)), key=lambda i: -valores[i])
    v = [round(valores[i] * 100) for i in orden]                    # en centavos: sin coma flotante
    resto = [sum(v[i:]) for i in range(len(v) + 1)]
    halladas: list[tuple[int, ...]] = []
    pasos = 0

    def buscar(desde: int, falta: int, van: tuple[int, ...]) -> None:
        nonlocal pasos
        for i in range(desde, len(v)):
            pasos += 1
            if len(halladas) > 1 or pasos > MAX_PASOS or resto[i] < falta:
                return
            if v[i] == falta:
                halladas.append(tuple(sorted(orden[j] for j in (*van, i))))
            elif v[i] < falta:
                buscar(i + 1, falta - v[i], (*van, i))

    buscar(0, round(total * 100), ())
    return None if pasos > MAX_PASOS and len(halladas) < 2 else halladas


def deducir(bruto: float | None, documento: str | None, ventas: list[Venta], sin_documento: int = 0) -> DeduccionResponse:
    if not bruto or not documento:
        falta = "el valor bruto" if not bruto else "el documento del caficultor"
        return DeduccionResponse(resultado="sin_datos", detalle=f"Para saber qué pedidos paga falta {falta} del comprobante")
    propias = [v for v in ventas if v.documento == documento and not v.pagada_en and v.valor]
    por_pagar = [_por_pagar(v) for v in propias]
    aviso = (f". {sin_documento} {'ventas' if sin_documento > 1 else 'venta'} sin pagar no se "
             f"{'tuvieron' if sin_documento > 1 else 'tuvo'} en cuenta: no {'tienen' if sin_documento > 1 else 'tiene'} "
             "el documento del caficultor") if sin_documento else ""
    tanda = [v for v in propias if v.de_esta_tanda]
    for grupo, donde in ((tanda, "de esta tanda"), (propias, "sin pagar de este caficultor")):
        halladas = combinaciones(bruto, [v.valor for v in grupo])
        if halladas is None:
            return DeduccionResponse(resultado="varias", por_pagar=por_pagar, detalle=(
                f"Hay demasiadas ventas sin pagar ({len(grupo)}) para saber cuáles paga: escoge los pedidos como están en el papel"))
        if len(halladas) > 1:
            return DeduccionResponse(resultado="varias", por_pagar=por_pagar, detalle=(
                f"Más de una combinación de ventas {donde} suma {_p(bruto)}: escoge los pedidos como están en el papel"))
        if halladas:
            elegidas = sorted((grupo[i] for i in halladas[0]), key=lambda v: v.numero_pedido)
            cuenta = " + ".join(_p(v.valor) for v in elegidas)
            return DeduccionResponse(
                resultado="unica", por_pagar=por_pagar, pedidos=[_por_pagar(v) for v in elegidas],
                detalle=f"Es la única combinación de ventas {donde} que suma el valor bruto: {cuenta} = {_p(bruto)}"
                        + (aviso if grupo is propias else ""))
    otros = sorted({v.documento for v in ventas if v.de_esta_tanda and v.documento and v.documento != documento})
    pista = f". Los recibos de esta tanda son del documento {' y '.join(otros)}: revisa el del comprobante" if otros else ""
    cuantas = (f"No hay ventas sin pagar del documento {documento}" if not propias else
               f"La única venta sin pagar del documento {documento} es de {_p(propias[0].valor)}, no de {_p(bruto)}" if len(propias) == 1 else
               f"Ninguna combinación de las {len(propias)} ventas sin pagar del documento {documento} suma {_p(bruto)}")
    return DeduccionResponse(resultado="ninguna", por_pagar=por_pagar,
                             detalle=f"{cuantas}{pista}{aviso}. Escribe los pedidos como están en el papel")


def _por_pagar(v: Venta) -> VentaPorPagar:
    return VentaPorPagar(numero_pedido=v.numero_pedido, valor=v.valor, de_esta_tanda=v.de_esta_tanda,
                         guardada=v.guardada, tipo_producto=v.tipo_producto, fecha=v.fecha)


def _mismo_caficultor(uno: str, documento: str, otro: str, su_documento: str) -> Validacion:
    bien = documento == su_documento
    return Validacion("pedido_caficultor", CUADRA if bien else NO_CUADRA, f"Cuadra: {uno} y {otro} son de {documento}." if bien else
                      f"No cuadra: {uno} es de {documento} y {otro} de {su_documento}.", ("caficultor_documento",))


def validar_pedidos(pedidos: list[tuple[str | None, float | None]], documento: str | None, ventas: dict[str, Venta],
                    filas: int | None = None) -> list[Validacion]:
    """Cada pedido del pago debe ser una venta del mismo caficultor, por el mismo valor y sin pagar todavía."""
    resultado = []
    if filas and pedidos and filas != len(pedidos):
        resultado.append(Validacion("pedidos_en_papel", SOSPECHOSO, (
            f"Revisa el papel: en la foto se ven {filas} filas de pedidos y aquí hay {len(pedidos)}."), ("pedidos",)))
    for i, (pedido, valor) in enumerate(pedidos):
        numero, del_valor = f"pedidos[{i}].numero_pedido", f"pedidos[{i}].valor"
        venta = ventas.get(pedido) if pedido else None
        if venta is None:
            resultado.append(Validacion("pedido_registrado", NO_CUADRA if pedido else SIN_DATOS, (
                f"No cuadra: el pedido {pedido} no está registrado como venta de café." if pedido else "Falta el número de un pedido"), (numero,)))
            continue
        if venta.pagada_en:
            resultado.append(Validacion("pedido_registrado", NO_CUADRA,
                                        f"No cuadra: el pedido {pedido} ya está en el pago {venta.pagada_en}.", (numero,)))
        else:
            resultado.append(Validacion("pedido_registrado", CUADRA, f"Cuadra: el pedido {pedido} está " + (
                "registrado como venta de café." if venta.guardada else "en un recibo de esta tanda, sin guardar todavía."), (numero,)))
        if not documento or not venta.documento:
            resultado.append(Validacion("pedido_caficultor", SIN_DATOS, (
                f"Pedido {pedido}: falta el documento del caficultor en {'el pago' if not documento else 'la venta'}"),
                ("caficultor_documento",)))
        else:
            resultado.append(_mismo_caficultor(f"en el pedido {pedido}, el pago", documento, "la venta", venta.documento))
        if valor is None or venta.valor is None:
            resultado.append(Validacion("pedido_valor", SIN_DATOS, (
                f"Pedido {pedido}: falta su valor en {'el pago' if valor is None else 'la venta'}"), (del_valor,)))
        else:
            resultado.append(Validacion("pedido_valor", *_comparar(
                f"valor de la venta {pedido}", venta.valor, valor, 1, "el pago dice"), (del_valor,)))
    return resultado


# ── Con la base ────────────────────────────────────────────────────────────────

async def _ventas(db: AsyncIOMotorDatabase, documento: str | None, tanda: list[Venta], numeros: set[str],
                  este_pago: ObjectId | None = None) -> tuple[dict[str, Venta], int]:
    """Las ventas que pueden entrar al pago, por número de pedido, y cuántas sin pagar no dicen de quién son. Si un
    recibo de la tanda ya está guardado, vale lo guardado. Al corregir un pago, las que él mismo paga (`este_pago`)
    cuentan como sin pagar."""
    de_quien = [{"caficultor_documento": {"$in": [None, ""]}}, *([{"caficultor_documento": documento}] if documento else [])]
    docs = await db[VENTA_CAFE].find(
        {**VIGENTE, "$or": [*de_quien, {"numero_pedido": {"$in": sorted(numeros | {v.numero_pedido for v in tanda})}}]},
        {"numero_pedido": 1, "valor_total": 1, "caficultor_documento": 1, "tipo_producto": 1, "fecha": 1}).to_list(None)
    pagos = await pagos_de(db, [d["numero_pedido"] for d in docs] + [v.numero_pedido for v in tanda], este_pago)
    ventas = {d["numero_pedido"]: Venta(d["numero_pedido"], d["valor_total"], d.get("caficultor_documento") or None,
                                        d["tipo_producto"], d["fecha"]) for d in docs}
    for v in tanda:
        ventas.setdefault(v.numero_pedido, v).de_esta_tanda = True
    for numero, v in ventas.items():
        v.pagada_en = pagos[numero]["numero_comprobante"] if numero in pagos else None
    return ventas, sum(v.documento is None and not v.pagada_en and not v.de_esta_tanda for v in ventas.values())


def _campos(d: DocumentoCruce, pedidos: list[tuple[str | None, float | None]]) -> dict[str, Campo]:
    planos: dict[str, object] = dict(d.valores)
    for i, (numero, valor) in enumerate(pedidos):
        planos |= {f"pedidos[{i}].numero_pedido": numero, f"pedidos[{i}].valor": valor}
    for i, x in enumerate(d.descuentos):
        planos |= {f"descuentos[{i}].concepto": x.concepto, f"descuentos[{i}].valor": x.valor}
    return {n: Campo(n, "", "leido" if v is not None else "vacio", v, 1.0) for n, v in planos.items()}


async def _venta_con_su_pago(db: AsyncIOMotorDatabase, guardada: dict, pedido: str | None, valor: float | None,
                             documento: str | None) -> list[Validacion]:
    """Al corregir una venta: ¿sigue cuadrando con el pago que la liquidó?"""
    antes = guardada.get("numero_pedido")
    pagos = await pagos_de(db, [n for n in (antes, pedido) if n])
    if pedido != antes and antes in pagos:
        return [Validacion("pedido_fijo", NO_CUADRA, pedido_de_un_pago(antes, pagos[antes]["numero_comprobante"]),
                           ("numero_pedido",))]
    pago = pagos.get(pedido)
    if pago is None:
        return []
    resultado = []
    if valor is not None:
        cuadra, aviso = cuadre_con_pago(pago, pedido, valor)
        resultado.append(Validacion("venta_pago", CUADRA if cuadra else NO_CUADRA, aviso, ("valor_total",)))
    if documento and (del_pago := pago.get("caficultor_documento")):
        resultado.append(_mismo_caficultor(f"el pago {pago['numero_comprobante']}", del_pago, "la venta", documento))
    return resultado


def _mismos_pedidos(guardados: list[dict], ahora: list[tuple[str | None, float | None]]) -> Validacion:
    """Al corregir un pago: si sigue pagando lo mismo que antes, o qué pedidos salen y entran."""
    antes, despues = {p["numero_pedido"]: p["valor"] for p in guardados}, {n: v for n, v in ahora if n}
    if antes == despues:
        return Validacion("pedidos_guardados", CUADRA, f"Cuadra: son los mismos que estaban guardados ({', '.join(sorted(antes))}).", ("pedidos",))
    partes = [("salen", sorted(antes.keys() - despues.keys())), ("entran", sorted(despues.keys() - antes.keys())),
              ("cambia el valor de", sorted(n for n in antes.keys() & despues.keys() if antes[n] != despues[n]))]
    return Validacion("pedidos_guardados", SOSPECHOSO, "Revisa el papel: ya no son los que estaban guardados, " + "; ".join(
        f"{que} {', '.join(cuales)}" for que, cuales in partes if cuales) + ".", ("pedidos",))


async def cruzar(db: AsyncIOMotorDatabase, documentos: list[DocumentoCruce]) -> CruceResponse:
    """Comprueba cada documento con los valores de la pantalla y une el pago con sus ventas. Con `corrige`, el
    documento ya está guardado y se compara también con lo que quedó unido a él."""
    texto = lambda d, c: str(d.valores.get(c) or "").strip() or None  # noqa: E731
    numero = lambda d, c: v if isinstance(v := d.valores.get(c), (int, float)) else None  # noqa: E731
    tanda = [Venta(texto(d, "numero_pedido"), numero(d, "valor_total"), texto(d, "caficultor_documento"),
                   TIPOS[d.tipo]["cuerpos"][d.tipo]["tipo_producto"], None, guardada=False)
             for d in documentos if d.tipo != "pago" and texto(d, "numero_pedido")]
    respuesta, deduccion = [], None
    for d in documentos:
        pedidos = [((p.numero_pedido or "").strip() or None, p.valor) for p in d.pedidos]
        extra: list[Validacion] = []
        documento = texto(d, "caficultor_documento")
        guardado = None
        if d.corrige:
            guardado = await buscar_o_404(db[PAGOS_COOPERATIVA if d.tipo == "pago" else VENTA_CAFE], d.corrige,
                                          "el pago de la Cooperativa" if d.tipo == "pago" else "la venta de café")
            exigir_vigente(guardado)
        if d.tipo == "pago":
            ventas, sin_documento = await _ventas(db, documento, tanda, {n for n, _ in pedidos if n},
                                                  guardado and guardado["_id"])
            deduccion = deducir(numero(d, "valor_bruto"), documento, list(ventas.values()), sin_documento)
            if pedidos:                          # la persona ya los escribió: valen los suyos
                deduccion = DeduccionResponse(resultado="a_mano", detalle="Pedidos escritos a mano", por_pagar=deduccion.por_pagar)
            else:
                pedidos = [(p.numero_pedido, p.valor) for p in deduccion.pedidos]
            extra = validar_pedidos(pedidos, documento, ventas, d.filas_pedidos)
            if guardado and pedidos:
                extra.append(_mismos_pedidos(guardado["pedidos"], pedidos))
            if not d.descuentos and numero(d, "total_descuentos"):
                extra.append(Validacion("suma_descuentos", NO_CUADRA, (
                    f"No cuadra: el comprobante trae {_p(d.valores['total_descuentos'])} de descuentos y aquí no hay ninguno."), ("total_descuentos",)))
        elif guardado:
            extra = await _venta_con_su_pago(db, guardado, texto(d, "numero_pedido"), numero(d, "valor_total"), documento)
        validaciones = comprobar(d.tipo, _campos(d, pedidos)) + extra
        respuesta.append(DocumentoCruceResponse(tipo=d.tipo, validaciones=[como_respuesta(v) for v in validaciones]))
    return CruceResponse(documentos=respuesta, deduccion=deduccion)


def como_respuesta(v: Validacion) -> ValidacionResponse:
    return ValidacionResponse(regla=v.regla, resultado=v.resultado, detalle=v.detalle, campos=list(v.campos), alerta=v.alerta)
