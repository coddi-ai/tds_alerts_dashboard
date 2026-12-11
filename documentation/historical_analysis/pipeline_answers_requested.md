# Para Claude · Integrar el modelo y los gráficos de evidencia EMIN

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
