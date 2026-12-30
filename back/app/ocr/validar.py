"""La aritmética del recibo. Cada regla devuelve resultado y detalle con los números; un fallo no bloquea
el borrador, solo lo marca. No escribe ni completa datos: lo único que puede cambiar es elegir OTRA lectura
que Tesseract ya hizo de un campo, y solo si es la única que hace cuadrar el documento.

Tolerancias: salen del redondeo de lo impreso (medio centavo o medio centésimo de cada factor, más medio
peso del resultado), salvo las que se acordaron fijas (1 peso, 0,5 kg)."""

from collections.abc import Callable
from dataclasses import dataclass
from itertools import product
from math import prod

from back.app.schemas.tiempo import fmt_num, texto_cuadre
from back.app.schemas.venta_cafe import TOLERANCIA_KG, discrepancia_kg

from .leer import Campo

CUADRA, CON_DIFERENCIA, NO_CUADRA, SIN_DATOS = "cuadra", "con_diferencia", "no_cuadra", "sin_datos"
SOSPECHOSO = "sospechoso"       # la cuenta no falla, pero el dato es raro

Valores = dict[str, float]


@dataclass
class Validacion:
    regla: str
    resultado: str
    detalle: str
    campos: tuple[str, ...]

    @property
    def alerta(self) -> bool:
        """Se muestra en la pantalla al confirmar, aunque deje guardar (como una diferencia de 0,1 kg)."""
        return self.resultado in (CON_DIFERENCIA, SOSPECHOSO, NO_CUADRA)


@dataclass(frozen=True)
class Regla:
    nombre: str
    campos: tuple[str, ...]
    revisar: Callable[[Valores], tuple[str, str]]


def _p(x: float) -> str:
    return fmt_num(x)


def _comparar(cuenta: str, da: float, impreso: float, tolerancia: float, dice: str = "el recibo dice") -> tuple[str, str]:
    bien, aviso = texto_cuadre(cuenta, da, dice, impreso, tolerancia)
    return CUADRA if bien else NO_CUADRA, aviso


def _producto(nombre: str, a: str, por: str, total: str, tolerancia: Callable[[Valores], float], entre: float = 1) -> Regla:
    def revisar(v):
        cuenta = f"{_p(v[a])} × {_p(v[por])}" + (f" ÷ {_p(entre)}" if entre != 1 else "")
        return _comparar(cuenta, v[a] * v[por] / entre, v[total], tolerancia(v))
    return Regla(nombre, (a, por, total), revisar)


def _por_unidad(nombre: str, kg: str, otro: str, veces: float, tolerancia: float) -> Regla:
    return Regla(nombre, (kg, otro), lambda v: _comparar(
        f"{_p(v[kg])} × {_p(veces)}", v[kg] * veces, v[otro], tolerancia))


def _kilos(v: Valores) -> tuple[str, str]:
    d = discrepancia_kg(v["kg_brutos"], v["destare"], v["kg_netos"])
    bien, aviso = texto_cuadre(f"{_p(v['kg_brutos'])} − {_p(v['destare'])}", v["kg_brutos"] - v["destare"], "el recibo dice",
                               v["kg_netos"], TOLERANCIA_KG, "kg")
    if bien and d:
        return CON_DIFERENCIA, aviso.replace("Cuadra: diferencia", "Cuadra, pero no exacto: diferencia") + " La diferencia queda guardada."
    return CUADRA if bien else NO_CUADRA, aviso


def _destare(v: Valores) -> tuple[str, str]:
    """El destare es el peso de los sacos: si hay sacos, algo pesan."""
    detalle = f"{_p(v['sacos'])} sacos y destare de {_p(v['destare'])} kg"
    if v["sacos"] > 0 and v["destare"] == 0:
        return SOSPECHOSO, f"Revisa el papel: {detalle}. El destare es el peso de los sacos, no debería ser 0."
    return CUADRA, f"Cuadra: {detalle}."


BASE, SECADO = "referencias_cooperativa.precio_base_factor_94", "referencias_cooperativa.descuento_secado"


def _bonificacion(v: Valores) -> tuple[str, str]:
    base, factor = v[f"{BASE}.por_arroba"], v["factor_rendimiento"]
    if not factor:
        return NO_CUADRA, "No cuadra: el factor leído es 0."
    return _comparar(f"{_p(base)} × 94 ÷ {_p(factor)} − {_p(base)}", base * 94 / factor - base,
                     v["bonificaciones.calidad"], 0.005 * base * 94 / factor**2 + 1)


