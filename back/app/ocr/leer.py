"""Lee cada campo del recibo por su ANCLA: busca la etiqueta impresa, toma la tinta que hay en el
lugar que dice la plantilla ("a la derecha, en su misma fila") y pasa solo ese pedazo a Tesseract.

Cada campo se lee varias veces, con preparaciones distintas de la imagen. La confianza es el promedio
de Tesseract en las lecturas que coinciden (las que no coinciden cuentan cero), y las demás quedan como
alternativas para que `validar` desempate. Lo que no se pudo leer queda en None con su motivo: nunca en cero.
"""

import os
import re
import shutil
import statistics
import tempfile
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher
from itertools import product
from pathlib import Path

import cv2
import numpy as np
import pytesseract

from .normalizar import Pagina

IDIOMA_TEXTO, IDIOMA_NUMEROS = "spa", "eng"
CONFIANZA_BAJA = 0.80        # por debajo, el campo sale marcado para revisar
HILOS = min(4, os.cpu_count() or 2)
os.environ.setdefault("OMP_THREAD_LIMIT", "1")   # ya se reparte en HILOS; con más, cada Tesseract estorba al otro

# Lista blanca de caracteres por tipo de campo (None: texto libre, en español).
CARACTERES = {
    "numero": "0123456789", "entero": "0123456789,.", "decimal": "0123456789,.", "porcentaje": "0123456789,.%",
    "dinero": "0123456789,.$-", "fecha": "0123456789/", "texto": None, "opcion": None,
}


class TesseractNoDisponible(Exception):
    """Falta Tesseract o un idioma; el mensaje dice qué falta y cómo instalarlo."""


@dataclass
class Palabra:
    texto: str
    x: int
    y: int
    w: int
    h: int
    confianza: float


@dataclass
class Ancla:
    x0: int
    y0: int
    x1: int
    y1: int
    parecido: float
    alto: float

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class Campo:
    campo: str
    tipo: str
    estado: str = "sin_ancla"      # leido | normalizado (de una lista cerrada) | vacio | ilegible | sin_ancla | a_mano
    #                                | derivado (calculado, no leído)
    valor: object = None
    confianza: float | None = None
    texto: str = ""                # lo que dijo Tesseract, tal cual
    alternativas: list = field(default_factory=list)
    caja: tuple[int, int, int, int] | None = None   # x0, y0, x1, y1 en la hoja enderezada
    motivo: str = ""
    reglas: tuple[str, ...] = ()
    concepto: str | None = None
    opcional: bool = False
    corregido_por_aritmetica: bool = False
    lectura_original: object = None
    filas: int | None = None       # en una tabla que no se lee: cuántas filas trae el papel

    @property
    def dudoso(self) -> bool:
        """Para resaltar en pantalla. Un campo opcional vacío en el papel no es una duda."""
        if self.estado == "vacio" and self.opcional:
            return False
        if self.estado == "normalizado":
            return False
        return self.estado != "leido" or self.corregido_por_aritmetica or (self.confianza or 0) < CONFIANZA_BAJA


# ── Tesseract ──────────────────────────────────────────────────────────────────

def comprobar_tesseract() -> None:
    ruta = os.getenv("TESSERACT_CMD", "").strip().strip('"') or shutil.which("tesseract") or ""
    if not ruta or not (Path(ruta).is_file() or shutil.which(ruta)):
        raise TesseractNoDisponible(
            (f"No existe el Tesseract que indica TESSERACT_CMD ({ruta}). " if ruta else "Falta Tesseract, el lector de recibos. ")
            + "En Windows instálalo desde github.com/UB-Mannheim/tesseract y escribe en el .env "
              r"TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe; en Linux: apt install tesseract-ocr tesseract-ocr-spa")
    pytesseract.pytesseract.tesseract_cmd = ruta
    try:
        idiomas = set(pytesseract.get_languages())
    except (pytesseract.TesseractError, OSError) as e:
        raise TesseractNoDisponible(f"Tesseract está en {ruta} pero no responde: reinstálalo") from e
    if faltan := {IDIOMA_TEXTO, IDIOMA_NUMEROS} - idiomas:
        archivos = " y ".join(f"{i}.traineddata" for i in sorted(faltan))
        raise TesseractNoDisponible(
            f"A Tesseract le falta {archivos}: descárgalo de github.com/tesseract-ocr/tessdata_fast y cópialo en la "
            f"carpeta tessdata ({Path(ruta).parent / 'tessdata'}); en Linux: apt install tesseract-ocr-spa")


