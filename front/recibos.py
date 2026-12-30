"""Pestaña "Recibos de la cooperativa" del libro: tres fotos, el borrador que leyó la API y un formulario por
documento para revisarlo. Nada se guarda hasta que la persona confirma cada uno, y cada uno se guarda por su lado.
El mismo formulario, con lo que ya está guardado, es el de front/corregir.py.

Los campos se llaman como los llama la API ("precios.por_kg"). Lo que no se pudo leer queda vacío y resaltado con
su pedazo de la foto. Las cuentas y el cruce no se calculan aquí: cada vez que algo cambia se le preguntan a la API.
"""

import base64
from datetime import date

import pandas as pd
import streamlit as st

import api
import ui

MOJADO, PASILLA, PAGO = "compraventa_mojado", "compraventa_pasilla", "pago"
DOCUMENTOS = {MOJADO: "Café mojado", PASILLA: "Pasilla", PAGO: "Recibo de caja"}
FORMAS_PAGO = ["Efectivo", "Consignación", "Transferencia"]

# (campo, rótulo, clase de dato, obligatorio). Clases: texto | fecha | entero | numero | con_signo | porcentaje
_DATOS = [("fecha", "Fecha", "fecha", True), ("almacen", "Almacén", "texto", True),
          ("numero_pedido", "Número de pedido", "texto", True), ("id_comprobante", "Id del comprobante", "texto", False),
          ("caficultor_documento", "Documento del caficultor", "texto", True),
          ("caficultor_nombre", "Nombre del caficultor", "texto", False),
          ("estado_cooperativa", "Estado en la Cooperativa", "texto", False),
          ("codigo_producto", "Código del producto", "texto", False),
          ("finca", "Finca", "texto", False), ("vereda", "Vereda", "texto", False)]
_KILOS = [("sacos", "Sacos", "entero", True), ("kg_brutos", "Kg brutos", "numero", True),
          ("destare", "Destare (kg)", "numero", True), ("kg_netos", "Kg netos", "numero", True)]
