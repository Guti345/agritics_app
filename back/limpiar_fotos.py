"""Agritics · limpia de fotos/ lo que creó la lectura de recibos y ya nadie usa.

Uso (desde la raíz del repo):
    python back/limpiar_fotos.py                    LISTA qué se podría borrar. No toca nada.
    python back/limpiar_fotos.py --dias 60          lo mismo, con otra antigüedad (por defecto 30 días)
    python back/limpiar_fotos.py --borrar           borra, solo si el último respaldo ya tiene esos archivos

Se borra un archivo solo si cumple las tres cosas:
  1. lo creó la app al leer un recibo: la copia enderezada (<original>_norm_<clave>.jpg, con su original al lado) o la
     lectura sin confirmar (lectura_<clave>.json);
  2. ningún documento de ninguna colección lo nombra. Cuentan los registros anulados, las fotos anteriores que
     quedaron en auditoría y las dos fotos de cada lectura guardada; también las lecturas sin confirmar recientes;
  3. pasó de la antigüedad pedida.

Una foto original no se borra nunca. Las que no usa ningún registro se listan aparte, para que decida una persona.
Con --borrar queda limpieza_AAAAMMDD.json en respaldos/: qué se borró, qué se dejó y por qué.
"""

import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# Con `python back/limpiar_fotos.py`, Python solo ve back/; se agrega la raíz del repo.
_RAIZ = str(Path(__file__).resolve().parents[1])
if _RAIZ not in sys.path:
    sys.path.insert(0, _RAIZ)

from pymongo.database import Database  # noqa: E402
from pymongo.errors import PyMongoError  # noqa: E402

from back.app import database as db  # noqa: E402
from back.app.reglas.fotos import FOTOS_DIR  # noqa: E402
from back.app.schemas.tiempo import BOGOTA, ahora  # noqa: E402
from back.backup import (  # noqa: E402
    IMAGENES, RESPALDOS_DIR, RespaldoMalo, colecciones, conectar, fotos_citadas, huella, tamano, ultimo_respaldo, verificar,
)

# Los nombres que ponen ocr/normalizar.py (guardar), reglas/lecturas.py y routers/uploads.py.
NORMALIZADA = re.compile(r"(?P<original>.+)_norm_[A-Za-z0-9_-]{22}\.jpg")
LECTURA = re.compile(r"lectura_[A-Za-z0-9_-]{32}\.json")
SUBIDA = re.compile(r"\d{8}-\d{6}-\d{6}_.+")

BORRAR, EN_USO, RECIENTE, ORIGINAL, OTRO = "borrar", "en uso", "reciente", "original sin registro", "no se reconoce"


@dataclass
class Archivo:
    ruta: Path
    que: str
    motivo: str


def usos_en_la_base(base: Database) -> dict[str, set[str]]:
    """{archivo: quién lo nombra}. Se miran todos los documentos completos, no una lista de campos."""
    usos = defaultdict(set)
    for c in colecciones(base):
        for doc in base[c].find():
            quien = "auditoria (historial)" if c == db.AUDITORIA else f"{c} (anulado)" if doc.get("anulado") else c
            for nombre in fotos_citadas(doc):
                usos[nombre].add(quien)
    return usos


def clasificar(base: Database, dias: int) -> list[Archivo]:
    usos, hoy = usos_en_la_base(base), ahora()
    archivos = sorted(p for p in FOTOS_DIR.glob("*") if p.is_file() and p.name != ".gitkeep")
    edad = {p.name: (hoy - datetime.fromtimestamp(p.stat().st_mtime, BOGOTA)).days for p in archivos}

    # Una lectura sin confirmar que todavía no se va a borrar también está usando sus dos fotos.
    ilegibles = set()
    for p in archivos:
        if not LECTURA.fullmatch(p.name):
            continue
        try:
            fotos = list(fotos_citadas(json.loads(p.read_text(encoding="utf-8"))))
        except ValueError:
            ilegibles.add(p.name)
            continue
        if edad[p.name] <= dias or p.name in usos:
            for nombre in fotos:
                usos[nombre].add("una lectura sin confirmar")

    originales = {p.stem for p in archivos if p.suffix.lower() in IMAGENES}
    salida = []
    for p in archivos:
        normalizada = NORMALIZADA.fullmatch(p.name)
        es_lectura = bool(LECTURA.fullmatch(p.name)) and p.name not in ilegibles
        es_derivada = es_lectura or bool(normalizada and normalizada["original"] in originales)
        n = edad[p.name]
        if p.name in usos:
            que, motivo = EN_USO, "lo nombra " + ", ".join(sorted(usos[p.name]))
        elif es_derivada and n > dias:
            que = BORRAR
            motivo = f"{'lectura sin confirmar' if es_lectura else 'copia enderezada'} de hace {n} días que nadie usa"
        elif es_derivada:
            que, motivo = RECIENTE, f"nadie lo usa, pero tiene {n} días (se borra con más de {dias})"
        elif normalizada or p.name in ilegibles or p.suffix.lower() not in IMAGENES:
            que, motivo = OTRO, ("parece copia enderezada, pero su original no está" if normalizada
                                 else "lectura que no se puede abrir" if p.name in ilegibles else "no es una foto de la app")
        else:
            que = ORIGINAL
            motivo = f"de hace {n} días, ningún registro la usa" + ("" if SUBIDA.fullmatch(p.name) else "; no la subió la app")
        salida.append(Archivo(p, que, motivo))
    return salida


