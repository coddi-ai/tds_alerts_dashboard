# Informe preliminar de fallas: de dónde sale cada dato

Actualizado: 2026-12-01 · `catalog.VERSION = 3` · prompts `secciones-2`.

Este documento recorre el PDF del **Informe preliminar de fallas** (Reportes > Informe preliminar de falla,
`/reporting/informe-falla`) **en el mismo orden en que aparece**. Para cada bloque dice:

- **Fuente**: archivo/tabla y columnas que se leen;
- **Filtro**: qué filas entran (unidad, ventana de fechas);
- **Cálculo**: cómo se transforma (función y archivo);
- **LLM**: si el texto lo escribe una IA en el momento de generar el informe, si viene ya escrito por una IA
  aguas arriba, o si lo escribe el código (determinista).

Documentos anteriores (contexto histórico, parcialmente desactualizados):
[informe_preliminar_contexto_y_detenciones.md](informe_preliminar_contexto_y_detenciones.md) y
[informe_falla_pendientes.md](informe_falla_pendientes.md).

---

## 0. Resumen rápido

| # | Bloque del PDF | Fuente principal | ¿LLM? |
|---|---|---|---|
| — | Cabecera (Detención, Equipo, Fecha de emisión, N.º de informe) | Formulario + `unit_status_summary`/`risk_scores` (nombre de la unidad) | No |
| — | Línea "Fuentes: …" | Disponibilidad de aceite y mantenciones | No |
| 1 | **Resumen**: Diagnóstico, Causa probable / Hipótesis, Acciones, riesgo | Textos de las secciones 2, 3.1–3.4 y 4 + catálogo de verificaciones + relato del formulario | **Sí — llamada IA n.º 3** |
| 1 | Resumen: Confianza (barras + nivel + motivo) | Nivel: IA, **acotado** por el techo de confianza calculado; motivo: IA | **Sí** (con tope determinista) |
| 1 | Resumen: "Basado en" (chips) | Presencia de muestras de aceite y de registros de mantención | No |
| 2 | Aceite: textos de muestreo, línea de tiempo, tabla de últimas muestras | `oil/golden/{cliente}/classified.parquet` | No |
| 2 | Aceite: Diagnóstico y Causa probable | `classified.parquet` (`ai_recommendation`, resultados) + modos destacados | **Sí — llamada IA n.º 1** (con respaldo sin IA) |
| 3.1 | Monitoreo de riesgo: Qué concluyó (Diagnóstico / Causa probable) | `predictive/golden/{cliente}/motor/unit_failure_analisis` | **No en el informe**: es texto que la IA del Predictivo publicó antes (análisis inteligente) |
| 3.2 | Desde cuándo la unidad estaba fuera de lo normal (frase + cuadros semanales) | `unit_status_summary` (`estado`, `dias_sin_datos`) | No |
| 3.3 | Qué modos de falla estaban más altos (tabla + gráficos) | `risk_scores` (`risk_value`, `risk_level`) y `unit_status_summary` (`modos_ordenados`) | No |
| 3.4 | Estado general del motor para sus horas de uso (frase + gráfico) | `cumulative_risk_curve` (+ metadatos del parquet) | No |
| 4 | Detenciones: cajas, línea de tiempo, antecedentes, detalle | `mantentions/golden/{cliente}/Maintance_Labeler_Views/query_3_…` y `query_7_…` | No |
| 4 | Detenciones: Diagnóstico y Causa probable | Las intervenciones de la tabla + antecedentes + modos destacados | **Sí — llamada IA n.º 2** (texto fijo si no hay registros) |
| — | Pie (alcance, limitación, brechas de datos) | Textos fijos + auditoría diaria de `risk_scores` | No |
| — | Anexo. Registro fotográfico | Imágenes subidas en el formulario | No |

**Total: hasta 3 llamadas a la IA por informe**, en este orden: Aceite → Detenciones → Resumen. El Resumen se
escribe al final y **solo** a partir de lo que dicen las otras secciones.

---

## 1. Flujo de generación

```mermaid
flowchart TD
    F[Formulario: unidad, sistema, fecha, relato, fotos] --> D[1. datos: unit_status_summary + risk_scores]
    D --> E[2. evidencia: armar_evidencia, sin IA]
    E --> P[3. predictivo: unit_failure_analisis + cumulative_risk_curve]
    P --> M[4. mantenciones: query_3 + query_7]
    M --> A[5. aceite: classified.parquet]
    A -->|hay muestras| IA1[6. IA n.º1: Diagnóstico/Causa de Aceite]
    A -->|sin muestras| IA2
    IA1 --> IA2[7. IA n.º2: Diagnóstico/Causa de Detenciones]
    IA2 --> IA3[8. IA n.º3: Resumen]
    IA3 --> PDF[9. HTML + WeasyPrint -> PDF + registro JSON]
```

