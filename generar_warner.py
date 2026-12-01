
import re
import time
import requests
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from pathlib import Path


# ==========================================================
# CONFIGURACIÓN
# ==========================================================

BASE = "https://mi.tv"

PAIS = "gt"
CANAL_URI = "warner"
CANAL_ID = "WarnerChannel.gt"
CANAL_NOMBRE = "Warner Channel"

LOGO = "https://cdn.mitvstatic.com/channels/gt_warner_m.png"

ZONA = ZoneInfo("America/Guayaquil")
OFFSET = -300

ARCHIVO = Path("warner.xml")

# Periodo fijo: 1 al 7 de diciembre de 2026
FECHA_INICIO = date(2026, 12, 1)
MAX_DIAS = 7

URL_CANAL = f"{BASE}/{PAIS}/canales/{CANAL_URI}"

# ==========================================================
# SESIÓN HTTP
# ==========================================================

sesion = requests.Session()

sesion.headers.update({
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
    "Referer": URL_CANAL
})


# ==========================================================
# UTILIDADES
# ==========================================================

def limpiar(texto):
    if not texto:
        return ""

    return re.sub(r"\s+", " ", texto).strip()


def fecha_xml(fecha):
    return fecha.strftime("%Y%m%d%H%M%S %z")


def obtener_html(fecha):
    fecha_texto = fecha.strftime("%Y-%m-%d")

    url = (
        f"{BASE}/{PAIS}/async/channel/"
        f"{CANAL_URI}/{fecha_texto}/{OFFSET}"
    )

    print(f"Consultando: {url}")

    for intento in range(1, 5):
        try:
            respuesta = sesion.get(url, timeout=40)

            if respuesta.status_code == 404:
                print(f"  Fecha no encontrada: {fecha_texto}")
                return None

            respuesta.raise_for_status()

            if not respuesta.text.strip():
                print("  Respuesta vacía.")
                return None

            return respuesta.text

        except requests.RequestException as error:
            print(
                f"  Error en intento {intento}/4: {error}"
            )

            if intento < 4:
                time.sleep(3)

    return None


# ==========================================================
# EXTRAER PROGRAMACIÓN DE MI.TV
# ==========================================================

def extraer_programas(html, fecha_base):
    soup = BeautifulSoup(html, "html.parser")

    lista = soup.select_one("ul.broadcasts")

    if lista is None:
        print("  No se encontró ul.broadcasts.")
        return []

    elementos = lista.find_all("li", recursive=False)

    if not elementos:
        print("  No se encontraron elementos de programación.")
        return []

    programas = []

    dia_actual = fecha_base
    ultima_hora = None

    for elemento in elementos:

        # Ignorar anuncios
        clases = elemento.get("class", [])

        if "native" in clases:
            continue

        enlace = elemento.select_one("a.program-link")

        if enlace is None:
            continue

        # --------------------------------------------------
        # HORA
        # --------------------------------------------------

        hora_elemento = enlace.select_one(".time")

        if hora_elemento is None:
            continue

        hora_texto = limpiar(hora_elemento.get_text())

        coincidencia_hora = re.search(
            r"(\d{1,2}):(\d{2})",
            hora_texto
        )

        if not coincidencia_hora:
            continue

        hora = int(coincidencia_hora.group(1))
        minuto = int(coincidencia_hora.group(2))

        if hora > 23 or minuto > 59:
            continue

        hora_actual = hora * 60 + minuto

        # Detectar cambio de día al pasar por medianoche
        if ultima_hora is not None:
            if hora_actual < ultima_hora:
                dia_actual += timedelta(days=1)

        ultima_hora = hora_actual

        inicio = datetime(
            dia_actual.year,
            dia_actual.month,
            dia_actual.day,
            hora,
            minuto,
            tzinfo=ZONA
        )

        # --------------------------------------------------
        # TÍTULO
        # --------------------------------------------------

        titulo_elemento = enlace.select_one("h2")

        if titulo_elemento is None:
            continue

        titulo = limpiar(
            titulo_elemento.get_text(" ", strip=True)
        )

        if not titulo:
            continue

        # --------------------------------------------------
        # SUBTÍTULO
        # --------------------------------------------------

        subtitulo_elemento = enlace.select_one(".sub-title")

        subtitulo = ""

        if subtitulo_elemento:
            subtitulo = limpiar(
                subtitulo_elemento.get_text(" ", strip=True)
            )

        # --------------------------------------------------
        # SINOPSIS
        # --------------------------------------------------

        sinopsis_elemento = enlace.select_one(".synopsis")

        sinopsis = ""

        if sinopsis_elemento:
            sinopsis = limpiar(
                sinopsis_elemento.get_text(" ", strip=True)
            )

        # --------------------------------------------------
        # URL DEL PROGRAMA
        # --------------------------------------------------

        url_programa = enlace.get("href", "")

        if url_programa.startswith("/"):
            url_programa = BASE + url_programa

        # --------------------------------------------------
        # TEMPORADA Y EPISODIO
        # --------------------------------------------------

        temporada = ""
        episodio = ""
        titulo_episodio = ""

        patron = re.search(
            r"temporada\s+(\d+)\s+episodio\s+(\d+)"
            r"(?:\s*[-–—]\s*(.*))?",
            subtitulo,
            re.IGNORECASE
        )

        if patron:
            temporada = patron.group(1)
            episodio = patron.group(2)
            titulo_episodio = limpiar(patron.group(3) or "")

        else:
            # Algunos programas solo muestran "Episodio 52"
            patron_episodio = re.search(
                r"\bepisodio\s+(\d+)\b",
                subtitulo,
                re.IGNORECASE
            )

            if patron_episodio:
                episodio = patron_episodio.group(1)

        programas.append({
            "inicio": inicio,
            "titulo": titulo,
            "subtitulo": subtitulo,
            "sinopsis": sinopsis,
            "temporada": temporada,
            "episodio": episodio,
            "titulo_episodio": titulo_episodio,
            "url": url_programa
        })

    return programas


