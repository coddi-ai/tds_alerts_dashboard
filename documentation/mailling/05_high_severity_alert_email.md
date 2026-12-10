# Correo por alerta de severidad alta (EMIN)

Requerimiento técnico del 2026-12-09 (v1.1). Un correo por cada alerta con `severity` = `high` (el requerimiento decía `Severidad` = Alta), enviado después de cada
corrida del particionador, además del resumen semanal (que no cambia). Solo Alertas V1. Apagado por defecto; solo EMIN lo
tiene encendido.

## Dónde está

| Pieza | Archivo |
|---|---|
| Interruptor por cliente, offset, columna y valor, contacto de soporte | `src/mailing/config.py` (`HIGH_SEVERITY_*`, `high_severity_enabled`) |
| Qué alertas, el correo, un chequeo | `src/mailing/high_severity_alert.py` |
| Lista de alertas tratadas (persistente) | `src/mailing/high_severity_store.py` |
| Plantilla HTML | `src/mailing/templates/high_severity_alert.html` |
| Cuándo corre | `src/mailing/scheduler.py` (`tick_high_severity`) |
| Textos (es / en) | `src/i18n/locales/*.json`, claves `high_severity_mail.*` |
| Pruebas | `tests/test_high_severity_alert.py` |

Cambios pequeños en código existente: `state.claim` acepta un estado inicial (`running`) y
`data_sync.sync_before_send` acepta una clave más fina que la fecha, para que cada chequeo del día refresque los datos y no
solo el primero.

## Cómo funciona

1. **Cuándo.** El scheduler de correo, en producción, revisa cada 30 s qué chequeos tocan: 08:30, 12:30, 16:30 y 20:30
   (America/Santiago), 30 min después de cada franja del particionador (`ALERT_PARTITIONS_TIMES`). Cada
   `(cliente, fecha, franja)` tiene su marcador (`high_severity_HHMM_<cliente>_<fecha>.json` en `MAILING_STATE_DIR`) con
   `running` → `ok` / `failed`; el marcador se toma con `O_EXCL`, así que solo un worker o máquina corre la franja.
2. **Compuerta.** Misma regla del resumen semanal (`partition_scheduler.partition_run_problem`): la corrida del
   particionador más reciente a la hora del chequeo debe estar `ok` y el cliente completo. Si no, no se envía nada, se
   registra un error y el chequeo queda `failed`. Las alertas quedan pendientes para el chequeo siguiente.
3. **Lectura.** Refresco S3 previo y luego `load_alerts_for_scope(cliente)` sobre **todo el historial** (la elegibilidad no
   depende de la fecha; la primera activación necesita todas las alertas ya Alta).
4. **Qué se envía.** `severity` = `high` (sin distinguir mayúsculas, tildes ni espacios) y `FusionID` fuera de la lista de
   tratadas. Se ordenan de la más antigua a la más nueva; un correo por alerta, nunca agrupadas, sin tope.
5. **Primera activación.** Si el cliente no tiene lista, las alertas ya Alta se registran como `baseline` sin enviar. Solo se
   registra después de leer los datos con la columna presente: un primer chequeo fallido o sin `severity` no convierte el
   historial en correos.
6. **Nunca dos veces.** Antes de enviar, `begin_send` toma la alerta (`sending`) bajo un bloqueo de archivo; solo cuando el
   transporte la acepta pasa a `sent`. Si el transporte falla, se libera y queda pendiente. Si el proceso muere a mitad de
   envío queda `sending`: no se reenvía (puede haber salido) y cada chequeo lo reporta como error para que alguien lo
   revise en el log del transporte y, si corresponde, borre la entrada a mano.
7. **Destinatarios.** `recipients.scheduled_emails(cliente)`: los mismos del resumen semanal (hoy EMIN solo recibe el equipo
   técnico por `SCHEDULED_TECHNICAL_ONLY_CLIENTS`).
8. **Solo producción.** `run_check` se niega a correr si `DEPLOY_STATUS` no es producción, además del scheduler.

## Encender otro cliente

Agregar su clave a `HIGH_SEVERITY_ALERT_CLIENTS` en `src/mailing/config.py`. Sin cambios de código, siempre que su
`consolidated_alerts.csv` tenga `severity`. Con la función encendida y sin la columna `severity` no se envía nada y se registra un
error en cada chequeo.

