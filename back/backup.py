"""Agritics · respaldo de la base y de fotos/ en un solo ZIP, con la misma fecha.

Uso (desde la raíz del repo):
    python back/backup.py                      deja el ZIP en respaldos/
    python back/backup.py --destino D:/copias  lo deja en otra carpeta

Dentro del ZIP:
    manifiesto.json          fecha, base de origen, documentos por colección, fotos y tamaños
    base/<colección>.json    todos los documentos, con sus tipos de BSON (ObjectId, fechas, enteros)
    fotos/...                la carpeta completa, también las lecturas sin confirmar

Solo lee: no cambia la base ni las fotos. El ZIP se escribe como .parcial, se vuelve a abrir y se compara con su
manifiesto; toma su nombre definitivo solo si cuadra. Lleva datos personales y no va cifrado: se cuida igual que la base.
Conviene correrlo cuando nadie esté registrando: la base se copia colección por colección, no toda en el mismo instante.
"""

import argparse
import hashlib
import json
import re
import sys
import zipfile
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

# Con `python back/backup.py`, Python solo ve back/; se agrega la raíz del repo.
_RAIZ = str(Path(__file__).resolve().parents[1])
if _RAIZ not in sys.path:
    sys.path.insert(0, _RAIZ)

from bson import json_util  # noqa: E402
from pymongo import MongoClient  # noqa: E402
from pymongo.database import Database  # noqa: E402
from pymongo.errors import PyMongoError  # noqa: E402

from back.app import database as db  # noqa: E402
from back.app.reglas.fotos import FOTOS_DIR, RAIZ  # noqa: E402
from back.app.schemas.tiempo import BOGOTA, ahora  # noqa: E402

RESPALDOS_DIR = RAIZ / "respaldos"
MANIFIESTO = "manifiesto.json"
IMAGENES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
CON_TIPOS = json_util.CANONICAL_JSON_OPTIONS      # el modo "relaxed" confunde enteros de 32 y 64 bits


class RespaldoMalo(Exception):
    """El ZIP no se puede abrir o no cuadra con su manifiesto."""


def conectar() -> MongoClient:
    cliente = MongoClient(db.MONGO_URI, serverSelectionTimeoutMS=3000)
    try:
        cliente.admin.command("ping")
    except PyMongoError:
        raise SystemExit("ERROR: MongoDB no responde. Revisa que esté encendido y el MONGO_URI del .env.") from None
    return cliente