_KILOS = Regla("kilos_netos", ("kg_brutos", "destare", "kg_netos"), _kilos)
_DESTARE = Regla("destare_sacos", ("sacos", "destare"), _destare)
_TOTAL = _producto("valor_total", "kg_netos", "precios.por_kg", "valor_total", lambda v: 0.005 * v["kg_netos"] + 0.5)
_ARROBA = _por_unidad("precio_arroba", "precios.por_kg", "precios.por_arroba", 12.5, 1)

REGLAS: dict[str, tuple[Regla, ...]] = {
    "compraventa_mojado": (
        _KILOS, _DESTARE, _TOTAL, _ARROBA,
        _por_unidad("precio_carga", "precios.por_kg", "precios.por_carga", 125, 0.005 * 125 + 0.5),
        _producto("valor_equivalente", "kg_pergamino_equivalente", "precios.por_arroba_equivalente", "valor_total",
                  lambda v: (0.005 * v["precios.por_arroba_equivalente"] + 0.5 * v["kg_pergamino_equivalente"]) / 12.5 + 0.5,
                  entre=12.5),
        Regla("bonificacion_calidad", (f"{BASE}.por_arroba", "factor_rendimiento", "bonificaciones.calidad"), _bonificacion),
        _por_unidad("base_arroba", f"{BASE}.por_kg", f"{BASE}.por_arroba", 12.5, 0.5 * 12.5 + 0.5),
        _por_unidad("base_carga", f"{BASE}.por_arroba", f"{BASE}.por_carga", 10, 0.5 * 10 + 0.5),
        _por_unidad("secado_arroba", f"{SECADO}.por_kg", f"{SECADO}.por_arroba", 12.5, 0.5 * 12.5 + 0.5),
        _por_unidad("secado_carga", f"{SECADO}.por_arroba", f"{SECADO}.por_carga", 10, 0.5 * 10 + 0.5),
    ),
    "compraventa_pasilla": (
        _KILOS, _DESTARE, _TOTAL, _ARROBA,
        _producto("precio_puntos", "puntos", "precios.valor_punto_arroba", "precios.por_arroba",
                  lambda v: 0.005 * v["precios.valor_punto_arroba"] + 0.5 * v["puntos"] + 0.5),
        Regla("precio_final", ("precios.por_arroba_equivalente", "precios.por_arroba"), lambda v: _comparar(
            "precio final por arroba", v["precios.por_arroba_equivalente"], v["precios.por_arroba"], 1, "el precio de compra es")),
    ),
}


TOTALES = ("valor_bruto", "total_descuentos", "valor_neto_pagado", "valor_forma_pago")


def _suma(nombre: str, partes: tuple[str, ...], total: str) -> Regla:
    return Regla(nombre, (*partes, total), lambda v: _comparar(
        " + ".join(_p(v[p]) for p in partes), sum(v[p] for p in partes), v[total], 1, "el comprobante dice"))


def _reglas_pago(campos: dict[str, Campo]) -> tuple[Regla, ...]:
    columna = lambda tabla: tuple(c for c in campos if c.startswith(f"{tabla}[") and c.endswith("].valor"))  # noqa: E731
    reglas = [
        Regla("pago_neto", ("valor_bruto", "total_descuentos", "valor_neto_pagado"), lambda v: _comparar(
            f"{_p(v['valor_bruto'])} − {_p(v['total_descuentos'])}", v["valor_bruto"] - v["total_descuentos"],
            v["valor_neto_pagado"], 1, "el comprobante dice")),
    ]
    if "valor_forma_pago" in campos:        # solo sirve para comprobar la lectura: no es un dato del formulario
        reglas.append(Regla("neto_repetido", ("valor_forma_pago", "valor_neto_pagado"), lambda v: _comparar(
            "valor de la forma de pago", v["valor_forma_pago"], v["valor_neto_pagado"], 0, "el neto dice")))
    if pedidos := columna("pedidos"):
        reglas.append(_suma("pago_bruto", pedidos, "valor_bruto"))
    if descuentos := columna("descuentos"):
        reglas.append(_suma("suma_descuentos", descuentos, "total_descuentos"))
    return tuple(reglas)


def _valores(campos: dict[str, Campo]) -> Valores:
    return {n: c.valor for n, c in campos.items() if c.valor is not None and not isinstance(c.valor, str)}


def _probar(regla: Regla, v: Valores) -> tuple[str, str]:
    faltan = [c for c in regla.campos if c not in v]
    if faltan:
        return SIN_DATOS, "No se puede comprobar, falta leer: " + ", ".join(faltan)
    return regla.revisar(v)