BASE = "referencias_cooperativa.precio_base_factor_94"
_POR = (("por_carga", "carga"), ("por_arroba", "arroba"), ("por_kg", "kg"))
SECCIONES = {
    MOJADO: [
        ("Datos del recibo", _DATOS),
        ("Kilos", [*_KILOS, ("kg_pergamino_equivalente", "Kg pergamino equivalente", "numero", True)]),
        ("Calidad", [("analisis_calidad.almendra_sana", "Almendra sana (%)", "porcentaje", True),
                     ("analisis_calidad.pasilla", "Pasilla (%)", "porcentaje", True),
                     ("analisis_calidad.broca", "Broca (%)", "porcentaje", True),
                     ("analisis_calidad.broca_compensada", "Broca compensada (%)", "porcentaje", False),
                     ("factor_rendimiento", "Factor de rendimiento", "numero", True)]),
        ("Precios", [(f"{BASE}.por_carga", "Precio base factor 94, por carga ($)", "numero", True),
                     ("precios.por_carga", "Precio por carga ($)", "numero", False),
                     ("precios.por_arroba", "Precio por arroba ($)", "numero", False),
                     ("precios.por_kg", "Precio por kg ($)", "numero", False),
                     ("precios.por_arroba_equivalente", "Precio por arroba, equivalente ($)", "numero", False),
                     ("bonificaciones.calidad", "Bonificación por calidad, por arroba ($)", "con_signo", False),
                     ("bonificaciones.cafe_especial", "Bonificación café especial, por arroba ($)", "con_signo", False),
                     ("valor_total", "Valor total ($)", "numero", True)]),
        ("Referencias de la Cooperativa", [
            *((f"{BASE}.{c}", f"Precio base, por {r} ($)", "numero", False) for c, r in _POR[1:]),
            *((f"referencias_cooperativa.descuento_secado.{c}", f"Descuento de secado, por {r} ($)", "con_signo", False)
              for c, r in _POR),
            *((f"referencias_cooperativa.bonificacion_cafe_especial.{c}", f"Bonificación especial, por {r} ($)", "con_signo", False)
              for c, r in _POR),
            *((f"referencias_cooperativa.{c}", r, "texto", False) for c, r in (
                ("programa", "Programa"), ("futuro", "Futuro"), ("futurito", "Futurito"),
                ("consignacion", "Consignación"), ("anticipo_cafe", "Anticipo soportado con café")))]),
    ],
    PASILLA: [
        ("Datos del recibo", [*_DATOS, ("referencias_cooperativa.programa", "Programa", "texto", False)]),
        ("Kilos", _KILOS),
        ("Calidad", [("puntos", "Puntos", "numero", True), ("humedad", "Humedad (%)", "porcentaje", False)]),
        ("Precios", [("precios.valor_punto_arroba", "Valor del punto, por arroba ($)", "numero", False),
                     ("precios.por_arroba_equivalente", "Precio final pagado, por arroba ($)", "numero", False),
                     ("precios.por_arroba", "Precio de compra, por arroba ($)", "numero", False),
                     ("precios.por_kg", "Precio de compra, por kg ($)", "numero", False),
                     ("valor_total", "Valor total ($)", "numero", True)]),
    ],
    PAGO: [
        ("Datos del comprobante", [
            ("fecha", "Fecha del pago", "fecha", True), ("numero_comprobante", "Número del comprobante", "texto", True),
            ("consecutivo", "Consecutivo", "texto", False), ("caficultor_documento", "Documento del caficultor", "texto", True),
            ("caficultor_nombre", "Nombre del caficultor", "texto", False), ("forma_pago", "Forma de pago", "opcion", True)]),
        ("Totales", [("valor_bruto", "Valor bruto ($)", "numero", True),
                     ("total_descuentos", "Total descuentos ($)", "numero", True),
                     ("valor_neto_pagado", "Valor neto pagado ($)", "numero", True)]),
    ],
}

CSS = """<style>
[class*="st-key-rc_dudoso_"] {border: 2px solid #D9822B; border-radius: .6rem; padding: .6rem .7rem; background: #FFFFFF;}
[class*="st-key-rc_dudoso_"] img {border-radius: .25rem;}
</style>"""


# ── Lo que se guarda en la sesión ──────────────────────────────────────────────
# rc_borrador_<tipo>: {"n", "lectura" (respuesta de la API), "foto" (bytes), "campos", "guardado", "filas_descuento"...}
# Las claves de los campos llevan "n", que cambia en cada lectura: así un recibo nuevo no hereda lo digitado en otro.
# Una corrección usa otro borrador igual, rc_borrador_corregir, con "corrige": True.

def borrador(tipo: str) -> dict | None:
    return st.session_state.get(f"rc_borrador_{tipo}")


def clave_de(tipo: str, campo: str) -> str:
    return f"rc_{tipo}_{borrador(tipo)['n']}_{campo}"


def valor_de(tipo: str, campo: str):
    """Lo que hay en pantalla; antes de dibujar el campo, lo que leyó la máquina."""
    leido = borrador(tipo)["campos"].get(campo, {}).get("valor")
    return st.session_state.get(clave_de(tipo, campo), leido)


def tocado(tipo: str, *campos: str) -> None:
    """Si algo cambia, la confirmación que había ya no vale."""
    st.session_state[clave_de(tipo, "confirmado")] = False
    if borrador(tipo).get("corrige"):
        st.session_state[clave_de(tipo, "acepta_diferencia")] = False
    borrador(tipo)["tocados"].update(campos)


# ── Leer ───────────────────────────────────────────────────────────────────────