def tamano(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{n / 1024:.1f} KB"


def colecciones(base: Database) -> list[str]:
    return sorted(c for c in base.list_collection_names(filter={"type": "collection"}) if not c.startswith("system."))


def fotos_citadas(valor) -> Iterator[str]:
    """Los archivos de fotos/ que nombra un documento, en cualquier campo y a cualquier profundidad: así no se escapa
    ninguno (foto_ruta, comprobante_ruta, las dos de una lectura, el valor anterior en auditoría)."""
    if isinstance(valor, dict):
        for v in valor.values():
            yield from fotos_citadas(v)
    elif isinstance(valor, list):
        for v in valor:
            yield from fotos_citadas(v)
    elif isinstance(valor, str) and "fotos/" in valor:
        yield from [valor.removeprefix("fotos/")] if valor.startswith("fotos/") else re.findall(r"fotos/([\w.-]+)", valor)


def huella(ruta: Path) -> str:
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


def _escribir(z: zipfile.ZipFile, base: Database) -> None:
    documentos, citadas, bytes_base = {}, set(), 0
    for nombre in colecciones(base):
        cuantos = 0
        with z.open(f"base/{nombre}.json", "w", force_zip64=True) as f:
            for doc in base[nombre].find():
                linea = (",\n" if cuantos else "[\n") + json_util.dumps(doc, json_options=CON_TIPOS, ensure_ascii=False)
                bytes_base += f.write(linea.encode())
                citadas.update(fotos_citadas(doc))
                cuantos += 1
            bytes_base += f.write(b"\n]\n" if cuantos else b"[]\n")
        documentos[nombre] = cuantos

    # Las fotos van después de la base: así ninguna foto de un registro copiado puede faltar por haber llegado tarde.
    archivos = []
    for ruta in sorted(p for p in FOTOS_DIR.rglob("*") if p.is_file() and p.name != ".gitkeep"):
        nombre = ruta.relative_to(FOTOS_DIR).as_posix()
        contenido = ruta.read_bytes()
        es_imagen = ruta.suffix.lower() in IMAGENES     # ya vienen comprimidas
        z.writestr(f"fotos/{nombre}", contenido, zipfile.ZIP_STORED if es_imagen else zipfile.ZIP_DEFLATED)
        archivos.append({"archivo": nombre, "bytes": len(contenido), "sha256": hashlib.sha256(contenido).hexdigest(),
                         "modificado": datetime.fromtimestamp(ruta.stat().st_mtime, BOGOTA).isoformat()})
    imagenes = sum(Path(a["archivo"]).suffix.lower() in IMAGENES for a in archivos)
    manifiesto = {
        "fecha": ahora().isoformat(timespec="seconds"), "base": base.name,
        "documentos": sum(documentos.values()), "documentos_por_coleccion": documentos,
        "fotos": imagenes, "otros_archivos_de_fotos": len(archivos) - imagenes,
        "bytes_base": bytes_base, "bytes_fotos": sum(a["bytes"] for a in archivos),
        "fotos_que_faltan": sorted(citadas - {a["archivo"] for a in archivos}),
        "archivos_de_fotos": archivos}
    z.writestr(MANIFIESTO, json.dumps(manifiesto, ensure_ascii=False, indent=2))


def verificar(ruta: Path) -> dict:
    """Abre el ZIP, lee todo lo que trae y lo compara con su manifiesto. Devuelve el manifiesto."""
    try:
        with zipfile.ZipFile(ruta) as z:
            m = json.loads(z.read(MANIFIESTO))
            esperados = [MANIFIESTO, *(f"base/{c}.json" for c in m["documentos_por_coleccion"]),
                         *(f"fotos/{a['archivo']}" for a in m["archivos_de_fotos"])]
            if sorted(esperados) != sorted(z.namelist()):
                raise RespaldoMalo(f"no trae los archivos que dice el manifiesto: {sorted(set(esperados) ^ set(z.namelist()))[:5]}")
            for c, n in m["documentos_por_coleccion"].items():
                hay = len(json_util.loads(z.read(f"base/{c}.json"), json_options=CON_TIPOS))
                if hay != n:
                    raise RespaldoMalo(f"'{c}' trae {hay} documentos y el manifiesto dice {n}")
            for a in m["archivos_de_fotos"]:
                contenido = z.read(f"fotos/{a['archivo']}")
                if len(contenido) != a["bytes"] or hashlib.sha256(contenido).hexdigest() != a["sha256"]:
                    raise RespaldoMalo(f"la foto '{a['archivo']}' no es igual a la que se copió")
            imagenes = sum(Path(a["archivo"]).suffix.lower() in IMAGENES for a in m["archivos_de_fotos"])
            if (m["documentos"], m["fotos"]) != (sum(m["documentos_por_coleccion"].values()), imagenes):
                raise RespaldoMalo("los totales del manifiesto no cuadran con su detalle")
            return m
    except RespaldoMalo:
        raise
    except Exception as e:      # ZIP dañado, JSON cortado, manifiesto sin un campo: en todos los casos no sirve
        raise RespaldoMalo(f"no se pudo leer completo ({type(e).__name__}: {e})") from e


def respaldar(base: Database, destino: Path) -> tuple[Path, dict]:
    """Escribe y verifica el ZIP. Si algo falla, no queda ningún .zip nuevo."""
    destino = destino.resolve()
    if destino.is_relative_to(FOTOS_DIR.resolve()):
        raise SystemExit("ERROR: el destino no puede estar dentro de fotos/: el respaldo se copiaría a sí mismo.")
    destino.mkdir(parents=True, exist_ok=True)
    final = destino / f"respaldo_{base.name}_{ahora():%Y%m%d-%H%M%S}.zip"
    parcial = final.with_suffix(".parcial")
    try:
        with zipfile.ZipFile(parcial, "x", zipfile.ZIP_DEFLATED) as z:
            _escribir(z, base)
        manifiesto = verificar(parcial)
        parcial.rename(final)           # en Windows falla si ya existe: no pisa otro respaldo
    finally:
        parcial.unlink(missing_ok=True)
    return final, manifiesto


def ultimo_respaldo(carpeta: Path, base: str) -> Path | None:
    """El más reciente de esa base, por la fecha del nombre."""
    patron = re.compile(rf"respaldo_{re.escape(base)}_\d{{8}}-\d{{6}}\.zip")
    return max((p for p in carpeta.glob("respaldo_*.zip") if patron.fullmatch(p.name)), key=lambda p: p.name, default=None)


def resumen(ruta: Path, m: dict) -> None:
    con_datos = sum(1 for n in m["documentos_por_coleccion"].values() if n)
    print(f"Respaldo de la base '{m['base']}' listo y verificado.")
    print(f"  colecciones  {len(m['documentos_por_coleccion'])} ({con_datos} con datos)")
    print(f"  documentos   {m['documentos']}")
    print(f"  fotos        {m['fotos']} ({tamano(m['bytes_fotos'])}), más {m['otros_archivos_de_fotos']} lectura(s) sin confirmar u otros archivos")
    print(f"  ZIP          {tamano(ruta.stat().st_size)}")
    print(f"  ruta         {ruta}")
    if faltan := m["fotos_que_faltan"]:
        print(f"\nATENCIÓN: {len(faltan)} foto(s) que nombran los registros no están en fotos/, y por eso no van en el respaldo:")
        for f in faltan[:20]:
            print(f"  {f}")
        if len(faltan) > 20:
            print(f"  y {len(faltan) - 20} más (todas están en el manifiesto)")


def main() -> None:
    p = argparse.ArgumentParser(description="Respalda la base del .env y la carpeta fotos/ en un ZIP.")
    p.add_argument("--destino", type=Path, default=RESPALDOS_DIR, help="carpeta donde queda el ZIP (por defecto, respaldos/)")
    destino = p.parse_args().destino
    with conectar() as cliente:
        try:
            ruta, manifiesto = respaldar(cliente[db.MONGO_DB], destino)
        except (RespaldoMalo, OSError, PyMongoError) as e:
            raise SystemExit(f"ERROR: NO QUEDÓ RESPALDO. {e}") from e
    resumen(ruta, manifiesto)


if __name__ == "__main__":
    main()