def listar(archivos: list[Archivo], dias: int) -> None:
    grupos = defaultdict(list)
    for a in archivos:
        grupos[a.que].append(a)
    titulos = ((BORRAR, f"SE PUEDEN BORRAR (derivados sin uso, con más de {dias} días)"),
               (ORIGINAL, "FOTOS ORIGINALES SIN REGISTRO (no se borran nunca: revísalas tú)"),
               (OTRO, "NO SE RECONOCEN (no se borran)"))
    for que, titulo in titulos:
        grupo = grupos[que]
        print(f"\n{titulo}: {len(grupo)}, {tamano(sum(a.ruta.stat().st_size for a in grupo))}")
        for a in grupo:
            print(f"  {a.ruta.name}  ({a.motivo})")
    print(f"\nSe quedan además {len(grupos[EN_USO])} en uso y {len(grupos[RECIENTE])} derivado(s) sin uso todavía recientes.")
    if archivos and not grupos[EN_USO]:
        print(f"OJO: ningún registro de la base '{db.MONGO_DB}' nombra estas fotos. ¿Es la base correcta?")


def exigir_respaldo(carpeta: Path, candidatos: list[Archivo]) -> tuple[Path, dict[str, str]]:
    """El respaldo más reciente de esta base tiene que servir y traer cada archivo, idéntico. Si no, no se borra nada."""
    ruta = ultimo_respaldo(carpeta, db.MONGO_DB)
    como = "Corre primero: python back/backup.py"
    if ruta is None:
        raise SystemExit(f"\nERROR: NO SE BORRÓ NADA. No hay ningún respaldo de la base '{db.MONGO_DB}' en {carpeta}.\n{como}")
    try:
        m = verificar(ruta)
    except RespaldoMalo as e:
        raise SystemExit(f"\nERROR: NO SE BORRÓ NADA. El respaldo más reciente ({ruta.name}) no sirve: {e}.\n{como}") from e
    respaldadas = {a["archivo"]: a["sha256"] for a in m["archivos_de_fotos"]}
    huellas = {a.ruta.name: huella(a.ruta) for a in candidatos}
    if faltan := [n for n, h in huellas.items() if respaldadas.get(n) != h]:
        raise SystemExit(f"\nERROR: NO SE BORRÓ NADA. El respaldo más reciente ({ruta.name}) no tiene {len(faltan)} de esos "
                         f"archivos, o los tiene distintos: {', '.join(faltan[:5])}.\n{como}")
    return ruta, huellas


def borrar(archivos: list[Archivo], dias: int, carpeta: Path) -> None:
    candidatos = [a for a in archivos if a.que == BORRAR]
    if not candidatos:
        print("\nNo hay nada para borrar.")
        return
    respaldo, huellas = exigir_respaldo(carpeta, candidatos)
    borrados, fallas = [], []
    try:
        for a in candidatos:
            ficha = {"archivo": a.ruta.name, "bytes": a.ruta.stat().st_size, "sha256": huellas[a.ruta.name], "motivo": a.motivo}
            try:
                a.ruta.unlink()
                borrados.append({**ficha, "borrado": ahora().isoformat(timespec="seconds")})
            except OSError as e:
                fallas.append({**ficha, "motivo": f"no se pudo borrar: {e}"})
    finally:                                # si se interrumpe, queda escrito lo que sí se borró
        informe = {
            "fecha": ahora().isoformat(timespec="seconds"), "base": db.MONGO_DB, "respaldo": respaldo.name,
            "criterio": f"copias enderezadas y lecturas sin confirmar, creadas por la app, que ningún documento nombra y con más de {dias} días",
            "dias": dias, "borrados": borrados,
            "se_dejaron": fallas + [{"archivo": a.ruta.name, "por_que": a.que, "motivo": a.motivo} for a in archivos if a.que != BORRAR]}
        nombre, n = f"limpieza_{ahora():%Y%m%d}", 2
        ruta = carpeta / f"{nombre}.json"
        while ruta.exists():                # otra limpieza el mismo día no pisa la anterior
            ruta, n = carpeta / f"{nombre}_{n}.json", n + 1
        ruta.write_text(json.dumps(informe, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nBorrados {len(borrados)} archivo(s), {tamano(sum(b['bytes'] for b in borrados))}. Siguen en el respaldo {respaldo.name}.")
    print(f"Informe: {ruta}")
    if fallas:
        raise SystemExit(f"ERROR: {len(fallas)} archivo(s) no se pudieron borrar; están en el informe.")


def _dias(texto: str) -> int:
    if not texto.isdigit() or int(texto) < 1:
        raise argparse.ArgumentTypeError("tiene que ser un número entero de 1 en adelante")
    return int(texto)


def main() -> None:
    p = argparse.ArgumentParser(description="Lista (o borra, con --borrar) los derivados de fotos/ que ya nadie usa.")
    p.add_argument("--dias", type=_dias, default=30, help="antigüedad mínima para borrar (por defecto 30)")
    p.add_argument("--borrar", action="store_true", help="borra de verdad; exige un respaldo que ya tenga esos archivos")
    p.add_argument("--respaldos", type=Path, default=RESPALDOS_DIR, help="carpeta de los respaldos (por defecto, respaldos/)")
    args = p.parse_args()
    with conectar() as cliente:
        try:
            archivos = clasificar(cliente[db.MONGO_DB], args.dias)
        except PyMongoError as e:           # sin saber qué está en uso no se borra nada
            raise SystemExit(f"ERROR: no se pudo leer la base completa. No se borró nada. {e}") from e
    print(f"fotos/ contra la base '{db.MONGO_DB}': {len(archivos)} archivo(s). {'BORRAR' if args.borrar else 'SOLO LISTA: no se toca nada'}")
    listar(archivos, args.dias)
    if args.borrar:
        borrar(archivos, args.dias, args.respaldos)
    elif any(a.que == BORRAR for a in archivos):
        print("\nNo se borró nada. Para borrar los del primer grupo: python back/limpiar_fotos.py --borrar")


if __name__ == "__main__":
    main()
