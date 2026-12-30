# Despliegue en Render

El repositorio trae un `Dockerfile` y un Blueprint (`render.yaml`): un solo servicio con la API y la app.

1. En Render: **New > Blueprint** y elige este repositorio.
2. Escribe `MONGO_URI` cuando lo pida. `MONGO_DB` ya viene como `agritics`.
3. Al arrancar, `deploy/start.sh` prepara la base, levanta la API (solo interna) y luego la app.

## Cuando cambia el esquema de la base

Una base que ya existe conserva las reglas viejas hasta que se actualizan. Si no se hace, Mongo
rechaza, por ejemplo, las ventas de pasilla sin factor de rendimiento.

`deploy/start.sh` ya corre esto en cada arranque, así que basta con volver a desplegar:

```
python -m back.init_db --actualizar-validadores
```

No borra documentos, y se puede repetir sin problema. Lo único que les cambia es agregar `anulado: false`
a las ventas de café y los pagos que no tengan el campo; después reemplaza los índices únicos viejos por
los que dejan libre el número de un recibo anulado. También se puede correr a mano desde
la consola (**Shell**) del servicio. En un equipo local hay que correrlo a mano una vez.

**Si hay pedidos repetidos o vacíos, el servicio no arranca.** El log muestra un bloque `ERROR: la base
NO está impidiendo numero_pedido repetido en 'venta_cafe'` con los números repetidos y los ids de esas
ventas. Es a propósito: sin ese índice la base dejaría entrar pedidos duplicados. Corrige esas ventas con
su número real, en la base (Atlas) o volviendo a desplegar la versión anterior, y despliega de nuevo.

Una venta vieja sin número de pedido se sigue viendo, pero no se puede corregir ningún otro dato
suyo sin ponerle antes el pedido.
