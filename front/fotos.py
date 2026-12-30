"""Ver una foto ya guardada (recibo, comprobante). La entrega la API, solo a administrador y superusuario."""

import streamlit as st

import api

VISIBLES = ["jpg", "jpeg", "png"]


def traer(ruta: str) -> bytes | str:
    """Los bytes de la foto, o por qué no se puede ver."""
    if ruta.lower().endswith((".heic", ".heif")):
        return "Esta foto se guardó en HEIC y el navegador no la muestra. El archivo se conserva"
    try:
        return api.get("/uploads/foto", foto_ruta=ruta)
    except api.ErrorApi as e:
        return e.detalle


def mostrar(foto: bytes | str, ancho: int | str = "stretch") -> None:
    if isinstance(foto, str):
        st.warning(foto, icon=":material/broken_image:")
    else:
        st.image(foto, width=ancho)