def _leer(por_leer: dict[str, str]) -> None:
    errores = {}
    with st.status("Leyendo los recibos…", expanded=True) as estado:
        for i, (tipo, ruta) in enumerate(por_leer.items(), 1):
            st.write(f"{i} de {len(por_leer)}: {DOCUMENTOS[tipo]}")
            try:
                r = api.leer_recibo(ruta, tipo)
            except api.ErrorApi as e:
                errores[tipo] = e.detalle
                continue
            n = st.session_state["rc_lecturas"] = st.session_state.get("rc_lecturas", 0) + 1
            archivo = st.session_state.get(f"rc_{tipo}_archivo_{st.session_state[f'rc_{tipo}_n']}")
            st.session_state[f"rc_borrador_{tipo}"] = {
                "n": n, "lectura": r, "foto": archivo.getvalue() if archivo else None, "tocados": set(), "guardado": None,
                "campos": {c["campo"]: c for c in r["campos"]},
                "descuentos": sum(c["campo"].endswith("].valor") for c in r["campos"] if c["campo"].startswith("descuentos["))}
        estado.update(label="Lectura terminada", state="error" if errores else "complete", expanded=False)
    st.session_state["rc_errores"] = errores
    st.rerun()


# ── Campos ─────────────────────────────────────────────────────────────────────

def ver_recorte(c: dict) -> None:
    if c.get("recorte"):
        st.image(base64.b64decode(c["recorte"]))


def _por_que(c: dict) -> str:
    """Por qué hay que revisar este campo, en una línea."""
    if c["motivo"]:
        return c["motivo"]
    if c["estado"] == "leido" and c["confianza"] is not None:
        return f"Lectura dudosa ({ui.numero(100 * c['confianza'])} % de confianza)"
    return "No se pudo leer"


def _dibujar(tipo: str, campo: str, rotulo: str, clase: str) -> None:
    clave, c = clave_de(tipo, campo), borrador(tipo)["campos"].get(campo)
    if clave not in st.session_state:                    # primera vez, o al volver de otra pantalla
        valor = c["valor"] if c else None
        if clase == "fecha":
            valor = date.fromisoformat(valor) if valor else None
        elif clase == "texto":
            valor = valor or ""
        elif clase == "entero":
            valor = int(valor) if valor is not None else None
        elif clase != "opcion":
            valor = float(valor) if valor is not None else None
        st.session_state[clave] = valor
    comun = {"key": clave, "on_change": tocado, "args": (tipo, campo), "disabled": borrador(tipo)["guardado"] is not None}
    if clase == "texto":
        st.text_input(rotulo, **comun)
    elif clase == "fecha":
        st.date_input(rotulo, max_value=max(ui.hoy(), st.session_state[clave] or ui.hoy()), format="DD/MM/YYYY", **comun)
    elif clase == "opcion":
        st.selectbox(rotulo, FORMAS_PAGO, accept_new_options=True, placeholder="Elige o escribe otra", **comun)
    elif clase == "entero":
        st.number_input(rotulo, min_value=0, step=1, **comun)
    else:
        # Una lectura negativa donde no puede haberla se muestra tal cual (la API la rechaza), no tumba la pantalla.
        limites = {"con_signo": {}, "porcentaje": {"min_value": 0.0, "max_value": 100.0}}.get(
            clase, {"min_value": min(0.0, st.session_state[clave] or 0.0)})
        st.number_input(rotulo, step=1.0, format="%.2f", **limites, **comun)


