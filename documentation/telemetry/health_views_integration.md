# Vistas de salud en Monitoreo: Telemetría

Integración de las vistas de salud del ETL de telemetría (D-112 en ese repo) en `/monitoring/telemetry`.
Reemplazan la versión anterior de la página, que lee `telemetry/golden/{cliente}/unit_health`,
`system_health`, `deviation`, `events`, `trends` y los comentarios de IA del pipeline anterior.

## Qué lee

Todo bajo el root que nombra `TELEMETRY_HEALTH_ROOT`, debajo de la raíz de datos (`DASHBOARD_DATA_ROOT`):

| Archivo | Para qué |
|---|---|
| `telemetry/{cliente}/gold/health_snapshot/units` | Vista de Flota: una fila por unidad del día del snapshot, con estado, prioridad de revisión y qué la explica |
| `…/health_snapshot/components` | Columnas de componente y franja de 30 días |
| `…/health_snapshot/groups`, `signals` | Detalle de Unidad: grupos funcionales y señales del componente |
| `…/health_snapshot/analyses` | Textos de IA (solo en español) y plantillas |
| `…/health_snapshot/freshness` | Frescura de los datos de la página |
| `telemetry/{cliente}/gold/signal_daily/month=YYYY-MM` | Gráfico de evidencia: 90 días cargados, 30 visibles |

`TELEMETRY_HEALTH_ROOT` vale `_prueba_modelo_v2` por defecto (el root de prueba). Con `""` o `"."` se lee el
root de producción, que la descarga deja en la raíz de datos.

La descarga de inicio no copia `telemetry/*/silver/signals_minute/`: es la telemetría por minuto que el ETL
publica para el flujo de alertas (evidencia de sus pre-alertas) y el dashboard no la usa.

## Fases

| Fase | Contenido | Estado |
|---|---|---|
| 0 | Lectura (`src/data/telemetry_health.py`), filtro de unidades, exclusión de `signals_minute` en la descarga | Hecha |
| 1 | Vista de Flota: columnas por componente, orden por prioridad, filtros modelo/estado/prioridad, navegación al detalle | Pendiente |
| 2 | Detalle de Unidad: texto de la unidad y qué revisar, componentes con franja de 30 días, grupos, señales | Pendiente |
| 3 | Evidencia: gráfico diario de `signal_daily` con límites, mediana móvil de 7 días y pre-alertas | Pendiente |
| 4 | Resumen lee las tablas nuevas; se retira el código y las fuentes del pipeline anterior | Pendiente |

## Idioma

Los textos de IA existen solo en español y se muestran así en ambos idiomas. Estados, motivos, prioridades,
encabezados y etiquetas se traducen con i18n.
