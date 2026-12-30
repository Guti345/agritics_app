"""Lectura local de los recibos de la Cooperativa (OCR con Tesseract, sin servicios externos).

    normalizar  foto -> hoja derecha, a 2000 px de ancho, lista para leer
    clasificar  qué documento es (compraventa de mojado, de pasilla o pago)
    leer        cada campo por su ancla: valor, confianza y otras lecturas posibles
    validar     la aritmética del recibo; desempata lecturas y marca lo que no cuadra
    borrador    el recorrido completo de una foto

Nada de aquí escribe en Mongo ni decide por la persona: el resultado es un borrador."""
