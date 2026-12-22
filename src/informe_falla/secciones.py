"""
Informe preliminar de falla: la IA redacta el diagnostico y la causa probable de Detenciones y el Resumen.
(Los de Aceite salen sin IA de los datos del laboratorio: aceite.observaciones_laboratorio.)

Dos llamadas, cada una sobre lo que se muestra en su seccion:
  - Detenciones (redactar_detenciones): las intervenciones de mantencion del sistema (mantenciones.py).
  - Resumen (redactar_resumen): SOLO lo que el cliente lee en Aceite, Monitoreo de riesgo (el analisis publicado,
    analisis_unidad, y las frases de respuesta de la seccion: desde cuando estaba fuera de lo normal, los modos
    frente a la flota y el estado general del motor) y Detenciones. No recibe otros datos, asi que no puede
    contradecir a las secciones ni agregar hechos que no esten en ellas. La causa probable sale como 1 o 2
    hipotesis, cada una con su respaldo; las acciones son solo para esta mantencion.

Todas siguen los lineamientos de mensajes del prompt del informe (agent.prompt_informe: Principios y Lenguaje) y
pasan por los mismos controles (vocabulario prohibido, terminos internos, afirmaciones que los registros no
permiten, largo). Detenciones tiene un limite mas amplio que el Resumen (c.LIMITES_SECCION).
"""

from __future__ import annotations

import json
import re
from typing import List, Optional

from src.informe_falla import catalog as c
from src.informe_falla.agent import (_AFIRMACIONES_PROHIBIDAS, _LENGUAJE_PROHIBIDO, _LISTA_TEXTO, _TERMINOS_INTERNOS,
                                     _TEXTO, LlmFn, _enum, _frases, _obj, _palabras, prompt_informe, validar_esquema)
from src.informe_falla.report_html import _fecha_corta, _textos_predictivo, frases_monitoreo
from src.utils.logger import get_logger

logger = get_logger(__name__)

# Cambia cada vez que cambian los prompts o los esquemas de este modulo o de aceite.py; queda en el registro.
PROMPT_VERSION = "secciones-5"

_VALOR = re.compile(r"\d+(?:[.,]\d+)?\s*(?:ppm|%|cSt)\b", re.IGNORECASE)

# Textos fijos de Detenciones cuando no hay registros que leer (sin IA).
SIN_REGISTROS = {"diagnostico": "No hay registros de mantención de la unidad para este período.",
                 "causa_probable": "Las detenciones no permiten orientar la causa."}


# Detenciones: el diagnostico lo compone el codigo (diagnostico_detenciones); la IA escribe solo la causa probable.
ESQUEMA_DETENCIONES = {"name": "detenciones_causa", "strict": True, "schema": _obj({"causa_probable": _TEXTO})}


# =============================================================================
# Comunes
# =============================================================================
def lineamientos(perfil: dict) -> str:
    """Principios y Lenguaje del prompt del informe: las mismas reglas de redaccion en todas las secciones."""
    p = prompt_informe(perfil)
    return p[p.index("Principios"):p.index("Diagnóstico (máximo")] + p[p.index("Lenguaje\n"):p.index("Casos especiales")]


