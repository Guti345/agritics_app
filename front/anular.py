"""Anular una venta de café o un pago de la Cooperativa. No se borra: queda guardado con su foto, el motivo, quién y
cuándo, y deja de contar en caja y reportes. Se ve en Trazabilidad."""

import streamlit as st

import api
import fotos
import ui

RUTAS = {"venta": "/ventas-cafe", "pago": "/pagos-cooperativa"}
AQUI = "an_registro"


def abrir(que: str, id_: str) -> None:
    try:
        doc = api.get(f"{RUTAS[que]}/{id_}")
    except api.ErrorApi as e:
        st.error(e.detalle, icon=":material/error:")
        return
    st.session_state[AQUI] = {"que": que, "doc": doc, "foto": fotos.traer(doc["foto_ruta"])}
    for clave in ("an_motivo", "an_confirmo"):
        st.session_state.pop(clave, None)


def ventana() -> None:
    """Va al final de la pantalla: abre la ventana mientras haya un registro por anular."""
    if x := st.session_state.get(AQUI):
        titulo = f"Anular pago {x['doc']['numero_comprobante']}" if x["que"] == "pago" else f"Anular venta de café, pedido {x['doc']['numero_pedido']}"
        st.dialog(titulo, width="medium", dismissible=False)(_contenido)(x)


def _cerrar(rotulo: str) -> None:
    if st.button(rotulo, icon=":material/close:", key="an_cerrar"):
        st.session_state.pop(AQUI, None)
        st.rerun()


def _contenido(x: dict) -> None:
    que, doc = x["que"], x["doc"]
    fotos.mostrar(x["foto"], 420)
    fecha = ui.fecha_corta(ui.a_fecha(doc["fecha"]))
    if que == "venta":
        st.markdown(f"{doc['tipo_producto'].capitalize()} del {fecha}: {ui.kg(doc['kg_netos'])} netos por {ui.pesos(doc['valor_total'])}")
        if doc["pago"]:
            st.error(f"No se puede anular: el pedido {doc['numero_pedido']} está liquidado en el pago "
                     f"{doc['pago']['numero_comprobante']}. Primero anula ese pago y después la venta.", icon=":material/block:")
            _cerrar("Cerrar")
            return
        st.info("La venta deja de contar en producción, en las ventas de café y en lo pendiente de cobro. Su número de pedido queda "
                "libre para registrar el recibo correcto. El recibo y su foto se conservan en Trazabilidad.", icon=":material/info:")
    else:
        pedidos = [p["numero_pedido"] for p in doc["pedidos"]]
        varios = len(pedidos) > 1
        st.markdown(f"Pago del {fecha}: {ui.pesos(doc['valor_neto_pagado'])} netos, {'pedidos' if varios else 'pedido'} {', '.join(pedidos)}")
        st.info(f"La caja baja {ui.pesos(doc['valor_neto_pagado'])} desde el {fecha} y {'esos pedidos vuelven' if varios else 'ese pedido vuelve'} "
                "a quedar por cobrar. El comprobante y su foto se conservan en Trazabilidad.", icon=":material/info:")
    motivo = st.text_area("Motivo de la anulación (obligatorio)", key="an_motivo", max_chars=300,
                          placeholder="Por ejemplo: se registró con el valor de otro recibo")
    confirmo = st.checkbox(f"Quiero anular {'este pago' if que == 'pago' else 'esta venta'}. No se puede deshacer", key="an_confirmo")
    puede = bool(motivo.strip()) and confirmo
    if st.button("Anular pago" if que == "pago" else "Anular venta", type="primary", icon=":material/block:", key="an_guardar",
                 disabled=not puede, help=None if puede else "Escribe el motivo y confirma") and puede:
        def anular():
            r = api.post(f"{RUTAS[que]}/{doc['id']}/anular", {"motivo": motivo.strip()})
            st.session_state.pop(AQUI, None)
            return r
        ui.enviar(anular, exito=(f"Pago {doc['numero_comprobante']} anulado" if que == "pago" else f"Venta {doc['numero_pedido']} anulada")
                  + ". Sigue en Trazabilidad con su motivo")
    _cerrar("Cancelar")
