"""Corregir una venta de café o un pago de la Cooperativa ya guardados: el formulario de front/recibos.py con los datos
guardados y la foto a la vista. Se manda a la API solo lo que cambió; ella vuelve a validar todo y deja cada campo en la
auditoría."""

from copy import deepcopy

import pandas as pd
import streamlit as st

import anular
import api
import fotos
import recibos
import ui
from recibos import BASE, MOJADO, PAGO, PASILLA, SECCIONES, como_texto, valor_de

AQUI = "corregir"           # su borrador en la sesión: rc_borrador_corregir
PRODUCTOS = {"pergamino": "Pergamino", "mojado": "Mojado", "pasilla": "Pasilla"}
RUTAS = {"venta": "/ventas-cafe", "pago": "/pagos-cooperativa"}
BONIFICACIONES = {"bonificaciones.calidad": "Calidad (por arroba)", "bonificaciones.cafe_especial": "Café especial (por arroba)"}
BASE_CARGA = f"{BASE}.por_carga"
PRECIO_BASE = ("precio_base", "Precio base ($)", "numero", True)

# Todos los campos de cada documento: {campo: (campo, rótulo, clase, obligatorio)}
CAMPOS = {
    "venta": {c[0]: c for t in (MOJADO, PASILLA) for _, campos in SECCIONES[t] for c in campos} | {"precio_base": PRECIO_BASE},
    "pago": {c[0]: c for _, campos in SECCIONES[PAGO] for c in campos},
}
# Lo que la API exige según el producto: se pide aunque el registro no lo tuviera (al cambiar de pasilla a mojado).
SEGUN_PRODUCTO = {"kg_pergamino_equivalente", "analisis_calidad.almendra_sana", "analisis_calidad.pasilla",
                  "analisis_calidad.broca", "factor_rendimiento", "precio_base", BASE_CARGA}


# ── Abrir ──────────────────────────────────────────────────────────────────────

def abrir(que: str, id_: str) -> None:
    """Trae el registro como está guardado en este momento, y su foto."""
    try:
        doc = api.get(f"{RUTAS[que]}/{id_}")
    except api.ErrorApi as e:
        st.error(e.detalle, icon=":material/error:")
        return
    foto = fotos.traer(doc["foto_ruta"])        # sin ella también se puede corregir, pero se dice
    n = st.session_state["rc_lecturas"] = st.session_state.get("rc_lecturas", 0) + 1
    antes = _plano(que, doc)
    datos = dict(antes)
    for i, d in enumerate(doc["descuentos"]):
        datos |= {f"descuentos[{i}].concepto": d["concepto"], f"descuentos[{i}].valor": d["valor"]}
    st.session_state[f"rc_borrador_{AQUI}"] = {
        "n": n, "corrige": True, "que": que, "doc": doc, "antes": antes, "foto": foto, "guardado": None, "tocados": set(),
        "campos": {c: {"valor": v} for c, v in datos.items()}, "descuentos": len(doc["descuentos"]), "corregido": None}
    ui.foto_nueva("rc_corregir")


def _cerrar() -> None:
    st.session_state.pop(f"rc_borrador_{AQUI}", None)


def _plano(que: str, doc: dict) -> dict:
    """El documento de la API con los nombres del formulario: {"precios.por_kg": 1, ...}."""
    plano = {}
    for campo in CAMPOS[que]:
        if campo in BONIFICACIONES:
            v = next((b["valor"] for b in doc.get("bonificaciones") or [] if b["concepto"] == BONIFICACIONES[campo]), None)
        else:
            v = doc
            for parte in campo.split("."):
                v = (v or {}).get(parte)
        plano[campo] = v
    if que == "venta":
        plano["tipo_producto"] = doc["tipo_producto"]
    return plano


# ── Lo que hay en pantalla ─────────────────────────────────────────────────────

def _secciones(b: dict) -> list[tuple]:
    """Las del recibo según el producto. El precio base va aparte cuando no es el mismo del precio de referencia, y lo
    que esté guardado y ese recibo no traiga (como el factor en una pasilla) también se muestra."""
    if b["que"] == "pago":
        return SECCIONES[PAGO]
    producto, antes = valor_de(AQUI, "tipo_producto"), b["antes"]
    secciones = SECCIONES[PASILLA if producto == "pasilla" else MOJADO]
    if producto != "pasilla" and not _un_solo_precio_base(b):
        secciones = [(t, [PRECIO_BASE, *((*c[:3], False) if c[0] == BASE_CARGA else c for c in campos)] if t == "Precios" else campos)
                     for t, campos in secciones]
    if producto == b["doc"]["tipo_producto"]:
        a_la_vista = {c[0] for _, campos in secciones for c in campos}
        if producto != "pasilla" and _un_solo_precio_base(b):
            a_la_vista.add("precio_base")
        otros = [c for nombre, c in CAMPOS["venta"].items() if antes[nombre] is not None and nombre not in a_la_vista]
        if otros:
            secciones = [*secciones, ("Otros datos guardados", otros)]
    return secciones