def _campo(tipo: str, campo: str, rotulo: str, clase: str, obligatorio: bool = False) -> None:
    b = borrador(tipo)
    c = b["campos"].get(campo)
    if b.get("corrige"):                                    # ya está guardado: se marca lo que la persona cambie
        _dibujar(tipo, campo, rotulo, clase)
        if limpio(valor_de(tipo, campo)) != (c and c["valor"]):
            st.markdown(f":blue[Antes: {como_texto(rotulo, clase, c and c['valor'])}]")
        return
    # Lo que se escribe siempre a mano y no es obligatorio (finca, vereda) no es una duda.
    a_mano = c and c["estado"] == "a_mano" and not c.get("recorte") and not obligatorio
    if not c or not c["dudoso"] or a_mano or b["guardado"]:
        _dibujar(tipo, campo, rotulo, clase)
        if a_mano and c["motivo"] and not b["guardado"]:
            st.caption(c["motivo"])
        elif c and c["estado"] == "normalizado" and campo not in b["tocados"] and not b["guardado"]:
            st.markdown(f":blue[:material/checklist: {c['motivo']}]")
            ver_recorte(c)
        return
    with st.container(key=f"rc_dudoso_{tipo}_{campo.replace('.', '_').replace('[', '_').replace(']', '')}"):
        _dibujar(tipo, campo, rotulo, clase)
        icono, color = (":material/check:", "green") if campo in b["tocados"] else (":material/visibility:", "orange")
        st.markdown(f":{color}[{icono} {'Corregido por ti' if campo in b['tocados'] else 'Revisa: ' + _por_que(c)}]")
        ver_recorte(c)


def seccion(tipo: str, titulo: str, campos: list[tuple]) -> None:
    st.markdown(f"**{titulo}**")
    for i in range(0, len(campos), 3):
        for columna, (campo, rotulo, clase, obligatorio) in zip(st.columns(3), campos[i:i + 3]):
            with columna:
                _campo(tipo, campo, rotulo, clase, obligatorio)


# ── Pago: descuentos y pedidos ─────────────────────────────────────────────────

def editar_descuentos(tipo: str = PAGO) -> list[dict]:
    """Una fila por descuento. Al leer un pago con uno solo, su valor es el bruto menos el neto mientras no lo cambien;
    al corregir no: el valor guardado solo cambia si la persona lo cambia."""
    b = borrador(tipo)
    st.markdown("**Descuentos**")
    unico = "descuentos[0].valor"
    if b["descuentos"] == 1 and unico not in b["tocados"] and not b["guardado"] and unico in b["campos"] and not b.get("corrige"):
        bruto, neto = valor_de(tipo, "valor_bruto"), valor_de(tipo, "valor_neto_pagado")
        resta = round(bruto - neto, 2) if bruto is not None and neto is not None and bruto >= neto else None
        st.session_state[clave_de(tipo, unico)] = resta
        b["campos"][unico] |= {"estado": "derivado" if resta is not None else "a_mano", "recorte": None, "motivo": (
            f"Calculado, no leído: {ui.numero(bruto)} − {ui.numero(neto)}" if resta is not None
            else "Se calcula con el bruto y el neto: complétalos")}
    filas = []
    for i in range(b["descuentos"]):
        x, y = st.columns([2, 1])
        with x:
            _campo(tipo, f"descuentos[{i}].concepto", "Concepto", "texto", True)
        with y:
            _campo(tipo, f"descuentos[{i}].valor", "Valor ($)", "numero", True)
        filas.append({"concepto": valor_de(tipo, f"descuentos[{i}].concepto") or None, "valor": valor_de(tipo, f"descuentos[{i}].valor")})
    if not b["guardado"]:
        x, y, _ = st.columns([1, 1, 2])
        if x.button("Agregar descuento", icon=":material/add:", key=f"rc_mas_descuento_{tipo}"):
            b["descuentos"] += 1
            tocado(tipo)
            st.rerun()
        if b["descuentos"] and y.button("Quitar el último", icon=":material/remove:", key=f"rc_menos_descuento_{tipo}"):
            b["descuentos"] -= 1
            tocado(tipo)
            st.rerun()
    return filas


def _nombre_venta(p: dict) -> str:
    producto = {"mojado": "mojado", "pasilla": "pasilla", "pergamino": "pergamino"}.get(p["tipo_producto"], "café")
    donde = "de esta tanda" if p["de_esta_tanda"] else (f"del {ui.fecha_corta(ui.a_fecha(p['fecha']))}" if p["fecha"] else "")
    return f"{p['numero_pedido']} · {producto} {donde} · {ui.pesos(p['valor'])}"


