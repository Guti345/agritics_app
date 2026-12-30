"""Piezas compartidas por todas las pantallas: marca, encabezado, semana en curso,
formato colombiano de cifras, tablas y el patrón de envío de formularios.

Reglas de UX que se aplican desde aquí:
- Voz de la finca (lote, labor, recolección, jornal, insumo, caja); un verbo por botón.
- Si la API responde 409/422, st.error con el `detail` tal cual y lo digitado se queda
  (los formularios usan clear_on_submit=False y solo se limpian tras guardar).
- Dinero "$ 125.000", kilos con coma decimal solo si aplica, cifras alineadas a la derecha.
"""

import re
from base64 import b64encode
from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta, timezone
from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st

import api

ASSETS = Path(__file__).resolve().parent / "assets"
LOGO = ASSETS / "marca" / "agritics_claro.png"
ICONO_APP = ASSETS / "marca" / "icono_app.png"
SOAGRO = ASSETS / "soagro" / "logo_original_nbg.png"      # logo de Soagro sin fondo
SEPARADOR = ASSETS / "fondos" / "separador_hojas.svg"

BOGOTA = timezone(timedelta(hours=-5))   # misma convención que la API (UTC-5, sin horario de verano)

ROLES = {
    "administrador": "Administrador",
    "mayordomo": "Mayordomo",
    "junta": "Junta familiar",
    "superusuario": "Superusuario",
}

MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]

