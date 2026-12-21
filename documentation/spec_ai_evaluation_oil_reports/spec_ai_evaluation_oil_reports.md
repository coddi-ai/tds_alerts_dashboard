# Technical Requirement — AI evaluation of oil reports

Date: 2026-12-14

## Context

The dashboard shows the oil comments and labels under Monitoreo > Aceite, but nobody can grade how good they are. This adds an admin-only section, **Evaluación IA**, where EMIN and ENEX oil reports are graded in rounds and the results are summarised.

- Repository: `coddi-ai/tds_alerts_dashboard`. Code references were checked against commit `9b2d934`.
- Mockups: two screens in `mockups/` (see [Mockups](#mockups)). Their values are invented; where mockup and text differ, this text applies.

## Required Changes

### 1. Navigation and access

- New sidebar section **Evaluación IA**, last in the navigation bar, below Administración. One link: **Reportes de aceite**, route `/evaluation/oil`.
- Admin users only. The route guard (`dashboard/callbacks/access_control_callbacks.py`) lets unknown routes through, so this route must be added to it.
- Check the role on the server in every callback that reads or writes evaluations. Keep the permission in one function so it can be widened later.
- It is not a client service (`client_services.json` is unchanged). The page has its own client filter and ignores the top-bar client selector.
- Spanish UI, with all strings in `es.json` and `en.json`.

### 2. Which reports are evaluated

Read `oil/golden/{client}/classified.parquet` through `load_oil_classified`. A report is eligible when all of these hold:

- Client is EMIN or ENEX.
- `report_status` is **Alerta** or **Anormal**. Normal samples are excluded.
- `ai_recommendation` is not empty.
- Its pair (client, `machineName`, `componentName`) has more than **X = 20** samples, so 21 or more. X is configurable. `machineName` is the machine type, not the unit.

A report is identified by client + `sampleNumber`. This pair is its `report_key`.

### 3. Rounds and files

Everything this view creates lives under `data/ai_evaluations/`.

```text
data/ai_evaluations/oil/
  active_round.json
  rounds/{round_id}/
    round.json                      creation date, clients, X, source file versions
    examples.parquet                frozen copy of every eligible report
    master.json                     guide: each report pending or resolved
    evaluations/{report_key}.json   one file per graded report
```

- **New round:** a backend command creates it and makes it active. It never changes or deletes an earlier round. All its reports start as pending.
- **Examples:** each keeps what the page shows: identification, the four graded values, essay values, limits, previous sample and trend history. Later pipeline runs do not change a round.
- **Master file:** one row per example with `report_key`, client, unit, machine, component, sample date, status, `updated_by` and `updated_at`. The backend updates it after every save. Saves made at the same time must not leave a saved report marked as pending.
- **Source of truth:** the evaluation files. The master is rewritten from them, never patched as the only record, so it can always be rebuilt.

Each evaluation file holds:

| Field | Content |
| --- | --- |
| `report_key`, `round_id`, `client`, `sample_number` | Identity |
| `ai_comment_grade` | Integer 1 to 7 |
| `ai_comment_justification` | Text, required |
| `sample_condition` | `good`, `bad` or null |
| `anomaly_type` | `good`, `bad` or null |
| `tracking_state` | `good`, `bad` or null |
| `graded_values` | Copy of `ai_recommendation`, `report_status`, `anomalyType`, `trackingState` |
| `created_by`, `created_at`, `updated_by`, `updated_at` | Session user and UTC time |
| `revision`, `schema_version` | Integers, starting at 1 |

### 4. EFS and S3 synchronisation

- `data/ai_evaluations/…` maps to `s3://{BUCKET_NAME}/MultiTechnique Alerts/ai_evaluations/…`. The start-up mirror (`src/data/s3_downloader.py`) already downloads that prefix.
- The mirror **deletes local files that S3 does not have**. So every file of this view is written to S3 first, then to EFS. Follow the pattern in `src/campbell_ai/persistence.py`.
- A grade counts as saved only when S3 accepted it. If the write fails, show "No se pudo guardar. Reintente." and keep the form filled.
- Sync runs in the backend. The user sees no sync button or status. The page shows a save immediately.
- Developer machines write to the shared bucket only with an explicit setting, as with `--sync-s3`. Without it, files stay local and the page shows "modo local".
- The round command uploads all round files before it updates `active_round.json`.

### 5. Tab "Panel de evaluación"

Default tab. The header shows the round and the progress ("N de M resueltos"). Mockup: `mockups/01_panel_evaluacion.png`.

**Report list (left)**

- Toggle **Pendientes / Resueltos** with counts. Filters: Cliente, Máquina, Componente.
- Sorted by sample date, newest first.
- Each entry shows unit, component, date, client and status. Resolved entries also show the grade.

**Report data (centre)**, simpler than the oil report tab:

- Unit, machine, component, client, sample date, oil hours and report ID.
- The AI comment.
- Values table grouped by essay group (`GroupElement`): Actual, Anterior, Marginal, Condenatorio, Estado. Show lower limits where an essay has them. Limits are the ones the oil report applies to that sample, by component and oil hour range (`get_essay_limits_four`).
- Trend charts by essay group, with limit lines. Use the oil report default window (`default_time_series_window`), ending at the sample date.
- No radar charts.

**Evaluation form (right)**, visible while scrolling:

| Item on screen | Value shown | Input |
| --- | --- | --- |
| Comentario de la IA | `ai_recommendation` | Grade 1 to 7 and justification |
| Condición de la muestra | `report_status` | Bien / Mal |
| Tipo de anomalía | `anomalyType` | Bien / Mal |
| Estado de seguimiento | `trackingState` | Bien / Mal |

- **Guardar y siguiente** is enabled only when the form is complete. It saves and opens the next pending report of the filtered list.
- Previous and next buttons move through the list without saving.
- A resolved report opens prefilled, with the button **Actualizar evaluación**.

### 6. Tab "Resumen"

Active round, resolved reports only. Mockup: `mockups/02_resumen.png`.

- **Filters:** Cliente, Máquina, Componente, Evaluador, sample date range.
- **KPIs:** reports evaluated (of the total, with %), mean comment grade, and % "Bien" for each of the three labels.
- **Charts:** distribution of grades 1 to 7, and mean grade by the selected group.
- **Desglosar por:** Máquina, Componente, Máquina y componente, Cliente, Tipo de anomalía, Evaluador.
- **Detail table:** for each group, count, mean grade and % "Bien" per label.

## Functional Rules

- **One report, one grade** per round, shared by all admins. Any admin can edit it; the last editor is recorded.
- **Resolved** means the grade, the justification and every applicable Bien / Mal are saved. Otherwise the report is pending, and partial input is not stored.
- **Scale:** 1 is the worst grade, 7 the best. A blank justification is not accepted.
- **Missing values:** if `anomalyType` or `trackingState` is empty, show "Sin dato", do not ask for it, store null and exclude it from that percentage.
- **Missing limits:** still show the values, show "—" as limit and say why. Match limit keys ignoring case, accents and spaces.
- **Concurrency:** different reports never share a file. If someone saved the same report after you opened it, your save is rejected and their grade is shown.
- **No later data:** tables and charts never include samples dated after the evaluated one. Normal samples stay in the trend history.
- **No side effects:** grades never change oil data, comments, the AI or any other page.

## Acceptance Criteria

- [ ] An admin sees Evaluación IA as the last sidebar section. A non-admin does not see it and cannot open the URL.
- [ ] A round contains only EMIN and ENEX reports with status Alerta or Anormal, from pairs with more than 20 samples.
- [ ] Pending and resolved lists are sorted by sample date, newest first, and their counts add up to the round total.
- [ ] Saving is impossible without a grade, a justification and every applicable Bien / Mal.
- [ ] A save creates or updates one JSON file under `data/ai_evaluations/`, present in S3 before the success message.
- [ ] With S3 unreachable, the page shows the error, keeps the input and marks nothing as resolved.
- [ ] After a restart with the start-up mirror, every saved grade is still there.
- [ ] Two admins saving different reports at the same time lose nothing, and both reports show as resolved. A second save on the same report is rejected.
- [ ] Deleting `master.json` and rebuilding it gives the same pending and resolved reports.
- [ ] Creating a second round leaves every file of the first round unchanged.
- [ ] Trend charts show no sample dated after the evaluated report.
- [ ] Summary KPIs, charts and table match the evaluation files under any filter.
- [ ] Monitoreo > Aceite and all other pages behave as before.

## Defaults to confirm

These were not specified. Engineering can build on them unless the requirement owner changes them.

| Topic | Default in this spec |
| --- | --- |
| Samples counted for the 20 threshold | All samples of the pair, including Normal ones |
| Reports in a new round | All eligible reports start pending, including ones graded before |
| Who creates a round | A backend command, no button in the page |
| Empty anomaly type or tracking state | Not asked |
| Two admins on the same report | The second save is rejected |

## Check before building

- Count the eligible reports per client. This is the size of round 1.
- Confirm that `trackingState` is filled for EMIN and ENEX, and list its values. No dashboard code reads it today.
- Confirm that `sampleNumber` is unique per client. If not, add unit and component to the report key.
- Confirm S3 write access for the `ai_evaluations/` prefix, and whether development and production share the bucket.

## Optional considerations (not in scope)

- A round selector in Resumen to view earlier rounds.
- Excel export of the grades.
- A warning before leaving a report with unsaved input.

## Mockups

Sample data is invented. The notes "Visible solo para admin" and "datos de ejemplo" are annotations, not UI text. The mockups do not show the save error, the "modo local" notice, "Sin dato" or missing limits.

### Panel de evaluación

![Panel de evaluación](mockups/01_panel_evaluacion.png)

### Resumen

![Resumen](mockups/02_resumen.png)

---

## Addendum v1 (15 dic 2026): cinco componentes y ronda v1

Cambia dos puntos de este documento. El resto de la especificación sigue igual.

**Elegibilidad (sección 2).** Se agrega un requisito: el componente del reporte es uno de los cinco de la ronda
(motor, transmisión, convertidor, diferencial y mandos finales). Siguen valiendo: cliente EMIN o ENEX, estado Alerta o Anormal,
`ai_recommendation` no vacío y más de X = 20 muestras en el par máquina–componente.

* La lista vive en `config/ai_evaluation.yaml` (X y, por cliente, los valores de `componentName` de cada componente). Cambiarla no requiere
  cambiar código. El comando copia la lista y X en `round.json`; una ronda no cambia después: una lista o X distintos valen solo para una ronda nueva.
* La lista y el conteo de 20 muestras leen la **misma columna: `componentName`**, comparada sin mayúsculas, tildes ni espacios repetidos.
  `componentNameNormalized` no sirve: en ENEX agrupa toda "transmision swing / propel / crowd / hoist" bajo "transmision".
* Un nombre que no es claramente uno de los cinco queda fuera y se informa (el comando imprime los nombres excluidos de reportes Alerta / Anormal).
* El filtro Componente de la página muestra solo los componentes presentes en la ronda; las grafías que difieren solo en mayúsculas,
  tildes o espacios se muestran como un solo componente.

**Creación de la ronda (sección 3).** La ronda se crea con `python scripts/create_ai_evaluation_round.py` (por defecto la ronda `v1`):

1. Lee EMIN y ENEX con `load_oil_classified`, deja los reportes elegibles y escribe `rounds/v1/round.json`, `examples.parquet` y
   `master.json` (todos pendientes; `evaluations/` vacía).
2. Con `--sync-s3`: sube los tres archivos a S3 (`MultiTechnique Alerts/ai_evaluations/oil/rounds/v1/`), comprueba que cada objeto existe con el tamaño
   enviado (si falta alguno, termina con error y no escribe nada local), escribe la copia local y, al final, `active_round.json` (primero S3, luego local).
   Sin `--sync-s3` no se escribe nada en el bucket.
3. Si `v1` ya existe (en disco o en S3, o con alguna evaluación) el comando se detiene sin cambiar nada. Nunca sobrescribe una ronda ni una nota.
4. Imprime el resumen: reportes elegibles por cliente y por componente, y los excluidos con su motivo.
5. `--dry-run` imprime el resumen sin escribir nada ni consultar S3.

---

## Addendum v1.1 (15 dic 2026): la página muestra los mismos datos que el informe de aceite

* **Causa.** `oil_element_groups()` (src/campbell_ai/oil_limits.py) vuelve en silencio a 5 ensayos fijos cuando no puede leer `essays_elements.xlsx`.
  La ronda v1 se construyó con el Python global (openpyxl antiguo, `pd.read_excel` falla) y guardó solo esos 5 ensayos por muestra. Además,
  el selector de tendencia era fijo y partía en un grupo sin datos ("Sin datos de tendencia"), aunque el historial de Físico químico existía.
* **Agrupación.** Igual que el informe: columna `GroupElement` de `essays_elements.xlsx` (Desgaste, Contaminante, Aditivo, Físico químico, Conteo de partículas).
  Oxidación, Hollín, Agua, Refrigerante y Combustible están en **Conteo de partículas**, no en Físico químico ni Contaminante.
* **Tabla de valores.** Un bloque por grupo, en el orden del informe. Solo se listan ensayos con valor **y** límite calibrado (como el informe); los que traen valor
  pero no límite se nombran en un aviso "Sin límite calibrado para: …". El 0 se muestra como 0.
* **Tendencias.** El selector lista todos los grupos de la muestra y se actualiza al cambiar de reporte; "Sin datos de tendencia para este grupo" solo aparece si no hay datos anteriores en la ventana.
* **Comando.** `load_groups()` falla con un mensaje claro si no puede leer el mapeo; use el `.venv` del proyecto. Opción `--rebuild`: reconstruye una ronda
  **solo si no tiene evaluaciones guardadas** (disco y S3), mismo orden S3 primero; si las tiene, se crea una ronda nueva y la anterior no se toca.
  Es la única excepción a "nunca sobrescribe una ronda".
* **Verificación.** `compare_report` (24 reportes, 12 EMIN y 12 ENEX, los cinco componentes, ambos estados): 470 filas, 0 diferencias en valor, estado, límites, anterior y puntos de tendencia.