Orquestación: `generar_informe` en [service.py](../../src/informe_falla/service.py). Las etapas y el % de avance
que ve el usuario (`ETAPAS`): datos 5 %, evidencia 15 %, predictivo 22 %, mantenciones 28 %, aceite 33 %,
observaciones 38 %, redacción_detenciones 55 %, redacción_resumen 72 %, pdf 92 %.

Corre en un hilo en segundo plano (`iniciar` / `estado`), con `INFORME_FALLA_MAX_WORKERS` (default 2) informes
simultáneos.

### Entrada: el formulario

[src/data/informe_falla_request.py](../../src/data/informe_falla_request.py) → `build_informe_request`:

| Campo | Uso |
|---|---|
| `client` | Cliente activo del dashboard. Define las carpetas de datos y el perfil (`config.PERFILES_CLIENTE`). |
| `unit` | Unidad. Se normaliza con `unit_key` y se resuelve al nombre que usan los datos del Predictivo (`T_9` → `T_09`). |
| `system` | Hoy solo se admite `motor` (`SISTEMAS_SOPORTADOS`). Otro valor → error `unsupported_system`. |
| `event_date` | Fecha de la detención. Todo lo que se lee es **estrictamente anterior** a esta fecha. |
| `title`, `description`, `findings`, `actions` | Relato del cliente. **No se muestra en el PDF**; va solo a la IA del Resumen como `contexto_cliente` (no verificado). Visible en el formulario solo con `INFORME_FALLA_FORMULARIO_COMPLETO=true`. |
| `images` | Fotos (máx. 6, 4 MB c/u, png/jpeg/webp/gif). Van al Anexo. No van a la IA. |
| `requested_by` | Solo para el registro JSON. |

### Ventanas de tiempo (comunes a todo el informe)

Definidas en [catalog.py](../../src/informe_falla/catalog.py) y calculadas en `evidence._evidencia_semanal`:

| Ventana | Valor | Se usa en |
|---|---|---|
| Período analizado ("3 meses") | `periodo_desde` = máx(`fecha_inicio_base` del cliente, lunes de la semana de la detención − 13 semanas); `periodo_hasta` = fecha − 1 día | Línea "Fuentes", 3.2, gráficos 3.3, Aceite |
| Último mes (semanal) | Semanas ISO −4 a −1 (la semana de la detención se **excluye**) | Niveles por modo, veredicto |
| Último mes (diario) | Los 28 días anteriores a la fecha (sí incluye los días de la semana de la detención previos a la fecha) | Niveles diarios, techo de confianza, brechas del pie |
| Mantenciones | fecha − 13 semanas a fecha − 1 día; antecedentes agregados: fecha − 180 días | Sección 4 |

`fecha_inicio_base`: Capstone = 2025-07-12 (inicio de la telemetría; antes el score solo usaba aceite). Otros
clientes: sin corte.

---

## 2. Fuentes de datos (inventario)

### 2.1 Predictivo (capa golden), motor

Lectura: [fuentes.py](../../src/informe_falla/fuentes.py). Origen según `INFORME_FALLA_ORIGEN`:

- `local` (default): `{INFORME_FALLA_DATA_DIR}` (default `data/`) →
  `data/predictive/golden/{cliente}/motor/{tabla}/year=YYYY/week=WW/<archivo>.parquet`
- `s3`: `s3://{ERS_S3_BUCKET}/MultiTechnique Alerts/predictive/golden/{cliente}/motor/{tabla}/year=YYYY/week=WW/<archivo>.parquet`

Archivo de cada semana (`_archivo_canonico`): primero `<tabla>.parquet`, si no `part-0.parquet`, si no el único
archivo de la carpeta; con varios y ninguno canónico, la semana se omite. Solo cuentan particiones que cuelgan
**directamente** de la tabla: `_staging/` y `_runs/` se ignoran.

| Tabla | Archivo típico | Qué semanas se leen | Columnas usadas |
|---|---|---|---|
| `unit_status_summary` | `part-0.parquet` | Solo las semanas cuyo lunes cae entre (lunes de la detención − 14 semanas) y el lunes de la detención (`semanas_del_informe`) | `Unit`, `Fecha`, `year`, `week`, `modos_ordenados` (JSON modo→score semanal), `estado`, `dias_sin_datos`, `ranking`, `peor_modo`, `peor_valor` |
| `risk_scores` | `part-0.parquet` | Las mismas semanas | `Unit`, `Fecha`, `failure_mode`, `risk_value`, `risk_level` |
| `unit_failure_analisis` | `unit_failure_analisis.parquet` | **Todas** las particiones publicadas | `Unit`, `Fecha`, `diagnostico`, `causa_probable`, `acciones`, `limitacion`, `analisis_fuente` |
| `cumulative_risk_curve` | `part-0.parquet` | **Una sola**: la última partición de una semana anterior a la de la detención (si no hay, la más antigua, marcada como posterior) | `Unit`, `Fecha`, `ciclo`, `curva`, `componentHours_filled`, `ranking_acumulado_ajustado`, `banda_media`, `banda_umbral`, `estado`, `evaluable` + metadatos del parquet `config` y `banda` |