def _desempatar(campos: dict[str, Campo], reglas: tuple[Regla, ...]) -> None:
    """Para lo que no cuadra, prueba las otras lecturas de sus campos. Una combinación sirve si todas las
    reglas que tocan los campos cambiados quedan cuadrando y ninguna se daña. Gana la que arregla más reglas
    y, a igualdad, la que cambia menos campos; si quedan dos, no elige: todo sigue como se leyó, marcado."""
    v = _valores(campos)
    completas = [r for r in reglas if all(c in v for c in r.campos)]
    cuadra = lambda r, x: r.revisar(x)[0] != NO_CUADRA  # noqa: E731
    malas = [r for r in completas if not cuadra(r, v)]
    for grupo in _por_campos_comunes(malas):
        nombres = sorted({c for r in grupo for c in r.campos if campos[c].alternativas})
        opciones = [[v[c], *campos[c].alternativas] for c in nombres]
        if not nombres or prod(map(len, opciones)) > 20_000:
            continue
        sirven: dict[tuple[int, int], list[dict]] = {}
        for combinacion in product(*opciones):
            cambios = {c: x for c, x in zip(nombres, combinacion) if x != v[c]}
            prueba = {**v, **cambios}
            if cambios and all(cuadra(r, prueba) for r in completas if cambios.keys() & set(r.campos)):
                arregla = sum(cuadra(r, prueba) for r in grupo)
                if arregla:
                    sirven.setdefault((-arregla, len(cambios)), []).append(cambios)
        if not sirven or len(mejores := sirven[min(sirven)]) != 1:
            continue
        for nombre, valor in mejores[0].items():
            c = campos[nombre]
            c.alternativas = [c.valor, *(a for a in c.alternativas if a != valor)]
            c.lectura_original, c.valor, c.corregido_por_aritmetica = c.valor, valor, True
            c.motivo = f"Corregido por aritmética: la lectura con más respaldo era {_p(c.lectura_original)}"


def _por_campos_comunes(reglas: list[Regla]) -> list[list[Regla]]:
    """Las reglas que comparten campos se resuelven juntas."""
    grupos: list[tuple[set[str], list[Regla]]] = []
    for r in reglas:
        campos, juntas = set(r.campos), [r]
        for g in [g for g in grupos if g[0] & campos]:
            campos, juntas = campos | g[0], [*g[1], *juntas]
            grupos.remove(g)
        grupos.append((campos, juntas))
    return [juntas for _, juntas in grupos]


def comprobar(tipo: str, campos: dict[str, Campo]) -> list[Validacion]:
    """Solo comprueba, sin cambiar nada: es lo que se usa con los valores que la persona ya corrigió."""
    reglas, v = REGLAS[tipo] if tipo in REGLAS else _reglas_pago(campos), _valores(campos)
    return [Validacion(r.nombre, *_probar(r, v), r.campos) for r in reglas]


def validar(tipo: str, campos: dict[str, Campo]) -> list[Validacion]:
    """Desempata y comprueba. Modifica `campos` solo en los que corrige, dejando la lectura original."""
    if tipo == "pago":
        totales = _reglas_pago({n: c for n, c in campos.items() if n in TOTALES})
        _desempatar(campos, totales)                        # antes de restar para sacar el descuento
        if any(_probar(r, _valores(campos))[0] != CUADRA for r in totales):
            _juntar_repetidos(campos, "valor_neto_pagado", "valor_forma_pago")
            _desempatar(campos, totales)
        _derivar_descuento(campos)
    _desempatar(campos, REGLAS[tipo] if tipo in REGLAS else _reglas_pago(campos))
    return comprobar(tipo, campos)


def _juntar_repetidos(campos: dict[str, Campo], a: str, b: str) -> None:
    """El mismo número impreso en dos lugares: lo leído en uno es otra lectura posible del otro."""
    if a not in campos or b not in campos:
        return
    lecturas = {n: [campos[n].valor, *campos[n].alternativas] for n in (a, b)}
    for este, otro in ((a, b), (b, a)):
        if campos[este].valor is not None:
            campos[este].alternativas += [x for x in lecturas[otro] if x is not None and x not in lecturas[este]]


def _derivar_descuento(campos: dict[str, Campo]) -> None:
    """Con una sola línea de descuentos, su valor es bruto − neto; la suma contra el total impreso lo comprueba."""
    lineas = [n for n in campos if n.startswith("descuentos[") and n.endswith("].valor")]
    bruto, neto = (campos[c].valor if c in campos else None for c in ("valor_bruto", "valor_neto_pagado"))
    if len(lineas) != 1 or campos[lineas[0]].estado != "a_mano" or campos[lineas[0]].valor is not None:
        return
    c = campos[lineas[0]]
    if bruto is None or neto is None or bruto < neto:
        c.motivo = "Sin el bruto y el neto leídos no se puede calcular: escríbelo como está en el papel"
        return
    c.estado, c.valor = "derivado", round(bruto - neto, 2)
    c.motivo = f"Calculado, no leído: {_p(bruto)} − {_p(neto)}"
