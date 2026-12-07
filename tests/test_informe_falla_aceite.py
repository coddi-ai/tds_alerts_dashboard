"""Informe preliminar de falla: muestras de aceite del sistema (src/informe_falla/aceite.py).

Las muestras son sinteticas: ninguna prueba lee data/.
"""

from __future__ import annotations

import json

import pandas as pd
import pytest

from src.informe_falla import aceite as a, agent, config, report_html

FECHA, DESDE = "2025-12-05", "2025-09-01"
PERFIL = config.perfil_cliente("CAPSTONE")


def _muestra(dia, unidad="CA-30", componente="MOTOR DIESEL", normalizado="motor diesel", horas_aceite=100.0,
             estado="Normal", fuera=(), anomalia="Normal", recomendacion="Continuar con monitoreo."):
    return {
        "unitId": unidad, "sampleDate": pd.Timestamp(dia), "componentName": componente,
        "componentNameNormalized": normalizado, "componentHours": 500.0, "oilMeter": horas_aceite,
        "report_status": estado, "anomalyType": anomalia, "ai_recommendation": recomendacion,
        "breached_essays": json.dumps([{"essay": e, "value": 8.4, "threshold": n, "limit": 3.5} for e, n in fuera]),
    }


@pytest.fixture
def fuente(monkeypatch):
    def usar(filas):
        tabla = a._preparar(pd.DataFrame(filas))
        monkeypatch.setattr(a, "_cargar", lambda cliente: tabla)
    return usar


def _evid(aceite_):
    return {"consulta": {"unidad": "CA-30", "fecha": FECHA}, "ranking_modos": [
        {"modo": "bearing_wear_risk", "nivel": "alto"}, {"modo": "thermal_imbalance_risk", "nivel": "alto"},
        {"modo": "blowby_risk", "nivel": "ninguno"}], "aceite": aceite_}


def test_solo_muestras_del_sistema_en_la_ventana(fuente):
    fuente([
        _muestra("2025-08-31"),                                                     # antes de la ventana
        _muestra("2025-09-01"),
        _muestra("2025-11-29"),
        _muestra("2025-11-30", componente="Motor de giro", normalizado="motor de giro"),   # otro sistema
        _muestra("2025-11-30", unidad="CA-31"),
        _muestra(FECHA),                                                            # el dia de la detencion
        _muestra("2025-12-08"),                                                     # posterior
    ])
    r = a.muestras_aceite("CAPSTONE", "CA-30", FECHA, DESDE)
    assert r["disponible"] and r["componentes"] == ["Motor diesel"]
    assert [m["fecha"] for m in r["muestras"]] == ["2025-09-01", "2025-11-29"]
    assert r["muestras"][-1]["dias_antes"] == 6
    assert (r["ventana_desde"], r["ventana_hasta"]) == ("2025-09-01", "2025-12-04")


def test_niveles_cualitativos_sin_concentraciones(fuente):
    fuente([_muestra("2025-11-22", estado="Alerta", fuera=[("Cobre", "Critico"), ("Viscocidad", "Marginal")],
                     recomendacion="Diagnóstico: cobre alto (Cu 8,4 ppm, K 2,7 ppm). Acción: Cambio de lubricante. "
                                   "Seguimiento cada 125 hrs.")])
    m = a.muestras_aceite("CAPSTONE", "CA-30", FECHA, DESDE)["muestras"][0]
    assert m["fuera_de_limite"] == {"Cobre": "crítico", "Viscosidad": "marginal"}
    assert "ppm" not in m["recomendacion"] and "8,4" not in m["recomendacion"]
    assert "cada 125 hrs" in m["recomendacion"]


def test_cambio_de_aceite_por_componente(fuente):
    fuente([
        _muestra("2025-10-01", componente="Motor diesel delantero", normalizado="motor diesel delantero", horas_aceite=50),
        _muestra("2025-10-02", componente="Motor diesel trasero", normalizado="motor diesel trasero", horas_aceite=400),
        _muestra("2025-10-10", componente="Motor diesel delantero", normalizado="motor diesel delantero", horas_aceite=200),
        _muestra("2025-10-11", componente="Motor diesel trasero", normalizado="motor diesel trasero", horas_aceite=20),
    ])
    r = a.muestras_aceite("CAPSTONE", "CA-30", FECHA, DESDE)
    assert r["componentes"] == ["Motor diesel delantero", "Motor diesel trasero"]
    # La primera de cada componente no marca cambio; solo el trasero reinicio su horometro.
    assert [(m["fecha"], m["cambio_de_aceite"]) for m in r["muestras"]] == [
        ("2025-10-01", False), ("2025-10-02", False), ("2025-10-10", False), ("2025-10-11", True)]