# ==========================================================
# XMLTV
# ==========================================================

def agregar_texto(padre, etiqueta, texto, idioma="es"):
    if not texto:
        return

    nodo = ET.SubElement(padre, etiqueta)
    nodo.text = texto
    nodo.set("lang", idioma)


def agregar_descripcion_episodio(programa, datos):
    temporada = datos.get("temporada", "")
    episodio = datos.get("episodio", "")
    titulo_episodio = datos.get("titulo_episodio", "")
    sinopsis = datos.get("sinopsis", "")

    partes = []

    if temporada and episodio:
        linea = f"Temporada {temporada} Episodio {episodio}"

        if titulo_episodio:
            linea += f" — {titulo_episodio}"

        partes.append(linea)

    elif episodio:
        linea = f"Episodio {episodio}"

        if titulo_episodio:
            linea += f" — {titulo_episodio}"

        partes.append(linea)

    if sinopsis:
        partes.append(sinopsis)

    descripcion = "\n".join(partes)

    if descripcion:
        agregar_texto(programa, "desc", descripcion)


def crear_nodo_programa(root, datos, fin):
    programa = ET.SubElement(root, "programme")

    programa.set("start", fecha_xml(datos["inicio"]))
    programa.set("stop", fecha_xml(fin))
    programa.set("channel", CANAL_ID)

    agregar_texto(
        programa,
        "title",
        datos["titulo"]
    )

    agregar_descripcion_episodio(
        programa,
        datos
    )

    if datos.get("temporada") and datos.get("episodio"):
        numero = ET.SubElement(programa, "episode-num")
        numero.set("system", "onscreen")
        numero.text = (
            f"Temporada {datos['temporada']} "
            f"Episodio {datos['episodio']}"
        )

    elif datos.get("episodio"):
        numero = ET.SubElement(programa, "episode-num")
        numero.set("system", "onscreen")
        numero.text = f"Episodio {datos['episodio']}"

    return programa


# ==========================================================
# CARGAR XML EXISTENTE
# ==========================================================

def cargar_xml():
    if ARCHIVO.exists():
        try:
            tree = ET.parse(ARCHIVO)
            root = tree.getroot()

            if root.tag == "tv":
                return tree, root

        except ET.ParseError:
            print("El XML anterior está dañado. Se creará uno nuevo.")

    root = ET.Element("tv")
    root.set("generator-info-name", "WARNER-GT")
    root.set("generator-info-url", URL_CANAL)

    return ET.ElementTree(root), root