def estilo_redaccion() -> str:
    """Como deben sonar el diagnostico y la causa probable de Aceite y Detenciones: prosa natural y conectada.

    Va despues de los lineamientos y prima sobre su "frases cortas": en estas secciones el texto telegrafico (una
    frase suelta por dato) se lee robotico."""
    return """REDACCIÓN (prima sobre "frases cortas" de los lineamientos):
- Escribe como un ingeniero con experiencia que le explica la situación a un supervisor de mantención: un párrafo
  natural y fluido, no una lista de datos convertida en frases. Une las ideas con conectores ("porque", "y", "aunque",
  "así que", "lo que indica") y explica qué significa cada dato para el equipo, no solo cuál es.
- Cada texto es una pequeña historia: qué se observó y qué quiere decir (diagnóstico); qué lo explica mejor y por qué
  (causa probable). Si dos datos están relacionados, ponlos en la misma frase.
- Varía la forma; no uses moldes repetidos como "salió en alerta: hay señales de…" ni empieces todo con "El
  laboratorio…". Las expresiones que se dan como ejemplo en estas instrucciones son ejemplos, no frases para copiar.
- No escribas lo que no aporta ni cómo razonaste: nada de "el monitoreo de riesgo no destacó un modo relacionado" o
  "no hubo trabajos en los días previos" si eso no cambia la lectura.
- La causa probable no repite el diagnóstico ni las acciones recomendadas (cambiar el lubricante, tomar muestras de
  seguimiento, inspeccionar): las acciones van en el Resumen.

Ejemplo de tono (un caso inventado; no copies sus palabras ni sus datos):
  Robótico: "La última muestra, del 14 may, salió anormal: el cobre estaba muy sobre el límite. El laboratorio
  sospecha desgaste. El laboratorio recomienda cambiar el lubricante."
  Natural: "La muestra más reciente, del 14 may, salió anormal porque el cobre y el plomo estaban muy por encima del
  límite, lo que indica que piezas internas del motor se están gastando más rápido de lo esperable." / "Lo más
  probable es un desgaste de cojinetes: esos dos metales suelen subir juntos cuando los cojinetes trabajan con poca
  lubricación, y coincide con lo que el monitoreo de riesgo venía marcando."
"""


def formato_seccion() -> str:
    (d_frases, d_palabras), (k_frases, k_palabras) = (c.LIMITES_SECCION[k] for k in ("diagnostico", "causa_probable"))
    return (f"- diagnostico: máximo {d_frases} frases, unas {d_palabras} palabras.\n"
            f"- causa_probable: máximo {k_frases} frases, unas {k_palabras} palabras.")


def _vocabulario(textos: List[str]) -> List[str]:
    problemas = []
    for patron, nombre in ((_LENGUAJE_PROHIBIDO, "palabra prohibida"), (_TERMINOS_INTERNOS, "término interno"),
                           (_AFIRMACIONES_PROHIBIDAS, "afirmación prohibida")):
        problemas += [f"{nombre} '{m.group(0)}'" for t in textos for m in patron.finditer(t or "")]
    problemas += [f"valor '{v}'" for t in textos for v in _VALOR.findall(t or "")]
    return problemas


def controles_diagnostico_causa(dc: dict, limites: Optional[dict] = None) -> List[str]:
    """Largo (con c.TOLERANCIA_LARGO) y vocabulario de un par diagnostico / causa probable."""
    limites = limites or c.LIMITES_SECCION
    problemas = []
    for campo in ("diagnostico", "causa_probable"):
        texto = dc.get(campo, "")
        frases, palabras = limites[campo]
        if _frases(texto) > frases or _palabras(texto) > palabras * c.TOLERANCIA_LARGO:
            problemas.append(f"{campo}: {_frases(texto)} frases, {_palabras(texto)} palabras")
    return problemas + _vocabulario([dc.get("diagnostico", ""), dc.get("causa_probable", "")])


def pedir(llm_fn: LlmFn, prompt: str, entrada: dict, esquema: dict) -> dict:
    """Una llamada a la IA con Structured Outputs; lanza si la respuesta no cumple el esquema."""
    respuesta = json.loads(llm_fn(prompt, json.dumps(entrada, ensure_ascii=False), esquema))
    errores = validar_esquema(respuesta, esquema)
    if errores:
        raise ValueError(f"la respuesta de {esquema['name']} no cumple el esquema: {errores}")
    return respuesta


# =============================================================================
# Detenciones
# =============================================================================
REPETIDO_DESDE = 3   # desde estas intervenciones en un mismo sistema, se dice la frecuencia en vez de las fechas
MAX_SISTEMAS_POR_TIPO = 3
_TIPOS = (("Correctiva", "no programada", "no programadas"), ("Programada", "programada", "programadas"),
          ("Sin clasificar", "sin clasificar", "sin clasificar"))