CSS = """
<style>
.ag-semana {text-align: right; font-weight: 600;}
.ag-semana span {background: #EBE2DD; border-radius: 8px; padding: .35rem .8rem; white-space: nowrap;}
.ag-bienvenida {font-size: 1.6rem; font-weight: 700; line-height: 1.25; color: #004846;}
/* calendario y cronograma: planeadas (borde punteado) vs. reales (abierta: borde vivo; completada: sólida) */
.ag-scroll {overflow-x: auto;}
table.ag-cal {border-collapse: separate; border-spacing: 0; width: 100%; background: #FFFFFF;
  border: 1px solid #EBE2DD; border-radius: 8px; font-size: 14px;}
table.ag-cal th {background: #EBE2DD; text-align: left; padding: .45rem .5rem; font-weight: 600; white-space: nowrap;}
table.ag-cal th.hoy {background: #004846; color: #FFF4E8;}
table.ag-cal td {border-top: 1px solid #EBE2DD; padding: .35rem .4rem; vertical-align: top; min-width: 105px;}
table.ag-cal td.nombre {font-weight: 600; min-width: 120px;}
table.ag-cal td.hoy {background: #FFF4E8;}
table.ag-cal th.fuera, table.ag-cal td.fuera {opacity: .45;}   /* día de la semana fuera del periodo elegido */
.ag-crono {display: grid; grid-template-columns: repeat(7, minmax(128px, 1fr)); gap: .5rem; overflow-x: auto;}
.ag-dia {background: #FFFFFF; border: 1px solid #EBE2DD; border-radius: 8px; padding: .45rem; min-height: 140px;}
.ag-dia.hoy {border: 2px solid #004846;}
.ag-dia-titulo {font-weight: 700; font-size: 14px; margin-bottom: .2rem;}
.ag-lote {font-weight: 600; font-size: 13px; margin: .45rem 0 .1rem; border-top: 1px solid #EBE2DD; padding-top: .3rem;}
.ag-vacio {opacity: .6; font-size: 13px;}
.ag-chip {display: block; border-radius: 6px; padding: .2rem .4rem; margin: .18rem 0; line-height: 1.3; font-size: 13px;}
.ag-chip small {display: block; font-size: 12px; opacity: .85;}
.ag-chip.plan {border: 1.5px dashed #009C48; background: #FFFFFF;}
.ag-chip.real.abierta {border: 2px solid #00C94B; background: #FFF4E8;}
.ag-chip.real.completada {background: #004846; color: #FFF4E8; border: 2px solid #004846;}
.ag-leyenda {display: flex; flex-wrap: wrap; gap: .5rem; font-size: 13px; margin: .2rem 0 .6rem;}
.ag-leyenda .ag-chip {display: inline-block; margin: 0;}
/* cronograma: vista día (un recuadro por lote) y vista mes (semanas x días, fichas compactas) */
.ag-lotes {display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: .5rem;}
.ag-mes {display: grid; grid-template-columns: 44px repeat(7, minmax(118px, 1fr)); gap: .35rem; overflow-x: auto;}
.ag-mes .cab {font-weight: 700; font-size: 13px; padding: 0 .2rem;}
.ag-mes .sem {font-weight: 700; font-size: 12px; opacity: .75; padding-top: .35rem;}
.ag-mes .celda {background: #FFFFFF; border: 1px solid #EBE2DD; border-radius: 8px; padding: .3rem; min-height: 96px;}
.ag-mes .celda.fuera {opacity: .45;}
.ag-mes .celda.hoy {border: 2px solid #004846;}
.ag-mes .num {font-weight: 700; font-size: 13px; margin-bottom: .1rem;}
.ag-mini {display: block; border-radius: 5px; padding: .06rem .3rem; margin: .12rem 0; font-size: 11.5px; line-height: 1.25;}
.ag-mini.planeada {border: 1.5px dashed #009C48; background: #FFFFFF;}
.ag-mini.abierta {border: 1.5px solid #00C94B; background: #FFF4E8;}
.ag-mini.completada {background: #004846; color: #FFF4E8; border: 1.5px solid #004846;}
/* programación: quitar preasignación, grande y a la vista */
.st-key-pg_quitar {background: #FFFFFF;}
.st-key-pg_quitar button {min-height: 3.2rem; font-size: 1.05rem;}
/* inicio del mayordomo: tarjetas de acceso */
.ag-tarjeta {display: flex; gap: .9rem; align-items: center; min-height: 92px;}
.ag-tarjeta img {flex: none; width: 52px; height: 52px; padding: 10px; border-radius: 14px; background: #FFF4E8;}
.ag-tarjeta b {font-size: 22px; display: block; line-height: 1.2;}
.ag-tarjeta small {font-size: 14px; opacity: .85;}
[class*="st-key-tarjeta_"] {background: #FFFFFF; border-left: 6px solid #009C48 !important;}
[class*="st-key-tarjeta_"] a[data-testid="stPageLink-NavLink"] {background: #004846; justify-content: center;
  border-radius: 8px; padding: .55rem .8rem;}
[class*="st-key-tarjeta_"] a[data-testid="stPageLink-NavLink"] * {color: #FFF4E8 !important; font-weight: 600;}
/* cajitas (st.metric): la etiqueta pasa a dos renglones en vez de cortarse con «…» */
[data-testid="stMetricLabel"], [data-testid="stMetricLabel"] * {white-space: normal !important;
  overflow: visible !important; text-overflow: clip !important; height: auto !important;}
/* el valor tampoco se corta: su letra se ajusta al ancho de la cajita (container query, tope en
   el tamaño normal de Streamlit) y, si aun así no cupiera, pasa a otro renglón en vez de «…» */
[data-testid="stMetric"] {container-type: inline-size;}
[data-testid="stMetricValue"] {font-size: clamp(1.25rem, 10.5cqi, 2.25rem) !important;}
[data-testid="stMetricValue"] * {white-space: normal !important; overflow: visible !important;
  text-overflow: clip !important; font-size: inherit !important;}
.ag-capital p {display: flex; justify-content: space-between; margin: .1rem 0; font-size: 13px;}
.ag-capital div {font-size: 26px !important;}
/* barra lateral: el pie («Una herramienta de» + Soagro) queda pegado al fondo. La columna de
   la barra es flexible y el pie empuja con margin-top: auto (sin posiciones fijas). */
[data-testid="stSidebarContent"] {display: flex; flex-direction: column;}
[data-testid="stSidebarUserContent"] {flex: 1 0 auto; display: flex; flex-direction: column; padding-bottom: 1.5rem;}
[data-testid="stSidebarUserContent"] > div,
[data-testid="stSidebarUserContent"] > div > [data-testid="stVerticalBlock"] {flex: 1 0 auto; display: flex; flex-direction: column;}
[data-testid="stLayoutWrapper"]:has(> .st-key-sidebar_pie) {margin-top: auto; padding-top: 1.5rem;}
.st-key-sidebar_pie [data-testid="stElementToolbar"] {display: none;}
.ag-fila {display: grid; gap: .8rem; padding: .45rem .6rem; font-size: 14px; border-bottom: 1px solid #EBE2DD; align-items: center;}
.ag-fila.titulo {font-weight: 600; opacity: .75;}
.ag-fila span {overflow-wrap: anywhere;}
.ag-fila .der {text-align: right; font-variant-numeric: tabular-nums;}
/* En el celular no caben las columnas sin partir las cifras: cada fila sale como ficha, con el rótulo de cada dato. */
@media (max-width: 640px) {
  .ag-fila {display: block;}
  .ag-fila.titulo {display: none;}
  .ag-fila span {display: block; text-align: left !important;}
  .ag-fila span::before {content: attr(data-col) ": "; opacity: .75;}
}
.ag-cifra {background: #FFFFFF; border: 1px solid #EBE2DD; border-radius: 8px; padding: .8rem 1rem;}
.ag-cifra div {font-size: 32px; font-weight: 700; line-height: 1.2;}
.ag-cifra small {font-size: 14px; opacity: .85;}
</style>
"""