def _pedidos(deduccion: dict) -> list[dict]:
    """Los pedidos que paga: los que dedujo la API, o los que la persona escoja del papel. Devuelve los escogidos
    a mano (vacío: valen los deducidos)."""
    b = borrador(PAGO)
    st.markdown("**Pedidos que paga**")
    if b["guardado"]:
        ui.tabla(tabla_pedidos(b["guardado"]["pedidos"]), dinero=["Valor"])
        return []
    unica = deduccion["resultado"] == "unica"
    if unica:
        a_mano = st.toggle("Escoger los pedidos a mano", key=clave_de(PAGO, "a_mano"), on_change=tocado, args=(PAGO,))
        if not a_mano:
            ui.tabla(tabla_pedidos(deduccion["pedidos"]), dinero=["Valor"])
            st.caption(f":material/calculate: Deducidos, no leídos. {deduccion['detalle']}. Compáralos con el papel:")
            ver_recorte(b["campos"].get("pedidos", {}))
            return []
    else:
        st.warning(deduccion["detalle"], icon=":material/visibility:")
    ver_recorte(b["campos"].get("pedidos", {}))
    return escoger_pedidos(PAGO, deduccion["por_pagar"])


def escoger_pedidos(tipo: str, por_pagar: list[dict], antes: list[dict] = ()) -> list[dict]:
    """Los pedidos a mano: marcados en la lista de ventas sin pagar, o escritos. `antes`: los que ya tenía el pago que
    se corrige; salen marcados, o escritos si su venta no está en la lista."""
    b = borrador(tipo)
    por_numero = {p["numero_pedido"]: p for p in por_pagar}
    escogidos, marcados = [], clave_de(tipo, "escogidos")
    if por_numero:
        if antes and marcados not in st.session_state:
            st.session_state[marcados] = [p["numero_pedido"] for p in antes if p["numero_pedido"] in por_numero]
        escogidos = st.multiselect("Ventas sin pagar de este caficultor", list(por_numero), key=marcados,
                                   format_func=lambda n: _nombre_venta(por_numero[n]), on_change=tocado, args=(tipo,),
                                   placeholder="Marca las que están en el papel")
    filas = [{"numero_pedido": n, "valor": por_numero[n]["valor"]} for n in escogidos]
    fuera = [p for p in antes if p["numero_pedido"] not in por_numero]
    b.setdefault("otros", len(fuera) if antes else 0 if por_numero else (b["campos"].get("pedidos", {}).get("filas") or 1))
    for i in range(b["otros"]):
        for dato, clave in (("numero_pedido", clave_de(tipo, f"otro_{i}_numero")), ("valor", clave_de(tipo, f"otro_{i}_valor"))):
            if i < len(fuera) and clave not in st.session_state:
                st.session_state[clave] = fuera[i][dato]
        x, y = st.columns([2, 1])
        x.text_input("Número de pedido", key=clave_de(tipo, f"otro_{i}_numero"), on_change=tocado, args=(tipo,))
        y.number_input("Valor en el comprobante ($)", min_value=0.0, step=1.0, value=None, format="%.2f",
                       key=clave_de(tipo, f"otro_{i}_valor"), on_change=tocado, args=(tipo,))
        numero, valor = valor_de(tipo, f"otro_{i}_numero"), valor_de(tipo, f"otro_{i}_valor")
        if numero or valor:
            filas.append({"numero_pedido": numero or None, "valor": valor})
    if st.button("Agregar un pedido que no está en la lista" if por_numero else "Agregar pedido", icon=":material/add:",
                 key=f"rc_mas_pedido_{tipo}"):
        b["otros"] += 1
        tocado(tipo)
        st.rerun()
    return filas


def tabla_pedidos(pedidos: list[dict]) -> pd.DataFrame:
    return pd.DataFrame([{"Pedido": p["numero_pedido"], "Valor": p["valor"]} for p in pedidos])


# ── Lo que se manda a la API ───────────────────────────────────────────────────