def _un_solo_precio_base(b: dict) -> bool:
    """En los recibos leídos de la foto, `precio_base` es el precio de referencia por carga: un solo campo."""
    return b["antes"]["precio_base"] == b["antes"][BASE_CARGA]


def _ahora(b: dict, secciones: list[tuple]) -> dict:
    valores = recibos.valores_de(AQUI, secciones)
    if b["que"] == "venta":
        valores["tipo_producto"] = valor_de(AQUI, "tipo_producto")
        if BASE_CARGA in valores and _un_solo_precio_base(b):
            valores["precio_base"] = valores[BASE_CARGA]
    # Al cambiar de producto, lo que el recibo nuevo no trae se quita; queda a la vista en «Qué cambia».
    return {**{c: None for c in b["antes"]}, **valores}


def _faltan(b: dict, secciones: list[tuple], ahora: dict) -> list[str]:
    """Lo obligatorio que quedó vacío. Lo que ya venía vacío en el registro no se exige."""
    return [rotulo.removesuffix(" ($)") for _, campos in secciones for campo, rotulo, _, obligatorio in campos
            if obligatorio and ahora[campo] is None and (b["antes"][campo] is not None or campo in SEGUN_PRODUCTO)]


def _filas(filas: list[dict], nombre: str) -> str:
    return "; ".join(f"{f[nombre] or '?'}: {como_texto('($)', '', f['valor'])}" for f in filas) or "ninguno"


def _diferencias(que: str, antes: dict, ahora: dict) -> pd.DataFrame:
    """Campo por campo: valor anterior y valor nuevo."""
    filas = []
    for campo, nuevo in ahora.items():
        viejo = antes.get(campo)
        if viejo == nuevo:
            continue
        if campo in ("descuentos", "pedidos"):
            nombre = "concepto" if campo == "descuentos" else "numero_pedido"
            filas.append((campo.capitalize(), _filas(viejo, nombre), _filas(nuevo, nombre)))
            continue
        _, rotulo, clase, _ = CAMPOS[que].get(campo) or (campo, OTROS_ROTULOS[campo], "texto", False)
        if campo == "tipo_producto":
            viejo, nuevo = PRODUCTOS[viejo], PRODUCTOS[nuevo]
        filas.append((rotulo.removesuffix(" ($)"), como_texto(rotulo, clase, viejo), como_texto(rotulo, clase, nuevo)))
    return pd.DataFrame(filas, columns=["Campo", "Antes", "Después"]).set_index("Campo")


OTROS_ROTULOS = {"tipo_producto": "Producto", "foto_ruta": "Foto", "discrepancia_kg": "Diferencia de kilos del papel"}


def _listas(doc: dict) -> dict:
    """Lo que no es un campo suelto del formulario."""
    return {"descuentos": doc["descuentos"], "foto_ruta": doc["foto_ruta"],
            **({"pedidos": _en_orden(doc["pedidos"])} if "pedidos" in doc else {"discrepancia_kg": doc.get("discrepancia_kg")})}


def _en_orden(pedidos: list[dict]) -> list[dict]:
    return sorted(({"numero_pedido": p["numero_pedido"], "valor": p["valor"]} for p in pedidos), key=lambda p: p["numero_pedido"] or "")


def _para_la_api(b: dict, ahora: dict) -> dict:
    """Solo lo que cambió. Un grupo (precios, análisis) va completo, con lo guardado y lo corregido."""
    doc, datos = b["doc"], {}
    for campo, nuevo in ahora.items():
        if campo in BONIFICACIONES or nuevo == {**b["antes"], **_listas(doc)}.get(campo):
            continue
        grupo, *resto = campo.split(".")
        if not resto:
            datos[campo] = nuevo
            continue
        lugar = datos.setdefault(grupo, deepcopy(doc.get(grupo) or {}))
        for parte in resto[:-1]:
            lugar = lugar.setdefault(parte, {})
        lugar[resto[-1]] = nuevo
    if any(ahora.get(c) != b["antes"].get(c) for c in BONIFICACIONES):
        otras = [x for x in doc.get("bonificaciones") or [] if x["concepto"] not in BONIFICACIONES.values()]
        datos["bonificaciones"] = [*otras, *({"concepto": nombre, "valor": ahora[c]} for c, nombre in BONIFICACIONES.items()
                                             if ahora.get(c) is not None)]
    return {c: _sin_vacios(v) if isinstance(v, dict) else v or None if c == "bonificaciones" else v for c, v in datos.items()}


