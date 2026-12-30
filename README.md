# Agritics by Soagro

**"Mi finca en datos"** - Los datos de tu finca, aliados para crecer.

Sistema de información para la operación diaria de la Finca Portugal (café y plátano,
Caldas, Colombia). Digitaliza lo que hoy se lleva en papel: labores y jornales, recolección
de café y plátano, lluvia, insumos, ventas, gastos y caja; liquida la nómina de la semana y
produce los reportes de producción, flujo de caja y nómina para el administrador y la junta
familiar.

MVP del Proyecto Empresarial - Maestría en Business Analytics, Universidad del Rosario.

## Stack

- **Frontend:** Streamlit (nunca habla directo con la base; solo con la API)
- **Backend:** FastAPI, ruta base `/api/v1`, routers + DTOs Pydantic + capa de reglas de
  negocio (las reglas viven en la API, no en triggers de base)
- **Base de datos:** MongoDB, colecciones con validadores `$jsonSchema` e índices únicos
  (segunda línea de defensa: toda regla falla antes, en la API, con mensaje claro en
  español)
- **Fotos** (lluvia, recibos de la Cooperativa, comprobantes): carpeta local `/fotos` del
  repo; el documento guarda la ruta
- Sin Docker en el MVP; reproducibilidad con `requirements.txt`

## Qué hay en el repositorio

```
agritics_app/
  back/                     # API FastAPI (75 endpoints en 21 routers)
    main.py                 #   app, ruta base /api/v1, Swagger en /docs
    init_db.py              #   crea colecciones con validadores $jsonSchema e índices (idempotente)
    backup.py               #   respaldo de la base y fotos/ en un ZIP
    restaurar.py            #   restaura un respaldo en una base nueva
    limpiar_fotos.py        #   lista (o borra) los derivados de fotos/ que ya nadie usa
    datos_mongo.py          #   UNA corrida deja todo: año simulado 2026 (W02-W46) y la coyuntura
                            #   de la sustentación (W47 pagada, W48 por pagar y planeada, W49 programada)
    app/                    #   database.py, routers/, schemas/, reglas/
    datos_finca.geojson     #   lotes de la finca para el mapa
  front/                    # app Streamlit por roles: mayordomo, administrador, junta, superusuario
    app.py                  #   entrada: sin iniciar sesión no se ve nada
    pages/                  #   29 pantallas (registro, programación, pool, cortes, caja, reportes R1-R3...)
    assets/                 #   marca, fuentes, íconos, fondos
  fotos/                    # imágenes subidas por la app (ruta guardada en el documento)
  evidencias_backend/       # capturas de las pruebas de los 75 endpoints (Swagger)
  evidencias_frontend/      # capturas de las pantallas de cada rol
  Agritics_Pruebas_Backend.pdf   # informe de pruebas del backend, endpoint por endpoint
  Agritics_Manual_Usuario.pdf    # manual de usuario por rol, pantalla por pantalla
  Agritics_ppt.pdf               # presentación del proyecto (se carga después)
  Agritics_kit_visual/      # marca: logos, paleta, fuentes, íconos y guía de marca
  .env.example              # MONGO_URI y MONGO_DB (copiar a .env)
  requirements.txt
```

## Cómo replicar el proyecto en cualquier computador (Windows / PowerShell)

Prerrequisitos: Python 3.10 o superior y MongoDB Community corriendo en local
(`mongodb://localhost:27017`). Sirve igual con MongoDB Atlas: basta cambiar `MONGO_URI`
en el `.env`.

```powershell
# 1. Clonar y entrar
git clone https://github.com/Guti345/agritics_app.git
cd agritics_app

# 2. Entorno virtual e instalación
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 3. Configuración: copiar el ejemplo y poner tus valores
copy .env.example .env
#   edita .env: MONGO_URI=mongodb://localhost:27017  y  MONGO_DB=agritics

# 4. Crear la base (colecciones, validadores e índices; idempotente)
python -m back.init_db

# 5. Cargar los datos de demostración (ver la ADVERTENCIA de abajo)
python back/datos_mongo.py            # primero en seco: muestra qué haría, no toca nada
python back/datos_mongo.py --confirmar

# 6. Levantar la API (queda en http://localhost:8000, Swagger en /docs)
uvicorn back.main:app --reload

# 7. Levantar la app, en OTRA consola PowerShell con el venv activado (queda en http://localhost:8501)
streamlit run front/app.py
```