Caché en memoria por cliente/origen/semana: `INFORME_FALLA_DATA_CACHE_SECONDS` (default 900 s).

### 2.2 Aceite

[aceite.py](../../src/informe_falla/aceite.py) → `src.data.loaders.load_oil_classified`.

- Archivo: `{DASHBOARD_DATA_ROOT}/oil/golden/{cliente}/classified.parquet` (default `data/oil/golden/{cliente}/classified.parquet`).
  Es la misma fuente que la vista de Aceite. **Siempre local** (no usa `INFORME_FALLA_ORIGEN` ni S3).
- Columnas: `unitId`, `sampleDate`, `componentName`, `componentNameNormalized`, `componentHours`, `oilMeter`,
  `report_status`, `breached_essays`, `anomalyType`, `ai_recommendation`.
- Componentes del sistema motor (`COMPONENTES_ACEITE`): `componentNameNormalized` ∈ {`motor`, `motor diesel`,
  `motor diesel delantero`, `motor diesel trasero`}.
- Nombres legibles de los ensayos: `src.data.predictive_catalog.get_signals_catalog(cliente)`.
- Ensayos asociados a cada modo de falla: `predictive_catalog.get_oil_variables_for_mode(modo, "motor", cliente)`.

### 2.3 Mantenciones

[mantenciones.py](../../src/informe_falla/mantenciones.py) → loaders de `src/data/loaders.py`.

- Carpeta: `{DASHBOARD_DATA_ROOT}/mantentions/golden/{cliente}/Maintance_Labeler_Views/` (siempre local).
  Ojo: `_get_mantentions_data_path` usa la variable `CLIENT_NAME` si está definida, en vez del cliente activo.
- `query_3_actions_all_equipment.parquet` (una fila por acción; una OT = un `record_id`): `record_id`,
  `machine_code`, `change_date`, `action_system_name`, `action_subsystem_name`, `action_type_name`,
  `action_detail_clean`, `component_names`, `record_original_text` (solo se extrae el rótulo
  `Categoría: …`; el resto se descarta).
- `query_7_intervention_hours_daily.parquet`: `machine_code`, `day`, `intervention_hours`.

### 2.4 Configuración y catálogos (sin datos externos)

- [config.py](../../src/informe_falla/config.py): modelo, timeout, carpetas, perfil del cliente (`equipo`,
  `nombre`, `fecha_inicio_base`).
- [catalog.py](../../src/informe_falla/catalog.py): ventanas, umbrales, nombres de los modos, catálogo de
  verificaciones (`VERIFICACIONES`, `VERIFICACIONES_POR_MODO`), equivalencias modo↔subsistema
  (`SUBSISTEMAS_POR_MODO`, **propuesta sin validar**, solo Capstone), límites de largo de los textos.

---

## 3. El informe, bloque por bloque

Plantilla: [report_html.py](../../src/informe_falla/report_html.py) (`generar`). Estilos:
`src/informe_falla/assets/report.css`. Numeración: si el cliente no tiene fuente de aceite, Monitoreo pasa a
ser la 2 y Detenciones la 3.

### Cabecera — "Informe preliminar de fallas"

| Dato | Fuente | Cálculo | LLM |
|---|---|---|---|
| **Detención** | Formulario `event_date` | Fecha normalizada (`evidence.preparar_consulta`; si trae zona horaria, a `America/Santiago`), formato "8 mar 2026" | No |
| **Equipo** | Formulario `unit`, resuelto contra `unit_status_summary` / `risk_scores` | `service.resolver_unidad`: el nombre de la unidad **tal como lo escriben los datos del Predictivo**. Si no aparece → error `unit_not_found` | No |
| **Fecha de emisión** | Reloj del servidor | `date.today()` al generar | No |
| **N.º de informe** | Unidad + fecha | `numero_informe`: `IPF-<unidad>-<AAAAMMDD de la detención>` | No |

El nombre del cliente no aparece en la cabecera del PDF (se usa en el prompt).

### Línea "Fuentes: …"

Frase armada por código: `aceite` (si hay fuente de aceite para el cliente), `monitoreo de riesgo` (siempre) y
`detenciones` (si `detenciones_previas` no es `None`, es decir, si hay cobertura de mantenciones), "de la unidad,
del `<periodo_desde>` al `<periodo_hasta>`". **Sin LLM.**

---

### 1. Resumen

Lo escribe la **IA (llamada n.º 3)** al final, en `secciones.redactar_resumen`
([secciones.py](../../src/informe_falla/secciones.py)). Bloque HTML: `_bloque_resumen`.