def _y(nombres: List[str]) -> str:
    return " y ".join([", ".join(nombres[:-1]), nombres[-1]]) if len(nombres) > 1 else "".join(nombres)


def _en_sistema(nombre: str) -> str:
    nombre = nombre.lower()
    return f"en el {nombre}" if nombre.startswith("sistema") else f"en {nombre}"


def _cuando(n: int, fechas: List[str]) -> str:
    """Las fechas de las intervenciones de un sistema, o su frecuencia si se repite (n cuenta intervenciones; dos el
    mismo dia son dos)."""
    if n >= REPETIDO_DESDE and len(fechas) > 1:
        return f"{n} veces entre el {_fecha_corta(fechas[0])} y el {_fecha_corta(fechas[-1])}"
    dias = _y([f"el {_fecha_corta(f)}" for f in fechas])
    return dias if n == len(fechas) else f"{n} veces, {dias}"


def diagnostico_detenciones(evid: dict, sistema: str) -> Optional[str]:
    """Cuantas intervenciones programadas y no programadas hubo sobre el sistema en la ventana, y en que sistemas
    (con sus fechas, o su frecuencia si se repiten). Sale de los datos, sin IA; None sin resumen de la ventana
    (registros antiguos)."""
    rv = (evid.get("antecedentes_mantencion") or {}).get("resumen_ventana")
    if not rv or not rv["total"]:
        return None
    presentes = [(rv["por_tipo"][t], sing, plur) for t, sing, plur in _TIPOS if rv["por_tipo"][t]["n"]]
    if len(presentes) == 1:
        d, sing, plur = presentes[0]
        frases = [f"En los 3 meses previos hubo {d['n']} {'intervención ' + sing if d['n'] == 1 else 'intervenciones ' + plur}"
                  f" sobre el {sistema}."]
    else:
        partes = _y([f"{d['n']} {sing if d['n'] == 1 else plur}" for d, sing, plur in presentes])
        frases = [f"En los 3 meses previos hubo {rv['total']} intervenciones sobre el {sistema}: {partes}."]
    for d, sing, plur in presentes:
        subs = d["subsistemas"]
        lugares = [f"{_en_sistema(x['subsistema'])} ({_cuando(x.get('n', len(x['fechas'])), x['fechas'])})"
                   for x in subs[:MAX_SISTEMAS_POR_TIPO]]
        if len(subs) > MAX_SISTEMAS_POR_TIPO:
            resto = len(subs) - MAX_SISTEMAS_POR_TIPO
            lugares.append(f"en {resto} {'sistema' if resto == 1 else 'sistemas'} más")
        sujeto = f"La {sing} fue" if d["n"] == 1 else f"Las {plur} fueron"
        frases.append(f"{sujeto} {_y(lugares)}.")
    return " ".join(frases)


def entrada_detenciones(evid: dict, perfil: dict, sistema: str) -> dict:
    a = evid.get("antecedentes_mantencion") or {}
    destacados = [r["modo"] for r in evid.get("ranking_modos", []) if r["nivel"] in ("alto", "medio")]
    return {
        "sistema": sistema, "equipo": perfil["equipo"], "fecha_de_analisis": evid["consulta"]["fecha"],
        "ventana": {"desde": evid["ventanas"]["periodo_desde"], "hasta": evid["ventanas"]["periodo_hasta"]},
        "diagnostico_de_la_seccion": diagnostico_detenciones(evid, sistema),
        "modos_destacados": [c.NOMBRE_MODO.get(m, m) for m in destacados],
        # Cada intervencion con sus acciones: cada observacion junto al subsistema al que pertenece y solo los
        # componentes que su texto nombra, lo mismo que el cliente lee en el detalle de la seccion.
        "intervenciones": [{
            "fecha": p["fecha"], "dias_antes": p["dias_antes"], "tipo": p["tipo"], "sin_cierre": p["sin_cierre"],
            "dias_previos_a_la_fecha_de_analisis": p["cerca_de_la_detencion"],
            "acciones": [{"subsistema": x["subsistema"], "que_se_hizo": x["accion"], "componentes": x["componentes"],
                          "registro": x["texto"]} for x in p.get("acciones") or []]
            or [{"subsistema": p["subsistema"], "componentes": p["componentes"], "registro": p["descripcion"]}],
            "modos_que_nombra_el_registro": _modos_por(p, "componente"),
            "modos_del_mismo_subsistema": _modos_por(p, "subsistema"),
        } for p in evid.get("detenciones_previas") or []],
        "ultimo_mantenimiento_programado_180_dias": a.get("ultimo_pm"),
        "correctivas_repetidas_por_subsistema_180_dias": a.get("recurrencia", []),
    }