## Comprobaciones de ingeniería (hallazgos)

1. **Columna y valor: `severity` = `high` (confirmado por el dueño del requerimiento el 2026-12-09).** El requerimiento decía
   `Severidad` = Alta, pero el pipeline publica `severity` en minúscula e inglés. El CSV de EMIN de esta máquina (2026-12-09, 789
   filas) trae `medium` (666) y `high` (123); con la regla actual 123 alertas serían línea base en la primera activación, sin
   envío. La columna y el valor son `HIGH_SEVERITY_COLUMN` y `HIGH_SEVERITY_VALUE` en `src/mailing/config.py`. El texto del
   correo sigue diciendo "Alta" (copy del requerimiento). Con el interruptor encendido y sin la columna `severity` no se envía nada y
   se registra un error en cada chequeo.
2. **`FusionID` estable al regenerar: sí, en los datos disponibles.** Los 782 `FusionID` del CSV del 2026-12-04 están en el
   del 2026-12-09, que tiene 789 filas; son únicos y su forma es `F-<TelemetryID>-<epoch>`, derivada de la alerta y no de la
   corrida. No se pudo comprobar contra una regeneración completa del pipeline.
3. **La página abre una alerta por enlace: sí.** `/monitoring/alerts?alert=<FusionID>` abre *Vista Detallada* con esa alerta
   (`monitoring_alerts.layout(alert=)` → `open_alert_from_url`), y la lee de su propia partición aunque esté fuera de las
   semanas cargadas. Verificado leyendo el código y con una prueba sobre el código fuente; no se probó en un navegador.
4. **Partición y normalización conservan `severity`: sí, sin cambios de código.** El particionador escribe todas las columnas del CSV
   y `_normalize_alerts_frame` solo agrega columnas. Una prueba lo comprueba CSV → particiones → `load_alerts_for_scope`. El
   índice de alertas no la lleva, ni hace falta. **Ojo con Alertas V2:** si `config/alerts_v2.yaml` pasa a `enabled: true`, los
   cargadores leen V2, que no trae `severity`; el correo registraría "no tiene columna severity" en cada chequeo.
5. **Dónde vive la lista de tratadas.** `MAILING_STATE_DIR` (por defecto `logs/mailing/high_severity/<cliente>.json`), fuera
   de `data/`, así que el espejo S3 → EFS no la toca. Es visible para todas las máquinas **solo si esa carpeta es el mismo
   volumen compartido y persistente** entre ellas y entre despliegues. Es el mismo supuesto de los marcadores de exactamente-una-vez
   del resumen semanal y del particionador. El diagnóstico de main/dev sobre EFS y bucket que cita el requerimiento no está
   en el repositorio, así que esto queda por confirmar en producción.

## Decisiones donde el requerimiento no decía

- Un chequeo bloqueado por la compuerta queda `failed` en su marcador, con el motivo.
- `sistema` = "Desconocido" (lo que el cargador pone cuando falta) se trata como sin sistema: fila "Sin sistema", punto gris claro,
  asunto sin paréntesis.
- Evento: las señales como las muestra la página (varias señales separadas por coma). Sin señal: "Sin evento registrado".
- Sin fecha parseable: la fila Observada dice "No disponible" y el subtítulo "Fecha de observación no disponible" (texto
  nuevo; el requerimiento no definía este caso).
- Filtro de unidades temporal: las alertas de unidades que un correo del cliente no puede mencionar no se envían (igual que
  el resumen semanal), pero sí entran en la línea base.
- `{cliente}` se muestra como el resumen semanal lo nombra ("Emin").
- Costo: leer todo el historial de EMIN tarda unos 4 s en local (la mayor parte es el enriquecimiento de mantenciones de EMIN),
  cuatro veces al día.

## Pruebas

`python -m pytest tests/test_high_severity_alert.py` (72). Cubren elegibilidad, línea base, no duplicados (reinicio, refresco
del folder de datos, dos workers, franjas solapadas), fallos de envío, compuerta, horario, producción, marcadores, interruptor
por cliente, columna ausente, filtro de unidades, contenido, los tres respaldos y el escape de HTML.