**Qué recibe la IA** (`secciones.entrada_resumen`) — solo lo que el cliente lee en las otras secciones, no
datos crudos:

| Clave de entrada | Origen |
|---|---|
| `aceite.diagnostico`, `aceite.causa_probable` | Lo que escribió la IA n.º 1 (o el respaldo sin IA). Sin muestras: textos fijos + `sin_muestras: true` |
| `monitoreo_de_riesgo.diagnostico`, `.causa_probable`, `.nota` | Texto de 3.1 (`unit_failure_analisis`, vía `_textos_predictivo`) |
| `monitoreo_de_riesgo.desde_cuando` | La frase de 3.2 (código) |
| `monitoreo_de_riesgo.modos_frente_a_la_flota` | Los modos de la tabla 3.3 que no están en "Saludable", con su nivel en palabras |
| `monitoreo_de_riesgo.estado_general_del_motor` | La frase de 3.4, solo si 3.4 se muestra |
| `detenciones.diagnostico`, `.causa_probable`, `.sin_registros` | Lo que escribió la IA n.º 2 (o el texto fijo) |
| `verificaciones_sugeridas` | Catálogo `VERIFICACIONES_POR_MODO` (acción + qué buscar) de los modos con nivel `alto`/`medio` |
| `techo_de_confianza` | Auditoría de datos (ver Confianza) |
| `advertencias_de_datos` | `evid.auditoria.advertencias` (datos viejos, semanas/días faltantes) |
| `contexto_cliente` | Título, descripción, hallazgos y acciones del formulario (si vienen) |
| `unidad`, `sistema`, `equipo`, `fecha_detencion` | Formulario + perfil del cliente |

| Dato del PDF | Campo de la respuesta IA | Detalle | LLM |
|---|---|---|---|
| **Diagnóstico** | `diagnostico` | Máx. 2 frases, ~35 palabras | **Sí** |
| **Causa probable** | `causas[]` | 1 causa, o **2 hipótesis** ("Hipótesis 1/2" + "Respaldo: …") cuando las secciones apuntan a causas distintas. Máx. 2 frases / ~30 palabras c/u | **Sí** |
| **Acciones** | `acciones[]` | 1 o 2 acciones en imperativo, tomadas de `verificaciones_sugeridas`; solo para esta mantención | **Sí** |
| Riesgo (debajo de las acciones) | `riesgo_si_no_se_hace` | Una frase corta | **Sí** |
| **Confianza** (barras + palabra) | `confianza` | La IA elige de un `enum` que **solo** contiene los niveles hasta `techo_confianza` (`esquema_resumen`), así que no puede superarlo | **Sí, acotada por código** |
| Motivo de la confianza | `motivo_confianza` | Una frase | **Sí** |
| **Basado en** (chips) | — | "Aceite: incorporado" si hubo muestras; "Monitoreo de riesgo: incorporado" siempre; "Detenciones: incorporado / sin registros" según `detenciones_previas` | No |

**Techo de confianza** (`evidence.auditoria` y `auditoria_diaria`, sin IA). Si la unidad tiene datos diarios en
`risk_scores`, manda el techo diario:
- `insuficiente`: < 7 días con dato en los últimos 28;
- `baja`: < 25 días con dato, o < 21 días de línea base;
- `media`: en otro caso. **`alta` no se alcanza** en esta versión (una sola fuente cuantitativa).

Sin datos diarios, el techo semanal: `insuficiente` con < 2 semanas válidas en el último mes; `baja` con < 4
semanas de base, < 4 semanas recientes o último dato > 14 días; si no, `media`.

**Prompt:** `secciones.prompt_resumen` + los lineamientos de mensajes de `agent.prompt_informe` (Principios y
Lenguaje). Esquema estricto `resumen_secciones` (Structured Outputs).

---

### 2. Aceite

Se muestra solo si `evid.aceite.disponible` (hay `classified.parquet` para el cliente y el sistema tiene
componentes de aceite). Con fuente pero sin muestras en la ventana, la sección es solo una frase.
Datos: `aceite.muestras_aceite`. Bloque HTML: `_bloque_aceite`.

**Filtro:** `unit_key(unitId)` = unidad, `componentNameNormalized` en los componentes del motor,
`periodo_desde` ≤ `sampleDate` (día) **<** fecha de la detención.