> **ADVERTENCIA:** `python back/datos_mongo.py --confirmar` **borra TODOS los datos de
> TODAS las colecciones** y vuelve a crear el mundo de demostración desde cero. Úsalo solo
> sobre una base desechable, nunca sobre datos reales.

### Entrar a la app

El seed crea un usuario por rol (la clave de demostración está en `back/datos_mongo.py`):

| Usuario | Rol | Qué ve |
| --- | --- | --- |
| `mayordomo` | Mayordomo | Registro de labores y recolección, programación, trabajadores |
| `jaime` | Administrador | Lo del mayordomo y además pagar nómina, ventas/compras/gastos, caja, catálogos, reportes R1-R3, trazabilidad y Excel |
| `junta` | Junta familiar | Reportes R1-R3 y nómina (solo lectura) |
| `antonio` | Superusuario | Todo lo anterior y además usuarios y auditoría |

### De dónde sale el ingreso de café

La **venta** (el recibo de compraventa) mide lo producido y vendido: de ahí salen el reporte de
producción (R1) y el ingreso estimado por lote. El **pago** de la Cooperativa es la plata que entra:
la caja, el flujo de caja (R2), el margen y el ROI cuentan su neto, el día del pago. Una venta sin
pago aparece en R2 como pendiente de cobro y no suma a la caja. La cuenta que muestra R2 cierra en
cualquier rango:

`por cobrar al empezar + ventas registradas = pagos recibidos + descuentos aplicados + pendiente`

Llevar la caja así muestra algo real: cuando la Cooperativa paga tarde, la finca necesita más capital
de trabajo. En los datos de demostración, los mismos gastos con los pagos llegando unos días después
de cada venta (y cuatro ventas sin pagar) piden $10.000.000 más de aportes de los socios en el año.

### Corregir y anular recibos de la Cooperativa

En **Ventas, compras y gastos** cada venta de café y cada pago tiene **Corregir** y **Anular**. Nada se
borra: anular marca el registro (`anulado`, `motivo_anulacion`, `anulado_por`, `fecha_anulacion`) y desde
ahí deja de contar en caja, reportes, pendientes y alertas. El registro y su foto se siguen viendo en
**Trazabilidad y Excel**, igual que las fotos reemplazadas al corregir.

- El motivo es obligatorio y la anulación no se puede deshacer: si fue un error, se registra otra vez.
- Una venta liquidada en un pago no se anula: primero se anula el pago, y sus pedidos vuelven a quedar
  por cobrar.
- El número de un recibo anulado queda libre. Los índices únicos solo miran los registros con
  `anulado: false`, así que toda escritura en `venta_cafe` y `pagos_cooperativa` tiene que llevar ese campo.

Una base creada antes de este cambio se actualiza una vez, con la API detenida:

```powershell
python -m back.init_db --actualizar-validadores
```

## Respaldo, restauración y limpieza de `fotos/`

Las fotos viven en `fotos/`, en la raíz del proyecto; la base solo guarda su ruta. Los recibos traen
**nombre, cédula y dirección del caficultor**. Por eso `fotos/` y `respaldos/` están en `.gitignore`: no
se suben a git, y la app no las manda a ningún servicio externo. Si el proyecto está dentro de OneDrive,
OneDrive sí sincroniza las dos carpetas. El ZIP de respaldo no va cifrado: cuídalo como a la base.

### Respaldar

```powershell
python back/backup.py                       # queda en respaldos/respaldo_<base>_<fecha>-<hora>.zip
python back/backup.py --destino E:\copias   # o en otra carpeta
```

Lleva la base completa y `fotos/` en el mismo ZIP, y lo verifica antes de darlo por bueno. No es automático.
Córrelo, con nadie registrando en ese momento:

- después de cargar, corregir o anular recibos;
- después de pagar la nómina de la semana;
- antes de actualizar la app, de correr `init_db` o de limpiar `fotos/`.

**Un respaldo en esta misma carpeta de OneDrive protege de un borrado accidental, no de perder el
computador.** Para eso, copia además el ZIP a otro lado, por ejemplo una memoria USB.

