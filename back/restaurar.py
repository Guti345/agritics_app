"""Agritics · restaura un respaldo de back/backup.py.

Uso (desde la raíz del repo):
    python back/restaurar.py --desde respaldos/respaldo_agritics_20261229-201500.zip --base agritics_restaurada

La base tiene que ser NUEVA (o estar vacía). Las fotos quedan aparte, en respaldos/fotos_<base>/, sin mezclarse con las
que usa la app; con --fotos se elige otra carpeta. Una foto que ya existe nunca se sobrescribe.

Sobre la base del .env se niega, salvo con --forzar. En ese caso:
  1. pide escribir el nombre de la base;
  2. si tiene datos, los respalda primero, para poder volver atrás;
  3. REEMPLAZA todo su contenido por el del ZIP y devuelve a fotos/ las que falten.
Con --forzar, la API tiene que estar detenida.

Al final compara los documentos de cada colección con el manifiesto. Termina con error (código 1) si algo no cuadra.
"""

import argparse
import asyncio
import hashlib
import os
import sys
import zipfile
from datetime import datetime
from pathlib import Path

# Con `python back/restaurar.py`, Python solo ve back/; se agrega la raíz del repo.
_RAIZ = str(Path(__file__).resolve().parents[1])
if _RAIZ not in sys.path:
    sys.path.insert(0, _RAIZ)

from bson import json_util  # noqa: E402
from pymongo.database import Database  # noqa: E402
from pymongo.errors import PyMongoError  # noqa: E402

from back.app import database as db  # noqa: E402
from back.app.reglas.fotos import FOTOS_DIR  # noqa: E402
from back.backup import (  # noqa: E402
    CON_TIPOS, RESPALDOS_DIR, RespaldoMalo, colecciones, conectar, huella, respaldar, verificar,
)
from back.init_db import SIN_INDICE_UNICO, init_db  # noqa: E402


def contar(base: Database) -> dict[str, int]:
    return {c: base[c].count_documents({}) for c in colecciones(base)}


def permiso_para_reemplazar(base: Database, hay: dict[str, int], m: dict) -> None:
    """Solo para la base del .env con --forzar: confirmación escrita y respaldo de lo que tiene."""
    print(f"\nVas a REEMPLAZAR la base '{base.name}', la que usa la app: tiene {sum(hay.values())} documento(s) y quedará "
          f"con los {m['documentos']} del respaldo del {m['fecha']}. La API tiene que estar detenida.")
    try:
        escrito = input(f"Escribe {base.name} para continuar: ").strip()
    except EOFError:
        escrito = ""
    if escrito != base.name:
        raise SystemExit("Cancelado: no se tocó nada.")
    if sum(hay.values()):
        ruta, _ = respaldar(base, RESPALDOS_DIR)
        print(f"Lo que tenía quedó respaldado en {ruta}")


def restaurar_base(base: Database, z: zipfile.ZipFile, m: dict) -> None:
    for c in colecciones(base):             # vacías, salvo la del .env con --forzar
        base[c].delete_many({})
    existentes = set(colecciones(base))
    for c, n in m["documentos_por_coleccion"].items():
        if c not in existentes:
            base.create_collection(c)
        docs = json_util.loads(z.read(f"base/{c}.json"), json_options=CON_TIPOS)
        for i in range(0, n, 1000):         # tal como estaban, aunque el validador de hoy pida algo más
            base[c].insert_many(docs[i:i + 1000], bypass_document_validation=True)


def restaurar_fotos(carpeta: Path, z: zipfile.ZipFile, m: dict) -> bool:
    """Agrega las que falten. Devuelve False si alguna ya existía con otro contenido."""
    nuevas, distintas, raiz = 0, [], carpeta.resolve()
    for a in m["archivos_de_fotos"]:
        ruta = (raiz / a["archivo"]).resolve()
        if not ruta.is_relative_to(raiz):
            raise RespaldoMalo(f"la ruta '{a['archivo']}' se sale de la carpeta de fotos")
        if ruta.exists():
            if huella(ruta) != a["sha256"]:
                distintas.append(a["archivo"])
            continue
        contenido = z.read(f"fotos/{a['archivo']}")
        if hashlib.sha256(contenido).hexdigest() != a["sha256"]:
            raise RespaldoMalo(f"la foto '{a['archivo']}' cambió mientras se restauraba")
        ruta.parent.mkdir(parents=True, exist_ok=True)
        with open(ruta, "xb") as f:
            f.write(contenido)
        fecha = datetime.fromisoformat(a["modificado"]).timestamp()     # la limpieza de fotos/ mira esta fecha
        os.utime(ruta, (fecha, fecha))
        nuevas += 1
    print(f"\nFotos: {nuevas} restaurada(s) en {raiz}; {len(m['archivos_de_fotos']) - nuevas - len(distintas)} ya estaban iguales.")
    for f in distintas:
        print(f"  ATENCIÓN: '{f}' ya existía con otro contenido. Se dejó la que estaba.")
    return not distintas