def valores_de(tipo: str, secciones: list[tuple] | None = None) -> dict:
    """Todos los campos del formulario, con los nombres de la API. Vacío es None, nunca 0."""
    valores = {}
    for _, campos in secciones or SECCIONES[tipo]:
        for campo, *_ in campos:
            valores[campo] = limpio(valor_de(tipo, campo))
    return valores


def limpio(v):
    """Como va a la API: sin espacios sobrantes, vacío es None y las fechas en texto."""
    if isinstance(v, str):
        return v.strip() or None
    return v.isoformat() if isinstance(v, date) else v


def como_texto(rotulo: str, clase: str, v) -> str:
    """Un dato para leerlo: $ 585.207, 143,5, 14 nov 2026. Con los decimales que tenga."""
    if v is None:
        return "vacío"
    if clase == "fecha":
        return ui.fecha_corta(ui.a_fecha(v))
    if isinstance(v, str):
        return v
    cifra = ui.numero(abs(v), next(d for d in range(4) if d == 3 or round(v, d) == round(v, 3)))
    return f"{'-' if v < 0 else ''}{'$ ' if rotulo.endswith('($)') else ''}{cifra}"


def para_cruzar(tipo: str, valores: dict, **pago) -> dict:
    return {"tipo": tipo, "valores": valores, **pago}


def _anidar(valores: dict) -> dict:
    """{"precios.por_kg": 1} -> {"precios": {"por_kg": 1}}, sin los vacíos."""
    doc: dict = {}
    for campo, v in valores.items():
        if v is None:
            continue
        *grupos, ultimo = campo.split(".")
        lugar = doc
        for g in grupos:
            lugar = lugar.setdefault(g, {})
        lugar[ultimo] = v
    return doc


def _venta(tipo: str, valores: dict) -> dict:
    doc = _anidar(valores)
    bonos = doc.pop("bonificaciones", {})
    if bonos:
        conceptos = borrador(tipo)["campos"]
        doc["bonificaciones"] = [{"concepto": conceptos[f"bonificaciones.{k}"]["concepto"], "valor": v} for k, v in bonos.items()]
    if tipo == MOJADO:
        doc["precio_base"] = valores[f"{BASE}.por_carga"]      # el mismo que imprime el recibo, por carga
    return {**doc, "tipo_producto": tipo.removeprefix("compraventa_"), "foto_ruta": borrador(tipo)["lectura"]["foto_ruta"]}


def _faltantes(tipo: str, valores: dict) -> list[str]:
    return [rotulo.removesuffix(" ($)") for _, campos in SECCIONES[tipo] for campo, rotulo, _, obligatorio in campos
            if obligatorio and valores[campo] is None]


# ── Un documento en pantalla ───────────────────────────────────────────────────

def _encabezado(tipo: str) -> None:
    b = borrador(tipo)
    guardado = b["guardado"]
    st.subheader(f"{DOCUMENTOS[tipo]} {':green-badge[:material/check: Guardado]' if guardado else ':orange-badge[Sin guardar]'}")
    if guardado:
        st.caption(_exito_pago(guardado) if tipo == PAGO else _exito_venta(guardado))
    elif b["lectura"]["aviso_codigo"]:
        st.warning(b["lectura"]["aviso_codigo"], icon=":material/warning:")


def _foto(tipo: str) -> None:
    if foto := borrador(tipo)["foto"]:
        st.image(foto, width="stretch" if tipo == PAGO else 560)


def mostrar_cuentas(validaciones: list[dict]) -> None:
    """Las que no cuadran van a la vista; el resto, plegado."""
    for v in validaciones:
        if v["alerta"]:
            st.warning(_aviso(v), icon=":material/warning:")
    iconos = {"cuadra": ":green[:material/check_circle:]", "sin_datos": ":gray[:material/help:]"}
    with st.expander(f"Cuentas comprobadas ({sum(v['resultado'] == 'cuadra' for v in validaciones)} de {len(validaciones)} cuadran)"):
        for v in validaciones:
            st.markdown(f"{iconos.get(v['resultado'], ':orange[:material/warning:]')} {_aviso(v)}")