### Restaurar

```powershell
python back/restaurar.py --desde respaldos/respaldo_agritics_20261229-201500.zip --base agritics_restaurada
```

Restaura en una base **nueva** y compara los documentos de cada colección con el respaldo. Las fotos quedan
en `respaldos/fotos_<base>/`. Para usar esa base en la app, pon su nombre en `MONGO_DB` (`.env`) y copia
esas fotos a `fotos/`.

Sobre la base del `.env` se niega. Con `--forzar`, y la API detenida, pide escribir el nombre de la base,
respalda lo que tenga y **reemplaza todo su contenido**; a `fotos/` solo le agrega las que falten.

### Limpiar

Cada recibo que se lee deja la foto original, una copia enderezada y, hasta que se confirma, la lectura.
Lo que no se confirma se queda ahí sin que nadie lo use.

```powershell
python back/limpiar_fotos.py                # solo lista, no toca nada
python back/limpiar_fotos.py --dias 60      # con otra antigüedad (por defecto, más de 30 días)
python back/limpiar_fotos.py --borrar       # borra, si el último respaldo ya tiene esos archivos
```

Solo borra copias enderezadas y lecturas sin confirmar que ningún registro nombra; cuentan los registros
anulados y las fotos reemplazadas al corregir. **Una foto original no se borra nunca**: las que quedaron sin
registro se listan aparte. Con `--borrar` deja en `respaldos/` un `limpieza_AAAAMMDD.json` con lo que borró,
lo que dejó y por qué.

### Antes de publicar en Render

El disco de un servicio en Render es efímero: sin un disco persistente, `fotos/` **se pierde en cada
despliegue**. `render.yaml` pide uno montado en `/app/fotos` (1 GB, exige plan pago); sin ese bloque, o en
el plan gratis, las fotos no sobreviven. Antes de publicar con datos reales hay que dejar resuelto y
comprobado dónde persisten; es una tarea aparte. `respaldos/` queda por fuera de ese disco: un ZIP hecho en
el servidor también se pierde si no se descarga.

## Credenciales y datos sensibles

Ninguna credencial real está en el repositorio. `.env` está en `.gitignore` y solo se
publica `.env.example` con valores de ejemplo. La clave de los usuarios de demostración la
define `back/datos_mongo.py`; cada quien puede cambiarla en su copia antes de correr el
seed.

## Evidencias y documentos

- `Agritics_Pruebas_Backend.pdf`: informe de las pruebas de los 75 endpoints (qué se
  probó, respuesta y captura de cada uno). Las capturas están en `evidencias_backend/`.
- `Agritics_Manual_Usuario.pdf`: manual de usuario organizado por rol, con cada pantalla
  explicada. Las capturas están en `evidencias_frontend/`.
- `Agritics_ppt.pdf`: presentación del proyecto en PDF (se carga después).

## Hacia dónde apunta

Agritics nace de la operación real de una finca cafetera familiar: el MVP demuestra que lo
que hoy se lleva en papel se puede digitalizar sin cambiar la forma de trabajar de quienes
están en el campo. Más allá del curso, el camino es crecer hacia modelos sostenibles de
agricultura regenerativa, con sensores IoT, diversidad de cultivos y una plataforma a la
mano del pequeño y mediano agricultor: varias fincas sobre la misma base, registro móvil
que funcione sin conexión y analítica sobre los datos acumulados para decidir mejor cada
semana.

## Matriz de uso de IA

| Etapa | Herramienta | Uso |
| --- | --- | --- |
| Alcance y diseño | Claude | Apoyo para aterrizar reglas de negocio y el modelo de datos. |
| Kit de marca | ChatGPT | Generación del kit visual (logos, paleta, íconos) a partir de la identidad definida. |
| Backend | Claude Code | Escritura y corrección de código con revisión y decisiones del equipo. |
| Frontend | Claude Code | Construcción de pantallas y estilos, verificadas en la app corriendo. |
| Datos y evidencias | Claude Code | Seed determinista y captura automática de las pruebas. |
| Documentos | Claude | Borradores del informe de pruebas y del manual, editados y aprobados por el equipo. |

Todas las decisiones de diseño, la verificación del código y la aprobación final de cada
entregable fueron del equipo.