| Dato del PDF | Fuente / columna | Cálculo | LLM |
|---|---|---|---|
| Texto de muestreo por componente ("Motor: N muestras de aceite entre el … y el …; X con resultado fuera de lo normal (… en Alerta y … en Anormal). La última se tomó el …, D días antes de la detención, con resultado …") | `sampleDate`, `report_status`, `componentName` | `_texto_muestreo`: conteos por `report_status` (`Alerta`, `Anormal`) | No |
| Línea de tiempo (un carril por componente, punto por muestra coloreado por resultado) | `sampleDate`, `report_status` | `_linea_muestras` | No |
| Triángulo "Cambio de aceite" | `oilMeter` | **Inferido**: el horómetro del aceite baja respecto de la muestra anterior del mismo componente (la primera muestra de la ventana nunca marca cambio) | No |
| Marca "Detención … · N días" | `query_3` (ver 4) | `_dias_detenida` | No |
| Tabla — Fecha | `sampleDate` | Últimas 3 muestras de cada componente (`MUESTRAS_EN_TABLA`) | No |
| Tabla — Componente | `componentName` | Solo si hay más de un componente | No |
| Tabla — Días antes | `sampleDate` vs fecha | Diferencia en días | No |
| Tabla — Horas motor | `componentHours` | Redondeo a 1 decimal | No |
| Tabla — Horas aceite | `oilMeter` | Redondeo a 1 decimal | No |
| Tabla — Resultado | `report_status` | Tal cual (Normal/Alerta/Anormal, del clasificador del laboratorio) | No |
| Tabla — Fuera de límite | `breached_essays` (JSON `[{essay, threshold}]`) | `niveles_fuera`: nombre legible del ensayo (catálogo de señales) + nivel "marginal"/"crítico". **Sin concentraciones** | No |
| **Diagnóstico** y **Causa probable** de Aceite | Ver abajo | `aceite.observaciones_laboratorio` | **Sí — llamada IA n.º 1** |
| Nota "Resumen de las recomendaciones del laboratorio de N muestras, del … al …" | `sampleDate` | Código | No |

**Llamada IA n.º 1 — Observaciones del laboratorio** (solo si hay al menos una muestra):

- Entrada (`entrada_observaciones`), por muestra: fecha, componente, horas motor, horas aceite,
  `horometro_aceite_reinicia_desde_la_anterior` (cambio de aceite inferido),
  `horas_motor_reinician_desde_la_anterior` (cambio de motor inferido), `motor_en_asentamiento` (≤ 500 h),
  resultado, ensayos fuera de límite con nivel, `tipo_de_anomalia` (`anomalyType`), `diagnostico_laboratorio` y
  `accion_laboratorio` (de `ai_recommendation`, separados por las etiquetas "Diagnóstico:" / "Acción:", **con las
  concentraciones eliminadas** por `sin_concentraciones`). Además, `modos_destacados`: los modos `alto`/`medio`
  del monitoreo de riesgo con sus ensayos de aceite asociados.
- Nota: `ai_recommendation` ya es texto generado por IA **aguas arriba** (pipeline de aceite, `ai_generated_at`);
  aquí se resume en conjunto.
- Prompt: `aceite.prompt_observaciones` + lineamientos. Esquema `aceite_diagnostico_causa`. Límite: 3 frases /
  ~55 palabras por campo.
- **Respaldo sin IA** (`observaciones_sin_ia`) si la llamada falla, no cumple el esquema o el texto trae valores
  de ensayos (ppm, %, cSt): "N de M muestras con resultado fuera de lo normal: <anomalyType> (n, desde el …)" y
  causa "No se pudo resumir la causa a partir de las recomendaciones del laboratorio.". Todas normales: textos
  fijos. Queda marcado en el registro como `origen: "sin_ia"`.

---

### 3. Monitoreo de riesgo

Bloque HTML: `_bloque_monitoreo`. Al pie de la sección: "Fuente: monitoreo de riesgo de CODDI Asset Health."
(fijo). En el PDF nunca se usa la palabra "Predictivo".

#### 3.1 Qué concluyó el monitoreo de riesgo

| Dato | Fuente / columna | Cálculo | LLM |
|---|---|---|---|
| **Diagnóstico** | `unit_failure_analisis.diagnostico` | `analisis_unidad.analisis_unidad`: la fila más reciente de la unidad con `Fecha` **anterior** a la detención | **No en el informe.** Es el "análisis inteligente" que la IA del Predictivo publicó esa semana (`analisis_fuente = "llm"`), el mismo texto que el cliente vio en la plataforma |
| **Causa probable** | `unit_failure_analisis.causa_probable` | Igual | Igual (pre-generado) |
| Nota "Análisis del monitoreo de riesgo del <fecha>[, N días antes de la detención]" | `unit_failure_analisis.Fecha` | Se agrega "N días antes" si tiene más de 14 días (`DIAS_ANALISIS_VIEJO`) | No |

Casos sin texto (código, `_textos_predictivo`):
- Fila sin `diagnostico` (unidad normal, `analisis_fuente = "omitida"`): "El monitoreo de riesgo no mostraba señales
  fuera de lo normal en la semana previa a la detención." / "Sin una causa identificada por el monitoreo de riesgo."
- Sin fila previa o tabla ilegible: "No hay un análisis del monitoreo de riesgo para esta unidad antes de la
  detención." Nunca bloquea el informe.

