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
| 1 | Vista de Flota: tarjetas por prioridad, una tabla en orden de revisión con columnas por componente y "lo explica", filtros modelo/estado, "Datos hasta" y aviso de feed pausado, clic al detalle | Hecha |
| 2 | Detalle de Unidad: estado y prioridad de la unidad, por qué y qué revisar, componentes con franja de 30 días, grupos funcionales del componente elegido | Hecha |
| 3 | Evidencia del grupo elegido: señales con su motivo, gráfico diario de `signal_daily` y cuatro cifras de respaldo | Hecha |
| 4 | Resumen lee las tablas nuevas; fuentes de datos de la página; se retira el código del pipeline anterior | Hecha |
| 5 | Ajustes tras la primera prueba: sin modelo de equipo, nota de IA una sola vez, leyenda y lectura del gráfico, tendencia que se corta, días parciales, eje ajustado | Hecha |
| 6 | Narrativa de grupos y evidencia: lado del límite según la señal, grupos fuera de normal primero, texto de la señal antes de sus señales | Hecha |

## Vista de Flota

- `dashboard/components/telemetry_health_view.py` arma las filas: orden por prioridad, estado, días en el
  estado, componente y grupo que lo explican. Los códigos crudos quedan en campos `_…` para filtros, estilos y
  navegación; lo que se lee pasa por i18n (`telemetry_health.*`).
- La pestaña no muestra el modelo de equipo (ni columna, ni filtro, ni en el selector de unidad).
- Un clic en una celda de componente abre el detalle con ese componente; en cualquier otra celda, con el
  componente que explica el estado de la unidad.
- Los nombres de grupos y señales vienen de las referencias del ETL, en español.

## Detalle de Unidad

- Encabezado: estado, prioridad, desde cuándo y el motivo de la prioridad (`priority_reason`).
- "Por qué está…": el texto de la unidad de `analyses`, sin el "Qué revisar" que el ETL le agrega; los
  chequeos se listan aparte desde los grupos fuera de normal, del más urgente al menos, sin repetir.
- Componentes: estado de hoy, franja de 30 días (`health_snapshot/components`), grupo principal y prioridad.
  Un clic elige el componente; al llegar desde la flota se abre el componente del clic o el que explica la unidad.
- Grupos funcionales del componente: estado, señales fuera de normal, tiempo sobre el límite marginal
  (`max_exceedance_ratio` × 2 %, o 4 % si la señal tiene riesgo hacia ambos lados), prioridad y qué revisar.
  El grupo elegido queda en `telemetry-detail-group` para la evidencia (fase 3).
- El detalle anterior (sistemas, señales y gráfico por minuto) se retiró. Las fases 1 a 3 se despliegan juntas.

## Grupos y evidencia: narrativa

- Los grupos fuera de normal van primero; los normales y sin datos quedan tras "Ver los otros N grupos"
  (el grupo elegido siempre se ve). Un grupo sin datos muestra "—" en señales fuera de normal, no "0 de N".
- "Qué revisar" se muestra en la caja de la unidad y en el encabezado del grupo, no como columna.
- El lado del límite sale de `direction` de la señal: "sobre" (ABOVE), "bajo" (BELOW) o "fuera del" (BOTH).
  Una presión de refrigerante se activa bajo su límite.
- La tabla de señales no repite el tiempo sobre el marginal: "Por qué" ya dice la regla que la activó.
- El texto de la señal elegida va bajo el encabezado del grupo, antes de sus señales.

## Evidencia

- Encabezado del grupo: estado, cuántas señales tiene y cuántas están fuera de lo normal, prioridad y qué revisar.
- Señales del grupo: estado, por qué (la regla que la activó: nivel, porcentaje de la ventana y lo que exige;
  o por qué no tiene estado), tiempo sobre el límite marginal y mediana del día frente a la flota.
- Gráfico (`dashboard/components/telemetry_health_charts.py`): un punto por día de `signal_daily` para el
  estado operativo elegido (operación por defecto). Mediana, p05–p95, mínimo y máximo, mediana móvil de 7
  días, los límites de cada día (pueden cambiar con la versión mensual) y el día que disparó la pre-alerta.
  Se cargan 90 días, se ven 30 (o 90) y el selector de rango los recorre.
- Cuatro cifras de `health_snapshot/signals`: la regla que la activó, frente a la flota, frente a su historia
  (28 días previos) y la calidad del dato.
- El texto de la señal de `analyses` se muestra solo si lo redactó la IA. La nota de que los textos los
  redacta la IA aparece una sola vez, bajo el texto de la unidad.
- Un día con menos de la mitad de los minutos válidos habituales (`n_valid` frente a la mediana de los 90
  días) se dibuja hueco y no entra en la tendencia; la tendencia se corta en los días sin datos. La leyenda va
  sobre el gráfico (debajo la tapaba el selector de rango), una línea explica cómo leerlo y el eje vertical se
  ajusta a los datos y los límites.

## Resumen y fuentes de datos

- Resumen > General toma la columna Telemetría del estado de cada unidad en `health_snapshot/units`
  (Anormal → Anormal, Advertencia → Alerta, Normal → Normal, Sin datos → Sin Datos). La frescura sigue
  saliendo de `Data_Date_Last_Update.csv`, como antes.
- El detalle de unidad de Resumen muestra una fila por componente con el grupo que lo explica.
- El botón de fuentes de datos de la página lista dos fuentes: Vistas de Salud (`health_snapshot`, fechada
  por `units.date`) y Historia Diaria de Señales (`signal_daily`). El catálogo las busca bajo
  `TELEMETRY_HEALTH_ROOT`, que también es parte de su clave de caché.
- Se retiraron `telemetry_report.py`, `telemetry_charts.py`, `telemetry_tables.py`, los lectores
  `load_telemetry_{unit_health,system_health,manifest,ai_comments,deviation_results,events,trends}` y
  `load_silver_telemetry_week`, sus fuentes en el catálogo y sus textos. Quedan `load_telemetry_limits` y
  `load_telemetry_baselines`, que usa Alertas, y el detalle de telemetría de cada alerta.

## Idioma

Los textos de IA existen solo en español y se muestran así en ambos idiomas. Estados, motivos, prioridades,
encabezados y etiquetas se traducen con i18n.