def _tesseract(imagenes: list[np.ndarray], idioma: str, psm: int, caracteres: str | None) -> list[list[Palabra]]:
    """Lee varias imágenes con una sola carga de Tesseract. Devuelve las palabras de cada una."""
    opciones = f"--psm {psm} --dpi 300" + (f" -c tessedit_char_whitelist={caracteres}" if caracteres else "")
    with tempfile.TemporaryDirectory(prefix="agritics_ocr_") as carpeta:
        rutas = []
        for i, im in enumerate(imagenes):
            rutas.append(str(Path(carpeta) / f"{i:03d}.png"))
            cv2.imencode(".png", im)[1].tofile(rutas[-1])
        lista = Path(carpeta) / "lista.txt"
        lista.write_text("\n".join(rutas), encoding="utf-8")
        d = pytesseract.image_to_data(str(lista), lang=idioma, config=opciones, timeout=60,
                                      output_type=pytesseract.Output.DICT)
    paginas: list[list[Palabra]] = [[] for _ in imagenes]
    for i, texto in enumerate(d["text"]):
        if str(texto).strip() and float(d["conf"][i]) >= 0:
            paginas[d["page_num"][i] - 1].append(Palabra(
                str(texto).strip(), d["left"][i], d["top"][i], d["width"][i], d["height"][i], float(d["conf"][i]) / 100))
    return paginas


# ── Anclas ─────────────────────────────────────────────────────────────────────

def _cerrar(gris: np.ndarray, ancho: int, alto: int, suavizado: float) -> np.ndarray:
    """Cierra los puntos de la impresora de aguja: con tinta oscura, dilatar y luego erosionar es un OPEN."""
    n = cv2.morphologyEx(gris, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ancho, alto)))
    return cv2.GaussianBlur(n, (0, 0), suavizado)


def _redimensionar(im: np.ndarray, f: float) -> np.ndarray:
    return cv2.resize(im, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC if f > 1 else cv2.INTER_AREA)


def palabras_de(pagina: Pagina) -> list[list[Palabra]]:
    """Las palabras de la hoja completa, en varias pasadas. Solo sirven para ubicar las etiquetas."""
    g = pagina.gris
    if pagina.matricial:
        suave = cv2.GaussianBlur(g, (0, 0), 1.6)
        pasadas = [(suave, 1.0), (_cerrar(_redimensionar(g, 1.5), 4, 6, 1), 1.5), (_redimensionar(suave, .7), .7)]
    else:
        pasadas = [(g, 1.0), (_redimensionar(g, .75), .75)]
    with ThreadPoolExecutor(HILOS) as hilos:
        lecturas = list(hilos.map(lambda p: _tesseract([p[0]], IDIOMA_TEXTO, 11, None)[0], pasadas))
    return [[Palabra(p.texto, round(p.x / f), round(p.y / f), round(p.w / f), round(p.h / f), p.confianza) for p in ps]
            for ps, (_, f) in zip(lecturas, pasadas)]


