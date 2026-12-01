
import re
import json
import time
import html
import logging
import unicodedata
import xml.etree.ElementTree as ET

from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup, Tag


# ==========================================================
# CONFIGURACIÓN
# ==========================================================

CANAL_ID = "WarnerChannel.gt"
CANAL_NOMBRE = "Warner Channel"

URL_BASE = "https://mi.tv"
URL_CANAL = "https://mi.tv/gt/canales/warner"

FECHA_INICIO = date(2026, 12, 1)
DIAS_EXTRAER = 7

ZONA_XMLTV = "-0500"

ARCHIVO_SALIDA = Path("warner.xml")

PAUSA = 0.5
TIMEOUT = 30

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

session = requests.Session()
session.headers.update(HEADERS)


# ==========================================================
# UTILIDADES
# ==========================================================

def limpiar_texto(texto):
    if not texto:
        return ""

    texto = html.unescape(str(texto))
    texto = re.sub(r"<[^>]+>", " ", texto)
    texto = re.sub(r"\s+", " ", texto)

    return texto.strip()


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(
        c for c in texto
        if not unicodedata.combining(c)
    )
    return texto.lower().strip()


def obtener_pagina(url):
    respuesta = session.get(
        url,
        timeout=TIMEOUT
    )

    respuesta.raise_for_status()

    if not respuesta.encoding or respuesta.encoding.lower() == "iso-8859-1":
        respuesta.encoding = respuesta.apparent_encoding

    return respuesta.text


def fecha_url(fecha):
    return f"{URL_CANAL}/{fecha.isoformat()}"


# ==========================================================
# CONVERSIÓN DE HORARIOS
# ==========================================================

def convertir_hora(valor):
    """
    Convierte horarios visibles de Mi.tv.
    No realiza conversiones entre países.
    """

    if not valor:
        return None

    valor = limpiar_texto(valor).lower()

    valor = (
        valor.replace("a. m.", "am")
        .replace("p. m.", "pm")
        .replace("a.m.", "am")
        .replace("p.m.", "pm")
        .replace("a. m", "am")
        .replace("p. m", "pm")
    )

    valor = valor.replace(".", "")
    valor = re.sub(r"\s+", " ", valor).strip()

    formatos = [
        "%H:%M",
        "%I:%M %p",
        "%I %p",
        "%H.%M",
    ]

    for formato in formatos:
        try:
            return datetime.strptime(
                valor,
                formato
            ).strftime("%H:%M")
        except ValueError:
            continue

    coincidencia = re.search(
        r"(\d{1,2}):(\d{2})\s*(am|pm)?",
        valor
    )

    if coincidencia:
        hora = int(coincidencia.group(1))
        minuto = int(coincidencia.group(2))
        periodo = coincidencia.group(3)

        if minuto > 59:
            return None

        if periodo:
            if hora < 1 or hora > 12:
                return None

            if periodo == "pm" and hora != 12:
                hora += 12

            if periodo == "am" and hora == 12:
                hora = 0

        if 0 <= hora <= 23:
            return f"{hora:02d}:{minuto:02d}"

    return None


def extraer_horarios(texto):
    """
    Detecta uno o dos horarios en el texto de un programa.
    """

    patron = re.compile(
        r"\b\d{1,2}:\d{2}"
        r"(?:\s*[ap]\s*\.?\s*m\.?)?",
        re.IGNORECASE
    )

    resultados = []

    for coincidencia in patron.finditer(texto or ""):
        hora = convertir_hora(coincidencia.group())

        if hora and hora not in resultados:
            resultados.append(hora)

    return resultados[:2]


def xmltv_datetime(fecha, hora):
    """
    Utiliza la hora tal como aparece en Mi.tv.
    Solo añade el desplazamiento de Ecuador al XMLTV.
    """

    return (
        fecha.strftime("%Y%m%d")
        + hora.replace(":", "")
        + "00 "
        + ZONA_XMLTV
    )


# ==========================================================
# EXTRACCIÓN DE SINOPSIS
# ==========================================================

