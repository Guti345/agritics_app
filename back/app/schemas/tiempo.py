"""Hora de Colombia y formato de números y pesos para los mensajes."""

from datetime import date, datetime, timedelta, timezone


BOGOTA = timezone(timedelta(hours=-5), "America/Bogota")  # Colombia no tiene horario de verano


def ahora() -> datetime:
    return datetime.now(BOGOTA)


def hoy() -> date:
    return ahora().date()


def fmt_num(x: float, decimales: int = 2) -> str:
    """1234567.5 -> '1.234.567,5' (formato colombiano, sin ceros sobrantes)."""
    entero, _, dec = f"{x:,.{decimales}f}".partition(".")
    entero = entero.replace(",", ".")
    dec = dec.rstrip("0")
    return f"{entero},{dec}" if dec else entero


def texto_cuadre(cuenta: str, da: float, dice: str, impreso: float, tolerancia: float, unidad: str = "") -> tuple[bool, str]:
    """(cuadra, aviso). El aviso empieza por el resultado: no se puede leer al revés.
    "No cuadra: 95 × 6.095,91 = 579.111,45, el recibo dice 585.207. Diferencia 6.095,55, tolerancia 0,98." """
    diferencia, u = abs(round(impreso - da, 4)), unidad and f" {unidad}"
    cuenta = "" if cuenta == fmt_num(da) else f"{cuenta} = "      # una suma de un solo valor no es una cuenta
    calculo = f"{cuenta}{fmt_num(da)}{u}, {dice} {fmt_num(impreso)}{u}"
    if diferencia <= tolerancia + 1e-6:
        return True, f"Cuadra: diferencia {fmt_num(diferencia, 3)}{u}, dentro de la tolerancia de {fmt_num(tolerancia)}{u} ({calculo})."
    return False, f"No cuadra: {calculo}. Diferencia {fmt_num(diferencia, 3)}{u}, tolerancia {fmt_num(tolerancia)}{u}."


def fmt_pesos(x: float) -> str:
    return "$" + fmt_num(x, 0)