def _modos_por(p: dict, por: str) -> List[str]:
    return sorted({c.NOMBRE_MODO.get(r["modo"], r["modo"]) for r in p.get("modos_relacionados", []) if r.get("por") == por})


def prompt_detenciones(perfil: dict, sistema: str) -> str:
    _, (k_frases, k_palabras) = (c.LIMITES_SECCION[k] for k in ("diagnostico", "causa_probable"))
    return f"""Eres un ingeniero de confiabilidad. Recibes las intervenciones de mantención del {sistema} de una unidad
({perfil["equipo"]}) en los 3 meses previos a la fecha de análisis de un informe preliminar de falla, ya filtradas a
ese sistema. Cada intervención trae su fecha, su tipo (correctiva = no programada, o programada), si quedó sin cierre,
si fue en los días previos a la fecha de análisis y sus acciones: cada acción con su subsistema, qué se hizo, los
componentes que nombra y el texto del registro. También recibes el último mantenimiento programado y las correctivas
repetidas por subsistema (los dos de los últimos 180 días), los modos de falla que el monitoreo de riesgo destacó y
el diagnóstico de la sección, ya escrito: cuántas intervenciones programadas y no programadas hubo y en qué sistemas.

Escribe SOLO la causa probable de la sección Detenciones ("causa_probable", máximo {k_frases} frases, unas {k_palabras}
palabras): qué sugieren las intervenciones sobre el origen de la falla, sin repetir el diagnóstico (no vuelvas a
contar las intervenciones ni a listar sistemas y fechas). Mira si un mismo problema se repitió en un sistema, si quedó
sin cierre o si hubo trabajos justo antes de la fecha de análisis; di qué origen se vuelve más probable y con qué modo
destacado concuerda. Es probable, nunca confirmado. Si las intervenciones no orientan la causa (por ejemplo, solo
trabajos programados), dilo en una frase.

Lo que NO va:
- Lo que el registro no dice: nada de "no quedó registrada una reparación", "no se anotaron mediciones", "sin causa
  confirmada", "no se especificó el componente". Esas frases ensucian el mensaje; si un registro no trae el dato,
  simplemente no lo uses.
- Lo que pasó en la fecha de análisis o después: no hay información de eso.

Coherencia con los registros:
- Cada afirmación sale del texto ("registro") de una acción, con el subsistema de ESA acción. No atribuyas lo que dice
  una acción a otro subsistema ni a otra intervención.
- Nombra solo componentes que el registro menciona.
- Relaciona una intervención con un modo destacado solo si ese modo está en modos_que_nombra_el_registro. Los
  modos_del_mismo_subsistema solo indican la misma zona del motor: puedes decir "en la misma zona", nunca que la
  intervención se relaciona con ese modo.
- Las correctivas repetidas y el último mantenimiento programado cubren 180 días: si los mencionas, di "en los últimos
  seis meses".

Reglas:
- No afirmes que una reparación falló, que causó la falla ni que algo quedó "confirmado por los registros".
- Fechas como "29 oct". Al sistema que destaca los modos llámalo "el monitoreo de riesgo".
- No menciones fuentes que no recibes (análisis de aceite, gráficos del monitoreo de riesgo).
- Si el registro usa una sigla o un código que no está explicado (por ejemplo "UF", "7313"), no lo expandas ni lo
  adivines: nombra el componente o el síntoma que sí describe el registro.
{lineamientos(perfil)}
{estilo_redaccion()}
Devuelve SOLO JSON con la estructura pedida."""