def extraer_sinopsis(url):
    if not url:
        return ""

    try:
        contenido = obtener_pagina(url)
        soup = BeautifulSoup(contenido, "lxml")

        selectores = [
            'meta[name="description"]',
            'meta[property="og:description"]',
            '[itemprop="description"]',
            ".program-description",
            ".episode-description",
            ".description",
            ".synopsis",
            ".summary",
        ]

        for selector in selectores:
            elemento = soup.select_one(selector)

            if elemento:
                texto = (
                    elemento.get("content")
                    if elemento.name == "meta"
                    else elemento.get_text(" ", strip=True)
                )

                texto = limpiar_texto(texto)

                if len(texto) > 25:
                    return texto

        return ""

    except Exception as error:
        logging.warning(
            "No se pudo obtener sinopsis: %s",
            error
        )

        return ""


# ==========================================================
# DETECCIÓN DE PROGRAMAS
# ==========================================================

def obtener_titulo(elemento):
    """
    Busca el nombre del programa en encabezados,
    enlaces y elementos con nombres habituales.
    """

    selectores = [
        "h1",
        "h2",
        "h3",
        "h4",
        ".program-title",
        ".title",
        ".name",
        '[itemprop="name"]',
        "a",
    ]

    for selector in selectores:
        for nodo in elemento.select(selector):
            texto = limpiar_texto(
                nodo.get_text(" ", strip=True)
            )

            if (
                texto
                and len(texto) > 1
                and not extraer_horarios(texto)
            ):
                return texto

    return ""


def obtener_url_detalle(elemento):
    enlace = elemento.select_one("a[href]")

    if not enlace:
        return ""

    href = enlace.get("href", "").strip()

    if not href:
        return ""

    url = urljoin(URL_BASE, href)

    if urlparse(url).netloc != "mi.tv":
        return ""

    return url


def obtener_candidatos(soup):
    """
    Busca bloques de programación utilizando varias
    estructuras HTML posibles.
    """

    selectores = [
        ".program",
        ".program-item",
        ".schedule-item",
        ".event",
        ".broadcast",
        ".listing-item",
        ".channel-program",
        "[itemtype*='BroadcastEvent']",
        "[itemtype*='TVEpisode']",
    ]

    encontrados = []

    for selector in selectores:
        try:
            encontrados.extend(
                soup.select(selector)
            )
        except Exception:
            pass

    # Buscar elementos con horas visibles.
    for nodo in soup.find_all(
        ["article", "li", "div", "section"]
    ):
        texto = nodo.get_text(" ", strip=True)

        if (
            len(texto) < 1500
            and extraer_horarios(texto)
            and obtener_titulo(nodo)
        ):
            encontrados.append(nodo)

    # Eliminar duplicados por identidad.
    unicos = []
    ids = set()

    for elemento in encontrados:
        identificador = id(elemento)

        if identificador not in ids:
            ids.add(identificador)
            unicos.append(elemento)

    return unicos


def extraer_programas(soup, fecha):
    programas = []

    for elemento in obtener_candidatos(soup):

        texto = elemento.get_text(
            " ",
            strip=True
        )

        horarios = extraer_horarios(texto)

        if not horarios:
            continue

        titulo = obtener_titulo(elemento)

        if not titulo:
            continue

        inicio = horarios[0]

        fin = horarios[1] if len(horarios) > 1 else ""

        url_detalle = obtener_url_detalle(elemento)

        # Evitar fichas repetidas.
        programas.append({
            "fecha": fecha,
            "inicio": inicio,
            "fin": fin,
            "titulo": titulo,
            "sinopsis": "",
            "url": url_detalle,
        })

    return eliminar_duplicados(programas)


def eliminar_duplicados(programas):
    resultado = []
    vistos = set()

    for programa in programas:
        clave = (
            programa["fecha"],
            programa["inicio"],
            normalizar(programa["titulo"])
        )

        if clave not in vistos:
            vistos.add(clave)
            resultado.append(programa)

    resultado.sort(
        key=lambda p: p["inicio"]
    )

    return resultado


# ==========================================================
# FINALIZAR HORARIOS
# ==========================================================

def completar_finales(programas):
    """
    Si Mi.tv no proporciona la hora de finalización,
    utiliza el inicio de la siguiente emisión.
    """

    for indice, programa in enumerate(programas):

        if programa["fin"]:
            continue

        if indice + 1 < len(programas):
            siguiente = programas[indice + 1]["inicio"]

            if siguiente != programa["inicio"]:
                programa["fin"] = siguiente

    return programas