def _llano(t: str) -> str:
    """'BONIFICACION CAFÉ' -> 'BONIFICACIONCAFE': sin tildes, signos ni espacios."""
    t = unicodedata.normalize("NFKD", t.replace("°", "").replace("º", "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9@]", "", t.upper())


def _candidatas(texto: str, pasadas: list[list[Palabra]]) -> list[Ancla]:
    """Dónde aparece la etiqueta, aceptando errores de lectura en las largas y ninguno en las cortas."""
    meta = _llano(texto)
    minimo = 1.0 if len(meta) <= 3 else 0.75
    halladas = []
    for palabras in pasadas:
        for i, primera in enumerate(palabras):
            alto = max(primera.h, 12)
            fila = sorted((p for p in palabras if p.x >= primera.x and
                           abs((p.y + p.h / 2) - (primera.y + primera.h / 2)) < 0.7 * alto), key=lambda p: p.x)
            tramo, junto, mejor = [], "", None
            for p in fila:
                if tramo and p.x - (tramo[-1].x + tramo[-1].w) > 2.5 * alto:
                    break
                tramo.append(p)
                junto += _llano(p.texto)
                if len(junto) > 1.4 * len(meta) + 2:
                    break
                r = SequenceMatcher(None, junto, meta, autojunk=False).ratio()
                if r >= minimo and (mejor is None or r > mejor[0]):
                    mejor = (r, list(tramo))
            if mejor:
                r, t = mejor
                fin = min([t[-1].x + t[-1].w, *(p.x for p in fila if p.x > t[-1].x)])   # sin invadir lo que sigue
                igual = " ".join(p.texto for p in t)[:len(texto)] == texto      # "Calidad" frente a "CALIDAD"
                halladas.append(Ancla(min(p.x for p in t), round(statistics.median(p.y for p in t)),
                                      fin, round(statistics.median(p.y + p.h for p in t)),
                                      r + (0.03 if igual else 0), min(max(statistics.median(p.h for p in t), 16), 36)))
    return sorted(halladas, key=lambda a: -a.parecido)


def _se_montan(a: Ancla, b: Ancla) -> bool:
    ancho = min(a.x1, b.x1) - max(a.x0, b.x0)
    alto = min(a.y1, b.y1) - max(a.y0, b.y0)
    return ancho > 0.4 * min(a.x1 - a.x0, b.x1 - b.x0) and alto > 0.3 * min(a.y1 - a.y0, b.y1 - b.y0)


def ubicar_anclas(textos: list[str], pasadas: list[list[Palabra]], ocupadas: tuple[str, ...] = ()) -> dict[str, Ancla]:
    """Primero las etiquetas largas, para que "BROCA" no caiga sobre "BROCA COMPENSADA". `ocupadas` son
    textos del formato que se parecen a una etiqueta y no lo son."""
    anclas: dict[str, Ancla] = {}
    todas = {t: _candidatas(t, pasadas) for t in {*textos, *ocupadas}}
    # Si "PR KG CP.HUMEDO" está tapada, se parece a "PR @ CP.HUMEDO", que sí está: ese lugar es de la que más coincide.
    def de_otra(t: str, c: Ancla) -> bool:
        largo = len(_llano(t))
        return any(o.parecido > c.parecido and _se_montan(o, c) for otro, cs in todas.items()
                   if otro != t and 0.7 <= len(_llano(otro)) / largo <= 1.4 for o in cs)
    for t in sorted(todas, key=lambda t: -len(_llano(t))):
        halladas = todas[t]
        for c in halladas:
            if not any(_se_montan(c, a) for a in anclas.values()) and not de_otra(t, c):
                # la misma etiqueta en las otras pasadas: la mediana descarta un borde mal puesto
                m = [o for o in halladas if o.parecido >= c.parecido - 0.15 and _se_montan(o, c)]
                x0, y0, x1, y1 = (round(statistics.median_low(getattr(o, k) for o in m)) for k in ("x0", "y0", "x1", "y1"))
                anclas[t] = Ancla(x0, y0, x1, y1, c.parecido, statistics.median_low(o.alto for o in m))
                break
    return anclas


# ── Tinta: qué hay en el lugar del campo ───────────────────────────────────────

Caja = tuple[int, int, int, int]


def _grupos(pagina: Pagina, x0: float, x1: float, cy: float, alto: float, separacion: float = 0.8) -> list[Caja]:
    """Los grupos de tinta de una fila entre x0 y x1, de izquierda a derecha."""
    c = pagina.componentes
    x0, x1 = max(x0, pagina.marco[0] - 4), min(x1, pagina.marco[1] + 4)
    medio = c[:, 1] + c[:, 3] / 2
    dentro = (c[:, 0] >= x0) & (c[:, 0] + c[:, 2] <= x1) & (np.abs(medio - cy) <= 0.75 * alto) & (c[:, 3] <= 2.2 * alto)
    letras = c[dentro & (c[:, 3] >= (0.3 if pagina.matricial else 0.5) * alto)]
    if not len(letras):
        return []
    arriba, abajo = np.percentile(letras[:, 1], 20), np.percentile(letras[:, 1] + letras[:, 3], 80)
    todo = c[(c[:, 0] >= x0) & (c[:, 0] + c[:, 2] <= x1) & (medio >= arriba - 2) & (medio <= abajo + 0.35 * alto)
             & (c[:, 3] <= 2.2 * alto)]
    grupos: list[list[int]] = []
    for x, y, w, h, _ in todo[todo[:, 0].argsort()]:
        if grupos and x - grupos[-1][2] <= separacion * alto:
            g = grupos[-1]
            g[1], g[2], g[3] = min(g[1], y), max(g[2], x + w), max(g[3], y + h)
        else:
            grupos.append([x, y, x + w, y + h])
    # un punto suelto o una mancha no es un dato
    return [tuple(int(v) for v in g) for g in grupos if g[3] - g[1] >= (0.25 if pagina.matricial else 0.4) * alto]


def _filas(pagina: Pagina, x0: float, x1: float, y0: float, y1: float, alto: float) -> list[tuple[float, float]]:
    """Las filas con texto dentro de una zona: (centro, alto)."""
    zona = pagina.tinta[max(int(y0), 0):int(y1), max(int(x0), 0):int(x1)]
    con = np.flatnonzero((zona > 0).sum(axis=1) >= 3)
    filas, salto = [], (0.5 if pagina.matricial else 0.35) * alto     # aguja: la fila puede salir partida
    for y in con:
        if filas and y - filas[-1][1] <= salto:
            filas[-1][1] = y
        else:
            filas.append([y, y])
    return [(y0 + (a + b) / 2, b - a + 1) for a, b in filas if b - a + 1 >= 0.5 * alto]


def _quitar_pesos(pagina: Pagina, caja: Caja) -> tuple[Caja, str]:
    """Separa el "$" y el menos que va antes ("-$ 44.457") y devuelve solo las cifras y lo que quitó.
    Tesseract confunde el "$" con un 8 o un 5, y con él no da una confianza que sirva."""
    c = pagina.componentes
    c = c[(c[:, 0] >= caja[0]) & (c[:, 0] + c[:, 2] <= caja[2]) & (c[:, 1] >= caja[1]) & (c[:, 1] + c[:, 3] <= caja[3])]
    c = c[c[:, 0].argsort()]
    altos = [i for i in range(len(c)) if c[i][3] > 0.5 * (caja[3] - caja[1])]
    if len(altos) < 2:
        return caja, ""
    pesos, cifras = c[altos[0]], c[altos[1]:]
    if pesos[3] < 1.08 * np.median(c[altos[1:], 3]) or altos[0] > 1:      # el "$" sobresale de las cifras
        return caja, ""
    signo = "-$ " if altos[0] == 1 and c[0][2] > c[0][3] or _menos_pegado(pagina, pesos) else "$ "
    return (int(cifras[0][0]), int(cifras[:, 1].min()), caja[2], int((cifras[:, 1] + cifras[:, 3]).max())), signo


def _menos_pegado(pagina: Pagina, pesos: np.ndarray) -> bool:
    """El menos puede tocar al "$" y quedar en un solo trazo: se nota en que empieza con una raya baja y larga."""
    x, y, w, h = (int(v) for v in pesos[:4])
    trazo = pagina.tinta[y:y + h, x:x + w] > 0
    raya = 0
    for columna in trazo.T:
        filas = np.flatnonzero(columna)
        if not len(filas) or filas[-1] - filas[0] + 1 > 0.35 * h or not 0.25 * h < filas.mean() < 0.75 * h:
            break
        raya += 1
    return raya >= 0.2 * h


# ── De la lectura al valor ─────────────────────────────────────────────────────

def _numero(t: str, con_signo: bool = False) -> float | None:
    """'$ 1.879.707' -> 1879707; '271,50' -> 271.5. Con tres cifras después del último separador es de
    miles; con una o dos, decimal. Cualquier otra forma no es un número de estos recibos."""
    t = t.replace("$", "").replace("%", "").replace(" ", "")
    negativo = t.startswith("-")
    t = t.strip("-.,")
    if not re.fullmatch(r"\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?", t):
        return None
    m = re.fullmatch(r"(.*)[.,](\d{1,2})", t)
    entero, decimal = m.groups() if m else (t, "0")
    v = float(f"{re.sub(r'[.,]', '', entero)}.{decimal}")
    return -v if negativo and con_signo else v


def _valor(tipo: str, texto: str, p: dict) -> object:
    """El valor con su tipo, o None si lo leído no puede ser un dato de ese campo."""
    t = texto.strip()
    if tipo == "texto":
        t = re.sub(r"^[^\w]+|[^\w.)%]+$", "", t)
        return t if len(_llano(t)) >= 2 else None
    if tipo == "opcion":                     # lista cerrada: "Efectiva" solo puede ser "Efectivo"
        r, opcion = max((SequenceMatcher(None, _llano(t), _llano(o), autojunk=False).ratio(), o) for o in p["opciones"])
        return opcion if r >= 0.7 else None
    if tipo == "numero":
        minimo, maximo = p.get("digitos", (1, 20))
        t = t.replace(" ", "")
        return t if t.isdigit() and minimo <= len(t) <= maximo else None
    if tipo == "fecha":
        m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", t.replace(" ", ""))
        return _fecha(*m.groups()) if m else None
    v = _numero(t, con_signo=tipo == "dinero")
    if v is None:
        return None
    if tipo == "entero":
        return int(v) if v == int(v) else None
    if tipo == "porcentaje" and v > 100:
        return None
    return abs(v) if p.get("signo") == "positivo" else -v if p.get("quitado") == "-$ " else v


def _fecha(d: str, m: str, a: str) -> str | None:
    try:
        f = date(int(a), int(m), int(d))
    except ValueError:
        return None
    return f.isoformat() if f.year >= 2000 else None


def _variantes(pagina: Pagina, caja: Caja) -> list[np.ndarray]:
    """El recorte del campo, preparado de varias formas."""
    x0, y0, x1, y1 = caja
    g = pagina.gris[max(y0 - 3, 0):y1 + 4, max(x0 - 3, 0):x1 + 4]
    f = 40 / max(y1 - y0, 12)
    borde = lambda im: cv2.copyMakeBorder(im, 22, 22, 22, 22, cv2.BORDER_CONSTANT, value=255)  # noqa: E731
    if pagina.matricial:
        # Ninguna preparación lee bien todos los dígitos de aguja: van varias y desempata la aritmética.
        doble = _redimensionar(g, 2)
        suave = cv2.GaussianBlur(doble, (0, 0), 2)
        _, umbral = cv2.threshold(suave, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        return [borde(_redimensionar(im, alto * f / 80)) for im, alto in (   # alto final de las cifras, en px
            (suave, 30), (umbral, 20), (_cerrar(doble, 3, 5, 1.2), 34), (_cerrar(doble, 4, 6, 1.5), 36),
            (_cerrar(doble, 4, 6, 1.5), 15), (_cerrar(doble, 9, 9, 3), 20), (_cerrar(doble, 9, 9, 3), 36))]
    doble = _redimensionar(g, 2)
    fina, suave = cv2.GaussianBlur(doble, (0, 0), .6), cv2.GaussianBlur(doble, (0, 0), 1.5)
    _, umbral = cv2.threshold(suave, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return [borde(_redimensionar(im, alto * f / 80)) for im, alto in ((fina, 40), (suave, 32), (umbral, 40), (fina, 24))]


def _resolver(campo: Campo, p: dict, lecturas: list[list[Palabra]]) -> None:
    """Junta las lecturas del mismo recorte: gana el valor con más respaldo, las demás son alternativas."""
    respaldo: dict[object, float] = {}
    veces: dict[object, int] = {}
    textos: dict[object, str] = {}
    crudos = []
    for palabras in lecturas:
        texto = " ".join(x.texto for x in palabras)
        crudos.append(texto)
        v = _valor(p["tipo"], texto, p)
        if v is None:
            continue
        clave = _llano(v) if p["tipo"] == "texto" else v     # "Efectivo" y "Efectivo." son la misma lectura
        respaldo[clave] = respaldo.get(clave, 0) + min(x.confianza for x in palabras) / len(lecturas)
        veces[clave] = veces.get(clave, 0) + 1
        textos.setdefault(clave, (v, texto))
    orden = sorted(respaldo, key=lambda k: (-respaldo[k], -veces[k]))
    # Una lectura que nadie más repite no es un dato: el campo queda vacío y las lecturas, como pista.
    if not orden or veces[orden[0]] < max(2, len(lecturas) / 4):
        campo.estado, campo.texto = "ilegible", max(crudos, key=len, default="")
        campo.alternativas = [textos[k][0] for k in orden]
        campo.motivo = ("Las lecturas no coinciden entre sí" if orden else "Hay algo escrito, pero no se pudo leer")
        return
    campo.estado = "leido"
    campo.valor, campo.texto = textos[orden[0]][0], p.get("quitado", "") + textos[orden[0]][1]
    campo.confianza = round(respaldo[orden[0]], 3)
    campo.alternativas = [textos[k][0] for k in orden[1:]]
    if p["tipo"] == "opcion" and not campo.alternativas:    # si unas lecturas dan una opción y otras otra, sí es una duda
        campo.estado = "normalizado"
        campo.motivo = f"Normalizado con la lista: el lector vio «{textos[orden[0]][1]}»"


# ── Lectura por plantilla ──────────────────────────────────────────────────────

def _cajas_del_campo(pagina: Pagina, p: dict, anclas: dict[str, Ancla]) -> tuple[Ancla | None, list[Caja]]:
    a = anclas.get(p["ancla"])
    if a is None:
        return None, []
    alto, sep = a.alto * p.get("alto", 1), p.get("separacion", 0.8)
    derecha = pagina.color.shape[1]
    if (h := p.get("hasta")) and h in anclas:
        derecha = anclas[h].x0 - 4
    lugar = p["lugar"]
    if lugar == "derecha":
        grupos = _grupos(pagina, a.x1 + 3, derecha, a.cy, alto, sep)
    elif lugar == "izquierda":
        grupos = _grupos(pagina, 0, a.x0 - 3, a.cy, alto, sep)[::-1]       # primero el más cercano
    elif lugar == "columna":
        c = anclas.get(f"columna:{p['columna']}")
        if c is None:
            return None, []
        centro = (c.x0 + c.x1) / 2
        grupos = [g for g in _grupos(pagina, a.x1 + 3, derecha, a.cy, alto, sep) if g[0] - alto <= centro <= g[2] + alto]
    elif lugar == "debajo":
        centro, grupos = (a.x0 + a.x1) / 2, []
        techo, piso = a.y1 + 2, a.y1 + 3.2 * a.alto
        linea = np.flatnonzero(pagina.renglones[techo:int(piso), int(centro) - 20:int(centro) + 20].any(axis=1))
        if len(linea):                                                      # sin salirse del recuadro de la etiqueta
            piso = techo + linea[0]
        for cy, h in _filas(pagina, a.x0, a.x1, techo - 1, piso, a.alto):
            grupos = [g for g in _grupos(pagina, a.x0 - a.alto, a.x1 + a.alto, cy, h, sep) if g[0] <= centro <= g[2]]
            break
    else:                                                                   # fila_siguiente
        filas = _filas(pagina, pagina.marco[0] + 4, pagina.marco[1] - 4, a.y1 + 0.4 * a.alto, a.y1 + 3 * a.alto, a.alto)
        grupos = _grupos(pagina, 0, derecha, filas[0][0], a.alto, sep) if filas else []
    # lo que ya es otra etiqueta no es el valor de esta
    otras = [o for o in anclas.values() if o is not a]
    limpios = []
    for g in grupos:
        if any(_se_montan(Ancla(*g, 0, 0), o) for o in otras):
            if lugar in ("derecha", "izquierda"):
                break
            continue
        limpios.append(g)
    return a, limpios[-1:] if p.get("cual") == "ultimo" else limpios[:1]


# ── Fecha en casillas (D | M | A) ──────────────────────────────────────────────

@dataclass
class _Casilla:
    """Una casilla de la fecha: su recuadro completo y, si los dígitos se ven separados, cada uno por su lado."""
    nombre: str
    caja: Caja
    digitos: tuple[int, int]
    rango: tuple[int, int]
    sueltos: list[Caja | None] = field(default_factory=list)     # None: es un 1, por la forma


def _letras_de_casilla(pagina: Pagina, p: dict, anclas: dict[str, Ancla], pasadas: list[list[Palabra]]) -> list[Ancla]:
    """El ancla de cada casilla es su letra impresa. Una letra suelta aparece en cualquier parte de la hoja: valen
    las que están en una misma fila, en orden y a distancias parecidas. Si alguna no se leyó, su lugar lo da la
    tinta: son los tres primeros grupos de la fila del encabezado."""
    halladas = [_candidatas(c["ancla"], pasadas) for c in p["casillas"]]
    for d, m, a in product(*halladas):
        paso1, paso2 = m.x0 - d.x1, a.x0 - m.x1
        if (paso1 > 0 and paso2 > 0 and max(abs(m.cy - d.cy), abs(a.cy - d.cy)) < 0.6 * d.alto
                and max(paso1, paso2) < 2.5 * min(paso1, paso2) and a.x1 - d.x0 < 0.25 * pagina.color.shape[1]):
            return [d, m, a]
    if (fila := anclas.get(p["ancla"])) is None:
        return []
    c = pagina.componentes                   # una letra mayúscula: casi tan ancha como alta
    c = c[(c[:, 0] >= pagina.marco[0]) & (c[:, 0] + c[:, 2] < fila.x0) & (np.abs(c[:, 1] + c[:, 3] / 2 - fila.cy) < 0.5 * fila.alto)
          & (c[:, 3] >= 12) & (c[:, 3] <= 36) & (c[:, 2] >= 0.6 * c[:, 3]) & (c[:, 2] <= 1.6 * c[:, 3])]
    c = c[c[:, 0].argsort()][:3]
    return [Ancla(int(x), int(y), int(x + w), int(y + h), 0, float(h)) for x, y, w, h, _ in c] if len(c) == 3 else []


def _trazos(pagina: Pagina, x0: float, x1: float, y0: float, y1: float, alto: float) -> np.ndarray:
    """Los trazos del tamaño de una letra dentro de una zona, de izquierda a derecha. Sin los restos de las líneas de
    la tabla, que son más altos que el renglón o demasiado finos."""
    c = pagina.componentes
    c = c[(c[:, 0] >= x0) & (c[:, 0] + c[:, 2] <= x1) & (c[:, 1] >= y0) & (c[:, 1] + c[:, 3] <= y1)
          & (c[:, 3] <= 1.4 * alto) & (c[:, 2] >= 0.25 * alto)]
    return c[c[:, 0].argsort()]


def _casillas_de_fecha(pagina: Pagina, p: dict, anclas: dict[str, Ancla], pasadas: list[list[Palabra]]) -> tuple[bool, list[_Casilla]]:
    """Por cada letra, lo escrito debajo de ella. Devuelve si se hallaron las letras y las casillas con tinta."""
    letras = _letras_de_casilla(pagina, p, anclas, pasadas)
    if not letras:
        return False, []
    centros = [(a.x0 + a.x1) / 2 for a in letras]
    medio = min(centros[1] - centros[0], centros[2] - centros[1]) / 2
    casillas = []
    for a, x, c in zip(letras, centros, p["casillas"]):
        t = _trazos(pagina, x - medio, x + medio, a.y1 + 2, a.y1 + 3.2 * a.alto, a.alto)
        altos = t[t[:, 3] >= 0.6 * a.alto]
        if len(altos):
            cy = (altos[:, 1] + altos[:, 3] / 2).min()                   # la primera fila debajo de la letra
            t = t[np.abs(t[:, 1] + t[:, 3] / 2 - cy) < 0.6 * a.alto]
            caja = tuple(int(v) for v in (t[:, 0].min(), t[:, 1].min(), (t[:, 0] + t[:, 2]).max(), (t[:, 1] + t[:, 3]).max()))
            casillas.append(_Casilla(c["nombre"], caja, tuple(c["digitos"]), tuple(c["rango"]), _digitos_sueltos(t, caja)))
    return True, casillas


def _digitos_sueltos(trazos: np.ndarray, caja: Caja) -> list[Caja | None]:
    """Los dígitos de aguja que se ven separados. Tesseract no lee un "11" impreso en aguja (le parecen rayas), pero
    en letra de ancho fijo el 1 es el único dígito más angosto que la mitad de su alto: ese se conoce por la forma.
    Solo si hay tantos trazos como dígitos caben en el ancho; así medio "0" roto no pasa por 1."""
    alto = caja[3] - caja[1]
    if (trazos[:, 3] < 0.7 * alto).any() or len(trazos) != round((caja[2] - caja[0]) / (0.6 * alto)):
        return []
    return [None if w < 0.5 * h else (int(x), int(y), int(x + w), int(y + h)) for x, y, w, h, _ in trazos]


def leer_campos(pagina: Pagina, plantilla: dict, tipo: str, pasadas: list[list[Palabra]]) -> dict[str, Campo]:
    """Todos los campos de la plantilla para ese tipo de documento, leídos o con el motivo de por qué no."""
    definidos = [p for p in [*plantilla["campos"], *([plantilla["codigo"]] if "codigo" in plantilla else [])]
                 if p.get("solo", tipo) == tipo]
    tablas = plantilla.get("tablas", [])
    textos = [p["ancla"] for p in definidos if "encima_de" not in p]
    for t in tablas:
        textos += [*t["debajo_de"], t["encima_de"], *(t[k] for k in ("hasta", "desde") if k in t)]
    if encabezado := plantilla.get("encabezado_columnas"):
        textos.append(encabezado)
    anclas = ubicar_anclas(textos, pasadas, tuple(plantilla.get("no_son_etiquetas", ())))
    _anclas_de_columna(anclas, definidos, encabezado, pasadas)
    for p in definidos:                      # etiquetas cortas que se repiten: la que está encima de otra
        if (debajo := anclas.get(p.get("encima_de"))) is not None:
            arriba = [c for c in _candidatas(p["ancla"], pasadas) if c.y1 < debajo.y0 - 2 * debajo.alto]
            if arriba:
                anclas[p["ancla"]] = max(arriba, key=lambda c: c.x0)

    campos: dict[str, Campo] = {}
    recortes: list[tuple[Campo, dict, list[Caja]]] = []
    caja_de = lambda cajas: (min(k[0] for k in cajas), min(k[1] for k in cajas),  # noqa: E731
                             max(k[2] for k in cajas), max(k[3] for k in cajas))

    def pedir(nombre: str, p: dict, cajas: list[Caja], hay_ancla: bool) -> None:
        c = Campo(nombre, p["tipo"], reglas=tuple(p.get("reglas", ())), concepto=p.get("concepto"),
                  opcional=p.get("opcional", False))
        campos[nombre] = c
        if not hay_ancla:
            c.motivo = p.get("sin_ancla") or f"No se encontró la etiqueta {p.get('ancla', '')} en la foto".replace("  ", " ")
        elif not cajas:
            c.estado, c.motivo = "vacio", "No hay nada escrito en ese lugar"
        elif "a_mano" in p:                 # se muestra el pedazo de la foto para escribirlo, pero no se lee
            c.estado, c.motivo, c.caja = "a_mano", p["a_mano"], caja_de(cajas)
        else:
            c.caja = caja_de(cajas)
            if p["tipo"] == "dinero":
                cifras, quitado = _quitar_pesos(pagina, cajas[0])
                p, cajas = {**p, "quitado": quitado}, [cifras]
            recortes.append((c, p, cajas))

    for p in definidos:
        if p["tipo"] == "fecha_casillas":
            hay, casillas = _casillas_de_fecha(pagina, p, anclas, pasadas)
            pedir(p["campo"], {**p, "casillas": casillas}, [c.caja for c in casillas], hay)
            continue
        a, cajas = _cajas_del_campo(pagina, p, anclas)
        pedir(p["campo"], p, cajas, a is not None)
    for t in tablas:
        filas = _filas_de_tabla(pagina, t, anclas)
        if "a_mano" in t:                   # solo se cuentan las filas y se guarda el pedazo de la foto
            campos[t["campo"]] = c = Campo(t["campo"], "tabla", estado="a_mano", motivo=t["a_mano"], filas=len(filas) or None)
            c.caja = caja_de([k for f in filas for k in f if k]) if filas else None
            continue
        for i, (primera, ultima) in enumerate(filas):
            for p, caja in ((t["primera"], primera), (t["ultima"], ultima)):
                if len(filas) == 1 and "si_es_una" in p:
                    p = {**p, "a_mano": p["si_es_una"]}
                pedir(f"{t['campo']}[{i}].{p['campo']}", p, [caja] if caja else [], True)

    _leer_recortes(pagina, recortes)
    for nombre, motivo in plantilla.get("no_se_leen", {}).items():
        campos[nombre] = Campo(nombre, "texto", estado="a_mano", motivo=motivo)
    return campos


def _anclas_de_columna(anclas: dict, definidos: list[dict], encabezado: str | None, pasadas) -> None:
    """CARGA, ARROBA y Kg se repiten en la hoja: valen las que están en la fila del encabezado."""
    fila = anclas.get(encabezado) if encabezado else None
    if fila is None:
        return
    for nombre in {p["columna"] for p in definidos if "columna" in p}:
        enfila = [c for c in _candidatas(nombre, pasadas) if abs(c.cy - fila.cy) < fila.alto and c.x0 > fila.x1]
        if enfila:
            anclas[f"columna:{nombre}"] = min(enfila, key=lambda c: c.x0)


def _filas_de_tabla(pagina: Pagina, t: dict, anclas: dict[str, Ancla]) -> list[tuple[Caja | None, Caja | None]]:
    """Una fila por cada dato de la primera columna; el valor es lo último escrito en la misma fila."""
    techo = next((anclas[a] for a in t["debajo_de"] if a in anclas), None)
    piso = anclas.get(t["encima_de"])
    if techo is None or piso is None:
        return []
    x0 = anclas[t["desde"]].x0 - 6 if t.get("desde") in anclas else pagina.marco[0] + 4
    x1 = anclas[t["hasta"]].x0 - 8 if t.get("hasta") in anclas else pagina.marco[1] - 4
    if (t.get("desde") and t["desde"] not in anclas) or (t.get("hasta") and t["hasta"] not in anclas):
        return []
    alto, mitad = piso.alto, (x0 + x1) / 2
    filas = []
    for cy, h in _filas(pagina, x0, mitad, techo.y1 + 0.5 * alto, piso.y0 - 0.4 * alto, alto):
        grupos = _grupos(pagina, x0, x1, cy, max(h, 0.8 * alto))
        primera = next((g for g in grupos if g[0] < mitad), None)
        if primera is None or primera[2] - primera[0] < 2 * alto:
            continue
        ultima = grupos[-1] if grupos[-1] is not primera and grupos[-1][2] > mitad else None
        filas.append((primera, ultima))
    return filas


def _leer_recortes(pagina: Pagina, recortes: list[tuple[Campo, dict, list[Caja]]]) -> None:
    """Agrupa los recortes por idioma y lista blanca para abrir Tesseract pocas veces."""
    lotes: dict[tuple, list[tuple[int, int, np.ndarray]]] = {}
    for i, (_, p, cajas) in enumerate(recortes):
        tipo = "numero" if p["tipo"] == "fecha_casillas" else p["tipo"]
        if p["tipo"] == "fecha_casillas":   # primero las casillas enteras y luego los dígitos sueltos de cada una
            cajas = [*cajas, *(d for c in p["casillas"] for d in c.sueltos if d)]
        for j, caja in enumerate(cajas):
            idioma = IDIOMA_TEXTO if tipo == "texto" else IDIOMA_NUMEROS
            for im in _variantes(pagina, caja):       # --psm 7, una línea: también lee mejor un dígito suelto que el 8
                lotes.setdefault((idioma, 7, CARACTERES[tipo]), []).append((i, j, im))
    # lotes parejos, para repartirlos entre los hilos
    trabajos = [(k, v[n:n + 24]) for k, v in lotes.items() for n in range(0, len(v), 24)]
    with ThreadPoolExecutor(HILOS) as hilos:
        resultados = list(hilos.map(lambda t: _tesseract([im for *_, im in t[1]], *t[0]), trabajos))
    lecturas: dict[tuple[int, int], list[list[Palabra]]] = {}
    for (_, items), paginas in zip(trabajos, resultados):
        for (i, j, _), palabras in zip(items, paginas):
            lecturas.setdefault((i, j), []).append(palabras)
    for i, (campo, p, cajas) in enumerate(recortes):
        if p["tipo"] == "fecha_casillas":
            n = iter(range(len(cajas), len(cajas) + sum(d is not None for c in p["casillas"] for d in c.sueltos)))
            _resolver_casillas(campo, [
                _resolver_casilla(c, lecturas[i, j], [d and lecturas[i, next(n)] for d in c.sueltos])
                for j, c in enumerate(p["casillas"])])
        else:
            _resolver(campo, p, lecturas[i, 0])


POR_LA_FORMA = 0.75     # confianza de un 1 reconocido por la forma: siempre por debajo de CONFIANZA_BAJA, se revisa


def _resolver_casilla(casilla: _Casilla, entera: list[list[Palabra]], sueltos: list[list[list[Palabra]] | None]) -> Campo:
    """La casilla leída entera y dígito por dígito. Si las dos lecturas no dan lo mismo, no elige."""
    def leer(palabras, digitos) -> Campo:
        c = Campo(casilla.nombre, "numero")
        _resolver(c, {"tipo": "numero", "digitos": digitos}, palabras)
        return c
    c = leer(entera, casilla.digitos)
    partes = [leer(p, (1, 1)) if p else Campo("", "numero", "leido", "1", POR_LA_FORMA) for p in sueltos]
    if partes and all(p.valor for p in partes):
        # Ya se sabe cuántos dígitos hay y cuáles son 1: de la lectura entera solo cuentan los que sí leyó Tesseract.
        armado = "".join(p.valor for p in partes)
        contradice = any(s and a != b for s, a, b in zip(sueltos, armado, c.valor)) if c.valor and len(c.valor) == len(armado) else False
        if contradice or not casilla.digitos[0] <= len(armado) <= casilla.digitos[1]:
            c.estado, c.alternativas, c.valor = "ilegible", [x for x in (c.valor, armado) if x], None
        else:
            coincide = c.confianza or 0 if c.valor == armado else 0
            c.estado, c.valor, c.texto = "leido", armado, armado
            c.confianza = max(coincide, min(p.confianza for p in partes))
    if c.valor and not casilla.rango[0] <= int(c.valor) <= casilla.rango[1]:
        c.estado, c.alternativas, c.valor = "ilegible", [c.valor], None
    return c


def _resolver_casillas(campo: Campo, partes: list[Campo]) -> None:
    """La fecha solo vale con las tres casillas leídas y si existe en el calendario."""
    campo.texto = " / ".join(x.valor or x.texto for x in partes)
    if len(partes) == 3 and all(x.valor for x in partes) and (f := _fecha(*(x.valor for x in partes))):
        campo.estado, campo.valor, campo.confianza = "leido", f, min(x.confianza for x in partes)
    else:
        campo.estado = "ilegible"
        campo.motivo = "No se pudieron leer las tres casillas de la fecha: " + ", ".join(
            f"{x.campo} {x.valor or 'sin leer' + (' (' + ' o '.join(x.alternativas[:3]) + ')' if x.alternativas else '')}"
            for x in partes)


def recorte_png(pagina_color: np.ndarray, caja: Caja, margen: int = 14) -> bytes:
    """La zona del campo, para que la persona compare con lo leído."""
    x0, y0, x1, y1 = caja
    zona = pagina_color[max(y0 - margen, 0):y1 + margen, max(x0 - margen, 0):x1 + margen]
    return cv2.imencode(".png", zona)[1].tobytes()
