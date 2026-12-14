"""Persistencia transaccional de publicados en PostgreSQL."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import pandas as pd
import psycopg

from app.config import CONFIG


COLUMNAS = (
    "folio", "anio", "oficio_cnbv", "expediente", "fecha_publicacion",
    "fecha_disponibilidad", "plazo", "area", "url_oficio",
    "url_requerimiento", "url_xml",
)
CLAVE = ("folio", "anio", "area")
UPSERT = """
INSERT INTO public.requerimientos_publicados (
    folio, anio, oficio_cnbv, expediente, fecha_publicacion,
    fecha_disponibilidad, plazo, area, url_oficio, url_requerimiento, url_xml
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (folio, anio, area) DO UPDATE SET
    oficio_cnbv = EXCLUDED.oficio_cnbv,
    expediente = EXCLUDED.expediente,
    fecha_publicacion = EXCLUDED.fecha_publicacion,
    fecha_disponibilidad = EXCLUDED.fecha_disponibilidad,
    plazo = EXCLUDED.plazo,
    url_oficio = EXCLUDED.url_oficio,
    url_requerimiento = EXCLUDED.url_requerimiento,
    url_xml = EXCLUDED.url_xml
"""


def _texto(valor):
    if pd.isna(valor):
        return None
    return str(valor).strip() or None


def _entero(valor, columna):
    texto = _texto(valor)
    if texto is None:
        return None
    try:
        numero = Decimal(texto)
        if not numero.is_finite() or numero != numero.to_integral_value():
            raise ValueError
        numero = int(numero)
        limite = 2147483647 if columna == "folio" else 32767
        if not -limite - 1 <= numero <= limite:
            raise ValueError
        return numero
    except (InvalidOperation, ValueError, OverflowError):
        raise ValueError(f"Entero inválido en {columna}") from None


def _fecha(valor, columna):
    texto = _texto(valor)
    if texto is None:
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    texto = texto.lower()
    for mes, numero in zip(
        ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"),
        range(1, 13),
    ):
        texto = texto.replace(mes, f"{numero:02d}")
    for formato in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%Y/%m/%d", "%d %m %Y", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            continue
    raise ValueError(f"Fecha inválida en {columna}")


def preparar_registros(df: pd.DataFrame) -> list[tuple]:
    """Valida toda la carga antes de escribir; prevalece la última fila por clave."""
    faltantes = set(COLUMNAS).difference(df.columns)
    if faltantes:
        raise ValueError(f"Faltan columnas del histórico: {', '.join(sorted(faltantes))}")
    registros = {}
    for indice, fila in enumerate(df.loc[:, list(COLUMNAS)].to_dict("records"), 1):
        try:
            registro = {columna: _texto(valor) for columna, valor in fila.items()}
            for columna in ("folio", "anio", "plazo"):
                registro[columna] = _entero(fila[columna], columna)
            for columna in ("fecha_publicacion", "fecha_disponibilidad"):
                registro[columna] = _fecha(fila[columna], columna)
            for columna in (*CLAVE, "oficio_cnbv", "fecha_publicacion"):
                if registro[columna] is None:
                    raise ValueError(f"Campo obligatorio vacío: {columna}")
        except ValueError as exc:
            raise ValueError(f"Fila {indice} del histórico: {exc}") from exc
        clave = tuple(registro[columna] for columna in CLAVE)
        registros[clave] = tuple(registro[columna] for columna in COLUMNAS)
    return list(registros.values())


def guardar_historico(df: pd.DataFrame) -> int:
    """Inserta o actualiza en una transacción; propaga errores y revierte la carga."""
    if df.empty:
        return 0
    registros = preparar_registros(df)
    if not CONFIG.get("DATABASE_URL"):
        raise ValueError("Falta DATABASE_URL para guardar el histórico")
    with psycopg.connect(CONFIG["DATABASE_URL"], connect_timeout=15) as conexion:
        with conexion.cursor() as cursor:
            cursor.executemany(UPSERT, registros)
    print(f"[DATOS] Histórico: {len(registros)} registros insertados o actualizados.")
    return len(registros)
