"""
Informe preliminar de falla: las muestras de aceite del sistema en los 3 meses previos a la detencion.

Para una unidad, un sistema y la fecha de la detencion, junta las muestras de laboratorio
(oil/golden/{cliente}/classified.parquet, la misma fuente que la vista de Aceite) de los componentes
del sistema, desde el inicio de la ventana del informe (evid["ventanas"]["periodo_desde"]) y
ESTRICTAMENTE ANTERIORES a la fecha. Nada posterior.

Al informe van la fecha y el resultado de cada muestra y el nivel cualitativo de los ensayos fuera de
limite (marginal o critico); no las concentraciones.

`observaciones_laboratorio` compone, SIN IA, el diagnostico y las posibles causas de la seccion:
- diagnostico: la ULTIMA muestra de cada componente (la misma de la tabla y de "La ultima se tomo el ..."): su
  resultado y, si esta fuera de lo normal (trackingState), solo el "Diagnóstico:" de ai_recommendation (la
  "Acción:" no va). Las anteriores de la ventana solo dicen si el problema se repite (mismos elementos fuera de
  limite en muestras fuera de lo normal).
- posibles causas: "En los últimos 3 meses, las muestras de aceite han salido anormales para: <elementos>", con los
  `essay` de breached_essays de las muestras fuera de lo normal de la ventana.

Notas:
- Los cambios de aceite no estan registrados: se infieren porque el horometro del aceite (oilMeter)
  vuelve a partir entre dos muestras del mismo componente. La primera muestra de la ventana no marca
  cambio (su anterior es de antes de los 3 meses). Igual con las horas del motor: si vuelven a partir, hubo un
  cambio de motor.
- Un motor con menos de RODAJE_HORAS_MOTOR horas esta en asentamiento: el cobre alto es esperable.
- El resultado de cada muestra y el nivel de cada ensayo los da el clasificador del laboratorio, con
  limites calculados sobre toda la historia; las recomendaciones se generaron despues
  (`ai_generated_at`), pero cada una describe solo su muestra.

Uso: muestras_aceite("CAPSTONE", "CA-30", "2025-12-05", desde="2025-09-01")
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import List, Optional

import pandas as pd

from src.data import predictive_catalog
from src.data import unit_filter
from src.data.loaders import load_oil_classified
from src.data.report_health import unit_key
from src.informe_falla import catalog as c
from src.informe_falla.agent import LlmFn
from src.informe_falla.config import get_informe_settings
from src.informe_falla.report_html import _fecha_corta
from src.utils.logger import get_logger

logger = get_logger(__name__)

# Componentes de cada sistema tal como los nombra el laboratorio (componentNameNormalized, de todos los
# clientes). Lista explicita a proposito: "motor de giro" o "motor de traccion" son otros sistemas.
COMPONENTES_ACEITE = {c.COMPONENTE: ("motor", "motor diesel", "motor diesel delantero", "motor diesel trasero")}

RODAJE_HORAS_MOTOR = 500   # bajo esto el motor esta en asentamiento: el cobre alto es esperable
NIVEL_ENSAYO = {"Marginal": "marginal", "Critico": "crítico", "Crítico": "crítico"}

# Concentraciones en el texto del laboratorio: "(Cu 6,7 ppm, K 17,5 ppm)" o "8,4 ppm". Las horas
# ("seguimiento cada 125 hrs") quedan.
_CONCENTRACION = re.compile(r"\s*\((?=[^)]*\d)[^)]*\)|\d+(?:[.,]\d+)?\s*(?:ppm|%|cSt)\b", re.IGNORECASE)
_VALOR = re.compile(r"\d+(?:[.,]\d+)?\s*(?:ppm|%|cSt)\b", re.IGNORECASE)


# =============================================================================
# Carga (con cache por cliente, como las mantenciones)
# =============================================================================
_CACHE: dict = {}
_LOCK = threading.Lock()


def _cargar(cliente: str) -> pd.DataFrame:
    """Muestras clasificadas del cliente, listas para filtrar; DataFrame vacio si no hay fuente."""
    cliente = (cliente or "").lower()
    # `load_oil_classified` narrows to the units the viewer may see (filtro temporal de unidades): la clave incluye
    # el alcance, para que la tabla de la flota completa (la del hilo que genera el informe) no se sirva a quien
    # solo ve algunas unidades, ni al reves.
    clave = (cliente, unit_filter.scope_token(cliente))
    with _LOCK:
        guardado = _CACHE.get(clave)
        if guardado and time.time() - guardado[0] < get_informe_settings().data_cache_seconds:
            return guardado[1]
        tabla = _preparar(load_oil_classified(cliente))
        _CACHE[clave] = (time.time(), tabla)
        return tabla


def _preparar(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty or not {"unitId", "sampleDate", "componentNameNormalized"} <= set(df.columns):
        return pd.DataFrame()
    df = df.copy()
    fechas = pd.to_datetime(df["sampleDate"], errors="coerce")
    if getattr(fechas.dt, "tz", None) is not None:
        fechas = fechas.dt.tz_localize(None)
    df["dia"] = fechas.dt.normalize()
    df["unidad_key"] = df["unitId"].map(unit_key)
    df["componente_norm"] = df["componentNameNormalized"].fillna("").str.strip().str.lower()
    nombre = df["componentName"] if "componentName" in df.columns else df["componente_norm"]
    df["componente"] = nombre.fillna(df["componente_norm"]).str.strip().str.capitalize()
    return df.dropna(subset=["dia"])


# =============================================================================
# Muestras
# =============================================================================
def niveles_fuera(valor) -> dict:
    """breached_essays (JSON del clasificador) como {ensayo: 'marginal' | 'crítico'}, sin valores."""
    try:
        ensayos = json.loads(valor) if isinstance(valor, str) else list(valor if valor is not None else [])
    except (TypeError, ValueError):
        return {}
    return {e.get("essay"): NIVEL_ENSAYO.get(e.get("threshold"), str(e.get("threshold")).lower())
            for e in ensayos if isinstance(e, dict) and e.get("essay")}


def sin_concentraciones(texto) -> str:
    return " ".join(_CONCENTRACION.sub("", texto if isinstance(texto, str) else "").split())


def _nombres_ensayo(cliente: str) -> dict:
    """Nombre legible de cada ensayo ("Viscocidad" -> "Viscosidad"), sin la unidad."""
    try:
        senales = predictive_catalog.get_signals_catalog((cliente or "").lower())
    except Exception:
        return {}
    return {k: v["label"].split(" (")[0] for k, v in senales.items() if v.get("label")}


def _horas(x) -> Optional[float]:
    return None if x is None or pd.isna(x) else round(float(x), 1)


def _texto(x) -> Optional[str]:
    return None if x is None or (isinstance(x, float) and pd.isna(x)) else str(x)


def muestras_aceite(cliente: str, unidad: str, fecha, desde, sistema: str = c.COMPONENTE) -> dict:
    """La clave `aceite` de la evidencia: las muestras del sistema entre `desde` y el dia anterior a `fecha`.

    `disponible` es False cuando no hay fuente para el cliente o el sistema no tiene componentes de aceite;
    con fuente, una ventana sin muestras queda como `muestras: []` (el informe lo dice).
    """
    fecha, desde = pd.Timestamp(fecha).normalize(), pd.Timestamp(desde).normalize()
    base = {"sistema": sistema, "ventana_desde": desde.date().isoformat(),
            "ventana_hasta": (fecha - pd.Timedelta(days=1)).date().isoformat()}
    componentes = COMPONENTES_ACEITE.get(sistema)
    if not componentes:
        return {"disponible": False, "motivo": "sistema_sin_componentes", **base}
    try:
        tabla = _cargar(cliente)
    except Exception as exc:   # una fuente ilegible no debe tumbar el informe
        logger.warning(f"Aceite {cliente}: no se pudieron leer las muestras ({type(exc).__name__}: {exc})")
        return {"disponible": False, "motivo": "error_de_lectura", **base}
    if tabla.empty:
        return {"disponible": False, "motivo": "sin_fuente", **base}

    propias = tabla[(tabla["unidad_key"] == unit_key(unidad)) & tabla["componente_norm"].isin(componentes)
                    & (tabla["dia"] >= desde) & (tabla["dia"] < fecha)].sort_values("dia")
    # Por componente: con dos motores (delantero y trasero) las muestras se intercalan.
    horometro = propias["oilMeter"] if "oilMeter" in propias.columns else pd.Series(index=propias.index, dtype=float)
    cambio = horometro < horometro.groupby(propias["componente"]).shift()
    nombres = _nombres_ensayo(cliente)
    muestras = [{
        "fecha": fila["dia"].date().isoformat(),
        "componente": fila["componente"],
        "dias_antes": int((fecha - fila["dia"]).days),
        "horas_motor": _horas(fila.get("componentHours")),
        "horas_aceite": _horas(fila.get("oilMeter")),
        "cambio_de_aceite": bool(cambio.get(i, False)),
        "resultado": _texto(fila.get("report_status")),
        "seguimiento": _texto(fila.get("trackingState")),
        "fuera_de_limite": {nombres.get(e, e): n for e, n in niveles_fuera(fila.get("breached_essays")).items()},
        "tipo_anomalia": _texto(fila.get("anomalyType")),
        "recomendacion": sin_concentraciones(fila.get("ai_recommendation")),
    } for i, fila in propias.iterrows()]
    return {"disponible": True, **base, "componentes": sorted(propias["componente"].unique().tolist()),
            "muestras": muestras}


# =============================================================================
# Diagnostico y posibles causas de la seccion Aceite (sin IA)
# =============================================================================
_DIAGNOSTICO = re.compile(r"Diagn[oó]stico:\s*(.+?)(?=\s*Acci[oó]n:|$)", re.IGNORECASE | re.DOTALL)
_ACCION = re.compile(r"Acci[oó]n:\s*(.+)", re.IGNORECASE | re.DOTALL)
_RESULTADO = {"Normal": "normal", "Alerta": "en alerta", "Anormal": "anormal"}


def partes_recomendacion(texto: str) -> tuple:
    """(diagnostico, accion) del texto del laboratorio; una muestra normal no trae las etiquetas."""
    diag, acc = _DIAGNOSTICO.search(texto or ""), _ACCION.search(texto or "")
    if not diag and not acc:
        return (texto or "").strip(), ""
    return (diag.group(1).strip() if diag else ""), (acc.group(1).strip() if acc else "")


def fuera_de_normal(m: dict) -> bool:
    """Muestra en seguimiento del laboratorio (trackingState distinto de Normal). Sin trackingState (registros
    antiguos u otra fuente), su resultado."""
    estado = m.get("seguimiento") or m.get("resultado")
    return estado not in (None, "", "Normal")


def diagnostico_laboratorio(m: dict) -> str:
    """Solo el "Diagnóstico:" de ai_recommendation, y solo si la muestra esta fuera de lo normal (las normales traen
    un texto estandar sin etiquetas)."""
    if not fuera_de_normal(m):
        return ""
    diag, _ = partes_recomendacion(m.get("recomendacion") or "")
    if not _DIAGNOSTICO.search(m.get("recomendacion") or ""):
        return ""
    diag = diag.strip().rstrip(".")
    return diag[0].upper() + diag[1:] + "." if diag else ""


def _y(nombres: List[str]) -> str:
    return " y ".join([", ".join(nombres[:-1]), nombres[-1]]) if len(nombres) > 1 else "".join(nombres)


def _desde_hasta(fechas: List[str]) -> str:
    return (f"el {_fecha_corta(fechas[0])}" if len(fechas) == 1 else
            f"entre el {_fecha_corta(fechas[0])} y el {_fecha_corta(fechas[-1])}")


def _diagnostico_componente(propias: List[dict], nombre: str) -> str:
    """La ultima muestra del componente (resultado y diagnostico del laboratorio) y la recurrencia en las anteriores
    del periodo: si sus elementos fuera de limite ya habian salido en muestras fuera de lo normal."""
    u, previas = propias[-1], [m for m in propias[:-1] if fuera_de_normal(m)]
    texto = (f"La última muestra{nombre}, del {_fecha_corta(u['fecha'])}, salió "
             f"{_RESULTADO.get(u['resultado'], (u['resultado'] or 'sin resultado').lower())}")
    if not fuera_de_normal(u):
        texto += "."
        if previas:
            ultima_previa = previas[-1]
            elementos = list(ultima_previa["fuera_de_limite"])
            texto += (f" Antes, en el período, " + ("una muestra había salido" if len(previas) == 1 else
                      f"{len(previas)} muestras habían salido") + " fuera de lo normal; la más reciente, el "
                      f"{_fecha_corta(ultima_previa['fecha'])}" + (f", por {_y(elementos)}." if elementos else "."))
        return texto
    diag = diagnostico_laboratorio(u)
    texto += f". {diag}" if diag else ", sin diagnóstico del laboratorio."
    elementos = list(u["fuera_de_limite"])
    repetidos = [e for e in elementos if any(e in m["fuera_de_limite"] for m in previas)]
    if repetidos:
        fechas = sorted({m["fecha"] for m in previas if any(e in m["fuera_de_limite"] for e in repetidos)})
        texto += (f" El problema se repite: {_y(repetidos)} ya " + ("había" if len(repetidos) == 1 else "habían")
                  + " salido fuera de límite en " + ("una muestra anterior" if len(fechas) == 1 else
                  f"{len(fechas)} muestras anteriores") + f" del período, {_desde_hasta(fechas)}.")
    elif previas:
        texto += " Es la primera muestra del período con estos elementos fuera de límite."
    else:
        texto += " Es la primera muestra fuera de lo normal del período."
    return texto


def posibles_causas(muestras: List[dict]) -> str:
    """Los elementos (breached_essays) de las muestras fuera de lo normal de la ventana, del mas al menos repetido."""
    veces: dict = {}
    for m in muestras:
        if fuera_de_normal(m):
            for e in m["fuera_de_limite"]:
                veces.setdefault(e, []).append(m["fecha"])
    if not veces:
        return "En los últimos 3 meses, las muestras de aceite no han salido anormales para ningún elemento."
    orden = sorted(veces, key=lambda e: (-len(veces[e]), veces[e][0]))
    return f"En los últimos 3 meses, las muestras de aceite han salido anormales para: {_y(orden)}."


def observaciones_laboratorio(evid: dict, cliente: str = "", perfil: Optional[dict] = None,
                              llm_fn: Optional[LlmFn] = None) -> Optional[dict]:
    """Diagnostico y posibles causas de la seccion Aceite, o None si no hay muestras. Sin IA: salen tal cual de los
    datos del laboratorio, asi que no pueden contradecir a la tabla.

    - diagnostico: la ultima muestra de cada componente, con el "Diagnóstico:" de su ai_recommendation cuando esta
      fuera de lo normal (trackingState), y la recurrencia de sus elementos en las muestras anteriores de la ventana.
    - causa_probable: "En los últimos 3 meses, las muestras de aceite han salido anormales para: <elementos>", con los
      elementos de breached_essays de las muestras fuera de lo normal.
    `cliente`, `perfil` y `llm_fn` quedan por compatibilidad con service.py.
    """
    muestras = (evid.get("aceite") or {}).get("muestras") or []
    if not muestras:
        return None
    por_componente: dict = {}
    for m in muestras:
        por_componente.setdefault(m["componente"], []).append(m)
    varios = len(por_componente) > 1
    diagnostico = " ".join(_diagnostico_componente(propias, f" del {comp.lower()}" if varios else "")
                           for comp, propias in por_componente.items())
    return {"origen": "laboratorio", "diagnostico": diagnostico, "causa_probable": posibles_causas(muestras),
            "controles": []}