def test_sin_fuente_o_sistema_sin_componentes(fuente):
    fuente([])
    assert a.muestras_aceite("CAPSTONE", "CA-30", FECHA, DESDE)["motivo"] == "sin_fuente"
    assert a.muestras_aceite("CAPSTONE", "CA-30", FECHA, DESDE, sistema="transmision")["motivo"] == "sistema_sin_componentes"


def _con_muestras(fuente):
    fuente([_muestra("2025-11-06", estado="Alerta", fuera=[("Cobre", "Critico")], anomalia="Desgaste de Componentes",
                     recomendacion="Diagnóstico: desgaste. Acción: Cambio inmediato de lubricante."),
            _muestra("2025-11-29")])
    return _evid(a.muestras_aceite("CAPSTONE", "CA-30", FECHA, DESDE))


REFRIGERANTE = "Diagnóstico: contaminación por refrigerante, posible fuga. Acción: revisar el sistema de refrigeración."


def _obs(fuente, filas):
    fuente(filas)
    return a.observaciones_laboratorio(_evid(a.muestras_aceite("CAPSTONE", "CA-30", FECHA, DESDE)), "CAPSTONE", PERFIL,
                                       lambda *_: pytest.fail("la sección Aceite no llama a la IA"))


def test_la_ultima_fuera_de_normal_con_su_diagnostico_y_la_recurrencia(fuente):
    obs = _obs(fuente, [
        {**_muestra("2025-10-10", estado="Anormal", fuera=[("Potasio", "Critico")], recomendacion=REFRIGERANTE),
         "trackingState": "Seguimiento"},
        {**_muestra("2025-10-20", estado="Alerta", fuera=[("Cobre", "Marginal")], recomendacion=REFRIGERANTE),
         "trackingState": "Seguimiento"},
        {**_muestra("2025-11-29", estado="Anormal", fuera=[("Potasio", "Critico"), ("Sodio", "Marginal")],
                    recomendacion=REFRIGERANTE), "trackingState": "Seguimiento"},
    ])
    # Solo el "Diagnóstico:" de ai_recommendation (la "Acción:" no va); la recurrencia por elemento.
    assert obs == {
        "origen": "laboratorio",
        "diagnostico": "La última muestra, del 29 nov, salió anormal. Contaminación por "
                       "refrigerante, posible fuga. El problema se repite: Potasio ya había salido fuera de límite en "
                       "una muestra anterior del período, el 10 oct.",
        "causa_probable": "En los últimos 3 meses, las muestras de aceite han salido anormales para: Potasio, Cobre "
                          "y Sodio.",
        "controles": []}


def test_la_ultima_normal_y_las_anteriores(fuente):
    obs = _obs(fuente, [
        {**_muestra("2025-10-10", estado="Alerta", fuera=[("Hierro", "Critico")], recomendacion=REFRIGERANTE),
         "trackingState": "Seguimiento"},
        # Normal con un ensayo marginal: no esta en seguimiento, su elemento no cuenta como anormal.
        {**_muestra("2025-11-29", fuera=[("Vanadio", "Marginal")]), "trackingState": "Normal"},
    ])
    assert obs["diagnostico"] == ("La última muestra, del 29 nov, salió normal. Antes, en el período, una muestra "
                                  "había salido fuera de lo normal; la más reciente, el 10 oct, por Hierro.")
    assert obs["causa_probable"] == "En los últimos 3 meses, las muestras de aceite han salido anormales para: Hierro."