Las columnas `acciones` y `limitacion` se leen pero **no** aparecen en el PDF ni van al Resumen.

#### 3.2 Desde cuándo la unidad estaba fuera de lo normal

| Dato | Fuente / columna | Cálculo | LLM |
|---|---|---|---|
| Cuadros semanales (uno por semana del período, etiqueta = lunes) | `unit_status_summary.estado` por `year`/`week` | `_semanas`: color Normal / Alerta / Anormal; "Sin datos" si la semana no tiene fila de la unidad o `dias_sin_datos` > 3 (valor congelado) | No |
| Frase de respuesta | Las mismas semanas | `_frase_desde`: busca el tramo final continuo en Alerta/Anormal → "La unidad estuvo fuera de lo normal desde la semana del X, N días antes de la detención[, y llegó a Anormal la semana del Y]." Variantes: "…estaba normal en la última semana con datos; estuvo fuera de lo normal k de las n semanas…", "…normal en todo el período.", "No hay datos…" | No |

Solo entran semanas −13 a −1 cuyo último dato es anterior a la fecha; la semana de la detención se excluye.

#### 3.3 Qué modos de falla estaban más altos

| Dato | Fuente / columna | Cálculo | LLM |
|---|---|---|---|
| Tabla — Modo de falla | `risk_scores.failure_mode` | Nombre en español de `catalog.NOMBRE_MODO`; solo modos que el cliente publica. Orden: nivel frente a la flota (mayor primero), luego el ranking frente a la unidad | No |
| Tabla — Frente a la flota | `risk_scores.risk_level` del **último día con nivel antes de la detención** (`evidence.niveles_flota`) | Traducción: Saludable → "Normal", Monitoreo → "Algo sobre lo normal", Prioridad alta → "10 % más alto", Crítico → "Entre los más altos" | No |
| Nota "Nivel del <fecha> frente a la historia de la flota." | Fecha más reciente de esos niveles | Código | No |
| *Respaldo* (si `risk_scores` no trae `risk_level`, p. ej. particiones antiguas): columna "Último mes" | Nivel frente a la propia unidad (`ranking_modos`) | `alto`/`medio` → "Sobre lo habitual", `bajo` → "Leve alza", resto "Sin cambios" (`_tabla_modos_habitual`) | No |
| Gráficos (uno por modo) | Diario: `risk_scores.risk_value` de los 91 días previos (`_serie_grafico`). Sin datos diarios: score semanal de `unit_status_summary.modos_ordenados` | Se grafican los modos con nivel `alto`/`medio` frente a la unidad **o** en Prioridad alta/Crítico frente a la flota (`_modos_graficados`); si ninguno, el modo principal. Puntos coloreados por `risk_level` del día. Sin niveles: zona "Último mes", línea "Nivel alto habitual de la unidad" (percentil 95 de la base diaria) o "Máximo habitual de la unidad" (semanal), y puntos azules = días/semanas anómalos | No |

Nivel frente a la unidad (`alto`/`medio`/`bajo`/`ninguno`), sin IA, en [evidence.py](../../src/informe_falla/evidence.py):
- **Semanal** (`analizar_metrica`): semana anómala = sobre el P90 de la flota esa semana **y** ≥ 3 desviaciones
  sobre la media de su base **y** ≥ 2 puntos sobre el máximo de su base; nivel según racha y conteo, ajustado por
  especificidad (≤ 20 % de la flota con el mismo patrón) y por el umbral de alerta del Predictivo (≥ 50).
- **Diario** (`analizar_modo_diario`): día anómalo = sobre P90 de la flota, sobre el P95 de su base diaria,
  ≥ 3 desviaciones y ≥ 2 puntos; episodio = 3 días anómalos en 5.
- Nivel final = el mayor entre semanal y diario. De aquí salen los "modos destacados" que usan Aceite,
  Detenciones y el Resumen.

#### 3.4 Estado general del motor para sus horas de uso

Solo aparece si la curva está disponible, la unidad es **evaluable** (≥ 1.500 h, `HORAS_MIN_CURVA`) y tiene
`estado`. Datos: `curva.ciclo_vida`. Bloque: `_bloque_ciclo_vida`.

| Dato | Fuente / columna | Cálculo | LLM |
|---|---|---|---|
| Frase "Para sus horas de uso, el motor estaba dentro de / por sobre / muy por sobre lo habitual de la flota [desde el X], con N horas." | `cumulative_risk_curve.estado` (última fila de la unidad antes de la fecha, ciclo vigente), `componentHours_filled`, `Fecha` | `fuera_de_normal_desde` = inicio del tramo final continuo en Alerta/Anormal | No |
| Gráfico (solo si Alerta o Anormal) | `componentHours_filled` (eje X), `ranking_acumulado_ajustado` (eje Y) de la unidad y de hasta 60 motores de la flota | Muestreo a ≤ 60 puntos por curva (120 la unidad) | No |
| Fondo verde/amarillo/rojo (zonas) | `banda_media`, `banda_umbral` + metadatos `config` (`K_ALERTA`, `K_SIGMA`) | Mediana por 80 tramos de horas; límite de alerta = media + K_ALERTA/K_SIGMA × (umbral − media). **Supuesto por confirmar** con el equipo del Predictivo | No |
| Nota "La curva disponible se calculó después de la detención…" | — | Si no había partición anterior a la semana de la detención | No |

