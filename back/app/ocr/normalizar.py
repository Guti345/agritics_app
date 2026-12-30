"""De la foto del celular a una hoja derecha y de tamaño fijo.

1. Si se ve el borde del papel completo, se recorta y se corrige la perspectiva (4 esquinas).
2. Con las líneas del formato se endereza lo que quede: giro, perspectiva y papel curvado.
   Es lo que más trabaja, porque en la foto real casi siempre hay una esquina tapada.
3. Se escala a ANCHO px y se saca la capa de gris y la de tinta, distintas para láser y matricial.
"""

import secrets
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

ANCHO = 2000


class FotoIlegible(Exception):
    """La foto no se puede abrir o no sirve; el mensaje es para la persona."""


@dataclass
class Pagina:
    color: np.ndarray            # hoja enderezada, BGR
    gris: np.ndarray             # lo que lee Tesseract
    tinta: np.ndarray            # 255 donde hay texto; sin las líneas de las tablas
    matricial: bool
    marco: tuple[int, int]       # x izquierda y derecha de las tablas del formato
    renglones: np.ndarray        # 255 en las líneas horizontales de las tablas
    componentes: np.ndarray = field(repr=False)  # x, y, ancho, alto, área de cada trazo


def abrir(ruta: Path) -> np.ndarray:
    if ruta.suffix.lower() in {".heic", ".heif"}:
        raise FotoIlegible("No se puede leer una foto HEIC: súbela en JPG (en el iPhone, Ajustes > Cámara > "
                           "Formatos > Más compatible)")
    try:
        with Image.open(ruta) as im:
            rgb = ImageOps.exif_transpose(im).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise FotoIlegible("La foto está dañada o no es una imagen: vuelve a tomarla") from e
    return cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)


def _escalar(im: np.ndarray) -> np.ndarray:
    alto = round(im.shape[0] * ANCHO / im.shape[1])
    return cv2.resize(im, (ANCHO, alto), interpolation=cv2.INTER_AREA if im.shape[1] > ANCHO else cv2.INTER_CUBIC)


def recortar_papel(im: np.ndarray) -> np.ndarray:
    """Endereza por las 4 esquinas del papel. Sin un cuadrilátero claro, devuelve la foto igual."""
    f = 800 / max(im.shape[:2])
    chica = cv2.GaussianBlur(cv2.resize(im, None, fx=f, fy=f, interpolation=cv2.INTER_AREA), (0, 0), 2)
    gris = cv2.cvtColor(chica, cv2.COLOR_BGR2GRAY)
    _, papel = cv2.threshold(gris, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    papel = cv2.morphologyEx(papel, cv2.MORPH_CLOSE, np.ones((25, 25), np.uint8))
    contornos, _ = cv2.findContours(papel, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contornos:
        return im
    c = max(contornos, key=cv2.contourArea)
    alto, ancho = gris.shape
    x, y, w, h = cv2.boundingRect(c)
    toca_borde = x <= 2 or y <= 2 or x + w >= ancho - 2 or y + h >= alto - 2
    p = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True).reshape(-1, 2).astype(np.float32)
    if toca_borde or len(p) != 4 or not cv2.isContourConvex(p.astype(np.int32)) \
            or cv2.contourArea(p) < 0.25 * ancho * alto or cv2.contourArea(c) < 0.95 * cv2.contourArea(p):
        return im
    s, d = p.sum(1), p[:, 0] - p[:, 1]
    q = np.array([p[s.argmin()], p[d.argmax()], p[s.argmax()], p[d.argmin()]], np.float32) / f  # si, sd, id, ii
    w = max(np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[3]))
    h = max(np.linalg.norm(q[3] - q[0]), np.linalg.norm(q[2] - q[1]))
    destino = np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32)
    return cv2.warpPerspective(im, cv2.getPerspectiveTransform(q, destino), (int(w), int(h)), flags=cv2.INTER_CUBIC)


def _pendientes(m, largo, pendiente, elegidas):
    """Pendiente de las líneas según dónde están en la hoja: a + b·x + c·y + d·x·y, sin atípicas."""
    a = np.c_[np.ones(len(m)), m[:, 0], m[:, 1], m[:, 0] * m[:, 1]]
    k = elegidas.copy()
    for _ in range(8):
        if k.sum() < 8:
            # pocas líneas: solo el giro medio, sin inventar curvatura
            return np.array([np.median(pendiente[elegidas]) if elegidas.any() else 0.0, 0, 0, 0])
        c = np.linalg.lstsq(a[k] * largo[k, None], pendiente[k] * largo[k], rcond=None)[0]
        r = np.abs(pendiente - a @ c)
        k = elegidas & (r < max(0.004, 2 * np.median(r[k])))
    return c