def test_primera_vez_y_sin_elementos_anormales(fuente):
    obs = _obs(fuente, [{**_muestra("2025-11-29", estado="Alerta", fuera=[("Cobre", "Critico")],
                                    recomendacion="Diagnóstico: desgaste. Acción: cambio de lubricante."),
                         "trackingState": "Alerta"}])
    assert obs["diagnostico"] == ("La última muestra, del 29 nov, salió en alerta. "
                                  "Desgaste. Es la primera muestra fuera de lo normal del período.")
    obs = _obs(fuente, [_muestra("2025-11-01"), _muestra("2025-11-29")])
    assert obs["diagnostico"] == "La última muestra, del 29 nov, salió normal."
    assert obs["causa_probable"] == ("En los últimos 3 meses, las muestras de aceite no han salido anormales para "
                                     "ningún elemento.")


def test_el_estado_de_seguimiento_manda_sobre_el_resultado(fuente):
    """trackingState Normal con resultado Alerta: no es una muestra fuera de lo normal para estos textos."""
    obs = _obs(fuente, [{**_muestra("2025-11-29", estado="Alerta", fuera=[("Cobre", "Marginal")]),
                         "trackingState": "Normal"}])
    assert obs["diagnostico"] == "La última muestra, del 29 nov, salió en alerta."
    assert "ningún elemento" in obs["causa_probable"]


def test_dos_motores_cada_uno_con_su_ultima_muestra(fuente):
    obs = _obs(fuente, [
        _muestra("2025-11-20", componente="Motor diesel delantero", normalizado="motor diesel delantero"),
        {**_muestra("2025-11-21", componente="Motor diesel trasero", normalizado="motor diesel trasero",
                    estado="Alerta", fuera=[("Potasio", "Critico")], recomendacion=REFRIGERANTE),
         "trackingState": "Seguimiento"},
    ])
    assert obs["diagnostico"].startswith("La última muestra del motor diesel delantero, del 20 nov, salió normal. "
                                         "La última muestra del motor diesel trasero, del 21 nov, salió en alerta.")


def test_sin_muestras_no_hay_observaciones(fuente):
    fuente([_muestra("2025-12-08")])
    evid = _evid(a.muestras_aceite("CAPSTONE", "CA-30", FECHA, DESDE))
    assert a.observaciones_laboratorio(evid, "CAPSTONE", PERFIL, None) is None


def test_tarjeta_del_informe(fuente):
    evid = _con_muestras(fuente)
    evid["aceite"]["observaciones"] = {"origen": "ia", "diagnostico": "Cobre crítico desde el 6 nov.",
                                       "causa_probable": "Se sospecha desgaste.", "controles": []}
    html = report_html._bloque_aceite(evid)
    assert "<h2>2. Aceite</h2>" in html and "<svg" in html
    assert ("Motor diesel: 2 muestras de aceite entre el 1 sep 2025 y el 4 dic 2025; 1 con resultado fuera de lo "
            "normal (1 en Alerta). La última se tomó el 29 nov 2025, 6 días antes de la detención, con resultado Normal.") in html
    assert "Cobre (crítico)" in html and "ppm" not in html
    # El diagnostico y la causa probable van en el mismo recuadro que Monitoreo de riesgo, con su nota.
    assert report_html._cierre("Cobre crítico desde el 6 nov.", "Se sospecha desgaste.",
                               "Según la última muestra antes de la detención (29 nov 2025) y el diagnóstico "
                               "del laboratorio.") in html


def test_tarjeta_sin_muestras_y_sin_fuente(fuente):
    fuente([_muestra("2025-12-08")])
    html = report_html._bloque_aceite(_evid(a.muestras_aceite("CAPSTONE", "CA-30", FECHA, DESDE)))
    assert "Motor: no hay muestras de aceite entre el 1 sep 2025 y el 4 dic 2025." in html
    fuente([])
    assert report_html._bloque_aceite(_evid(a.muestras_aceite("CAPSTONE", "CA-30", FECHA, DESDE))) == ""
    assert report_html._bloque_aceite({"consulta": {"unidad": "CA-30", "fecha": FECHA}}) == ""   # registros antiguos


def test_la_ia_del_informe_no_recibe_el_aceite():
    enviada = agent.evidencia_para_ia({"consulta": {"unidad": "CA-30"}, "aceite": {"muestras": [1]}})
    assert "aceite" not in enviada