def redactar_detenciones(evid: dict, perfil: dict, sistema: str, llm_fn: LlmFn) -> dict:
    """Diagnostico (de los datos, diagnostico_detenciones) y causa probable (la IA) de Detenciones. Sin registros que
    leer, o sin intervenciones del sistema en la ventana, textos fijos (`fijo`: True) y sin IA."""
    previas = evid.get("detenciones_previas")
    if previas is None:
        return {**SIN_REGISTROS, "origen": "fijo", "fijo": True, "controles": []}
    if not previas:
        return {"diagnostico": f"No hubo intervenciones del {sistema} en los 3 meses previos a la fecha de análisis.",
                "causa_probable": "Las detenciones no orientan la causa de la falla.",
                "origen": "fijo", "fijo": True, "controles": []}
    diagnostico = diagnostico_detenciones(evid, sistema) or (
        f"En los 3 meses previos hubo {len(previas)} intervenciones sobre el {sistema}.")
    r = pedir(llm_fn, prompt_detenciones(perfil, sistema), entrada_detenciones(evid, perfil, sistema), ESQUEMA_DETENCIONES)
    causa = r["causa_probable"].strip()
    return {"diagnostico": diagnostico, "causa_probable": causa, "origen": "ia", "fijo": False,
            "controles": controles_diagnostico_causa({"diagnostico": "", "causa_probable": causa})}


# =============================================================================
# Resumen
# =============================================================================
def confianzas_permitidas(evid: dict) -> List[str]:
    """Las confianzas hasta el techo que permiten los datos (auditoria.techo_confianza)."""
    techo = (evid.get("auditoria") or {}).get("techo_confianza")
    return c.CONFIANZAS[:c.CONFIANZAS.index(techo) + 1] if techo in c.CONFIANZAS else list(c.CONFIANZAS)


# Causa probable del Resumen: una, o dos hipotesis cuando las secciones apuntan a causas distintas, cada una con las
# secciones que la respaldan ("el aceite y la detención del 30 sep").
_CAUSAS = {"type": "array", "items": _obj({"causa": _TEXTO, "respaldo": _TEXTO})}


def esquema_resumen(evid: dict) -> dict:
    return {"name": "resumen_secciones", "strict": True, "schema": _obj({
        "diagnostico": _TEXTO, "causas": _CAUSAS, "acciones": _LISTA_TEXTO, "riesgo_si_no_se_hace": _TEXTO,
        "confianza": _enum(confianzas_permitidas(evid)), "motivo_confianza": _TEXTO,
    })}