---

### 4. Detenciones

Datos: `mantenciones.antecedentes_mantencion`. Bloque HTML: `_bloque_detenciones`.

**Filtro y reglas (sin IA):**
- Unidad: `unit_key(machine_code)`. Sistema: `action_system_name` ∈ {motor, sistema motor, sistema de motor,
  sistema de motor básico}. Se excluye el subsistema "Cabina de operación".
- Un registro (OT) = un `record_id`. Fecha = primer `change_date` del record. Entran solo records **cerrados antes
  de la fecha** (un record abierto en la fecha puede ser la detención misma).
- Acciones `action_type_name = "Relleno"` no son intervenciones: se cuentan aparte como rellenos (aceite /
  refrigerante / otro, por texto).
- Records sin contenido ("no especifica operación", "sin detalle") se cuentan pero no se muestran.
- **Tipo**: Capstone, por el rótulo `Categoría:` de `record_original_text` ("Programada" vs. "No programada");
  otros clientes, por palabras clave en `action_detail_clean` → Correctiva / Programada / Sin clasificar.
- Cobertura (`_cobertura`): `completa`, `parcial`, `unidad_sin_registros`, `fuera_de_cobertura`, `sin_fuente`.
  En los tres últimos, `detenciones_previas = None` y la sección muestra solo una frase + textos fijos.

| Dato del PDF | Fuente / columna | Cálculo | LLM |
|---|---|---|---|
| Caja "Detenciones relevantes: N en los 3 meses previos" | `query_3` | `len(detenciones_previas)` — **tope de 8** filas (`MAX_FILAS_TABLA`) | No |
| Caja "No programadas" | `query_3` | Cuántas de esas son `Correctiva` | No |
| Caja "Horas de intervención" | `query_7.intervention_hours` | Suma de las horas del **equipo-día** del inicio de cada record | No |
| Línea de tiempo (puntos ámbar/gris/blanco + marca roja de la detención) | `query_3` | Un punto por intervención de la tabla, color por tipo | No |
| "Detención <fecha> · N días" | `query_3` | `_detencion_actual`: OTs con registro entre el día antes y 2 días después de la fecha, hasta su último día. **Posterior a la detención: solo se muestra, nunca va a la IA** | No |
| Tabla "Antecedentes de mantención" — Último mantenimiento programado | `query_3` (ventana de 180 días) | Último record `Programada`, con días antes | No |
| — Rellenos en el período | `query_3` (`action_type_name = Relleno`, 13 semanas) | Conteo por fluido (aceite, refrigerante) | No |
| — No programadas en los últimos 180 días | `query_3` | Subsistemas con ≥ 2 correctivas | No |
| — Otros registros del período | — | Registros por encima del tope de 8 | No |
| Lista "Detalle, de la más reciente a la más antigua" | `query_3`: fecha, `action_subsystem_name`, `action_detail_clean` (recortado a 220 caracteres), `component_names`; `query_7` para las horas | Primera fila fija: "Detención actual — Motivo por confirmar en la inspección." Pastilla "Días previos" si la intervención fue ≤ 2 días antes | No |
| Nota de cobertura parcial | Rango de fechas de `query_3` | `nota_cobertura_mantenciones` | No |
| **Diagnóstico** y **Causa probable** de Detenciones | Ver abajo | `secciones.redactar_detenciones` | **Sí — llamada IA n.º 2** |

**Llamada IA n.º 2 — Detenciones:**
- Entrada (`entrada_detenciones`): sistema, equipo, fecha, ventana, `modos_destacados` (nombres en español), y por
  intervención: fecha, días antes, tipo, subsistema, componentes, descripción, `sin_cierre`,
  `dias_previos_a_la_detencion`, `modos_relacionados` (por subsistema con `SUBSISTEMAS_POR_MODO` o por palabra
  clave en componentes, **propuesta sin validar**). Más `ultimo_mantenimiento_programado`, `recurrencias` y
  conteo de `rellenos`.
- Prompt: `secciones.prompt_detenciones` + lineamientos. Esquema `detenciones_diagnostico_causa`. Límite: 3 frases /
  ~55 palabras por campo.
- **Sin IA** (texto fijo, `fijo: true`, se ve atenuado en el PDF):
  - Sin cobertura (`detenciones_previas = None`): "No hay registros de mantención de la unidad para este período." /
    "Las detenciones no permiten orientar la causa."
  - Cobertura pero ninguna intervención del motor: "No hubo intervenciones del motor en los 3 meses previos a la
    detención." / "Las detenciones no orientan la causa de esta detención."