# ==========================================================
# ACTUALIZAR CANAL
# ==========================================================

def actualizar_canal(root):
    canal = None

    for elemento in root.findall("channel"):
        if elemento.get("id") == CANAL_ID:
            canal = elemento
            break

    if canal is None:
        canal = ET.SubElement(root, "channel")
        canal.set("id", CANAL_ID)

    else:
        for hijo in list(canal):
            canal.remove(hijo)

    nombre = ET.SubElement(canal, "display-name")
    nombre.set("lang", "es")
    nombre.text = CANAL_NOMBRE

    icono = ET.SubElement(canal, "icon")
    icono.set("src", LOGO)


# ==========================================================
# OBTENER PROGRAMAS ANTERIORES
# ==========================================================

def obtener_programas_anteriores(root):
    anteriores = []

    for programa in root.findall("programme"):
        if programa.get("channel") != CANAL_ID:
            continue

        inicio_texto = programa.get("start", "")
        fin_texto = programa.get("stop", "")

        try:
            inicio = datetime.strptime(
                inicio_texto,
                "%Y%m%d%H%M%S %z"
            )

            fin = datetime.strptime(
                fin_texto,
                "%Y%m%d%H%M%S %z"
            )

            inicio = inicio.astimezone(ZONA)
            fin = fin.astimezone(ZONA)

        except (ValueError, TypeError):
            continue

        titulo_elemento = programa.find("title")
        desc_elemento = programa.find("desc")
        episodio_elemento = programa.find("episode-num")

        titulo = (
            titulo_elemento.text
            if titulo_elemento is not None
            else ""
        )

        descripcion = (
            desc_elemento.text
            if desc_elemento is not None
            else ""
        )

        temporada = ""
        episodio = ""
        titulo_episodio = ""

        if descripcion:
            patron = re.search(
                r"Temporada\s+(\d+)\s+Episodio\s+(\d+)"
                r"(?:\s*[—-]\s*([^\n]+))?",
                descripcion,
                re.IGNORECASE
            )

            if patron:
                temporada = patron.group(1)
                episodio = patron.group(2)
                titulo_episodio = limpiar(patron.group(3) or "")

        anteriores.append({
            "inicio": inicio,
            "fin": fin,
            "titulo": titulo,
            "sinopsis": descripcion,
            "temporada": temporada,
            "episodio": episodio,
            "titulo_episodio": titulo_episodio
        })

    return anteriores


# ==========================================================
# GUARDAR XML
# ==========================================================

def guardar_xml(tree):
    ET.indent(tree, space="    ")

    temporal = ARCHIVO.with_suffix(".tmp")

    tree.write(
        temporal,
        encoding="utf-8",
        xml_declaration=True
    )

    temporal.replace(ARCHIVO)


# ==========================================================
# PROCESO PRINCIPAL
# ==========================================================