def _sin_vacios(grupo: dict) -> dict | None:
    limpio = {k: _sin_vacios(v) if isinstance(v, dict) else v for k, v in grupo.items()}
    return {k: v for k, v in limpio.items() if v is not None} or None


# ── La ventana ─────────────────────────────────────────────────────────────────

def ventana() -> None:
    """Va al final de la pantalla: abre la ventana mientras haya un registro en corrección."""
    if b := recibos.borrador(AQUI):
        titulo = f"Corregir pago {b['doc']['numero_comprobante']}" if b["que"] == "pago" else f"Corregir venta de café, pedido {b['doc']['numero_pedido']}"
        st.dialog(titulo, width="large", dismissible=False)(_contenido)()


def _contenido() -> None:
    b = recibos.borrador(AQUI)
    st.html(recibos.CSS)
    if b["corregido"]:
        _resultado(b)
        return
    ruta_foto = _foto(b)
    if b["que"] == "venta":
        clave = recibos.clave_de(AQUI, "tipo_producto")
        if clave not in st.session_state:
            st.session_state[clave] = b["doc"]["tipo_producto"]
        st.segmented_control("Producto", list(PRODUCTOS), format_func=PRODUCTOS.get, required=True, key=clave,
                             on_change=recibos.tocado, args=(AQUI,))
    secciones = _secciones(b)
    for titulo, campos in secciones:
        recibos.seccion(AQUI, titulo, campos)
    descuentos = recibos.editar_descuentos(AQUI)
    ahora = {**_ahora(b, secciones), "descuentos": descuentos, "foto_ruta": ruta_foto}

    tipo = PAGO if b["que"] == "pago" else PASILLA if ahora["tipo_producto"] == "pasilla" else MOJADO
    documento = recibos.para_cruzar(tipo, {c: v for c, v in ahora.items() if c in CAMPOS[b["que"]]}, corrige=b["doc"]["id"])
    if tipo == PAGO:
        documento["descuentos"] = descuentos
    cruce = recibos.cruzar({tipo: documento})
    if cruce and tipo == PAGO:
        ahora["pedidos"] = _en_orden(_pedidos(b, cruce["deduccion"], ahora["valor_bruto"]))
        cruce = recibos.cruzar({tipo: {**documento, "pedidos": ahora["pedidos"]}})
    if cruce:
        validaciones = cruce["documentos"][0]["validaciones"]
        recibos.mostrar_cuentas(validaciones)
        _guardar(b, ahora, validaciones, _faltan(b, secciones, ahora))
    if st.button("Cancelar", icon=":material/close:", key="rc_corregir_cancelar", help="Cierra sin cambiar nada"):
        _cerrar()
        st.rerun()


def _foto(b: dict) -> str:
    """La foto guardada, y la opción de cambiarla por otra. La anterior no se borra. Devuelve la ruta que vale."""
    fotos.mostrar(b["foto"], "stretch" if b["que"] == "pago" else 560)
    with st.expander("Cambiar la foto"):
        st.caption("Al corregir solo se aceptan fotos JPG o PNG. La anterior se conserva y se puede ver en Trazabilidad.")
        return ui.foto("rc_corregir", "Foto nueva del recibo", fotos.VISIBLES) or b["doc"]["foto_ruta"]


def _pedidos(b: dict, deduccion: dict, bruto: float | None) -> list[dict]:
    """Los pedidos que paga. Se quedan los guardados mientras no cambie el bruto; si cambia, valen los que da la
    deducción cuando es única. Siempre se pueden cambiar a mano."""
    st.markdown("**Pedidos que paga**")
    guardados = _en_orden(b["doc"]["pedidos"])
    if st.toggle("Cambiar los pedidos a mano", key=recibos.clave_de(AQUI, "a_mano"), on_change=recibos.tocado, args=(AQUI,)):
        return recibos.escoger_pedidos(AQUI, deduccion["por_pagar"], guardados)
    unica = deduccion["resultado"] == "unica"
    deducidos = _en_orden(deduccion["pedidos"])
    cambio = bruto != b["doc"]["valor_bruto"]
    pedidos = deducidos if unica and cambio else guardados
    ui.tabla(recibos.tabla_pedidos(pedidos), dinero=["Valor"])
    if not unica:
        st.warning(f"La deducción no da los pedidos: {deduccion['detalle']}. Por ahora siguen los guardados."
                   if cambio else f"Son los guardados. La deducción no los pudo comprobar: {deduccion['detalle']}.",
                   icon=":material/visibility:")
    elif cambio:
        st.caption(f":material/calculate: Deducidos otra vez con el bruto nuevo. {deduccion['detalle']}.")
    elif [p["numero_pedido"] for p in deducidos] == [p["numero_pedido"] for p in guardados]:
        st.caption(f":material/check: La deducción da los mismos pedidos. {deduccion['detalle']}.")
    else:
        st.warning(f"La deducción da otros pedidos ({', '.join(p['numero_pedido'] for p in deducidos)}). {deduccion['detalle']}. "
                   "Siguen los guardados: si el papel dice otra cosa, cámbialos a mano.", icon=":material/visibility:")
    return pedidos