- Si la llamada falla, el informe completo falla con error `llm` (a diferencia de Aceite, no hay respaldo).

---

### Pie

| Texto | Fuente | LLM |
|---|---|---|
| "Informe preliminar elaborado con los datos del monitoreo de riesgo de los 3 meses previos a la detención. Indica la falla más probable; la causa debe confirmarse con la inspección de la unidad." | Fijo (`ALCANCE`) | No |
| "El monitoreo de riesgo no mide fallas eléctricas, estructurales ni de montaje." | Fijo | No |
| "Faltan datos del monitoreo de riesgo de la unidad: <rangos>." | `risk_scores`: días de los últimos 28 sin dato de la unidad (`auditoria_diaria`, tipo `unidad_sin_datos`), hasta 3 rangos | No |

### Anexo. Registro fotográfico

Imágenes del formulario, tal cual, con su leyenda y nombre de archivo (`_fotos`). Solo data URIs de imagen.
No van a la IA.

---

## 4. Las llamadas a la IA

| | n.º 1 Aceite | n.º 2 Detenciones | n.º 3 Resumen |
|---|---|---|---|
| Función | `aceite.observaciones_laboratorio` | `secciones.redactar_detenciones` | `secciones.redactar_resumen` |
| Cuándo | Solo si hay muestras de aceite | Solo si hay intervenciones del motor en la ventana | Siempre |
| Salida en el PDF | Diagnóstico + Causa probable de la sección 2 | Diagnóstico + Causa probable de la sección 4 | Toda la sección 1 salvo los chips |
| Si falla | Respaldo sin IA; el informe sigue | El informe falla (`llm`) | El informe falla (`llm`) |
| Esquema | `aceite_diagnostico_causa` | `detenciones_diagnostico_causa` | `resumen_secciones` (con `enum` de confianza acotado) |

- **Proveedor / modelo:** OpenAI Chat Completions con Structured Outputs (`response_format: json_schema`,
  `strict: true`), `agent.openai_llm`. Modelo `INFORME_FALLA_MODEL` (default `gpt-6-luna`), timeout
  `INFORME_FALLA_LLM_TIMEOUT_SECONDS` (180 s). `temperature` y `seed` solo se envían si están configurados.
  Clave: `OPENAI_API_KEY` (resuelta por `src.utils.openai_key`).
- **Mensaje system** = el prompt de la sección; **mensaje user** = la entrada en JSON.
- **Lineamientos comunes:** `secciones.lineamientos` recorta "Principios" y "Lenguaje" de `agent.prompt_informe`
  (vocabulario para operador, prohibido "score", "anomalía", "percentil", "curva", "PM", "Predictivo", niveles del
  laboratorio/flota, etc.). `agent.prompt_informe` completo y `agent.correr_agente` **ya no se usan** para
  generar el informe; solo aportan ese texto y los patrones de control.
- **Controles** (no bloquean, salvo el valor de ensayos en Aceite): validación de esquema (`jsonschema`), largo
  (frases/palabras con tolerancia 1,25), palabras prohibidas, términos internos, afirmaciones que los registros no
  permiten ("confirmado por los registros", "causado por la mantención") y valores con unidades. Quedan en el
  registro JSON y en la vista del dashboard; **no van al PDF**.
- **Qué nunca recibe la IA:** concentraciones de los ensayos, la duración de la detención actual, las series de los
  gráficos, las fotos.

---

## 5. Lo que se guarda y lo que no va al PDF

Cada informe queda en `{INFORME_FALLA_OUTPUT_DIR}/{cliente}/` (default `outputs/informe_falla/`):

- `IPF_<unidad>_<fecha>_<AAAAMMDDhhmmss>.pdf`
- `IPF_<unidad>_<fecha>_<AAAAMMDDhhmmss>.json`: `resumen` (para el listado), modelo / temperatura / semilla /
  versión del prompt, `version`, `solicitud` (sin las imágenes), `evidencia` completa, `informe` (textos de la IA
  y sus controles) y `entrada_resumen` (exactamente lo que recibió la IA del Resumen).

En el registro y en la vista, pero **no** en el PDF:
- **Veredicto de las reglas** (`veredicto_reglas`: SEÑAL CLARA / SEÑAL DÉBIL / SIN SEÑAL ANÓMALA / DATOS
  INSUFICIENTES), calculado por código a partir de los niveles por modo y el techo de confianza;
- los controles que fallaron (`report_html.problemas`);
- el relato del formulario.

Validación previa (opcional, `INFORME_FALLA_VALIDAR_DATOS=true`): si el veredicto es DATOS INSUFICIENTES, no se
llama a la IA y la vista explica cuántos días/semanas faltan (`service.disponibilidad`).