def main():
    print("=" * 60)
    print("       EXTRACTOR WARNER CHANNEL GUATEMALA")
    print("=" * 60)

    fecha_fin = FECHA_INICIO + timedelta(days=MAX_DIAS)
    limite = datetime.combine(
        fecha_fin,
        datetime.min.time(),
        tzinfo=ZONA
    )

    inicio_periodo = datetime.combine(
        FECHA_INICIO,
        datetime.min.time(),
        tzinfo=ZONA
    )

    fechas_objetivo = [
        FECHA_INICIO + timedelta(days=i)
        for i in range(MAX_DIAS)
    ]

    # Se consulta también el día siguiente para calcular
    # correctamente el final del último programa.
    fechas_consulta = fechas_objetivo + [fecha_fin]

    tree, root = cargar_xml()

    actualizar_canal(root)

    anteriores = obtener_programas_anteriores(root)

    todos = []
    fechas_actualizadas = set()

    # ------------------------------------------------------
    # CONSULTAR MI.TV
    # ------------------------------------------------------

    for fecha in fechas_consulta:
        print()
        print(f"Procesando fecha: {fecha}")

        html = obtener_html(fecha)

        if not html:
            print("  No se pudo obtener la programación.")
            continue

        programas = extraer_programas(html, fecha)

        if not programas:
            print("  No se encontraron programas.")
            continue

        print(f"  Programas encontrados: {len(programas)}")

        todos.extend(programas)

        if fecha in fechas_objetivo:
            fechas_actualizadas.add(fecha)

        time.sleep(0.5)

    # ------------------------------------------------------
    # ELIMINAR DUPLICADOS
    # ------------------------------------------------------

    unicos = {}

    for programa in todos:
        inicio = programa["inicio"]

        if inicio not in unicos:
            unicos[inicio] = programa

    todos = sorted(
        unicos.values(),
        key=lambda x: x["inicio"]
    )

    # ------------------------------------------------------
    # CONSERVAR PROGRAMACIÓN ANTERIOR
    # ------------------------------------------------------

    inicios_nuevos = {
        programa["inicio"]
        for programa in todos
    }

    for anterior in anteriores:
        fecha_anterior = anterior["inicio"].date()

        if fecha_anterior not in fechas_actualizadas:
            todos.append({
                "inicio": anterior["inicio"],
                "titulo": anterior["titulo"],
                "sinopsis": anterior["sinopsis"],
                "temporada": anterior["temporada"],
                "episodio": anterior["episodio"],
                "titulo_episodio": anterior["titulo_episodio"],
                "subtitulo": "",
                "url": ""
            })

    # ------------------------------------------------------
    # ORDENAR Y ELIMINAR DUPLICADOS OTRA VEZ
    # ------------------------------------------------------

    unicos = {}

    for programa in todos:
        inicio = programa["inicio"]

        if inicio not in unicos:
            unicos[inicio] = programa

    todos = sorted(
        unicos.values(),
        key=lambda x: x["inicio"]
    )

    # ------------------------------------------------------
    # CALCULAR FINAL DE CADA PROGRAMA
    # ------------------------------------------------------

    programas_xml = []

    for i, programa in enumerate(todos):
        inicio = programa["inicio"]

        if inicio < inicio_periodo or inicio >= limite:
            continue

        fin = None

        if i + 1 < len(todos):
            siguiente_inicio = todos[i + 1]["inicio"]

            if siguiente_inicio > inicio:
                fin = siguiente_inicio

        if fin is None:
            fin = inicio + timedelta(minutes=30)

        # --------------------------------------------------
        # REEMPLAZAR SOLO LOS DÍAS ACTUALIZADOS
        # --------------------------------------------------

        programas_xml.append((programa, fin))

    for programa in list(root.findall("programme")):
        if programa.get("channel") != CANAL_ID:
            continue

        try:
            inicio = datetime.strptime(
                programa.get("start"),
                "%Y%m%d%H%M%S %z"
            ).astimezone(ZONA)

        except (ValueError, TypeError):
            continue

        if inicio.date() in fechas_actualizadas:
            root.remove(programa)

    # ------------------------------------------------------
    # AGREGAR PROGRAMACIÓN NUEVA
    # ------------------------------------------------------

    agregados = 0

    for datos, fin in programas_xml:
        crear_nodo_programa(root, datos, fin)
        agregados += 1

    # ------------------------------------------------------
    # ORDENAR XML
    # ------------------------------------------------------

    programas_finales = list(root.findall("programme"))

    programas_finales.sort(
        key=lambda p: p.get("start", "")
    )

    for programa in programas_finales:
        root.remove(programa)

    for programa in programas_finales:
        root.append(programa)

    # ------------------------------------------------------
    # GUARDAR
    # ------------------------------------------------------

    guardar_xml(tree)

    print()
    print("=" * 60)
    print("             EXTRACCIÓN FINALIZADA")
    print("=" * 60)

    print(f"Canal: {CANAL_NOMBRE}")
    print(f"ID: {CANAL_ID}")
    print(f"Periodo: {FECHA_INICIO} al {fechas_objetivo[-1]}")
    print(f"Zona horaria: {ZONA}")
    print(f"Offset XMLTV: -0500")
    print(f"Días actualizados: {len(fechas_actualizadas)}/7")
    print(f"Programas agregados: {agregados}")
    print(f"Archivo generado: {ARCHIVO}")

    if len(fechas_actualizadas) < MAX_DIAS:
        print()
        print("AVISO: No se pudieron actualizar todos los días.")
        print("Se conservó la programación anterior cuando existía.")

    print("=" * 60)


# ==========================================================
# EJECUCIÓN
# ==========================================================

if __name__ == "__main__":
    main()