def comparar(base: Database, m: dict) -> bool:
    hay, esperado = contar(base), m["documentos_por_coleccion"]
    print(f"\n  {'colección':<20} {'respaldo':>9} {'base':>9}")
    for c in sorted(hay.keys() | esperado.keys()):
        a, b = esperado.get(c, 0), hay.get(c, 0)
        print(f"  {c:<20} {a:>9} {b:>9}{'' if a == b else '   NO COINCIDE'}")
    print(f"  {'TOTAL':<20} {m['documentos']:>9} {sum(hay.values()):>9}")
    return all(esperado.get(c, 0) == hay.get(c, 0) for c in hay.keys() | esperado.keys())


async def reglas(nombre: str) -> list[str]:
    """Validadores e índices de hoy, después de los datos. Devuelve las colecciones sin su índice único."""
    try:
        resultado = await init_db(db.get_client()[nombre], actualizar_validadores=True)
        return [c for c, estado in resultado.items() if estado == SIN_INDICE_UNICO]
    finally:
        db.close_client()


def main() -> None:
    p = argparse.ArgumentParser(description="Restaura un respaldo en una base nueva.")
    p.add_argument("--desde", type=Path, required=True, help="el ZIP que hizo back/backup.py")
    p.add_argument("--base", required=True, help="nombre de la base donde se restaura")
    p.add_argument("--fotos", type=Path, help="carpeta para las fotos (por defecto, respaldos/fotos_<base>/)")
    p.add_argument("--forzar", action="store_true", help="permite reemplazar la base del .env, con confirmación escrita")
    args = p.parse_args()

    es_la_de_la_app = args.base.lower() == db.MONGO_DB.lower()      # Mongo no distingue mayúsculas entre bases
    if es_la_de_la_app and not args.forzar:
        raise SystemExit(f"ERROR: '{args.base}' es la base que usa la app (.env). No se tocó nada.\n"
                         f"Restaura en una base nueva, por ejemplo --base {db.MONGO_DB}_restaurada. Para reemplazar la de la "
                         f"app hay que agregar --forzar.")
    nombre = db.MONGO_DB if es_la_de_la_app else args.base

    try:
        m = verificar(args.desde)
    except RespaldoMalo as e:
        raise SystemExit(f"ERROR: ese respaldo no sirve: {e}. No se tocó nada.") from e

    empezo = False
    with conectar() as cliente, zipfile.ZipFile(args.desde) as z:
        try:
            base = cliente[nombre]
            hay = contar(base)
            if es_la_de_la_app:
                permiso_para_reemplazar(base, hay, m)
            elif sum(hay.values()):
                raise SystemExit(f"ERROR: la base '{nombre}' ya tiene {sum(hay.values())} documento(s). No se tocó nada: "
                                 f"escribe el nombre de una base nueva.")
            print(f"Restaurando en '{nombre}' el respaldo de '{m['base']}' del {m['fecha']}...")
            empezo = True
            restaurar_base(base, z, m)
            sin_indice = asyncio.run(reglas(nombre))
            carpeta = args.fotos or (FOTOS_DIR if es_la_de_la_app else RESPALDOS_DIR / f"fotos_{nombre}")
            fotos_bien = restaurar_fotos(carpeta, z, m)
            coincide = comparar(base, m)
        except (RespaldoMalo, OSError, PyMongoError) as e:
            raise SystemExit(f"ERROR: {'LA RESTAURACIÓN QUEDÓ A MEDIAS' if empezo else 'No se tocó nada'}. {e}") from e

    if not coincide:
        raise SystemExit("\nERROR: la base NO quedó igual al respaldo: mira las colecciones que no coinciden.")
    print("\nLos documentos coinciden con el manifiesto en todas las colecciones.")
    if sin_indice or not fotos_bien:
        raise SystemExit("ERROR: quedó algo por revisar: "
                         + "; ".join([f"falta el índice único de {c}" for c in sin_indice] + ["hay fotos distintas"] * (not fotos_bien)))
    if not es_la_de_la_app:
        print(f"Para usarla con la app: pon MONGO_DB={nombre} en el .env y copia esas fotos a fotos/.")


if __name__ == "__main__":
    main()