# ── fechas ─────────────────────────────────────────────────────────────────────

def hoy() -> date:
    return datetime.now(BOGOTA).date()


DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]


def semana_iso(dia: date | None = None) -> str:
    """'2026-W48': el formato que pide la API en ?semana=."""
    anio, numero, _ = (dia or hoy()).isocalendar()
    return f"{anio}-W{numero:02d}"


def dias_de(semana: str) -> list[date]:
    """Lunes a domingo de una semana ISO ('2026-W48')."""
    lunes = date.fromisocalendar(int(semana[:4]), int(semana[6:]), 1)
    return [lunes + timedelta(days=i) for i in range(7)]


def rotulo_semana(semana: str) -> str:
    """'2026-W48' -> 'Semana 48: 23-29 nov'. Si cruza de mes: 'Semana 49: 30 nov-6 dic'."""
    dias = dias_de(semana)
    lunes, domingo = dias[0], dias[-1]
    if lunes.month == domingo.month:
        rango = f"{lunes.day}-{domingo.day} {MESES[domingo.month - 1]}"
    else:
        rango = f"{lunes.day} {MESES[lunes.month - 1]}-{domingo.day} {MESES[domingo.month - 1]}"
    return f"Semana {int(semana[6:])}: {rango}"


def semana_en_curso(dia: date | None = None) -> str:
    """'Semana 48: 23-29 nov' (ISO, lunes a domingo), calculada de la fecha real."""
    return rotulo_semana(semana_iso(dia))


def elegir_semana(rotulo: str = "Semana", key: str = "semana", donde=None,
                  adelante: int = 0, atras: int = 53) -> str:
    """Selector de semana ISO (por defecto la semana en curso). Devuelve '2026-W48'."""
    base = hoy()
    opciones = [semana_iso(base + timedelta(weeks=adelante - k)) for k in range(adelante + atras + 1)]
    return (donde or st).selectbox(rotulo, opciones, index=adelante, format_func=rotulo_semana, key=key)


# Movimientos de caja (capital y deuda): entran o salen de caja, NUNCA son ingreso ni gasto
# operacional. El valor se guarda positivo (salvo el ajuste) y el tipo dice si sale.
MOVIMIENTOS_CAJA = {"aporte_capital": "Aporte de capital", "retiro": "Retiro", "ajuste": "Ajuste",
                    "prestamo_recibido": "Préstamo recibido", "abono_deuda": "Abono a deuda",
                    "pago_intereses": "Pago de intereses"}
SALEN_DE_CAJA = {"retiro", "abono_deuda", "pago_intereses"}


def sin_corte(texto: str) -> str:
    """En pantalla la nómina se «paga»: la palabra «corte» de la API (pagada en el corte 2 de
    2026-W48, semana cortada completa...) se muestra como «pago»."""
    texto = re.sub(r"pagada en el corte (\d+) de (\d{4})-W(\d{2})",
                   lambda m: f"pagada en el pago {m[1]} de la semana {int(m[3])}", texto)
    texto = re.sub(r"cortada completa", "pagada completa", texto)
    texto = re.sub(r"\bcortes\b", "pagos", texto)
    texto = re.sub(r"\bCorte\b", "Pago", texto)
    return re.sub(r"\bcorte\b", "pago", texto)