def _guardar(b: dict, ahora: dict, validaciones: list[dict], faltan: list[str]) -> None:
    antes = {**b["antes"], **_listas(b["doc"])}
    cambios = _diferencias(b["que"], antes, ahora)
    st.markdown("**Qué cambia**")
    if cambios.empty:
        st.caption("Todavía no has cambiado nada.")
        return
    st.table(cambios)
    if any(d["concepto"] is None or d["valor"] is None for d in ahora["descuentos"]):
        faltan.append("el concepto y el valor de cada descuento")
    if b["que"] == "pago" and (not ahora["pedidos"] or any(p["numero_pedido"] is None or p["valor"] is None for p in ahora["pedidos"])):
        faltan.append("los pedidos que paga")
    if faltan:
        st.info("Falta escribir: " + ", ".join(faltan) + ".", icon=":material/edit:")
    fijo = next((v["detalle"] for v in validaciones if v["regla"] == "pedido_fijo"), None)
    if fijo:                        # el aviso ya salió arriba, con las cuentas
        faltan.append(fijo)
    descuadre = next((v for v in validaciones if v["regla"] == "venta_pago" and v["resultado"] == "no_cuadra"), None)
    descuadre = descuadre and any(ahora[c] != antes[c] for c in ("valor_total", "numero_pedido"))
    acepta = not descuadre or st.checkbox("La venta queda por un valor distinto al que pagó la Cooperativa. Lo revisé y es correcto",
                                          key=recibos.clave_de(AQUI, "acepta_diferencia"), disabled=bool(faltan))
    listo = st.checkbox("Revisé los cambios contra el papel y están bien", key=recibos.clave_de(AQUI, "confirmado"), disabled=bool(faltan))
    puede = listo and acepta and not faltan      # se revisa otra vez al guardar: un clic puede llegar junto con un cambio
    if st.button("Guardar corrección", type="primary", icon=":material/save:", key="rc_corregir_guardar", disabled=not puede,
                 help=None if puede else "Primero confirma que lo revisaste") and puede:
        ruta = f"{RUTAS[b['que']]}/{b['doc']['id']}" + ("?confirmar_diferencia=true" if descuadre else "")
        try:
            b["corregido"] = api.patch(ruta, _para_la_api(b, ahora))
        except api.ErrorApi as e:
            st.error(e.detalle, icon=":material/error:")
            return
        st.rerun()


def _resultado(b: dict) -> None:
    """Lo que quedó guardado, comparado con lo que había: sale de lo que devolvió la API, no de la pantalla."""
    doc = b["corregido"]
    st.success("Corrección guardada. Estos cambios quedaron en la auditoría.", icon=":material/check_circle:")
    st.table(_diferencias(b["que"], {**b["antes"], **_listas(b["doc"])}, {**_plano(b["que"], doc), **_listas(doc)}))
    if st.button("Cerrar", type="primary", key="rc_corregir_cerrar"):
        _cerrar()
        st.rerun()


# ── Las tablas ──────────────────────────────────────────────────────────────

def ultimos_pagos() -> None:
    st.subheader("Últimos 20 pagos de la Cooperativa")
    pagos = ui.leer(lambda: api.get("/pagos-cooperativa"))[:20]
    if not pagos:
        ui.sin_datos("Sin pagos de la Cooperativa registrados.")
        return
    ui.tabla_con_acciones([{
        "Fecha": ui.a_fecha(p["fecha"]), "Comprobante": p["numero_comprobante"],
        "Pedidos": ", ".join(x["numero_pedido"] for x in p["pedidos"]), "Bruto": p["valor_bruto"],
        "Descuentos": p["total_descuentos"], "Neto pagado": p["valor_neto_pagado"]} for p in pagos],
        formato={"Fecha": ui.fecha_corta, "Bruto": ui.pesos, "Descuentos": ui.pesos, "Neto pagado": ui.pesos},
        acciones=acciones("pago", pagos), clave="pagos")


def acciones(que: str, registros: list[dict]) -> list[tuple]:
    """Los botones de cada fila de ventas o de pagos."""
    return [("Corregir", ":material/edit:", lambda i: abrir(que, registros[i]["id"])),
            ("Anular", ":material/block:", lambda i: anular.abrir(que, registros[i]["id"]))]
