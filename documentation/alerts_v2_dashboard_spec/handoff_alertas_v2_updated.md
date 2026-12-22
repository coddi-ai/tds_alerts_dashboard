# Handoff técnico de Alertas V2

Fecha de traspaso · 9 de diciembre de 2026

## Repositorios y responsabilidades

| Repositorio | Responsabilidad |
|---|---|
| [ETL Telemetría Alertas V2](https://github.com/coddi-ai/ETL_Telemetria_Alertas_V2) | ETL telemétrico, adaptadores, reglas de promoción, evidencia, mensajes y publicación del flujo V2. |
| [Contratos de telemetría](https://github.com/portizv26/telemetry_pipeline) | Origen de los contratos. El ETL ejecuta la copia versionada en `packages/data_contracts/`, con divergencias locales documentadas. |
| [Dashboard de alertas](https://github.com/coddi-ai/tds_alerts_dashboard) | Repositorio del dashboard registrado en Coddi. Confirmar con su responsable qué ruta lee antes de conectar el subset. |
| [Evaluador de análisis de aceite](https://github.com/Pancho-Coddi/oil-analysis-evaluator) | Referencia del origen del clasificado de tribología que consume V2 cuando está configurado. |
| [Alertas MultiTécnica](https://github.com/coddi-ai/Alertas-MultiTecnica) | Repositorio relacionado registrado en Coddi. Referencia de coordinación, sin dependencia de ejecución confirmada para V2. |

## Cómo se genera una alerta

1. **Entradas.** CDA y Capstone consumen prealertas telemétricas publicadas y contexto contractual de eventos, estados de componentes y resumen diario de señales. Pueden sumar tribología desde `classified.parquet`, con un mapeo de unidad y componente. EMIN obtiene eventos y estados desde SharePoint en el flujo operativo y los convierte en entradas contractuales. El subset de EMIN procede de un snapshot ya procesado.
2. **Telemetría.** El modelo calibrado compara minutos evaluados con tres límites por señal y estado: marginal, condenatorio y crítico. Las reglas de fracción evalúan una hora móvil o un día local. Conservan el tipo contractual `SIGNAL_LIMIT_SCORE`, pero `score` y `threshold` expresan fracciones. El dataset `score_thresholds` se retiró de este formato. Los cambios de calibración pertenecen a telemetría, antes de la promoción a alerta.
3. **Promoción.** El flujo común aplica la política por cliente y fuente, considera disponibilidad temporal, corroboración, repetición y cooldown, y produce una decisión por prealerta evaluada. La promoción normal parte en MEDIUM para telemetría y aceite. Una alerta nueva conserva su disparador y la evidencia que la sustenta.
4. **Mensajes.** La etapa independiente de IA produce texto en español desde la alerta y su evidencia. Valida el mensaje y las citas, incluida evidencia de disparo. El mensaje no recalcula severidad ni prioridad. En el subset de CDA, el archivo de mensajes conserva el esquema contractual y contiene un texto genérico de plantilla, sin llamadas a IA.

## Qué archivos se entregan

| Archivo en `alerts/gold/{cliente}/alerts_v2/` | Cómo se genera y para qué sirve |
|---|---|
| `alerts.parquet` | Snapshot de alertas procesadas del lote. Es el punto de partida para el listado y el detalle. Una fila por `alert_id`. |
| `alert_evidence.parquet` | Lo genera el flujo de alertas al vincular cada alerta con su disparador, soporte, corroboración o contexto. Sirve para trazabilidad y detalle. Hay varias filas por `alert_id`. |
| `ai_analyses.parquet` | Lo genera la etapa de mensajes o, para CDA, la plantilla genérica. Unir por `alert_id` y usar `text` cuando `status = OK`. El manifiesto de CDA distingue el texto de plantilla. |
| `_manifest.json` | Describe el lote exportado, su origen, el número de filas y SHA-256 de cada Parquet. Sirve para verificar que el conjunto se descargó completo. |

Para una vista de una fila por alerta, unir alertas y mensajes por `alert_id`. Cargar la evidencia como colección separada para evitar multiplicar filas. En producción también existen `pre_alert_decisions` para auditoría y `ops/runs` para procedencia de las corridas. Esos dos registros no forman parte del subset entregado.

## Paquetes Alertas V2 publicados · referencia vigente

Las referencias actuales de alertas para este handoff son los paquetes completos publicados aquí:

| Cliente | Alertas y cobertura | Mensajes | Acceso S3 |
|---|---|---|---|
| CDA | **943** alertas; `alert_date` del 2021-01-05 al 2026-07-16. Incluye el historial clasificado disponible de aceite y telemetría del prefijo de prueba hasta julio de 2026. | 943 mensajes genéricos deterministas. | [CDA · alerts/gold/cda/alerts_v2](https://s3.console.aws.amazon.com/s3/buckets/teck-cda-datasource?prefix=MultiTechnique%20Alerts%2Falerts%2Fgold%2Fcda%2Falerts_v2%2F) |
| Capstone | **444** alertas; `alert_date` del 2026-08-03 al 2026-12-03. | 444 mensajes `gpt-6-luna` existentes conservados. | [Capstone · alerts/gold/capstone/alerts_v2](https://s3.console.aws.amazon.com/s3/buckets/teck-cda-datasource?prefix=MultiTechnique%20Alerts%2Falerts%2Fgold%2Fcapstone%2Falerts_v2%2F) |
| EMIN | **85** alertas; `alert_date` del 2026-08-02 al 2026-12-07. | 66 mensajes `gpt-6-luna` conservados y 19 plantillas deterministas nuevas. | [EMIN · alerts/gold/emin/alerts_v2](https://s3.console.aws.amazon.com/s3/buckets/teck-cda-datasource?prefix=MultiTechnique%20Alerts%2Falerts%2Fgold%2Femin%2Falerts_v2%2F) |

Se publicaron cinco objetos por cliente (15 en total): `alerts.parquet`, `alert_evidence.parquet`, `pre_alert_decisions.parquet`, `ai_analyses.parquet` y `_manifest.json`. Los SHA-256 de los 15 objetos remotos coinciden con los paquetes locales. El estado de publicación es `PUBLISHED_WITH_WARNINGS`: CDA conserva 16 referencias `REVISED` y Capstone 138, por lo que sus manifiestos indican `INCOMPLETE`. EMIN usa la referencia candidata `seed-4978bfbbd215887a`. El dashboard todavía debe validar la lectura de la ruta nueva. Los subsets temporales anteriores quedan fuera de las referencias vigentes de este handoff.

## Operación y continuidad

- La operación incremental, variables y permisos están en [documentación de producción](https://github.com/coddi-ai/ETL_Telemetria_Alertas_V2/blob/main/documentation/alerts/production_incremental.md). La entrada implementada es `telemetry-alerts incremental --client <cliente>`. El estado confirmado usa `alerts/{cliente}/_state/current.json`. El bootstrap, las referencias y los permisos deben estar configurados antes de ejecutar.
- La etapa productiva de mensajes usa `telemetry-alerts generate-ai --client <cliente> --drain`. Ejecutarla sobre producción cambia el estado confirmado. Para revisar este traspaso basta con leer los archivos de `test/`.
- El replay de prueba se ejecutó con `telemetry-alerts replay-history --source-root "s3://teck-cda-datasource/MultiTechnique Alerts/_prueba_modelo_v2" --as-of <UTC>`. El comando calcula alertas y evidencia localmente. Los mensajes y exportaciones entregados se prepararon en pasos separados.
- Estado Git al entregar. Base local `53c3df5`, con cambios locales sin commit en el replay y sus ajustes. El enlace del repo sirve para revisar el flujo base. Antes de reproducir los replays desde otro clon queda pendiente versionar el comando histórico y formalizar las utilidades de exportación. Los datos de prueba y sus manifiestos ya están disponibles.
- Siguiente paso para quien recibe. Revisar el join por `alert_id` y el detalle de evidencia con los tres lotes temporales. Confirmar con los responsables el contrato y la ruta del consumidor antes de usar snapshots productivos.

## Handoff de integración EMIN V2 · 9 de diciembre de 2026

### Objetivo y estado

Se conectó el catálogo provisional EMIN a un backtest V2 reproducible: el overlay se aplica en memoria, los episodios y prealertas de evento se recalculan desde el dataset externo manifestado de la corrida telemétrica y el resto de las prealertas publicadas se conserva. Se incorporaron 11 equivalencias confirmadas por el usuario. La referencia fijada D-77 no se modifica. Se validaron una ventana semanal y un replay exploratorio de 187 días con corte único; todavía faltan la paridad histórica punto-en-tiempo y la prueba incremental/publicación.

### Resultado del replay

- Estado `SUCCESS`, modo `BACKTEST`, run `run_8508e0b2d95529fd83ff`.
- Salida local: `data/alert_backtests/run_8508e0b2d95529fd83ff/`; resumen: [summary.json](../../data/alert_backtests/run_8508e0b2d95529fd83ff/summary.json).
- Entrada telemétrica local: `run_3af13c91860a5baf2eb2`, con 480.688 eventos externos en siete particiones (mayo–noviembre de 2026); se reconstruyeron 376.001 episodios y 420 candidatos de condición.
- Ventana evaluada: 12–18 de noviembre de 2026; `as_of` telemétrico `2026-11-18T23:07:34.098245Z`, corte de alertas `2026-11-18T23:15:00Z`.
- Se regeneraron seis prealertas `EVENT_SEVERITY`. Las cinco prealertas leídas de S3 eran `EVENT_CLUSTER` y se conservaron; no hubo prealertas de severidad anteriores que reemplazar. Se añadieron seis prealertas de aceite: 17 prealertas totales, 15 alertas, 17 decisiones y 34 evidencias. La asignación de los seis eventos fue igual al replay anterior: BRAKES (1), ENGINE (1), TRANSMISSION (2) e HYDRAULIC (2); las equivalencias nuevas no tuvieron eventos en esta semana.
- Hay 15 registros de análisis con `status=OK` y `model=DETERMINISTIC_TEMPLATE`. No se llamó a un LLM; para generar mensajes IA reales hace falta ejecutar y validar la etapa separada de generación.
- El usuario confirmó estas 11 equivalencias: `CAT:432-2426-12` y `CAT:432-2426-14` → `HYDRAULIC`; los cuatro códigos CAT de voltaje (`462-168-4`, `263-41-4`, `407-41-4`, `299-41-4`) → `ELECTRICAL`; `CAT:432-1952-12/-14` → `STEERING`; `JOHN_DEERE:HVC-3331-10` y `JOHN_DEERE:DEF-11081/20853` → `IMPLEMENT`. Los códigos de luces, asiento, aire acondicionado y calibración permanecen en `OTHER` según lo indicado.
- El replay anterior (`run_4906aa637438cd258c79`) y el actualizado tienen los mismos seis eventos por código/componente, 15 alertas y 34 evidencias. El cambio de equivalencias se refleja en el overlay, pero no cambia el resultado de esta ventana.

### Replay exploratorio de historial completo

Se añadió `--emin-full-history` para `backtest` de EMIN con catálogo overlay. La opción arma el rango por fechas locales de los eventos manifestados y las prealertas publicadas, amplía la ventana de aceite y registra `point_in_time=false`. Está limitada a backtest y no acepta `--previous-run`.

- Estado `SUCCESS`, run `run_23a9ebe34bbdd5661d2f`, local en [data/alert_backtests/run_23a9ebe34bbdd5661d2f](../../data/alert_backtests/run_23a9ebe34bbdd5661d2f/).
- Rango: 16 de mayo–18 de noviembre de 2026, 187 días locales; corte único `2026-11-18T23:15:00Z`.
- Entradas locales: 480.688 eventos externos, con disponibilidad hasta el corte; se reconstruyeron 376.001 episodios y 420 prealertas `EVENT_SEVERITY`.
- Entradas de prealertas publicadas: cinco filas `EVENT_CLUSTER`; aceite: 484 prealertas `OIL_ABNORMAL_SAMPLE`. Total: 909 prealertas, 881 alertas, 909 decisiones y 1.593 evidencias.
- Análisis: 881 registros `DETERMINISTIC_TEMPLATE`; no se llamó a un LLM y no son mensajes IA.
- Mantenciones: cinco registros de contexto de 13 archivos semanales consultados.
- Entradas S3: cinco prealertas desde la partición publicada de noviembre, el clasificado de aceite EMIN y 13 CSV semanales de mantención, todos dentro de los prefijos autorizados para lectura.
- No hubo escrituras S3; toda la salida quedó local. El detalle se encuentra en [summary.json](../../data/alert_backtests/run_23a9ebe34bbdd5661d2f/summary.json).

Es un barrido de rango con un único corte de noviembre, no una reconstrucción de lo que se sabía en cada semana histórica. Datos disponibles después de la fecha de una alerta pueden afectar la evaluación. El total 881 sirve como resultado del backtest exploratorio, no como estimación de paridad histórica.

### Operaciones y límites

La prueba leyó únicamente estas entradas S3 autorizadas: `alerts/silver/emin/pre_alerts/source=TELEMETRY/` (manifiesto y Parquet de noviembre), `oil/golden/emin/classified.parquet` y `mantentions/golden/emin/42-2026.csv`. El adaptador listó el prefijo semanal de mantenciones, pero descargó solo ese archivo. Las 480.688 filas de `events_external` vinieron de la corrida local manifestada. Los outputs se escribieron solo bajo `data/alert_backtests/`; no hubo escrituras, sobrescrituras ni borrados en S3.

El catálogo sigue siendo provisional y `approved_for_production=false`; D-77 y las referencias operativas no cambiaron. Quedan 56 equivalencias ambiguas en `OTHER`, 145 códigos sin regla compartida conservan el componente V2 previo y 56 subsistemas con jerarquía ambigua mantienen el valor anterior. Los hashes actuales del catálogo normalizado y del archivo overlay son `33b8574ddaa8ec9e3f550eba29e54f6bc1945d35dab2a890bafa57f59891b130` y `a32e6a51b87a3ef66f87cd1b62ae7b9e572a46fc317a453d74771caa867a475d`.

El modo incremental carga `ALERTS_EMIN_WORKSPACE/reference/emin.json` (o `reference/emin.json` sin ese override) y exige que las prealertas publicadas compartan su `reference_version`. La referencia archivada sigue en `seed-5636a161403b1fbf` con 758 códigos y hash canónico `67746c00eacdb899918768a0acf936ca13086b617e3183d06d17283677771c40`; por eso los 859 códigos del overlay no se usan aún en incremental. Activarlos requiere aprobar el nuevo hash, regenerar/publicar prealertas compatibles y realizar la migración/backfill de estado V2 aprobada. No se hizo ninguna de esas operaciones.

Para comprobar si había snapshots históricos, se solicitó `list_object_versions` sobre el prefijo aprobado de prealertas. AWS respondió `AccessDenied` porque el rol no tiene `s3:ListBucketVersions`; la existencia de versiones anteriores queda sin verificar. La consulta fue solo lectura y no cambió datos.

El snapshot local abarca eventos externos del 17 de mayo al 18 de noviembre de 2026 UTC (480.688 filas). Un barrido en memoria reconstruyó 376.001 episodios y produjo 420 prealertas de evento en esas fechas: 72 HYDRAULIC, 25 ELECTRICAL, 37 STEERING, 18 IMPLEMENT, y el resto en componentes ya mapeados o `OTHER`. Siete códigos generan las 16 prealertas que quedan en `OTHER`: `JOHN_DEERE:VCU-516688-6` (7), `CAT:272-E2292` (3), `CAT:299-3657-3` (2), `CAT:304-1426-5` (1), `JOHN_DEERE:DEF-37139` (1), `JOHN_DEERE:VCU-516689-6` (1) y `JOHN_DEERE:HVC-5493-13` (1). Este barrido usa el mismo corte Nov 18 para todo el período; es triage de catálogo, no un replay histórico punto-en-tiempo ni un conteo final de alertas.

### Comandos ejecutados

Compose recibió por `--env-file` la ruta local que el usuario proporcionó para `.env`; su contenido no se leyó ni se imprimió. En los comandos se representa esa ruta como `$taskEnvFile` para no registrar la ubicación privada en el handoff.

```powershell
uv run --offline python scripts/materialize_emin_catalog_overlay.py --replace-provisional
docker compose --env-file $taskEnvFile build pipeline
docker compose --env-file $taskEnvFile run --rm pipeline python -m alerts_pipeline.cli backtest --client emin --telemetry-run data/production/emin/data/backtests/run_3af13c91860a5baf2eb2 --references data/production/emin/reference --as-of 2026-11-18T23:15:00Z --oil-classified 's3://teck-cda-datasource/MultiTechnique Alerts/oil/golden/emin/classified.parquet' --emin-event-catalog-overlay reference/emin/event_catalog_provisional.json --output-root data/alert_backtests
docker compose --env-file $taskEnvFile run --rm pipeline python -m alerts_pipeline.cli backtest --client emin --telemetry-run data/production/emin/data/backtests/run_3af13c91860a5baf2eb2 --references data/production/emin/reference --as-of 2026-11-18T23:15:00Z --prealerts-s3-root 's3://teck-cda-datasource/MultiTechnique Alerts' --oil-classified 's3://teck-cda-datasource/MultiTechnique Alerts/oil/golden/emin/classified.parquet' --emin-event-catalog-overlay reference/emin/event_catalog_provisional.json --emin-full-history --output-root data/alert_backtests
docker compose --env-file $taskEnvFile run --rm -T pipeline python -
uv run --offline pytest -q
git diff --check
```

La entrada estándar del último comando llamó a `s3_filesystem().call_s3('list_object_versions', Bucket='teck-cda-datasource', Prefix='MultiTechnique Alerts/alerts/silver/emin/pre_alerts/source=TELEMETRY/', MaxKeys=500)` y paginó si era necesario. AWS respondió `AccessDenied` por `s3:ListBucketVersions`; no se recibieron versiones ni se modificó el bucket.

Materialización, build y replays terminaron con código 0. La consulta de versiones S3 falló sin cambiar datos: `AccessDenied` para `s3:ListBucketVersions`. La suite offline completa pasó 448 pruebas en 65,05 s tras añadir la opción de rango completo. `git diff --check` terminó sin errores; Git solo informó sus avisos habituales de conversión LF/CRLF en archivos modificados existentes.

### Actualización: consecuencias EMIN en catálogo y replay (9 de diciembre)

El materializador del catálogo ahora también aplica las tres reglas de `alertas_consecuencia.csv` del ETL EMIN (SHA-256 `bf36db57356e0f8fef432b11e4506c82bbd316c744795412801f2edc03b2e99a`). Se actualizaron siete códigos: `DEF-21488`, `DEF-31686`, `DEF-7634`, `ECU-189-31`, `DEF-28025` y dos filas Volvo de tablero general. Las asignaciones de causa fijan correctamente el componente y ámbito; los eventos generales de tablero Volvo permanecen en `OTHER`. El catálogo tiene 859 códigos y SHA canónico `8a21315af249dfed6e997264b3e953da6152c07972b50fdf8541658a17e40ab2`; el archivo overlay tiene SHA `ca5ec58e3a6f7499431fd8ad2cb359714a1bb9748acb89518f47e9748a0201d6`. Sigue siendo provisional (`approved_for_production=false`) y no se instaló sobre D-77.

La prueba añadida para consecuencias y la regresión de muestras antiguas pasaron con la suite offline completa: `uv run --offline pytest -q` → **450 passed** en 68,53 s. La regresión verifica que una muestra EMIN con más de 30 días queda como evidencia `CONTEXT` (citable como antecedente) y no corrobora la alerta; el cambio QA fuente `9f0427c` queda cubierto. La imagen Docker se reconstruyó y ambos replays con el overlay actualizado finalizaron con código 0:

- Semanal, `run_7abbf048c7904392056d`: 17 prealertas, 15 alertas, 17 decisiones, 34 evidencias y 15 análisis deterministas.
- Rango completo, `run_ffd99f6ea8cc826154f5`: 187 días (16 de mayo–18 de noviembre de 2026), 909 prealertas, 881 alertas, 909 decisiones, 1.593 evidencias y 881 análisis `DETERMINISTIC_TEMPLATE`. La comparación con `run_23a9ebe34bbdd5661d2f` conservó los mismos totales. Para `DEF-21488`, la prealerta `pa_e2966a715c2338c6f286` conserva su content hash `74925d3b7c861fe0be20` y el componente ENGINE; el subsistema pasa del valor heredado “Sistema de Motor Básico” a nulo conforme a la regla de consecuencia.

El resumen del run corregido está en [summary.json](../../data/alert_backtests/run_ffd99f6ea8cc826154f5/summary.json). La ejecución solo leyó las entradas S3 EMIN autorizadas (prealertas, clasificado de aceite y semanas de mantención requeridas); toda salida quedó local. No hubo llamadas a LLM ni escrituras S3. Los resultados son de un único corte al 18 de noviembre, por lo que no son una simulación histórica punto-en-tiempo.

### Preflight del snapshot S3 actual

Lectura autorizada de solo lectura en `alerts/silver/emin/pre_alerts/source=TELEMETRY/`: hoy contiene el manifiesto y el Parquet de `month=2026-11`, sin otros objetos en el prefijo. El manifiesto `run_334ba45a0e2d04f08fd3` (modificado el `2026-11-18T21:30:48Z`) declara 5 filas y `reference_version=seed-5636a161403b1fbf`; al leer el Parquet se confirma que las cinco son `EVENT_CLUSTER`, severidad MEDIUM, contrato `0.3.1`. La referencia archivada sigue siendo la que coincide con el snapshot publicado. El overlay nuevo no puede usarse en incremental con estas prealertas hasta publicar una versión compatible. El acceso a `ListObjectVersions` sigue denegado; no hubo escrituras ni borrados S3.

Comando ejecutado con el `.env` autorizado inyectado a Docker, sin leer ni imprimir su contenido. El código enviado por stdin usó `s3_filesystem().find()` y abrió el manifiesto y el Parquet dentro del prefijo indicado:

```powershell
docker compose --env-file $taskEnvFile run --rm --no-deps -T pipeline python -
```

La propuesta `4ecbf88143a19e9e` fija hashes de las tres tablas de jerarquía EMIN y del `RULESET`; todos coinciden con los archivos locales usados al generarla. El árbol fuente estaba en `main` (`9f0427c`, que incluye `b95aafe`) y se dejó en solo lectura. La edición local de `publication.py` en ese repo agrega un campo `severity` en minúsculas. Alertas V2 ya emite `severity` y `priority` en su contrato común; el Parquet de este replay confirma ambas columnas y mantiene severidad `HIGH`/`MEDIUM` conforme a la enum compartida.

### Cambios y commits

En esta continuidad se añadieron `--emin-full-history` y el uso de las reglas de consecuencia en `scripts/materialize_emin_catalog_overlay.py`, junto con sus pruebas y una regresión de aceite antiguo como contexto; se actualizaron el overlay, su manifiesto y los documentos de integración y handoff. También había modificaciones locales de trabajo anteriores, que se preservaron. No se creó ningún commit ni se hizo push.

### Siguiente acción

El run corregido `run_ffd99f6ea8cc826154f5` sigue siendo un barrido de 187 días a un corte único, no un replay punto-en-tiempo. El snapshot S3 vigente tiene solo cinco `EVENT_CLUSTER` de noviembre con la referencia archivada; se requiere regenerar y publicar prealertas con el catálogo compatible antes de sustituir D-77 o iniciar un incremental, y después migrar/backfill del estado V2. Para comparar cada período sin fuga temporal se necesitan snapshots fechados o permiso acotado `s3:ListBucketVersions`, actualmente denegado por IAM. También faltan los umbrales técnicos por ensayo para sustituir los 10% referenciales. No se escribieron datos S3 ni se generaron mensajes mediante LLM; los análisis del replay son `DETERMINISTIC_TEMPLATE`.

La persona usuaria decidió continuar solo con trabajo local y no autorizó leer la fuente SharePoint ni publicar una corrida candidata en S3. El catálogo provisional y los outputs del replay permanecen locales; D-77 y los prefijos operativos no se modificaron.

### Ensayo local de migración EMIN

Se reconstruyó el estado anterior desde la corrida archivada `run_334ba45a0e2d04f08fd3` y su referencia `seed-5636a161403b1fbf`. Cinco prealertas produjeron tres alertas. El incremental rechazó el cambio directo de referencia. La migración simulada a `seed-4978bfbbd215887a` conservó exactamente los registros de alertas, decisiones, evidencia y análisis. El siguiente incremental recibió las seis prealertas regeneradas con el catálogo candidato para la misma ventana histórica y terminó con nueve alertas. Conservó los tres IDs anteriores y agregó seis IDs únicos, sin reutilizar los IDs de disparo anteriores.

`uv run --offline python data/alert_backtests/candidate_ee3h99um/run_migration_local.py` terminó con código 0. El [reporte](../../data/alert_backtests/candidate_ee3h99um/migration_report.json) registra los IDs. El ensayo usó almacenamiento en memoria y fuentes locales. Queda pendiente repetir con una copia del estado operativo real, comprobar equivalencia de episodios cuando cambia el ID de disparo y validar una ventana posterior con eventos recién llegados.

La revisión posterior con `uv run --offline python data/alert_backtests/candidate_ee3h99um/check_episode_overlap.py` encontró dos eventos de BULL-035 compartidos entre las prealertas archivadas `EVENT_CLUSTER` y dos prealertas candidatas `EVENT_SEVERITY`, con IDs de prealerta distintos. El ciclo candidato promovió las seis prealertas. Por tanto, la unicidad de IDs no demuestra que los nuevos disparos correspondan a eventos distintos de los ya cubiertos. El [reporte de cruce](../../data/alert_backtests/candidate_ee3h99um/episode_overlap_report.json) registra los eventos compartidos. El último evento de la fuente local está fechado el 18 de noviembre de 2026 a las 07:25:37 UTC, antes del corte anterior de las 23:15 UTC. No se ejecutó otra ventana con datos reales posteriores.

### Corrección de deduplicación EMIN

El incremental compara el disparo candidato con la evidencia de disparo de alertas EMIN previas del mismo equipo. Si una sola alerta cubre todos los eventos de disparo, la nueva decisión queda vinculada a esa alerta como `IN_COOLDOWN`. La evidencia nueva guarda los IDs de las filas de origen para reconocer cambios de agrupación. Para evidencia antigua se usa el ID del evento o el tipo e inicio exacto cuando están disponibles. Una prealerta con eventos de disparo nuevos sigue la evaluación normal.

`uv run --offline python data/alert_backtests/candidate_ee3h99um/run_migration_dedup_local.py` terminó con código 0. Conservó íntegramente las tres alertas previas y añadió cuatro. Las dos prealertas de BULL-035 quedaron vinculadas a la alerta original. El [reporte del replay](../../data/alert_backtests/candidate_ee3h99um/migration_dedup_report.json) guarda ambos vínculos. La regresión automatizada añade un caso sintético posterior del mismo código y comprueba que se eleva por separado. El replay real cubre los datos ya archivados. La validación con eventos reales posteriores al corte y con una copia del estado operativo sigue pendiente. No hubo publicación en S3 ni commits.

### Incremental local con el export Gold y la corrida EMIN del 9 de diciembre

**Validación posterior desde los Parquet de origen.** Con autorización de lectura se descargaron los consolidados de eventos y estados de CAT, John Deere y Volvo desde SharePoint. El [manifiesto local](../../data/alert_backtests/emin_sharepoint_raw_85xk4z7c/source_manifest.json) registra versiones y hashes. Con la referencia candidata se normalizaron 526.114 eventos y 1.035.796 lecturas de horómetro, se reconstruyeron 416.448 episodios y se generaron 34 prealertas posteriores al corte, 24 de noviembre y 10 de diciembre.

El primer intento de pasar las filas en memoria al motor encontró el campo auxiliar `as_of`; se ejecutó el incremental con las prealertas Parquet materializadas según el contrato V2. `uv run --offline python data/alert_backtests/emin_sharepoint_raw_85xk4z7c/validate_fold.py` terminó con código 0. Conservó las 66 alertas originales, agregó 19 y dejó 15 fuera por superar el máximo de 14 días al detectarse en este corte. Al reenviar con IDs de prealerta distintos, no se agregaron alertas. El total final fue 85 IDs únicos. El [reporte local](../../data/alert_backtests/emin_sharepoint_raw_85xk4z7c/raw_validation.json) registra IDs y decisiones. La prueba usó el export Gold como estado inicial de prueba y no escribió en S3.

La corrida local completada `20261209T170215966133Z-1` del ETL EMIN dejó 35 registros de alertas de telemetría posteriores al corte del 18 de noviembre a las 23:15 UTC. El último registro de alerta de telemetría fue del 6 de diciembre a las 17:39:27, interpretando como UTC las marcas sin zona del CSV. La prueba usó las alertas exportadas por el ETL como entradas, por lo que cubre la promoción incremental con esos episodios de origen. La detección desde eventos crudos queda fuera de esta prueba.

`uv run --offline python data/alert_backtests/emin_s3_read_8bm1_dnz/validate_gold_increment.py` terminó con código 0. Se cargaron las 66 alertas del export Gold y sus decisiones, evidencia y análisis. De las 35 entradas adaptadas, 31 se mapearon por etiqueta del catálogo y cuatro por el sistema del ETL. El primer ciclo conservó las 66 y agregó 35 alertas. Al reenviar las 35 entradas con IDs distintos de evento y prealerta y la misma clave de origen, las 35 quedaron vinculadas a alertas existentes y el total siguió en 101. El [reporte local](../../data/alert_backtests/emin_s3_read_8bm1_dnz/gold_incremental_validation.json) contiene los IDs. No se publicó en S3.

### Dos ciclos incrementales locales con la referencia candidata

La referencia `seed-4978bfbbd215887a` se generó con el catálogo provisional y la configuración de flota de la referencia local. La regeneración telemétrica `run_d706fb3220cd0a12c550` produjo 376.001 eventos, 2.681 estados y seis prealertas en 23 particiones, con cero fallos bloqueantes.

```powershell
uv run --offline telemetry-etl backtest --config data/alert_backtests/candidate_ee3h99um/config/backtest.json
uv run --offline python data/alert_backtests/candidate_ee3h99um/run_incremental_local.py
```

La prueba usó el motor incremental y los lectores contractuales con un almacén local en memoria. Las prealertas se materializaron con la función de preparación del publicador para obtener el contrato unificado. El primer ciclo creó seis alertas. El segundo volvió a procesar las mismas filas y guardó un nuevo estado con exactamente los mismos seis IDs, sin duplicados ni alertas nuevas. Se usó una nueva versión del objeto vacío de aceite para activar el segundo cálculo. Aceite y mantenciones quedaron fuera del alcance de la prueba. El [reporte local](../../data/alert_backtests/candidate_ee3h99um/incremental_report.json) contiene los IDs y los resultados de ambos ciclos. El workspace de corrida está ignorado por Git. Esta validación cubre el arranque desde estado vacío. Sigue pendiente validar una migración desde el estado operativo y una ventana con datos nuevos.

## Preparación local de paquetes para CDA, Capstone y EMIN · 10 de diciembre de 2026

### Objetivo y resultado

Se prepararon localmente los paquetes completos de Alertas V2 para las rutas acordadas:

- `s3://teck-cda-datasource/MultiTechnique Alerts/alerts/gold/cda/alerts_v2/`
- `s3://teck-cda-datasource/MultiTechnique Alerts/alerts/gold/capstone/alerts_v2/`
- `s3://teck-cda-datasource/MultiTechnique Alerts/alerts/gold/emin/alerts_v2/`

Por instrucción explícita del usuario del 10 de diciembre se publicaron los 15 objetos (cinco por cliente) en esas rutas. El estado consolidado es `PUBLISHED_WITH_WARNINGS`: CDA y Capstone conservan `INCOMPLETE` por referencias de evidencia revisadas, y el lector actual del dashboard aún no se validó para la ruta nueva. No se borraron objetos ni se creó una carpeta de respaldo. No se hicieron commits ni push.

### Paquetes candidatos

| Cliente | Alertas | Evidencia | Decisiones | Mensajes | Rango de `alert_date` | Estado de mensajes |
|---|---:|---:|---:|---:|---|---|
| CDA | 943 | 227.616 | 8.636 | 943 | 2021-01-05–2026-07-16 | 943 plantillas deterministas genéricas; sin LLM |
| Capstone | 444 | 395.927 | 12.365 | 444 | 2026-08-03–2026-12-03 | Se conservaron exactamente los 444 mensajes existentes `gpt-6-luna`; sin LLM |
| EMIN | 85 | 120 | 130 | 85 | 2026-08-02–2026-12-07 | Se conservaron 66 mensajes `gpt-6-luna`; 19 nuevas plantillas deterministas; sin LLM |

Cada paquete incluye `alerts.parquet`, `alert_evidence.parquet`, `pre_alert_decisions.parquet`, `ai_analyses.parquet` y `_manifest.json`. El consolidado local es [`_release_manifest.json`](../../data/alert_backtests/release_20261210/packages/_release_manifest.json); registra `PUBLISHED_WITH_WARNINGS` y los prefijos remotos. El reporte por objeto y la verificación de hashes están en [`publication_report.json`](../../data/alert_backtests/release_20261210/publication_report.json). Los Parquet y utilidades están en [packages](../../data/alert_backtests/release_20261210/packages/) y los validadores/publicadores en el mismo directorio; son artefactos locales bajo `data/alert_backtests/`, ignorados por Git.

### Fuentes y decisiones

- **CDA y Capstone.** Se leyeron las prealertas publicadas bajo `_prueba_modelo_v2/alerts/silver/` y el clasificado de aceite de cada cliente en `oil/golden/{cliente}/classified.parquet`. CDA usa todo el historial clasificado disponible de aceite: por eso su rango empieza en 2021; sus prealertas telemétricas del prefijo de prueba cubren diciembre de 2025–julio de 2026. Capstone conserva los mensajes y las 444 alertas del paquete Gold existente, incorporando el subsistema calculado para el replay candidato.
- **EMIN.** El estado inicial es el export Gold existente de 66 alertas. Se usaron los Parquet crudos de eventos/estados ya descargados de SharePoint, el clasificado autorizado `oil/golden/emin/classified.parquet` y el prefijo semanal autorizado `mantentions/golden/emin/`. Hubo 34 prealertas telemétricas, 91 candidatas de aceite desde agosto, cero muestras de aceite sin mapear y tres registros de contexto de mantención provenientes de cuatro semanas consultadas. Se conservaron las 66 alertas y sus mensajes, se agregaron 19 alertas de eventos y el paquete quedó en 85 IDs únicos.
- **Deduplicación incremental.** La repetición cambió IDs solo para prealertas de eventos `EVENT_CLUSTER`/`EVENT_SEVERITY`, como cuando cambia el catálogo; los IDs de aceite permanecieron ligados al `sampleNumber` estable. El segundo ciclo agregó cero alertas. También se añadió una protección por `sampleNumber` para que una muestra EMIN ya alertada no vuelva a abrir otra alerta si se regenerara su ID de prealerta.
- **Alcance de mensajes.** La etapa LLM no se ejecutó. CDA usa plantillas genéricas conforme a la instrucción del usuario; Capstone conserva sus mensajes existentes, y EMIN conserva los 66 existentes y usa plantilla para los 19 nuevos.

### Validaciones ejecutadas

```powershell
uv run --offline pytest -q
```

Resultado: **452 passed** en 71,46 s.

```powershell
uv run --offline python data/alert_backtests/release_20261210/validate_release_packages.py
```

Resultado: código 0. Verificó SHA-256 y conteos del manifiesto de cada Parquet, IDs de alerta únicos, una fila de análisis `OK` por alerta, evidencia `TRIGGER` para cada alerta, presencia del campo `subsystem`, preservación exacta de los mensajes previos de Capstone/EMIN y del contenido principal de las 66 alertas Gold de EMIN. La segunda corrida EMIN terminó con `retry_added_alerts=0`.

CDA y Capstone retienen sus contadores de cobertura del replay: CDA `HASH_MATCH=227.307`, `SOURCE_PINNED=293`, `REVISED=16`; Capstone `HASH_MATCH=395.787`, `SOURCE_PINNED=2`, `REVISED=138`. Las referencias `REVISED` hacen que ambos manifiestos se mantengan en `INCOMPLETE`; no se ocultaron ni se eliminaron. EMIN usa la referencia candidata `seed-4978bfbbd215887a`; subir el paquete no constituye aprobación de esa referencia ni su instalación en el ETL productivo.

El builder EMIN se ejecutó en Docker con el `.env` autorizado inyectado como archivo de entorno. No se leyó ni imprimió su contenido:

```powershell
$base='C:\Users\panch\Documents\ChatGPT\Coddi\telemetry_pipeline_v1'
$envFile='C:\Users\panch\Desktop\Coddi\ETL_Alertas_Eventos_EMIN_local_20261013\ETL_Alertas_Eventos_EMIN_local_20261029\ETL_Alertas_Eventos_EMIN\.env'
docker compose run --rm --no-deps -T --env-from-file $envFile -e PYTHONPATH=/app/src:/app/packages/data_contracts/src --volume "${base}\src:/app/src:ro" --volume "${base}\packages\data_contracts\src:/app/packages/data_contracts/src:ro" pipeline python data/alert_backtests/release_20261210/build_emin_candidate.py
```

Resultado: código 0; 66 alertas previas conservadas, 19 nuevas, 85 finales, 120 evidencias, 130 decisiones, 85 mensajes `OK` y cero alertas nuevas en el retry. El reporte está en [`_manifest.json` de EMIN](../../data/alert_backtests/release_20261210/packages/emin/_manifest.json). El builder CDA/Capstone ejecutado fue `uv run --offline python data/alert_backtests/release_20261210/build_cda_capstone_packages.py`; finalizó con código 0.

### Riesgos y decisión de publicación

1. **Integridad de evidencia.** Las 16 referencias revisadas de CDA y 138 de Capstone indican que las filas fuente disponibles ya no coinciden con los hashes guardados. Los snapshots se conservaron y el manifiesto sigue declarando `INCOMPLETE`; la instrucción posterior del usuario autorizó publicar esos paquetes con esa advertencia visible.
2. **Consumidor.** El dashboard registrado todavía lee su fuente local/legada y no se encontró soporte validado para `alerts/{layer}/{cliente}/alerts_v2/`. No se modificó el repositorio del dashboard, que pertenece a otro repo y tiene cambios locales propios.
3. **Cortes de origen.** Los manifiestos no comparten un solo `as_of`: CDA `2026-12-10T03:55:51Z`, Capstone `2026-12-09T17:39:38Z` y EMIN `2026-12-10T04:17:34Z`. Los archivos representan la última candidata disponible para cada flujo, no un snapshot sincronizado a un corte común.
4. **Corte histórico CDA.** La solicitud de procesar toda la data se interpretó como incluir el clasificado histórico completo de aceite; la candidata CDA contiene fechas desde 2021. Si se mantiene vigente un corte funcional estricto desde agosto de 2026, se debe recortar esa entrada antes de publicar.

### Archivos modificados, commits y siguiente acción

Se ajustó `src/alerts_pipeline/alert_generation.py` para reconocer una muestra EMIN ya cubierta por evidencia de disparo usando `sampleNumber`; se añadió la regresión `test_emin_incremental_deduplicates_oil_sample_when_prealert_id_changes` en `tests/alerts/test_alert_generation.py`. Se añadió el validador local señalado arriba y esta sección del handoff. El árbol ya tenía otros cambios locales; se conservaron. **No se creó ningún commit.**

### Publicación S3

Se subieron cinco archivos por cliente a los prefijos de la sección Objetivo. El manifiesto se escribió al final de cada paquete. Se usaron escrituras condicionales (`If-Match` para claves existentes, `If-None-Match` para las nuevas) y se leyó cada objeto remoto en modo secuencial; los SHA-256 de los 15 objetos coincidieron con los candidatos locales. El postflight confirmó exactamente cinco claves por prefijo y cero claves inesperadas. El bucket devolvió `VersionId` para los objetos sobrescritos, por lo que las versiones anteriores quedan retenidas por el versionado de S3; no se creó una carpeta de respaldo.

Comando de publicación ejecutado:

```powershell
$base='C:\Users\panch\Documents\ChatGPT\Coddi\telemetry_pipeline_v1'
$envFile='C:\Users\panch\Desktop\Coddi\ETL_Alertas_Eventos_EMIN_local_20261013\ETL_Alertas_Eventos_EMIN_local_20261029\ETL_Alertas_Eventos_EMIN\.env'
docker compose run --rm --no-deps -T --env-from-file $envFile -e PYTHONPATH=/app/src:/app/packages/data_contracts/src --volume "${base}\src:/app/src:ro" --volume "${base}\packages\data_contracts\src:/app/packages/data_contracts/src:ro" pipeline python data/alert_backtests/release_20261210/publish_release_to_s3.py
```

Resultado final: código 0, `PUBLISHED_WITH_WARNINGS`, 15 objetos verificados. El postflight confirmó CDA 943 filas, Capstone 444 y EMIN 85; cada prefijo tiene exactamente los cinco archivos esperados y no hay claves inesperadas:

```powershell
docker compose run --rm --no-deps -T --env-from-file $envFile -e PYTHONPATH=/app/src:/app/packages/data_contracts/src --volume "${base}\src:/app/src:ro" --volume "${base}\packages\data_contracts\src:/app/packages/data_contracts/src:ro" pipeline python data/alert_backtests/release_20261210/preflight_s3_publish.py
```

El `.env` se inyectó sin leer ni imprimir su contenido. Durante la verificación inicial se corrigió el uso de rangos/caché de `s3fs`; la repetición final verificó los objetos ya presentes sin volver a crear versiones.

Siguiente acción: confirmar la lectura de estos prefijos desde el dashboard, revisar las referencias `REVISED` y decidir si CDA debe conservar aceite histórico previo a agosto de 2026. El contenido ya está en S3; la conexión del consumidor y la aprobación de la referencia EMIN siguen pendientes. No se creó ningún commit ni se hizo push.

