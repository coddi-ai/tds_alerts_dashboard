# Handoff para Asset Health · Histórico de flota EMIN

## Entrega disponible

El productor [Analisis_Historico_Flota](https://github.com/coddi-ai/Analisis_Historico_Flota), commit `dafafc6`, publica el modelo histórico `coddi.emin.historical-dashboard.v5` con `beta_report.version = 1`. La corrida verificada publicó el ranking y el detalle de 50 equipos, con corte operativo del 8 de diciembre de 2026 y 84 jornadas de puntaje diario. Es una referencia para validar la integración. La aplicación debe resolver la publicación vigente en cada sincronización.

| Dato verificado | Valor |
| --- | --- |
| Bucket | `teck-cda-datasource` |
| Prefijo | `MultiTechnique Alerts/fleet_history/golden/emin/` |
| Puntero de la publicación verificada | `2026-W50/latest.json` bajo el prefijo |
| Run de referencia | `20261209T0000-0300-d05a8af19038b6df7db3fbe7acc088b4a014321d4acdd08d8ca204aac2064382` |
| Ruta local que puede usar el sincronizador existente | `data/fleet_history/golden/emin/<YYYY-Www>/` |

## Sincronización y selección del paquete

1. Busca punteros `latest.json` dentro de las carpetas de semana ISO `YYYY-Www`. Ordena por `published_at` como instante, del más reciente al más antiguo. La carpeta corresponde a la semana ISO del corte; la jornada operativa puede caer en la semana anterior.
2. Para cada candidato, resuelve `files` desde el mismo directorio del puntero. Los valores son nombres de objetos y los cuatro deben corresponder al mismo `run`. Carga el conjunto en una ubicación temporal y activa ese run en el consumidor después de validar todos los archivos. Una descarga incompleta deja disponible la última entrega compatible.
3. Comprueba que el puntero, `manifest.dashboard_contract` y `dashboard.contract` declaren `coddi.emin.historical-dashboard.v5`. Para la pestaña Beta exige además `beta_report.version = 1` y la correspondencia de los equipos entre `beta_report.rows`, `beta_report.units` y `manifest.units`. Si el candidato más reciente no cumple, intenta el siguiente candidato completo y compatible. Muestra el corte y la vigencia de la entrega que realmente abriste.
4. Indexa la caché del consumidor por `run`. Un reproceso de una misma semana puede publicar otro run. Mantén juntos datos, referencias y caché de la misma publicación. El rol del sincronizador requiere lectura de los objetos y, si descubre los punteros listando carpetas, permiso para listar el prefijo.

| Archivo en `latest.json.files` | Uso en el dashboard |
| --- | --- |
| `manifest.json` | Contrato, cantidad de equipos (`units`), ventana (`weeks`), vigencia de fuentes (`online.evidence_as_of`) y metadatos de la entrega. |
| `dashboard.json.gz` | JSON comprimido con `catalog`, `fleet`, `units`, `period_tops` y `beta_report`. Contiene valores precalculados para presentar en la interfaz. |
| `daily.json` | Lista de rankings por equipo y jornada dentro de la ventana. Usar para navegación histórica y para resolver `daily_ids` y `trend_ids`. |
| `observed.json` | Lista de evidencias anotadas. Usar para resolver `evidence_ids`, `event_ids` y referencias de origen del informe. |

## Cómo alimentar las vistas

| Vista o control | Campos a consumir |
| --- | --- |
| Resumen de flota | `beta_report.cutoff`, `counts`, `quadrants` y `scoring_coverage` cuando esté presente. |
| Ranking histórico y filtro de grupo | `beta_report.rows` en el orden publicado. Mostrar `rank`, `points`, `priority`, `observed_weeks`, `observed_days`, `domains` y `comparison`. Usar `beta_report.groups` para las opciones y `rows[].groups` para filtrar sin renumerar el ranking. |
| Revisión de la semana | `beta_report.weekly_review_order` y `rows[].scoring_review`, cuando estén presentes. Mantener el orden de revisión publicado separado del ranking histórico. |
| Historial por equipo | Cruzar `rows[].unit` con `beta_report.units[unit]`. Mostrar `records`, `timeline`, `oil` y `score_drivers`. Resolver `milestone_ids`, `headline` y los IDs de ejemplos buscando `records[].id` dentro de ese equipo. El ID de evidencia también es el índice de la fila correspondiente en `observed.json` del mismo run. |
| Metodología | Usar `beta_report.methodology` y mostrar `beta_report.cutoff.complete` para distinguir semanas parciales. |
| Ranking de una jornada | Usar `daily.json` del mismo run para la navegación integrada. Para una consulta independiente por fecha, usar `daily_scores/day=YYYY-MM-DD/scores.json` bajo el prefijo S3. |

Los puntajes, puestos, variaciones y niveles vienen calculados por el productor. En el ranking diario, `has_observation: true` indica datos de la jornada; `estimated: true` indica una estimación basada en los días observados de la semana anterior. Cuando ambos son `false`, la interfaz debe indicar **Sin evidencia**, aun con `points: 0`. Un `null` en los campos del informe Beta representa falta de valor. El puntaje de revisión es heurístico.

La partición diaria usa `coddi.emin.daily-scores.v1` y contiene `day`, `cutoff`, `run`, `evidence_as_of` y `scores` con los 50 equipos. La fecha es la jornada operativa de Santiago. El objeto se puede actualizar con evidencia posterior, incluidas alertas D+1. Si se combinan vistas o referencias del paquete semanal con una partición, exige que coincidan sus runs o usa el `daily.json` del paquete seleccionado.

## Criterios de aceptación en Asset Health

- Tras sincronizar, la vista **Histórico de flota · Beta** abre con el run v5 seleccionado, muestra el corte y carga el ranking de 50 equipos al quitar los filtros. Deja de aparecer el aviso de paquete sin informe Beta.
- El filtro de grupo reduce la tabla y conserva los puestos originales. Abrir **Historial por equipo** conserva el mismo run y muestra al menos un hito, una intervención o una muestra verificable contra la evidencia de ese equipo.
- La vista diaria abre la jornada operativa previa al corte y distingue una observación, una estimación y una jornada sin evidencia. En el run de referencia, el 8 de diciembre contiene 50 filas.
- Si falla la descarga o el paquete no es compatible, conservar la última entrega compatible, mostrar su vigencia y registrar el run, el contrato leído y el archivo faltante o inválido para diagnosticar la sincronización.

El productor ya publicó en S3. Se verificaron `latest.json`, los cuatro objetos del mismo run, el bloque Beta de 50 equipos y la partición del 8 de diciembre. La sincronización y la comprobación visual en Asset Health son el siguiente paso del consumidor.
