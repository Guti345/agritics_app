"""Agritics · deja la base VACÍA para empezar a cargar datos reales.

Uso (desde la raíz del repo):
    python back/base_limpia.py              DRY-RUN: muestra qué borraría. No toca nada.
    python back/base_limpia.py --confirmar  Borra todo y crea el primer superusuario.

Qué hace con --confirmar:
  1. Corre init_db (idempotente): colecciones, validadores e índices quedan listos.
  2. Borra TODOS los documentos de TODAS las colecciones (delete_many, sin drop: los
     validadores y los índices se conservan).
  3. Borra todas las fotos de fotos/ (conserva .gitkeep).
  4. Pide nombre, usuario y clave del primer superusuario y lo crea. Sin él nadie podría
     entrar a la app: crear usuarios exige ser superusuario. La clave se escribe en la
     consola y no queda guardada en ningún archivo, solo su hash en la base.

Todo lo demás (otros usuarios, lotes, labores, trabajadores, insumos) se crea desde la app.
"""

import asyncio
import getpass
import sys
from datetime import datetime, timezone
from pathlib import Path

# Con `python back/base_limpia.py`, Python solo ve back/; se agrega la raíz del repo.
_RAIZ = str(Path(__file__).resolve().parents[1])
if _RAIZ not in sys.path:
    sys.path.insert(0, _RAIZ)

from pydantic import ValidationError  # noqa: E402

from back.app import database as db  # noqa: E402
from back.app.auth import hashear_clave  # noqa: E402
from back.app.reglas.fotos import FOTOS_DIR  # noqa: E402
from back.app.schemas import Rol, UsuarioCreate  # noqa: E402
from back.init_db import init_db  # noqa: E402


def fotos() -> list[Path]:
    if not FOTOS_DIR.exists():
        return []
    return sorted(p for p in FOTOS_DIR.iterdir() if p.is_file() and p.name != ".gitkeep")


def pedir_superusuario() -> UsuarioCreate:
    print("\nPrimer superusuario (con él se entra a la app y se crean los demás usuarios):")
    while True:
        nombre = input("  Nombre completo: ").strip()
        usuario = input("  Usuario (sin espacios): ").strip()
        clave = getpass.getpass("  Clave (mínimo 6 caracteres, no se ve al escribir): ")
        if clave != getpass.getpass("  Repite la clave: "):
            print("  Las claves no coinciden. Otra vez.\n")
            continue
        try:
            return UsuarioCreate(nombre=nombre, usuario=usuario, clave=clave, rol=Rol.superusuario)
        except ValidationError as e:
            for err in e.errors():
                print(f"  {err['loc'][0]}: {err['msg']}")
            print("  Corrige y vuelve a intentar.\n")


async def main() -> None:
    confirmar = "--confirmar" in sys.argv
    base = db.get_db()
    try:
        if not await db.ping():
            raise SystemExit(f"MongoDB no responde. Revisa que esté encendido y el MONGO_URI del .env.")
        existentes = set(await base.list_collection_names())
        print(f"Base '{db.MONGO_DB}' · {'EJECUCIÓN (--confirmar)' if confirmar else 'DRY-RUN (no se toca nada)'}\n")
        print("Borraría:")
        total = 0
        for c in db.COLECCIONES:
            n = await base[c].count_documents({}) if c in existentes else 0
            total += n
            print(f"  {c:<16} {n:>6}")
        lista_fotos = fotos()
        print(f"  {'fotos/':<16} {len(lista_fotos):>6}")
        print(f"  {'TOTAL':<16} {total:>6} documento(s)")

        if not confirmar:
            print("\nDRY-RUN: no se borró nada. Para ejecutar: python back/base_limpia.py --confirmar")
            return

        superusuario = pedir_superusuario()  # se pide ANTES de borrar: si se cancela, no pasa nada
        print(f"\nVas a BORRAR {total} documento(s) y {len(lista_fotos)} foto(s) de la base '{db.MONGO_DB}'.")
        if input("Escribe BORRAR para continuar: ").strip() != "BORRAR":
            print("Cancelado: no se tocó nada.")
            return

        await init_db(base)
        for c in db.COLECCIONES:
            await base[c].delete_many({})
        for p in lista_fotos:
            p.unlink()
        FOTOS_DIR.mkdir(exist_ok=True)

        doc = superusuario.a_mongo()
        doc["clave"] = hashear_clave(superusuario.clave)
        doc.update(registrado_por=superusuario.usuario, fecha_captura=datetime.now(timezone.utc))
        await base[db.USUARIOS].insert_one(doc)

        print(f"\nListo: base '{db.MONGO_DB}' vacía y superusuario '{superusuario.usuario}' creado.")
        print("Arranca la API y la app, entra con ese usuario y crea lo demás desde la app.")
    finally:
        db.close_client()


if __name__ == "__main__":
    asyncio.run(main())