def enderezar(im: np.ndarray) -> np.ndarray:
    """Deja horizontales y verticales las líneas de las tablas. El texto acompaña a sus líneas."""
    h, w = im.shape[:2]
    gris = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    if (papel := np.percentile(gris, 90)) < 180:     # foto oscura: sin aclararla se pierden las líneas tenues
        gris = cv2.convertScaleAbs(gris, alpha=255 / max(papel, 1))
    # Un suavizado leve une los puntos de las líneas del matricial; el texto no da trazos tan largos.
    lineas = cv2.createLineSegmentDetector().detect(cv2.GaussianBlur(gris, (0, 0), 2))[0]
    if lineas is None:
        return im
    s = lineas.reshape(-1, 4).astype(float)
    s = s[np.hypot(s[:, 2] - s[:, 0], s[:, 3] - s[:, 1]) >= 70]
    if not len(s):
        return im
    d = s[:, 2:] - s[:, :2]
    largo = np.hypot(d[:, 0], d[:, 1])
    medio = (s[:, :2] + s[:, 2:]) / 2 / [w, h]
    angulo = np.degrees(np.arctan2(d[:, 1], d[:, 0]))
    horizontal, vertical = np.abs(angulo) < 15, np.abs(np.abs(angulo) - 90) < 15
    ph = np.divide(d[:, 1], d[:, 0], out=np.zeros(len(d)), where=horizontal)
    pv = np.divide(d[:, 0], d[:, 1], out=np.zeros(len(d)), where=vertical)
    a, v = _pendientes(medio, largo, ph, horizontal), _pendientes(medio, largo, pv, vertical)

    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    ox, oy = xs, ys                                  # de qué punto de la foto sale cada píxel
    for _ in range(4):
        x, y = ox / w, oy / h
        dy = w * ((a[0] + a[2] * y) * (x - .5) + (a[1] + a[3] * y) * (x * x - .25) / 2)
        dx = h * ((v[0] + v[1] * x) * (y - .5) + (v[2] + v[3] * x) * (y * y - .25) / 2)
        ox, oy = xs + dx, ys + dy
    return cv2.remap(im, ox.astype(np.float32), oy.astype(np.float32), cv2.INTER_CUBIC,
                     borderMode=cv2.BORDER_REPLICATE)


def _sin_sombra(gris: np.ndarray) -> np.ndarray:
    """Compara cada zona con el blanco del papel que la rodea: quita sombras y aclara las fotos oscuras."""
    chico = cv2.resize(gris, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
    papel = cv2.GaussianBlur(cv2.dilate(chico, np.ones((11, 11), np.uint8)), (0, 0), 8)
    return cv2.divide(gris, cv2.resize(papel, (gris.shape[1], gris.shape[0])), scale=255)


def _capas(color: np.ndarray, matricial: bool) -> tuple[np.ndarray, np.ndarray]:
    if matricial:
        # La cinta azul se ve más oscura en el canal rojo; el mínimo sirve también para tinta roja o negra.
        gris = _sin_sombra(color.min(axis=2))
        # Ampliar, cerrar los puntos de la aguja (engorda la tinta y la vuelve a adelgazar) y umbralizar.
        doble = cv2.resize(gris, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        doble = cv2.morphologyEx(doble, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 7)))
        cerrado = cv2.resize(doble, (gris.shape[1], gris.shape[0]), interpolation=cv2.INTER_AREA)
        tinta = 255 - cv2.adaptiveThreshold(cerrado, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 61, 25)
    else:
        gris = _sin_sombra(cv2.cvtColor(color, cv2.COLOR_BGR2GRAY))
        tinta = 255 - cv2.adaptiveThreshold(gris, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 41, 15)
    return gris, tinta


def _quitar_lineas(tinta: np.ndarray, matricial: bool) -> tuple[np.ndarray, tuple[int, int], np.ndarray]:
    """Borra las líneas de las tablas (en el matricial son punteadas); devuelve también su ancho y las horizontales."""
    abrir_h = lambda im, n: cv2.morphologyEx(im, cv2.MORPH_OPEN, np.ones((1, n), np.uint8))  # noqa: E731
    unida = cv2.morphologyEx(tinta, cv2.MORPH_CLOSE, np.ones((3, 5), np.uint8))
    horizontales = abrir_h(unida, 120)
    x = np.flatnonzero(abrir_h(cv2.dilate(horizontales, np.ones((5, 9), np.uint8)), ANCHO // 3).any(axis=0))
    marco = (int(x[0]), int(x[-1])) if len(x) else (0, tinta.shape[1] - 1)
    sin_h = cv2.bitwise_and(tinta, cv2.bitwise_not(cv2.dilate(horizontales, np.ones((5, 9), np.uint8))))
    # Las verticales, ya sin horizontales: si no, el texto de dos filas se une a través de la línea.
    hueco = 13 if matricial else 5
    unida = cv2.morphologyEx(sin_h, cv2.MORPH_CLOSE, np.ones((hueco, 3), np.uint8))
    verticales = cv2.morphologyEx(unida, cv2.MORPH_OPEN, np.ones((38 if matricial else 50, 1), np.uint8))
    return cv2.bitwise_and(sin_h, cv2.bitwise_not(cv2.dilate(verticales, np.ones((9, 5), np.uint8)))), marco, horizontales


def preparar(color: np.ndarray, matricial: bool) -> Pagina:
    gris, tinta = _capas(color, matricial)
    tinta, marco, renglones = _quitar_lineas(tinta, matricial)
    datos = cv2.connectedComponentsWithStats(tinta, connectivity=8)[2][1:]
    return Pagina(color, gris, tinta, matricial, marco, renglones, datos[datos[:, 4] >= 6])


def normalizar(ruta: Path, cuartos: int = 0) -> np.ndarray:
    """La hoja enderezada, en color y a ANCHO px. `preparar` saca de ella las capas de lectura.
    `cuartos`: vueltas de 90° a la derecha para una foto acostada o al revés."""
    im = abrir(ruta)
    if cuartos % 4:
        im = cv2.rotate(im, (cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE)[cuartos % 4 - 1])
    return enderezar(_escalar(recortar_papel(im)))


def guardar(color: np.ndarray, original: Path) -> Path:
    """Guarda la hoja enderezada junto a la foto original, con un nombre que no se puede adivinar."""
    destino = original.with_name(f"{original.stem}_norm_{secrets.token_urlsafe(16)}.jpg")
    ok, datos = cv2.imencode(".jpg", color, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if not ok:
        raise FotoIlegible("No se pudo preparar la foto para leerla")
    with open(destino, "xb") as f:
        f.write(datos.tobytes())
    return destino