# ==========================================================
# EXTRAER LOS SIETE DÍAS
# ==========================================================

def extraer_programacion():
    todos = []

    for numero in range(DIAS_EXTRAER):

        fecha = FECHA_INICIO + timedelta(
            days=numero
        )

        url = fecha_url(fecha)

        logging.info("=" * 55)
        logging.info("Consultando fecha: %s", fecha)
        logging.info("URL: %s", url)

        try:
            contenido = obtener_pagina(url)

            soup = BeautifulSoup(
                contenido,
                "lxml"
            )

            programas = extraer_programas(
                soup,
                fecha
            )

            if not programas:
                logging.warning(
                    "No se detectaron programas para %s",
                    fecha
                )

                continue

            programas = completar_finales(programas)

            logging.info(
                "Programas encontrados: %s",
                len(programas)
            )

            # Sinopsis individuales.
            for programa in programas:
                if programa["url"]:
                    programa["sinopsis"] = extraer_sinopsis(
                        programa["url"]
                    )

                    time.sleep(PAUSA)

            todos.extend(programas)

        except Exception as error:
            logging.error(
                "Error en %s: %s",
                fecha,
                error
            )

        time.sleep(PAUSA)

    return todos


# ==========================================================
# GENERAR XMLTV
# ==========================================================

def generar_xml(programas):

    tv = ET.Element(
        "tv",
        {
            "generator-info-name": "Warner Mi.tv EPG",
            "generator-info-url": URL_CANAL,
        }
    )

    canal = ET.SubElement(
        tv,
        "channel",
        {"id": CANAL_ID}
    )

    ET.SubElement(
        canal,
        "display-name"
    ).text = CANAL_NOMBRE

    ET.SubElement(
        canal,
        "display-name",
        {"lang": "es"}
    ).text = "Warner Channel Guatemala"

    for programa in programas:

        fecha = programa["fecha"]

        inicio = programa["inicio"]
        fin = programa["fin"]

        if not fin:
            logging.warning(
                "Sin finalización: %s %s",
                fecha,
                programa["titulo"]
            )
            continue

        inicio_dt = xmltv_datetime(
            fecha,
            inicio
        )

        fecha_fin = fecha

        if fin <= inicio:
            fecha_fin = fecha + timedelta(days=1)

        fin_dt = xmltv_datetime(
            fecha_fin,
            fin
        )

        elemento = ET.SubElement(
            tv,
            "programme",
            {
                "start": inicio_dt,
                "stop": fin_dt,
                "channel": CANAL_ID,
            }
        )

        ET.SubElement(
            elemento,
            "title",
            {"lang": "es"}
        ).text = programa["titulo"]

        if programa["sinopsis"]:
            ET.SubElement(
                elemento,
                "desc",
                {"lang": "es"}
            ).text = programa["sinopsis"]

    ET.indent(
        tv,
        space="  "
    )

    return ET.ElementTree(tv)


# ==========================================================
# EJECUCIÓN PRINCIPAL
# ==========================================================

def main():

    logging.info("=" * 60)
    logging.info("GENERADOR EPG WARNER CHANNEL")
    logging.info("=" * 60)

    logging.info("Canal: %s", CANAL_NOMBRE)
    logging.info("ID: %s", CANAL_ID)
    logging.info("Inicio: %s", FECHA_INICIO)
    logging.info("Días: %s", DIAS_EXTRAER)
    logging.info("Zona XMLTV: %s", ZONA_XMLTV)

    programas = extraer_programacion()

    if not programas:
        raise RuntimeError(
            "No se encontró programación. "
            "No se modificará el XML anterior. "
            "Revisar la estructura HTML de Mi.tv."
        )

    programas.sort(
        key=lambda p: (
            p["fecha"],
            p["inicio"]
        )
    )

    arbol = generar_xml(programas)

    arbol.write(
        ARCHIVO_SALIDA,
        encoding="utf-8",
        xml_declaration=True
    )

    logging.info("=" * 60)
    logging.info("GENERACIÓN FINALIZADA")
    logging.info("Total de programas: %s", len(programas))
    logging.info("Archivo: %s", ARCHIVO_SALIDA)
    logging.info("=" * 60)


if __name__ == "__main__":
    main()
