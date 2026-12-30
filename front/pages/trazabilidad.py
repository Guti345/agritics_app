"""Administrador: trazabilidad (auditoría de correcciones, recibos anulados y fotos reemplazadas) y Excel consolidado de
la semana."""

import pandas as pd
import streamlit as st

import api
import fotos
import ui

COLECCIONES = {None: "Todas", "labor_diaria": "Labor diaria", "lotes": "Lotes", "labores": "Labores",
               "trabajadores": "Trabajadores", "insumos": "Insumos", "venta_cafe": "Venta de café",
               "pagos_cooperativa": "Pagos de la Cooperativa",
               "venta_platano": "Venta de plátano", "compra_insumo": "Compra de insumos", "gasto": "Gastos",
               "movimiento_caja": "Caja", "cosecha_platano": "Cosecha de plátano", "lluvia": "Lluvia",
               "pool_semana": "Pool", "usuarios": "Usuarios"}

st.title("Trazabilidad y Excel")

# ── Excel consolidado ──
st.subheader("Excel consolidado")
e1, e2 = st.columns([1, 1], vertical_alignment="bottom")
semana = ui.elegir_semana(key="excel_semana", donde=e1)


ui.boton_excel(semana, donde=e2)
st.caption("Ingresos vs. egresos por semana del año hasta la semana elegida, con el detalle diario y la nómina de esa semana.")

# ── auditoría ──
st.subheader("Auditoría de correcciones")
f1, f2, f3 = st.columns(3)
coleccion = f1.selectbox("Registro", list(COLECCIONES), format_func=COLECCIONES.get, key="aud_coleccion")
usuario = f2.text_input("Usuario", key="aud_usuario", placeholder="Todos")
limite = f3.selectbox("Mostrar", [100, 300, 1000], format_func=lambda n: f"Últimas {n}", key="aud_limite")
filas = ui.leer(lambda: api.get("/auditoria", coleccion=coleccion, usuario=usuario.strip() or None, limite=limite))


def texto(v) -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "Sí" if v else "No"
    if isinstance(v, float):
        return ui.numero(v, 2).removesuffix(",00")
    return str(v)


if filas:
    st.dataframe(pd.DataFrame([{
        "Fecha": ui.fecha_hora(f["fecha"]), "Usuario": f["usuario"],
        "Registro": COLECCIONES.get(f["coleccion"], f["coleccion"]), "Campo": f["campo"],
        "Antes": texto(f["valor_anterior"]), "Después": texto(f["valor_nuevo"]),
        "Registro anulado": f"Anulado: {f['registro_anulado']}" if f["registro_anulado"] is not None else "", "Id": f["documento_id"],
    } for f in filas]), hide_index=True)
    st.caption(f"{len(filas)} correcciones, más recientes primero.")
else:
    ui.sin_datos("Sin correcciones registradas con esos filtros.")

# ── recibos de la Cooperativa anulados: no cuentan en ninguna parte, aquí se ven completos ──
FECHAS = {"Fecha": ui.fecha_corta, "Cuándo": ui.fecha_hora}


def ver_fotos(titulo: str, rutas: list[tuple[str, str]]) -> None:
    st.session_state["tz_fotos"] = {"titulo": titulo, "fotos": [(rotulo, fotos.traer(ruta)) for rotulo, ruta in rutas]}


st.subheader("Recibos de la Cooperativa anulados")
anulados = [{"Registro": "Venta de café", "Número": v["numero_pedido"], "Valor": v["valor_total"], **v}
            for v in ui.leer(lambda: api.get("/ventas-cafe", anulados="true"))]
anulados += [{"Registro": "Pago", "Número": p["numero_comprobante"], "Valor": p["valor_neto_pagado"], **p}
             for p in ui.leer(lambda: api.get("/pagos-cooperativa", anulados="true"))]
if anulados:
    ui.tabla_con_acciones([{
        "Cuándo": a["fecha_anulacion"], "Registro": a["Registro"], "Número": a["Número"], "Fecha": ui.a_fecha(a["fecha"]),
        "Valor": a["Valor"], "Motivo": a["motivo_anulacion"], "Anuló": a["anulado_por"]} for a in anulados],
        formato={**FECHAS, "Valor": ui.pesos}, clave="anulados",
        acciones=[("Ver foto", ":material/image:", lambda i: ver_fotos(
            f"{anulados[i]['Registro']} {anulados[i]['Número']}", [("Anulado: " + anulados[i]["motivo_anulacion"], anulados[i]["foto_ruta"])]))])
else:
    ui.sin_datos("Sin recibos anulados.")

# ── fotos reemplazadas en una corrección ──
st.subheader("Fotos reemplazadas")
cambios = [c for c in ui.leer(lambda: api.get("/auditoria", campo="foto_ruta", limite=1000)) if c["valor_anterior"]]
if cambios:
    ui.tabla_con_acciones([{
        "Cuándo": c["fecha"], "Registro": COLECCIONES.get(c["coleccion"], c["coleccion"]), "Cambió": c["usuario"],
        "Foto anterior": c["valor_anterior"].removeprefix("fotos/")} for c in cambios],
        formato=FECHAS, clave="reemplazadas",
        acciones=[("Ver fotos", ":material/image:", lambda i: ver_fotos(
            "Foto reemplazada", [("La anterior", cambios[i]["valor_anterior"]), ("La que quedó", cambios[i]["valor_nuevo"])]))])
else:
    ui.sin_datos("Sin fotos reemplazadas.")


def _ventana_fotos(vista: dict) -> None:
    for rotulo, foto in vista["fotos"]:
        st.markdown(f"**{rotulo}**")
        fotos.mostrar(foto)
    if st.button("Cerrar", type="primary", key="tz_cerrar"):
        st.session_state.pop("tz_fotos", None)
        st.rerun()


if vista := st.session_state.get("tz_fotos"):
    st.dialog(vista["titulo"], width="large", dismissible=False)(_ventana_fotos)(vista)
