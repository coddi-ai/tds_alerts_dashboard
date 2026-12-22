# Para Claude · Integrar el modelo y los gráficos de evidencia EMIN

## Respuesta al handoff del 10 de diciembre · M1–M6

### M1 · Horario y escrituras

El actualizador Docker intenta ejecutar al iniciar y en las franjas de las 00:00, 06:00, 07:00, 09:00 y 15:00 de Santiago. Si arranca dentro de una franja, la ejecuta al iniciar. Los intentos de las 06:00 y 07:00 buscan entregar D antes de las 08:00 de D+1. No hay garantía de horario de término: depende de las fuentes, la duración del proceso y la disponibilidad del contenedor. El consumidor debe conservar su control del día y vigencia. El proceso actual reescribe **todos** los objetos diarios de la ventana en cada publicación, incluso los históricos; su fecha de modificación no identifica cambios de score. Los paquetes por corrida conservan el identificador de corrida y el puntero semanal se actualiza al final. Si se requiere una línea base inmutable, conservar el objeto y run utilizados por cada correo; no asumir que la ruta diaria conserva una versión anterior.

### M2 · Vigencia y fuentes

Lee `condition_model.source_dates` y el nuevo `source_freshness.sources` (también se mantienen las fechas por equipo). Cada fuente incluye `last_record`, `age_days` respecto al corte y `old` desde 14 días; sin registro los tres valores son nulos. Es una señal informativa de antigüedad, no certifica cobertura ni reduce el puntaje. La ausencia de alertas recientes puede dejar hallazgos abiertos acumulados. El objetivo operativo es disponer de alertas hasta D para la entrega de D+1; todavía no existe un SLA confirmado por fuente para alertas, mantención o tribología. Requiere confirmar los plazos con los dueños de cada fuente.

`online.unconfigured` identifica fuentes específicas sin integración independiente (`alert_coverage`, `corrective`, `downtime`): no aplican penalización automática ni sustituyen los registros existentes. Los eventos de mantención disponibles pueden aportar evidencia y resolver condiciones cuando existe un reemplazo vinculado. Mostrar las limitaciones de cobertura junto al nivel y la semana parcial.

### M3 · Nombres y escalas

El puntaje histórico diario pondera por igual las semanas observadas y, dentro de cada semana, los días observados. Las comparaciones entre semanas usan sus medias respectivas.

`beta_report.rows[].points` y `comparison.*` son medias de puntajes diarios observados; la fila declara `scale = daily_score_mean`. No tienen bandas 10/29. `condition_model.rows[].historical_points` es la media de los puntos acumulados semanales conocidos **incluyendo** la semana de corte; `previous_average` excluye la semana de corte. Ambas usan `risk_points_cumulative`, declarado en cada fila. Para el eje vertical del scatter usar `previous_average`; para el valor histórico de la ficha usar `historical_points` con la etiqueta «Promedio acumulado semanal».

### M4 · Cuadrantes

`beta_report.quadrants` queda disponible por compatibilidad y está marcado como obsoleto en `legacy_fields.quadrants`. No usarlo para el nivel. `condition_model.quadrants` clasifica la posición del acumulado actual y del promedio semanal anterior frente a 29: ambos altos = critical, solo actual alto = recent_worsening, solo anterior alto = recent_improvement, ambos bajos = healthy. Es una clasificación de movimiento entre bandas; el nivel actual se lee de `rows[].current.level`. Los casos sin ambas coordenadas no cuentan en los cuadrantes.

### M5 · Procedencia

En `condition_model.provenance` exigir `run_id`, `sha256`, `manifest_sha256` y `cutoff` contra la entrada de alertas y el corte del paquete. Se publica `preview = false` y `source_columns_sha256` (SHA-256 de los nombres de columna en orden, unidos por salto de línea). El bloque declara `provenance_version = 2` en el modelo. Las claves `base_package_*` corresponden a un paquete base materializado y no se generan en la captura directa actual; validarlas solo si existen. `history_basis = retrospective_occurrence_date` indica reconstrucción por fecha de ocurrencia con los datos disponibles en esta corrida: no representa lo que se conocía en cada corte histórico.

### M6 · Acumulado diario

Usar `condition_model.rows[].recent_cutoffs`: 14 días calendario hasta el corte inclusive, ordenados de antiguo a reciente. Cada entrada contiene `day`, `points` y `level` en escala acumulada. Antes de contar con evidencia, puntos y nivel son nulos; después se conserva la condición activa en días sin novedades. Las bandas son 0–10, 11–28 y ≥29 (cero sin hallazgos evaluados). Comparar los días elegidos para los correos usando estos cortes y mostrar vigencia de fuentes. Los objetos diarios de scores mantienen su escala anterior.

Trabaja en el consumidor de Asset Health. Los cambios pertenecen al productor `coddi-ai/Analisis_Historico_Flota`. El contrato externo sigue siendo `coddi.emin.historical-dashboard.v5` y `beta_report.version = 1`. Los campos de esta entrega son aditivos y están en `dashboard.json.gz`.

## Selección de la publicación

Usa `s3://teck-cda-datasource/MultiTechnique Alerts/fleet_history/golden/emin/<YYYY-Www>/latest.json`. Resuelve `files` desde ese puntero y carga el manifiesto, el gzip, los scores diarios y la evidencia del mismo `run`. Invalida la caché por `run`, incluso si la semana ISO no cambió. El run W50 del 9 de diciembre que analizó la nota es anterior a estos cambios. Para activar las nuevas vistas comprueba los campos en el gzip de la entrega que realmente seleccionó el dashboard.