def efecto_en_caja(tipo: str, valor: float) -> float:
    """Valor con su signo en la caja (los que salen, negativos)."""
    return -valor if tipo in SALEN_DE_CAJA else valor


MESES_LARGOS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
                "octubre", "noviembre", "diciembre"]
PERIODOS = ["Semana", "Mes", "Año", "Rango de días"]


def elegir_periodo(clave: str = "periodo", donde=None) -> tuple[date, date, str]:
    """Filtro único de periodo: Semana / Mes / Año / Rango de días. Devuelve (desde, hasta,
    rótulo); `hasta` nunca pasa de hoy. Deja en st.session_state[f"{clave}_modo"] el modo y,
    en modo Semana, la semana ISO en st.session_state[f"{clave}_semana"]."""
    hoy_ = hoy()
    c1, c2, c3 = (donde or st).columns([2.3, 1.3, 1.3], vertical_alignment="bottom")
    modo = c1.segmented_control("Periodo", PERIODOS, default="Semana", required=True, key=f"{clave}_modo")
    if modo == "Semana":
        semana = elegir_semana("Semana", key=f"{clave}_semana", donde=c2)
        dias = dias_de(semana)
        return dias[0], min(dias[-1], hoy_), rotulo_semana(semana)
    if modo == "Mes":
        meses, m = [], date(hoy_.year, hoy_.month, 1)
        for _ in range(24):                                   # dos años hacia atrás
            meses.append(m)
            m = date(m.year - (m.month == 1), (m.month - 2) % 12 + 1, 1)
        mes = c2.selectbox("Mes", meses, format_func=lambda m: f"{MESES_LARGOS[m.month - 1].capitalize()} {m.year}",
                           key=f"{clave}_mes")
        fin = date(mes.year + mes.month // 12, mes.month % 12 + 1, 1) - timedelta(days=1)
        return mes, min(fin, hoy_), (f"{MESES_LARGOS[mes.month - 1]} de {mes.year}"
                                     + (f" (hasta el {fecha_corta(hoy_)})" if fin > hoy_ else ""))
    if modo == "Año":
        anio = c2.selectbox("Año", [hoy_.year - k for k in range(3)], key=f"{clave}_anio")
        fin = date(anio, 12, 31)
        return date(anio, 1, 1), min(fin, hoy_), f"año {anio}" + (f" (hasta el {fecha_corta(hoy_)})" if fin > hoy_ else "")
    desde = c2.date_input("Desde", value=date(hoy_.year, hoy_.month, 1), max_value=hoy_, format="DD/MM/YYYY",
                          key=f"{clave}_desde")
    hasta = c3.date_input("Hasta", value=hoy_, max_value=hoy_, format="DD/MM/YYYY", key=f"{clave}_hasta")
    if desde > hasta:
        st.error("La fecha «Desde» debe ser anterior a «Hasta»", icon=":material/error:")
        st.stop()
    return desde, hasta, f"del {fecha_corta(desde)} al {fecha_corta(hasta)}"


def a_fecha(valor) -> date:
    """'2026-11-24' (o date) -> date."""
    return valor if isinstance(valor, date) else date.fromisoformat(str(valor)[:10])


def dia_bogota(valor: str) -> date:
    """'2026-11-25T03:15:00Z' -> date(2026, 11, 24): el día en hora de Colombia."""
    momento = datetime.fromisoformat(str(valor).replace("Z", "+00:00"))
    return (momento.astimezone(BOGOTA) if momento.tzinfo else momento).date()


def fecha_hora(valor: str) -> str:
    """'2026-11-24T22:15:00Z' -> '24 nov 2026 17:15' (hora de Colombia)."""
    momento = datetime.fromisoformat(str(valor).replace("Z", "+00:00"))
    if momento.tzinfo is not None:
        momento = momento.astimezone(BOGOTA)
    return f"{fecha_corta(momento.date())} {momento:%H:%M}"


def dia_corto(dia: date) -> str:
    """'Lun 23 nov'."""
    return f"{DIAS[dia.weekday()]} {dia.day} {MESES[dia.month - 1]}"


def fecha_corta(dia: date) -> str:
    """'24 nov 2026'."""
    return f"{dia.day} {MESES[dia.month - 1]} {dia.year}"


# ── números en formato colombiano ──────────────────────────────────────────────

def numero(valor: float | None, decimales: int = 0) -> str:
    """1234567.5 -> '1.234.567,5' (punto de miles, coma decimal)."""
    if valor is None:
        return ""
    texto = f"{valor:,.{decimales}f}"
    return texto.replace(",", "_").replace(".", ",").replace("_", ".")


def pesos(valor: float | None) -> str:
    """125000 -> '$ 125.000'; negativos '-$ 1.250.000'. Sin centavos."""
    if valor is None:
        return ""
    texto = f"$ {numero(abs(round(valor)))}"
    return f"-{texto}" if round(valor) < 0 else texto


def kg(valor: float | None, decimales: int = 1) -> str:
    """54638 -> '54.638 kg'; 12.5 -> '12,5 kg' (coma decimal solo si aplica)."""
    if valor is None:
        return ""
    redondo = round(valor, decimales)
    return f"{numero(redondo, 0 if redondo == int(redondo) else decimales)} kg"


def jornales(j: float) -> str:
    """1 -> '1 jornal'; 1.5 -> '1,5 jornales'."""
    return f"{numero(j, 1).removesuffix(',0')} {'jornal' if j == 1 else 'jornales'}"


def tabla(df: pd.DataFrame, dinero: Iterable[str] = (), kilos: Iterable[str] = (),
          cifras: Iterable[str] = (), **kwargs) -> None:
    """st.dataframe con dinero ($ 125.000), kilos y otras cifras en formato colombiano,
    alineadas a la derecha. `cifras`: números sin unidad (jornales, mm, ha).
    Sin filas (o sin columnas) muestra «Sin datos para mostrar.» y no dibuja la tabla."""
    if df.empty:
        sin_datos("Sin datos para mostrar.")
        return
    df = df.copy()
    config = dict(kwargs.pop("column_config", {}) or {})
    for columnas, formato in ((dinero, pesos), (kilos, kg), (cifras, lambda v: numero(v, 1).removesuffix(",0"))):
        for col in columnas:
            if col not in df.columns:         # guarda: una columna pedida que la tabla no trae
                continue
            df[col] = df[col].map(lambda v: "" if pd.isna(v) else formato(v))
            # Ancho explícito: el automático se calcula antes de cargar Montserrat (más ancha) y recorta cifras.
            ancho = max([len(col), *(len(x) for x in df[col])]) * 9 + 28
            config.setdefault(col, st.column_config.TextColumn(col, alignment="right", width=ancho))
    st.dataframe(df, hide_index=True, column_config=config, **kwargs)


def tabla_con_acciones(filas: list[dict], formato: dict[str, Callable], acciones: list[tuple[str, str, Callable[[int], object]]],
                       clave: str) -> None:
    """Una tabla con botones al final de cada fila: st.dataframe no los tiene, y por eso tampoco se ordena al hacer clic
    en la columna; se ordena con «Ordenar por». `formato`: cómo se escriben las columnas de cifras o fechas; las que
    salen de un número van a la derecha. `acciones`: (rótulo, ícono, función que recibe la posición de la fila)."""
    columnas = list(filas[0])
    a, b, _ = st.columns([1.4, 1.6, 2])
    por = a.selectbox("Ordenar por", columnas, key=f"{clave}_orden")
    mayor = b.segmented_control("Orden", ["Descendente", "Ascendente"], default="Descendente", required=True,
                                key=f"{clave}_sentido", label_visibility="hidden") == "Descendente"
    orden = sorted(range(len(filas)), key=lambda i: filas[i][por], reverse=mayor)
    textos = [{c: formato[c](v) if c in formato else str(v) for c, v in f.items()} for f in filas]
    cifras = {c for c in columnas if isinstance(filas[0][c], (int, float))}
    # El ancho de cada columna sale de su texto más largo, con tope: las muy largas pasan a otro renglón. El mínimo es
    # su palabra más larga (una cifra es una sola palabra), para no partirla; en el celular se reparte lo que haya.
    minimo = {c: min(16, max(len(p) for t in (c, *(f[c] for f in textos)) for p in ([t] if c in cifras else t.split() or [""])))
              + 2 for c in columnas}
    anchos = " ".join(f"minmax(min({minimo[c]}ch, {75 * minimo[c] / sum(minimo.values()):.1f}%), "
                      f"{min(22, max(len(c), *(len(f[c]) for f in textos))) + 2}fr)" for c in columnas)

    def renglon(valores: Iterable[str], extra: str = "") -> str:
        celdas = "".join(f"<span data-col='{escape(c)}'{' class=der' if c in cifras else ''}>{escape(v)}</span>"
                         for c, v in zip(columnas, valores))
        return f"<div class='ag-fila{extra}' style='grid-template-columns: {anchos}'>{celdas}</div>"

    reparto = [7 - len(acciones), *[1] * len(acciones)]
    with st.container(key=f"filas_{clave}", gap=None):
        st.columns(reparto)[0].html(renglon(columnas, " titulo"))
        for i in orden:
            datos, *botones = st.columns(reparto, vertical_alignment="center", gap="small")
            datos.html(renglon(textos[i].values()))
            for n, (boton, (rotulo, icono, accion)) in enumerate(zip(botones, acciones)):
                boton.button(rotulo, icon=icono, key=f"{clave}_{n}_{i}", type="tertiary", on_click=accion, args=(i,))


# ── encabezado y pantallas ─────────────────────────────────────────────────────

def estilos() -> None:
    st.html(CSS)


def encabezado(usuario: dict) -> None:
    """Encabezado permanente: el saludo («Hola, <nombre>») y la semana en curso. El logo de
    Agritics va arriba de la barra lateral (st.logo), así que aquí no se repite."""
    saludo, semana = st.columns([3, 2], vertical_alignment="center")
    saludo.html(f"<div class='ag-bienvenida'>Hola, {escape(usuario['nombre'])}</div>")
    semana.html(f"<div class='ag-semana'><span>{semana_en_curso()}</span></div>")
    st.image(str(SEPARADOR), width="stretch")


def chip_real(texto: str, completada: bool, detalle: str = "") -> str:
    """Labor real (labor_diaria): abierta (borde vivo) o completada (sólida)."""
    estado = "completada" if completada else "abierta"
    extra = f" · {escape(detalle)}" if detalle else ""
    return (f"<span class='ag-chip real {estado}'>{escape(texto)}"
            f"<small>{estado}{extra}</small></span>")


# ── envío de formularios ───────────────────────────────────────────────────────

_AVISO = "_aviso_guardado"
_LIMPIAR = "_campos_por_limpiar"


def aviso_guardado() -> None:
    """Al empezar cada recarga, antes de la pantalla: vacía los campos que dejó enviar() y
    muestra (una vez) su 'Registro guardado'."""
    for clave, vacio in st.session_state.pop(_LIMPIAR, {}).items():
        st.session_state[clave] = vacio
    mensaje = st.session_state.pop(_AVISO, None)
    if mensaje:
        st.success(mensaje, icon=":material/check_circle:")


def enviar(accion: Callable[[], object], limpiar: Iterable[str] = (),
           exito: str | Callable[[object], str] = "Registro guardado", refrescar: bool = False, donde=None):
    """Ejecuta la escritura. Si la API la rechaza (409/422/...), st.error con su `detail` tal
    cual y NO se borra nada de lo digitado. Si sale bien, se limpian las claves `limpiar` de
    st.session_state (los campos del formulario), se deja el aviso y se recarga.
    `exito`: el aviso, o una función que lo arma con lo que devolvió `accion`.
    `refrescar`: limpia el caché de listas (pool, trabajadores, labores) antes de recargar.
    `donde`: contenedor para el error (por defecto, donde se llama)."""
    try:
        resultado = accion()
    except api.ErrorApi as e:
        (donde or st).error(e.detalle, icon=":material/error:")
        return None
    # Borrar la clave no basta: el navegador seguiría mostrando el valor viejo. Se deja el valor
    # vacío pendiente y app.py lo asigna al empezar la recarga, ANTES de dibujar los campos.
    pendientes = {}
    for clave in limpiar:
        if clave not in st.session_state:
            continue
        valor = st.session_state[clave]
        if isinstance(valor, bool):
            pendientes[clave] = False
        elif isinstance(valor, str):
            pendientes[clave] = ""
        elif isinstance(valor, (list, tuple)):
            pendientes[clave] = []
        elif isinstance(valor, (date, time, dict)):     # fechas: vuelven a su valor por defecto
            st.session_state.pop(clave)
        else:
            pendientes[clave] = None
    st.session_state[_LIMPIAR] = pendientes
    if refrescar:
        api.refrescar_listas()
    st.session_state[_AVISO] = exito(resultado) if callable(exito) else exito
    st.rerun()
    return resultado


FORMATOS_FOTO = ["jpg", "jpeg", "png", "webp", "heic", "heif"]


def foto(clave: str, rotulo: str, formatos: list[str] = FORMATOS_FOTO) -> str | None:
    """Foto obligatoria de un registro (recibo, comprobante...). Se sube a la API apenas se
    elige, UNA vez por archivo, y su ruta queda en la sesión: si el registro falla, al
    reintentar no se vuelve a subir. Devuelve la ruta (o None si no hay foto)."""
    n = st.session_state.setdefault(f"{clave}_n", 0)
    archivo = st.file_uploader(rotulo, type=formatos, key=f"{clave}_archivo_{n}")
    subida = st.session_state.get(f"{clave}_foto")
    if archivo is None:
        st.session_state.pop(f"{clave}_foto", None)
        return None
    if subida is None or subida["archivo"] != archivo.file_id:
        try:
            r = api.post("/uploads/foto", archivos={"archivo": (archivo.name, archivo.getvalue(), archivo.type)})
        except api.ErrorApi as e:
            st.session_state.pop(f"{clave}_foto", None)
            st.error(e.detalle, icon=":material/error:")
            return None
        subida = st.session_state[f"{clave}_foto"] = {"archivo": archivo.file_id, "ruta": r["ruta"]}
    if archivo.type in ("image/jpeg", "image/png", "image/webp"):
        st.image(archivo, width=200, caption="Foto adjunta")
    else:
        st.caption(f":material/check_circle: Foto adjunta: {archivo.name}")
    return subida["ruta"]


def foto_nueva(clave: str) -> None:
    """Tras guardar: el uploader vuelve a quedar vacío para el siguiente registro."""
    st.session_state[f"{clave}_n"] = st.session_state.get(f"{clave}_n", 0) + 1
    st.session_state.pop(f"{clave}_foto", None)


def boton_excel(semana: str, donde=None) -> None:
    """«Descargar Excel» del consolidado semanal. El archivo se genera al pulsar; el usuario va
    explícito porque st.download_button llama a su función por fuera de la sesión."""
    quien = st.session_state["usuario"]["usuario"]
    (donde or st).download_button(
        "Descargar Excel", data=lambda: api.archivo(f"/reportes/consolidado-semanal/{semana}", quien),
        file_name=f"Agritics_consolidado_{semana}.xlsx", type="primary", icon=":material/download:",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"excel_{semana}")


def tarjeta(clave: str, ruta: str, titulo: str, texto: str, svg: str, icono: str, enlace: str | None = None) -> None:
    """Tarjeta grande de acceso a una pantalla (ícono, título, una línea y botón). `svg`: el
    ícono como texto SVG (va como <img>: st.html no deja pasar el SVG en línea)."""
    imagen = f"<img alt='' src='data:image/svg+xml;base64,{b64encode(svg.encode()).decode()}'>"
    with st.container(border=True, key=f"tarjeta_{clave}"):
        st.html(f"<div class='ag-tarjeta'>{imagen}<div><b>{escape(titulo)}</b><small>{escape(texto)}</small></div></div>")
        st.page_link(ruta, label=enlace or f"Abrir {titulo.lower()}", icon=icono, width="stretch")


def cifra_grande(rotulo: str, valor: str, nota: str = "") -> None:
    """Indicador destacado (guía: Bold 28-32 px, unidad al lado)."""
    st.html(f"<div class='ag-cifra'><small>{escape(rotulo)}</small><div>{escape(valor)}</div>"
            f"{f'<small>{escape(nota)}</small>' if nota else ''}</div>")


def sin_datos(texto: str = "Sin registros") -> None:
    st.caption(texto)


def leer(accion: Callable[[], object]):
    """Lectura para pintar la pantalla: si la API falla, st.error con su `detail` y se
    detiene la pantalla (sin traceback)."""
    try:
        return accion()
    except api.ErrorApi as e:
        st.error(e.detalle, icon=":material/error:")
        st.stop()


def puede(*roles: str) -> bool:
    """¿El usuario que inició sesión tiene alguno de estos roles?"""
    return st.session_state["usuario"]["rol"] in roles
