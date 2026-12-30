#!/bin/sh
# Arranque del contenedor: base -> API (interna) -> Streamlit (pública).
set -e

# 1. Colecciones, validadores e índices (idempotente: no borra nada). Con la opción, un cambio
#    de esquema llega también a una base ya creada; sin ella Mongo seguiría con las reglas viejas.
#    Si hay repetidos que impiden un índice único, sale con error y `set -e` detiene el arranque:
#    es preferible a seguir con una base que no frena pedidos duplicados.
python -m back.init_db --actualizar-validadores

# 2. API solo en localhost: Streamlit la llama por dentro del contenedor.
uvicorn back.main:app --host 127.0.0.1 --port 8000 &

# 3. Streamlit desde front/ para que tome front/.streamlit/config.toml (tema y fuentes).
cd front
exec streamlit run app.py \
  --server.port "${PORT:-8501}" \
  --server.address 0.0.0.0 \
  --server.headless true \
  --browser.gatherUsageStats false
