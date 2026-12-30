# Agritics en un solo contenedor: la API (FastAPI) y la app (Streamlit) corren juntas.
# La API escucha SOLO en 127.0.0.1:8000 (no sale a internet: su autenticación por header
# X-Usuario es de MVP local). Lo único público es Streamlit, en el puerto $PORT.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AGRITICS_API=http://127.0.0.1:8000/api/v1

WORKDIR /app

# Tesseract lee los recibos de la Cooperativa dentro del contenedor: "eng" para las cifras (viene con el
# paquete) y "spa" para el texto. En Linux queda en el PATH: no hace falta TESSERACT_CMD.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-spa \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY back/ back/
COPY front/ front/
COPY deploy/start.sh deploy/start.sh

# fotos/ es donde la API guarda lo que se sube; en producción conviene montar ahí un disco.
# El sed quita CRLF por si el script se clonó en Windows.
RUN mkdir -p fotos && sed -i 's/\r$//' deploy/start.sh

EXPOSE 8501
CMD ["sh", "deploy/start.sh"]