def entrada_resumen(evid: dict, perfil: dict, sistema: str, detenciones: dict,
                    contexto_cliente: Optional[dict] = None) -> dict:
    diag_m, causa_m, nota_m = _textos_predictivo(evid)
    obs = (evid.get("aceite") or {}).get("observaciones")
    aceite = ({"diagnostico": obs["diagnostico"], "causa_probable": obs["causa_probable"]} if obs else
              {"diagnostico": "No hay muestras de aceite del sistema en los 3 meses previos.",
               "causa_probable": "El aceite no orienta la causa de la detención.", "sin_muestras": True})
    entrada = {
        "unidad": evid["consulta"]["unidad"], "sistema": sistema, "equipo": perfil["equipo"],
        "fecha_detencion": evid["consulta"]["fecha"],
        "aceite": aceite,
        # El analisis publicado mas las frases de respuesta de la seccion (desde cuando estaba fuera de lo normal,
        # los modos frente a la flota y el estado general del motor), tal como las lee el cliente.
        "monitoreo_de_riesgo": {"diagnostico": diag_m, "causa_probable": causa_m, "nota": nota_m,
                                **{k: v for k, v in frases_monitoreo(evid).items() if v}},
        "detenciones": {"diagnostico": detenciones["diagnostico"], "causa_probable": detenciones["causa_probable"],
                        "sin_registros": bool(detenciones.get("fijo"))},
        # Las verificaciones del catalogo para los modos destacados: de ahi salen las acciones concretas.
        "verificaciones_sugeridas": {
            c.NOMBRE_MODO.get(r["modo"], r["modo"]): [
                {k: v for k, v in x.items() if k in ("accion", "que_buscar")}
                for x in c.verificaciones(c.VERIFICACIONES_POR_MODO.get(r["modo"], []))]
            for r in evid.get("ranking_modos", []) if r["nivel"] in ("alto", "medio")},
        "techo_de_confianza": confianzas_permitidas(evid)[-1],
        "advertencias_de_datos": (evid.get("auditoria") or {}).get("advertencias", []),
    }
    contexto = {k: v for k, v in (contexto_cliente or {}).items() if v}
    if contexto:
        entrada["contexto_cliente"] = contexto
    return entrada


def prompt_resumen(perfil: dict) -> str:
    d, k, a = (c.LIMITES_MENSAJE[x] for x in ("diagnostico", "causa_probable", "acciones"))
    return f"""Eres un ingeniero de confiabilidad. Una unidad ({perfil["equipo"]}, cliente {perfil["nombre"]}) tuvo una
detención y su informe preliminar de falla ya tiene tres secciones escritas, cada una con su diagnóstico y su causa
probable: Aceite (las muestras de laboratorio), Monitoreo de riesgo (el análisis publicado para la unidad) y
Detenciones (las intervenciones de mantención). Las recibes tal como las lee el cliente, más el techo de confianza
que permiten los datos, sus advertencias y las verificaciones sugeridas para los modos destacados. A veces llega un
relato del cliente (contexto_cliente) que nadie verificó.

Aceite describe la última muestra antes de la detención (y un antecedente solo cuando cambia esa lectura): úsala con
esa misma lectura. Si la última salió normal, no digas que el aceite estaba mal salvo que la sección lo diga.

Monitoreo de riesgo trae además las frases que el cliente lee en esa sección: desde_cuando (desde cuándo la unidad
estaba fuera de lo normal), modos_frente_a_la_flota (los modos más altos frente a la flota, ya en palabras del
cliente) y, si aplica, estado_general_del_motor. Úsalas con las mismas palabras; no las conviertas en cifras.

Escribe el Resumen del informe, integrando SOLO esas tres secciones:
- diagnostico (máximo {d[0]} frases, unas {d[1]} palabras): qué pasa probablemente en el equipo.
- causas: la causa probable, como una lista de 1 o {c.MAX_HIPOTESIS} hipótesis. Cada una con causa (máximo {k[0]} frases,
  unas {k[1]} palabras) y respaldo (qué secciones la sostienen, en pocas palabras: "el aceite y la detención del 30
  sep"). Una sola hipótesis si las secciones apuntan a lo mismo o si solo una aporta. Dos hipótesis solo si las
  secciones apuntan a causas distintas y los datos no permiten elegir: no fuerces una sola ni inventes una segunda.
- acciones (1 o {c.MAX_ACCIONES} acciones; unas {a[1]} palabras en total contando riesgo_si_no_se_hace): qué revisar o
  medir durante esta mantención, y dónde. Tómalas de verificaciones_sugeridas de los modos que coinciden con lo que
  dicen las secciones; primero lo del modo más alto frente a la flota. Con dos hipótesis, las acciones deben permitir
  distinguirlas. Si ninguna sección muestra algo, el procedimiento habitual (tomar una muestra de aceite antes de
  drenar).
- riesgo_si_no_se_hace: qué pasa si no se hace, en una frase corta.
- confianza (como máximo el techo de confianza) y motivo_confianza: una frase en palabras del cliente (por ejemplo,
  "el aceite y el monitoreo de riesgo apuntan a lo mismo").

Reglas:
- No agregues hechos, fechas ni causas que no estén en las tres secciones. Una sección sin registros o sin señales no
  aporta: no la uses para subir ni bajar la confianza.
- contexto_cliente no está verificado: úsalo para orientar la redacción, sin subir la confianza.
- Todo es probable, nunca confirmado; la inspección de la unidad confirma la causa. Nunca lo llames "RCA".
- La unidad YA está detenida: las acciones son solo tareas para hacer durante esta mantención. No agregues cuándo
  (nada de "antes de volver a operar", "en la próxima detención" ni plazos) ni lo que viene después de la mantención.
- No uses los niveles del laboratorio ("marginal", "crítico") ni los nombres de los niveles de la flota: dilo en
  palabras simples ("bajó, aunque seguía sobre lo normal").
- Acciones en imperativo formal (usted): "tome", "revise", "mida".
- Al sistema que destaca los modos llámalo "el monitoreo de riesgo".
{lineamientos(perfil)}
Devuelve SOLO JSON con la estructura pedida."""