def _aviso(v: dict) -> str:
    """El resultado primero («No cuadra: …»), para que no se pueda leer al revés; al final, de qué cuenta es."""
    resultado, dos_puntos, resto = v["detalle"].partition(":")
    return f"**{resultado}{dos_puntos}**{resto} *({NOMBRES.get(v['regla'], v['regla'])})*"


NOMBRES = {
    "kilos_netos": "Kilos netos", "destare_sacos": "Destare", "valor_total": "Valor total", "precio_arroba": "Precio por arroba",
    "precio_carga": "Precio por carga", "valor_equivalente": "Valor por el equivalente", "bonificacion_calidad": "Bonificación por calidad",
    "base_arroba": "Precio base por arroba", "base_carga": "Precio base por carga", "secado_arroba": "Secado por arroba",
    "secado_carga": "Secado por carga", "precio_puntos": "Precio por los puntos", "precio_final": "Precio final",
    "pago_neto": "Neto pagado", "pago_bruto": "Suma de los pedidos", "suma_descuentos": "Suma de los descuentos",
    "pedido_registrado": "Pedido", "pedido_caficultor": "Caficultor", "pedido_valor": "Valor del pedido",
    "pedidos_en_papel": "Pedidos en el papel", "pedido_fijo": "Número de pedido", "venta_pago": "Valor que pagaron",
    "pedidos_guardados": "Pedidos que paga",
}


def _confirmar(tipo: str, faltan: list[str], ruta: str, armar, exito) -> None:
    """Casilla de confirmación y botón. Sin confirmar no se puede guardar, y cualquier cambio la quita."""
    b = borrador(tipo)
    if faltan:
        st.info("Falta escribir: " + ", ".join(faltan) + ".", icon=":material/edit:")
    listo = st.checkbox("Revisé este documento contra el papel y está bien", key=clave_de(tipo, "confirmado"), disabled=bool(faltan))
    puede = listo and not faltan        # se revisa otra vez al guardar: un clic puede llegar junto con un cambio
    if st.button(f"Guardar {DOCUMENTOS[tipo].lower()}", type="primary", icon=":material/save:", key=f"rc_guardar_{tipo}",
                 disabled=not puede, help=None if puede else "Primero confirma que lo revisaste") and puede:
        def guardar():
            r = api.post(f"{ruta}?lectura={b['lectura']['lectura']}", armar())
            b["guardado"] = r
            ui.foto_nueva(f"rc_{tipo}")
            return r
        ui.enviar(guardar, exito=exito)


def _exito_venta(r: dict) -> str:
    pago = f". Ya está en el pago {r['pago']['numero_comprobante']}" if r["pago"] else ""
    return f"Registro guardado: venta de {r['tipo_producto']} por {ui.pesos(r['valor_total'])}{pago}"


def _exito_pago(r: dict) -> str:
    return f"Registro guardado: pago de la Cooperativa por {ui.pesos(r['valor_neto_pagado'])}"


# ── La pestaña ─────────────────────────────────────────────────────────────────

def pestana() -> None:
    st.html(CSS)
    st.caption("Sube las fotos y la app llena los formularios. Nada se guarda hasta que revises y confirmes cada documento. "
               "Puedes subir solo la venta y dejar el pago para otro día.")
    rutas = {}
    for columna, tipo in zip(st.columns(3), DOCUMENTOS):
        with columna:
            rutas[tipo] = ui.foto(f"rc_{tipo}", DOCUMENTOS[tipo])
    por_leer = {t: r for t, r in rutas.items() if r and not (borrador(t) and borrador(t)["lectura"]["foto_ruta"] == r)}
    rotulo = {1: f"Leer {DOCUMENTOS[next(iter(por_leer))].lower()}" if por_leer else "", 2: "Leer los dos"}.get(len(por_leer), "Leer los tres")
    if st.button(rotulo, type="primary", icon=":material/document_scanner:", disabled=not por_leer, key="rc_leer",
                 help="Tarda unos 10 segundos por foto" if por_leer else "Sube una foto nueva para leerla"):
        _leer(por_leer)
    for tipo, detalle in st.session_state.get("rc_errores", {}).items():
        st.error(f"**{DOCUMENTOS[tipo]}:** {detalle}", icon=":material/error:")

    leidos = [t for t in DOCUMENTOS if borrador(t)]
    if leidos:
        _documentos(leidos)