# ---------------------------------------------------------------------------
# Con la data real (data/): se saltan si la copia local no esta
# ---------------------------------------------------------------------------
DATA_ACEITE = config.PROJECT_ROOT / "data" / "oil" / "golden" / "capstone" / "classified.parquet"
DATA_PREDICTIVO = config.PROJECT_ROOT / "data" / "predictive" / "golden" / "capstone"
con_data = pytest.mark.skipif(not DATA_ACEITE.is_file(), reason="sin data/oil local de Capstone")
con_data_completa = pytest.mark.skipif(not (DATA_ACEITE.is_file() and DATA_PREDICTIVO.is_dir()),
                                       reason="sin data/ local de Capstone (aceite y Predictivo)")

# Los dos casos revisados en el notebook borrador: (unidad, fecha, inicio de la ventana, muestras, fuera de lo normal,
# ultima muestra, su resultado, cambios de aceite inferidos).
CASOS = [
    ("CA-30", "2025-12-05", "2025-09-01", 13, 9, "2025-11-29", "Normal",
     ["2025-09-19", "2025-09-26", "2025-11-02", "2025-11-29"]),
    ("CA-80", "2026-10-04", "2026-06-29", 12, 9, "2026-10-01", "Alerta",
     ["2026-08-09", "2026-09-02", "2026-09-18", "2026-10-01"]),
]


@con_data
@pytest.mark.parametrize("unidad, fecha, desde, n, fuera, ultima, resultado, cambios", CASOS)
def test_data_real_muestras_de_la_ventana(unidad, fecha, desde, n, fuera, ultima, resultado, cambios):
    r = a.muestras_aceite("CAPSTONE", unidad, fecha, desde)
    ms = r["muestras"]
    assert r["disponible"] and r["componentes"] == ["Motor diesel"]
    assert len(ms) == n and sum(m["resultado"] != "Normal" for m in ms) == fuera
    assert (ms[-1]["fecha"], ms[-1]["resultado"]) == (ultima, resultado)
    assert [m["fecha"] for m in ms if m["cambio_de_aceite"]] == cambios
    # Nada fuera de la ventana y ninguna concentracion en lo que viaja.
    assert all(desde <= m["fecha"] < fecha for m in ms)
    assert not any(a._VALOR.search(m["recomendacion"]) for m in ms)


@con_data_completa
@pytest.mark.parametrize("unidad, fecha, desde, n, fuera, ultima, resultado, cambios", CASOS)
def test_data_real_informe_con_la_tarjeta(monkeypatch, tmp_path, unidad, fecha, desde, n, fuera, ultima, resultado, cambios):
    """El flujo del boton del dashboard (service.generar_informe) con la data real; la IA y el PDF simulados."""
    from src.informe_falla import service
    from src.informe_falla.probar_informe import ia_de_relleno

    monkeypatch.setenv("INFORME_FALLA_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("INFORME_FALLA_ORIGEN", "local")
    monkeypatch.setattr(service, "pdf_disponible", lambda: True)
    documentos = []
    monkeypatch.setattr(service, "html_a_pdf", lambda html: documentos.append(html) or b"%PDF-sintetico")
    esquemas = []

    def llm(system, user, esquema):
        esquemas.append(esquema["name"])
        return ia_de_relleno(system, user, esquema)

    etapas = []
    resultado_ = service.generar_informe({"client": "CAPSTONE", "unit": unidad, "event_date": fecha, "system": "motor",
                                          "images": [], "requested_by": "pytest"}, llm_fn=llm, avance=etapas.append)
    assert resultado_["status"] == service.STATUS_READY
    assert etapas == list(service.ETAPAS)             # la barra de progreso de la vista pasa por todas, en orden
    # Aceite, Detenciones (solo con registros de mantencion: CA-80 no tiene) y el Resumen, en ese orden.
    con_registros = unidad == "CA-30"
    assert esquemas == ((["detenciones_causa"] if con_registros else []) + ["resumen_secciones"])
    html = documentos[0]
    assert (html.index("<h2>1. Resumen</h2>") < html.index("<h2>2. Aceite</h2>")
            < html.index("<h2>3. Monitoreo de riesgo</h2>") < html.index("<h2>4. Detenciones</h2>"))
    assert "calefacción" not in html                # la cabina no es del motor (CA-30 tiene un registro)
    assert f"{n} muestras de aceite" in html and f"{fuera} con resultado fuera de lo normal" in html
    assert f"Última: {report_html._fecha_corta(ultima)}" in html
    assert "Según la última muestra antes de la detención" in html and "ppm" not in html
    assert "Aceite: incorporado" in html