def controles_resumen(r: dict) -> List[str]:
    causas = [x["causa"] for x in r["causas"]] or [""]
    problemas = []
    for i, causa in enumerate(causas):
        problemas += [p.replace("causa_probable", f"causa {i + 1}") for p in
                      controles_diagnostico_causa({"diagnostico": r["diagnostico"] if i == 0 else "",
                                                   "causa_probable": causa}, c.LIMITES_MENSAJE)
                      if not p.startswith(("palabra", "término", "afirmación", "valor"))]
    if not r["causas"] or len(r["causas"]) > c.MAX_HIPOTESIS:
        problemas.append(f"causas: {len(r['causas'])} (deben ser 1 o {c.MAX_HIPOTESIS})")
    total = sum(_palabras(x) for x in r["acciones"]) + _palabras(r["riesgo_si_no_se_hace"])
    if not r["acciones"] or len(r["acciones"]) > c.MAX_ACCIONES:
        problemas.append(f"acciones: {len(r['acciones'])} (deben ser 1 o {c.MAX_ACCIONES})")
    if total > c.LIMITES_MENSAJE["acciones"][1] * c.TOLERANCIA_LARGO:
        problemas.append(f"acciones: {total} palabras")
    return problemas + _vocabulario([r["diagnostico"], *causas, *[x["respaldo"] for x in r["causas"]],
                                     r["riesgo_si_no_se_hace"], r["motivo_confianza"], *r["acciones"]])


def redactar_resumen(evid: dict, perfil: dict, sistema: str, detenciones: dict, llm_fn: LlmFn,
                     contexto_cliente: Optional[dict] = None) -> dict:
    """El Resumen (diagnostico, causa probable, acciones, riesgo, confianza y su motivo) desde las tres secciones."""
    entrada = entrada_resumen(evid, perfil, sistema, detenciones, contexto_cliente)
    r = pedir(llm_fn, prompt_resumen(perfil), entrada, esquema_resumen(evid))
    causas = [{"causa": x["causa"].strip(), "respaldo": x["respaldo"].strip()} for x in r["causas"] if x["causa"].strip()]
    r = {**r, "diagnostico": r["diagnostico"].strip(), "causas": causas[:c.MAX_HIPOTESIS] if causas else r["causas"],
         "acciones": [x.strip() for x in r["acciones"][:c.MAX_ACCIONES]]}
    # causa_probable en un solo texto, para el registro y la vista (el PDF muestra las hipotesis por separado)
    r["causa_probable"] = (r["causas"][0]["causa"] if len(r["causas"]) == 1 else
                           " ".join(f"Hipótesis {i}: {x['causa']}" for i, x in enumerate(r["causas"], 1)))
    return {**r, "controles": controles_resumen(r), "entrada": entrada}