def cruzar(documentos: dict[str, dict]) -> dict | None:
    """Las cuentas de lo que está en pantalla. Sin ellas no se muestran los botones de guardar."""
    try:
        return api.post("/ocr/cruce", {"documentos": list(documentos.values())})
    except api.ErrorApi as e:
        st.error(e.detalle, icon=":material/error:")
        return None


def _documentos(leidos: list[str]) -> None:
    documentos, cuentas, pies = {}, {}, {}
    for tipo in leidos:
        with st.container(border=True):
            _encabezado(tipo)
            with st.expander("Ver lo que se guardó") if borrador(tipo)["guardado"] else st.container():
                _foto(tipo)
                for titulo, campos in SECCIONES[tipo]:
                    seccion(tipo, titulo, campos)
                extra = {}
                if tipo == PAGO:
                    extra = {"descuentos": editar_descuentos(),
                             "filas_pedidos": borrador(PAGO)["campos"].get("pedidos", {}).get("filas")}
                    lugar_pedidos = st.container()
            documentos[tipo] = para_cruzar(tipo, valores_de(tipo), **extra)
            cuentas[tipo], pies[tipo] = st.container(), st.container()

    cruce = cruzar(documentos)
    if cruce is None:
        return
    pedidos = []
    if PAGO in leidos:
        with lugar_pedidos:
            escogidos = _pedidos(cruce["deduccion"])
        pedidos = escogidos or cruce["deduccion"]["pedidos"]
        if escogidos:                                   # con los pedidos a mano, se vuelve a comprobar
            documentos[PAGO]["pedidos"] = escogidos
            cruce = cruzar(documentos)
            if cruce is None:
                return

    for tipo, resultado in zip(leidos, cruce["documentos"]):
        b, valores = borrador(tipo), valores_de(tipo)
        if b["guardado"]:
            continue
        with cuentas[tipo]:
            mostrar_cuentas(resultado["validaciones"])
        with pies[tipo]:
            faltan = _faltantes(tipo, valores)
            if tipo != PAGO:
                _confirmar(tipo, faltan, "/ventas-cafe", lambda t=tipo, v=valores: _venta(t, v), _exito_venta)
                continue
            descuentos = documentos[PAGO]["descuentos"]
            if any(d["concepto"] is None or d["valor"] is None for d in descuentos):
                faltan.append("el concepto y el valor de cada descuento")
            if not pedidos or any(p["numero_pedido"] is None or p["valor"] is None for p in pedidos):
                faltan.append("los pedidos que paga")
            _confirmar(PAGO, faltan, "/pagos-cooperativa", lambda v=valores: {
                **_anidar(v), "descuentos": descuentos, "foto_ruta": borrador(PAGO)["lectura"]["foto_ruta"],
                "pedidos": [{"numero_pedido": p["numero_pedido"], "valor": p["valor"]} for p in pedidos]}, _exito_pago)
    if st.button("Empezar con otros recibos", icon=":material/restart_alt:", key="rc_otros",
                 help="Quita los formularios de la pantalla. Lo que no hayas guardado se pierde"):
        for tipo in DOCUMENTOS:
            st.session_state.pop(f"rc_borrador_{tipo}", None)
            ui.foto_nueva(f"rc_{tipo}")
        st.session_state.pop("rc_errores", None)
        st.rerun()