**Entrega de referencia verificada en S3.** `2026-W50/latest.json` apuntó a `20261210T0000-0300-4f70141aed00f87f64050adcd48378661167c03cf968ad6856061a0d4c37c85e`. El corte operativo es **9 de diciembre de 2026**, semana parcial. El paquete trae 50 equipos, 3.985 combinaciones equipo-semana con puntaje observado y 2.724 celdas grupo-semana. Hay 11 equipos sin media en la semana de corte. El modelo recibió 789 alertas detalladas, de las cuales clasificó 737 como puntuables. Los valores son de esta entrega de referencia, por lo que sirven para verificar la integración sin quedar fijos en el código del consumidor.

## A · Posición en la flota

| Pregunta | Decisión para el consumidor |
| --- | --- |
| A1 y A3 | Las bandas de piloto **10 / 29** corresponden a la escala de Puntos de Riesgo acumulados. Lee `beta_report.condition_model.bands.green_max` y `.red_min`, o los campos compatibles `alert_threshold` (11) y `threshold` (29). Para la escala diaria, `beta_report.daily_score_scale.id` es `daily_score_mean` y `bands` viene en `null`. Si muestras el gráfico alternativo, etiqueta ambos ejes como promedios diarios y omite bandas de riesgo. |
| A2 | Usa el modelo acumulado como primera opción cuando esté disponible y conserva los promedios diarios como una métrica separada. El productor online ya selecciona la última corrida completa de `Alertas/Corridas` de SharePoint y valida `manifest.json` y `alertas_emin.csv` de esa carpeta. La corrida W50 anterior usaba el CSV Golden para el score diario y omitía el paso de condición. `online.unconfigured` sigue describiendo cobertura y fuentes de correctivas/detenciones. La ausencia anterior del modelo se debía a la entrada de alertas detalladas que faltaba integrar. |
| A4 | Un `comparison.current_average = null` significa que no hay un día observado y elegible en la semana de corte. Para el gráfico diario, usa `latest_average`, `latest_bucket` y `latest_days` del productor. Si la última semana observada es anterior, usa el marcador de diamante y fecha el dato en el tooltip. Mantén vacío `current_average` en la tarjeta de la semana de corte. |

En el gráfico acumulado, cruza las filas por `unit`. Usa `condition_model.rows[].current.points` en X y `.previous_average` en Y. Toma el nivel de `.current.level`, los cambios de `.current.changes`, la urgencia de `.urgent_week` y el orden semanal de `condition_model.review_order`. Usa `beta_report.cutoff.complete` para señalar una semana parcial y `condition_model.source_dates` junto con `condition_model.provenance` para mostrar la vigencia. Si falta alguna coordenada del modelo, deja al equipo en la tabla con su disponibilidad y omite ese punto del gráfico acumulado.

## B · Historial por equipo

| Vista | Datos e instrucciones |
| --- | --- |
| B1 · Barras por fuente | En `beta_report.units[unit].weekly_scores`, apila `alert_points`, `event_points` y `oil_points`. La media semanal usa **solo días observados**, incluidos los ceros observados. `points = null` indica una semana sin observaciones. `partial` marca la semana ISO incompleta al corte. `estimated_days` y `no_evidence_days` son `null` cuando esa semana no está íntegramente cubierta por la ventana publicada de `daily.json`. Muestra la brecha y deja fuera el umbral acumulado de 29. |
| B2 · Mapa de calor | Lee `group_week_counts[group][week]` y suma `alert + event + oil` para colorear la celda. Las claves ausentes de un tipo valen cero. Marca intervenciones con `group_intervention_weeks[group]`, que usa el componente registrado cuando se puede vincular con un solo grupo. El conteo incluye registros no informativos con grupo explícito. `ungrouped_week_counts` conserva la evidencia comparable sin grupo. `records[].group` es `null` si no hay atribución explícita. El `timeline` aplica filtros de hitos y no es el total de control del mapa. |
| B3 y B4 · Aportes en «Qué destaca» | Lee `group_points[group]` como contribución al **promedio histórico diario** del equipo. Muestra `+n pts` solo cuando el campo existe para el grupo. Reconcilia por dominio con `ungrouped_domain_points[domain]` bajo la etiqueta «Sin grupo». Allí quedan las alertas sin atribución, la tribología sin desglose de puntaje por grupo y el residual de cálculo. Una alerta no puntuable por grupo puede tener una categoría en la evidencia. |

Los índices de registros pertenecen al mismo run. Para validar la integración, compara la media de las semanas con `points` no nulo contra `beta_report.rows[].points`. En la semana de corte con observación, compara la barra total contra `comparison.current_average`. Para el mapa, las semanas con conteo se corresponden con `group_weeks[group]`. Para cada dominio, la suma de los grupos más su residual debe coincidir con `score_drivers[].points` con tolerancia `1e-6`. Evita derivar estos valores de `daily.json` o del historial truncado del navegador.

## Severidad y correo

La fuente de alertas de la corrida `20261209T170215966133Z-1` contiene `Severidad` e `episodio_id`. El manifiesto declara 789 filas históricas, 11 alertas procesadas y 7 nuevas en el ETL de origen. El productor histórico consume ese archivo para puntuar el modelo, sin emitir alertas ni correos. No hay confirmación de entrega a `tds@coddi.ai`. Para validar el correo, usa una alerta real que cumpla las reglas de envío y busca su `Alert_Id` en el registro de entrega del sistema de notificaciones.
