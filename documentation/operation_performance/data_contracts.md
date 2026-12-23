# Operación y rendimiento (OP-PE) · contrato de datos del dashboard

Pestaña **Monitoreo > Operación y rendimiento** (`/monitoring/operation-and-performance`, servicio
`monitoring-operation-performance`). Compara cada camión de extracción contra **su curva del
fabricante** (rimpull en subida, retardo en bajada) para decidir quién está **conforme** y quién se
**revisa**, y por qué. En pantalla el IV se llama **índice de velocidad**.

**Seis pestañas**: Flota, Evidencia por unidad y Rutas, que siguen la semana y la flota elegidas; y Caminos, Carga,
combustible y frenos y Recorridos, que salen de GPS Analytics (ver "Vistas de GPS Analytics").

- **Flota** (la decisión): los **indicadores de la semana** (desempeño ligado a la operación, con su
  color contra las semanas anteriores); **Qué revisar primero** (los camiones con señales en más áreas a la
  vez; ver "Reglas"); una tarjeta a todo el ancho con un selector de vista: el
  **scatter litros/km vs IV contra la curva, con el radio según las alertas** (vista principal; eje
  horizontal en un desplegable: litros/km —por defecto, si GPS Analytics los publicó—, carga de motor
  cargado, payload medio (CDA) o distancia en rampa; eje vertical siempre el IV contra la curva, con
  1,00 marcado) o el
  **tabla ¿Quién va a fondo de mina?** (como "Estado por Componente y Máquina" del monitor de aceite:
  una fila por unidad, mejor IV relativo arriba, ordenable por cualquier columna; unidad, decisión,
  carga —payload medido; distancia en rampa sin payload— e IV relativo, que es el que decide, quedan
  fijas a la izquierda; el botón **Más variables** agrega el resto —IV contra la curva, pérdida por
  viaje, variables de operación, índice de estrés y flota— y la tabla se desplaza a lo largo y a lo
  ancho con el encabezado y las columnas fijas a la vista. IVs y pérdida por viaje en el tono de su
  nivel (`kpi_level`); las demás contra la mediana de su flota: naranja ≥ +15 %, azul ≤ −15 %). Un
  clic en una unidad la elige y abre su evidencia. Debajo, el
  **mapa de exigencia y desempeño** (trazado GPS real sobre imagen satelital: banda por
  pendiente de cada tramo + color por IV de la flota en la rampa) junto a la potencia en la rampa
  elegida (en el desplegable, en cualquiera de los mapas o en la ficha de la unidad).
- **Evidencia por unidad** (el porqué), con **un solo selector de unidad arriba a la izquierda**: ficha
  de la unidad (sin causa probable), **semanas anteriores** (media móvil de 3 días) junto a la curva
  del fabricante con la unidad destacada, y el **mapa de la unidad en sus rampas** con la lista de sus
  rampas (de la más a la menos exigente) al lado. La pestaña abierta se mantiene al cambiar de semana
  o flota. **Fuera de la página en esta versión** (sus figuras siguen en
  `operation_performance_charts.py`): el ranking por unidad, la tabla de decisión, las vistas de estrés
  "desempeño según la carga" y "ranking de una variable", la causa probable y el mapa de velocidad
  unidad / flota por tramo. Los paneles
de diagnóstico, tendencia, bajada y calidad de datos de la especificación **quedan fuera de la página
por ahora**; sus figuras siguen en `operation_performance_charts.py` por si se reincorporan.

El cálculo lo hace el pipeline semanal del repositorio OP-PE (bronce → plata → oro). El dashboard
**no recalcula el método**: lee, filtra y agrega las tablas oro y la tabla de calidad de plata.

| Cliente | Camión | Carga |
|---|---|---|
| CDA | Cat 789C | Medida en cada ciclo (`payload_t_media`) |
| Capstone | Komatsu 830E-5 (CA-30 a CA-65) y 830E-AC (CA-80 a CA-93, "830E-1 MCRS") | No hay: carga nominal de ficha |

## Dónde está la data

El gestor de descargas (`src/data/s3_downloader.py`) sincroniza todo `MultiTechnique Alerts/`, así que
la data llega a:

```
data/operation-performance/<cliente>/gold/WeekNNYearYYYY/*.parquet        paneles
data/operation-performance/<cliente>/silver/WeekNNYearYYYY/tramos.parquet   posición GPS cada 100 m (mapa)
data/operation-performance/<cliente>/silver/WeekNNYearYYYY/calidad.parquet  calidad de datos (fuera de la página)
data/operation-performance/<cliente>/gps_analytics/WeekNNYearYYYY/causas_unidad.parquet  causas operacionales (GPS Analytics)
data/operation-performance/<cliente>/gps_analytics/WeekNNYearYYYY/causas_rampa.parquet   su detalle por rampa
data/operation-performance/<cliente>/gps_analytics/WeekNNYearYYYY/modos_unidad.parquet   minutos detenidos (respaldo)
data/operation-performance/<cliente>/gps_analytics/combustible/WeekNNYearYYYY.parquet    litros y km por camión (scatter)
data/operation-performance/<cliente>/gps_analytics/periodo/*.parquet, solidez.json, vistas.json   vistas del período (Caminos, Carga, ficha GPS, Supuestos)
data/operation-performance/<cliente>/gps_analytics/detenciones/WeekNNYearYYYY.parquet     detenciones clasificadas (Recorridos)
data/operation-performance/<cliente>/silver/WeekNNYearYYYY/senales.parquet, pasadas.parquet   señales cada ~5 s y estado de carga (Recorridos)
```

- `<cliente>` en minúsculas (`cda`, `capstone`). La raíz respeta `DASHBOARD_DATA_ROOT`.
- La carpeta de semana es la semana ISO en hora de Chile (lunes a domingo).
- **Una semana está completa solo si tiene `manifest.json`** (el pipeline lo escribe al final). Las
  semanas sin manifiesto no se listan.
- El pipeline reescribe las 2 últimas semanas cada vez; la lectura se cachea por (mtime, tamaño), así
  que un archivo reescrito se vuelve a leer y uno intacto no.
- De plata se usa `tramos.parquet` (solo `pasada_id`, `tramo`, `lat`, `lon`, `pend_pct`, `v_kmh`, para el
  mapa) y `calidad.parquet`. `senales.parquet` (75–115 MB) y
  `pasadas.parquet` los usa solo Recorridos, filtrados por camión y hora al leer.

## Tablas

| Tabla | Capa | Una fila por | Llave | Paneles |
|---|---|---|---|---|
| `camiones` | oro | camión de la semana | `unidad` | KPIs, ranking, decisión, minutos perdidos; color por decisión |
| `pasadas_eval` | oro | pasada en rampa (≥ 300 m, \|pend.\| ≥ 4 %) | `pasada_id` | KPIs, causa, curva, potencia en la rampa, retardo |
| `camion_dia` | oro | camión y día | `unidad` + `dia` | Tendencia (todas las semanas juntas) |
| `rampas` | oro | rampa | `rampa_id` | Mapa, nombre de la rampa |
| `curvas` | oro | punto de curva | `modelo` + `curva` | Curva del fabricante |
| `frenos` | oro, **solo CDA** | camión y estado | `unidad` + `estado` | Temperatura de frenos |
| `potencia` | oro, **solo Capstone** | camión y día | `unidad` + `dia` | Potencia sostenida del motor |
| `escape` | oro, **solo Capstone** | camión y cilindro | `unidad` + `cilindro` | Escape por cilindro |
| `verificacion` | oro, desde que existe la etapa | camión e hipótesis | `unidad` + `hipotesis` | Posibles causas (Evidencia por unidad) |
| `tramos` | **plata** | tramo de 100 m de una secuencia | `pasada_id` + `tramo` | Mapa: trazado real y pendiente por tramo |
| `calidad` | **plata** | camión y día | `unidad` + `dia` | Calidad de datos (fuera de la página) |

Los paneles propios de un cliente aparecen solo si su tabla existe (no hay configuración por cliente).

Relaciones: `pasadas_eval.unidad → camiones.unidad`; `pasadas_eval.rampa_id → rampas.rampa_id`
(estable entre semanas; `S…` subida, `B…` bajada); `pasadas_eval.modelo → curvas.modelo` con
`tipo == "propulsión"`. `camion_dia` no trae la semana: se agrega desde el nombre de la carpeta, y si
un día aparece en dos semanas se queda la más nueva.

### Posibles causas (`verificacion`)

La escribe la etapa `verificacion/` de OP-PE, reglas `0.3-motor`. Causas, reglas, veredictos y columnas:
[causas_motor.md](causas_motor.md), copia de `OP-PE/docs/causas_motor_evaluadas.md`. Trae un veredicto por
camión e hipótesis: Confirmada, Apoyada, Hallazgo en aceite, Parcial, Descartada o Sin datos, más la fila
"Sin causa mecánica" en los camiones que rinden bajo sin una causa del motor que lo explique. Una semana
procesada antes de la etapa no la tiene, y la tarjeta lo dice.

El dashboard no recalcula nada; solo elige qué mostrar (`unit_causes`):

- La tabla lista Confirmada, Apoyada, Sin causa mecánica y Hallazgo en aceite, de la más fuerte a la más débil.
  Parcial, Descartada y Sin datos solo se cuentan bajo la tabla.
- Sobre la tabla va una fila con los camiones de la semana que tienen alguna causa posible, teñidos
  por su veredicto más fuerte. Un clic abre la evidencia de ese camión.

Al pinchar una fila, la tarjeta se gira y muestra la evidencia de esa causa
(`src/data/operation_performance_evidence.py`). La evidencia también la publica OP-PE en gold, junto a
los veredictos (`verificacion/evidencia.py`; columnas en el anexo A.6 de [causas_motor.md](causas_motor.md)). El
dashboard no recalcula nada: dibuja las mismas series con que se decidió el veredicto.

Se publica aparte, y no se calcula desde la telemetría que ya tiene el dashboard, por tres razones:

- Los umbrales de rendimiento (p10/p90 de la flota y 3 % de su mediana, en una condición de operación)
  no son los límites de alerta de telemetría.
- Las condiciones y las señales derivadas viven en un solo lugar, OP-PE.
- Cada fila dice de qué archivo salió.

| Tabla (oro, por semana) | Grano | Lo que dibuja |
|---|---|---|
| `verificacion_senales` | unidad × hipótesis × señal | Título de cada fila: percentil y r con el IV. La mediana de la semana (`valor_unidad`) y el umbral que la decide (`umbral_pct`, `umbral_desvio`), con su `grupo` y `condicion` |
| `evidencia_senales` | unidad × señal × día de la ventana | La serie diaria de la unidad (`valor`, `n`, `cuenta`), la banda `flota_p10`…`flota_p90` del resto de su flota (`flota_n` camiones) y el archivo de origen (`fuente`). `referencia` viene siempre nula: era la línea del payload, que ya no se evalúa. El IV diario viaja como una señal más (`senal == "iv_rel_p50"`; `n` = subidas) |
| `verificacion_aceite` | unidad × hipótesis × elemento | Percentil, mediana de la flota y límites que cuentan |
| `evidencia_aceite` | unidad × elemento × muestra | Valor de cada muestra, el límite superado (`nivel_limite`, `valor_limite`, `sentido`) y si cuenta para la semana (`cuenta`: Condenatorio o Crítico, en el sentido de la causa, dentro de los 60 días) |
| `escape` | unidad × cilindro | Termocuplas (ya existía) |
| `verificacion_fuentes.json` | semana | Versión de las reglas, ventanas, condiciones de cada grupo y la lista de archivos leídos, con tamaño y fecha. El respaldo la copia en `manifest.json`, sección `verificacion` |

Lectura:

- `evidencia_senales` y `evidencia_aceite` vienen ordenadas por unidad, con un *row group* por unidad.
- Un clic lee solo la unidad y las señales de la causa: `pd.read_parquet(..., filters=[("unidad", "==", u), ("senal", "in", [...])])`. Pesa unos 0,2–0,7 MB por semana y responde en menos de 1 s.
- Una semana procesada antes de que existiera la evidencia sigue mostrando el veredicto, con un aviso.

Cómo se dibuja:

- La ventana es la semana evaluada y las 3 anteriores, y la semana va sombreada.
- Sobre la semana se dibujan:
  - la mediana semanal de la unidad;
  - el umbral del veredicto, en rojo discontinuo. Como deben cumplirse el percentil y el 3 %, el umbral es la línea más exigente: la menor si la anomalía es baja y la mayor si es alta.
  - en las señales comparadas con su propia historia (`verificacion_senales.referencia = propia`, reglas `0.3-motor`): su nivel de los 3 meses previos (`valor_base`), punteado; el umbral es esa base ∓ el cambio mínimo, y el título dice "cambió / estable contra su propia historia" en vez de la posición en la flota.
- Los días que no cuentan van con punto hueco (en el IV, los días con menos de 5 subidas).
- La banda de la flota solo existe los días con al menos 3 camiones más.
- En aceite:
  - las muestras que cuentan van en rojo y las fuera de límite que no cuentan, en ámbar;
  - van sombreados los 60 días previos a la semana.
- Los textos son para el usuario, que no tiene acceso a la data:
  - nada de nombres de archivos, columnas ni versiones de reglas;
  - el percentil se dice en palabras: "entre los más bajos de su flota" (p ≤ 10), "entre los más altos" (p ≥ 90) o "dentro de lo habitual";
  - la correlación con el IV también: "empeora en los días lentos" si r ≥ 0,3 con al menos 8 días, y si no, "no sigue a los días lentos";
  - la condición de medición va en una frase según `grupo`, por ejemplo "Medido con el camión cargado y acelerando a fondo".
- `condicion`, `fuente` y la versión de las reglas se quedan en los datos (`CauseEvidence.sources`, `rules_version`) para trazabilidad, pero no se muestran.

Consistencia:

- OP-PE la comprueba al generar. Las 12 semanas actuales (CDA S25–S29, Capstone S43–S49; reglas `0.3-motor`, 16-12-2026) cuadran:
  - mediana semanal de la evidencia = `valor_unidad` en 4.261 de 4.261 valores;
  - suma de `cuenta` = `n_fuera_limite` en 2.578 de 2.578.
- En el dashboard, `test_real_evidence_matches_the_verdict_and_draws` repite la primera comprobación con la data local y arma la vista de cada causa.

### Causas operacionales (`gps_analytics/causas_unidad`)

En **Evidencia por unidad > Posibles causas** hay dos tablas:

1. **Causas mecánicas (OP-PE):** la de `verificacion`, sin cambios.
2. **Causas operacionales (GPS Analytics):** las cinco causas del checklist operacional (`GPS-Analytics/docs/checklist_performance_operacional.md`, paso 2), una fila cada una, en este orden:

| # | Causa | Criterio de GPS Analytics | Siguiente paso (Sí o Revisar) | Cómo se confirma |
|---|---|---|---|---|
| 1 | Le tocan los tramos más difíciles | `tramos_dificiles` | Revisar la asignación de ruta | Comparando las rutas asignadas |
| 2 | El camino está malo en un sector | `sector_lento` | Inspeccionar el sector | Inspección en terreno o bitácora de caminos |
| 3 | Pierde tiempo detenido | `detenciones` | Revisar despacho y colas | Eventos de despacho |
| 4 | Va sobrecargado | `carga` | Revisar el carguío | Payload por ciclo |
| 5 | Forma de manejar | `conduccion` | Conversar con Operaciones | Operador y turno |

La segunda tabla aparece solo si GPS Analytics publicó las causas de la semana, y eso pasa solo en las semanas comparables (Capstone S44–S48, CDA S25–S28). Si no las publicó, la tarjeta queda como antes, solo con la tabla mecánica y sin títulos.

**Origen.** Las tablas están en S3, en `MultiTechnique Alerts/operation-performance/<cliente>/gps_analytics/WeekNNYearYYYY/`, con el `manifest.json` de cada carpeta. Las publica `scripts/publicar_s3.py --tablas operacional` de GPS-Analytics. Se leen tres:
- `causas_unidad.parquet`: unidad × criterio. Columnas `estado`, `rampas_evaluadas`, `rampas_si`, `subidas_evaluadas`, `subidas_si`, `fraccion_si` y `rampas_si_ids`.
- `causas_rampa.parquet`: unidad × rampa × criterio. Columnas `estado`, `iv_p50`, `iv_pares_p50` y `pasadas`; en las rampas donde la unidad es caso de IV bajo, además `metrica`, `valor`, `valor_pares` y `detalle`.
- `modos_unidad.parquet`: solo para respaldar las detenciones, con los minutos en espera y en otras detenciones y los minutos sobre la flota.

**Veredicto** (`op.operational_verdict`): sale del estado del criterio en GPS Analytics, que pondera las rampas comparables de la unidad por subidas.

| Estado en GPS Analytics | Veredicto |
|---|---|
| Sí: rampas con ≥ 50 % de sus subidas | **Sí** |
| Parcial: en menos rampas | **Revisar en terreno** |
| No descartable: la carga sin pesaje, en Capstone | **Revisar en terreno** |
| No | **No** |
| Sin datos, o sin fila | **Sin datos** |

«Sí» quiere decir que hay que ir a mirar, como en el checklist: la causa se confirma en terreno o con despacho.

**Columnas de respaldo:** reemplazan a Telemetría y Aceite.

| Columna | Qué muestra |
|---|---|
| Causa | Número, nombre y la pregunta simple del checklist. |
| Dónde se cumple | En cuántas de sus rampas comparables se cumple, qué % de sus subidas suman esas rampas y cuáles son. |
| La unidad frente a sus pares | Hasta 2 rampas. Primero las rampas con caso de IV bajo, donde va la métrica de la causa con el valor de la unidad frente al de sus pares y el detalle. Después, si faltan, las rampas donde la causa se cumple, con el IV de la unidad frente al de sus pares. En «Pierde tiempo detenido» se agregan los minutos de espera y de otras detenciones de la semana. |
| Siguiente paso | Con Sí o Revisar: la acción del checklist (paso 3) y qué dato la confirma. Si no, «Nada por ahora». |
| Desde | Con Sí o Revisar: la primera semana de la racha seguida de semanas con Sí o Revisar (`op.operational_since`). |

Las filas operacionales no giran la tarjeta.

### Vistas de GPS Analytics (`gps_analytics/periodo`)

Cubren **todas las semanas comparables** (`vistas.json → semanas`; Capstone S44–S48, CDA S25–S28) y **no cambian con el
filtro de semana**: cada tarjeta dice qué semanas usa. El método es de GPS Analytics (`docs/handoff_dashboard.md`, §9); aquí
solo se lee, filtra y resume, con las mismas reglas que su tablero local. Las escribe `scripts/exportar_dashboard.py` y las
publica `scripts/publicar_s3.py --tablas todo` de GPS-Analytics.

| Tabla | Una fila por | Dónde se usa |
|---|---|---|
| `vista_camion` | camión | Flota: columna "Todo el período" (confirmado / a confirmar) y nota de la tarjeta |
| `mapa_tramos`, `areas` | tramo visible; área de carga o descarga | Caminos > Zonas; fondo de la ficha GPS y de Recorridos |
| `sectores` | sector lento de 200 m | Caminos > Zonas: cartera, polígono y horas por semana (`serie_semanas`, `serie_horas`) |
| `zonas` | zona de detención | Caminos > Zonas: capa opcional; solo zonas con 3 camiones o más |
| `pendiente_velocidad` | celda de 50 m × rumbo × camión (o `todos`) × estado | Caminos > Pendiente y velocidad. Se lee solo al abrir esa vista |
| `viajes` | viaje pesado | Carga por viaje (CDA); solo `pesaje_valido` |
| `consumo_camion` | camión | Consumo: L/h, L/km, L/ciclo y L/t, y su diferencia con la mediana del modelo (`*_rel`) |
| `tendencias` | camión × día × señal | Patinaje y frenos (CDA) |
| `ficha_camion`, `lento_camion` | camión; camión × enlace lento | Evidencia por unidad > Ficha GPS |
| `tasa_base`, `sensibilidad`, `solidez.json` | criterio; variante de una regla | Supuestos y calidad |
| `vistas.json` | — | Semanas, carga nominal por modelo y km de un día operativo |

- **Falta la tabla ≠ tabla sin filas.** Si el archivo no existe, la tarjeta dice que aún no está publicado. Si existe y no
  tiene filas, el cliente no mide esa señal, y la página lo dice (Capstone: sin pesaje, patinaje ni temperatura de frenos).
- **Regla 10/10/20**: cumple si la media no pasa del objetivo, a lo más el 10 % de los viajes supera el 110 % y ninguno
  supera el 120 %. El objetivo parte en la carga nominal de la ficha (177 t en CDA), se edita en pantalla y todo se recalcula.
- **Lo que se destaca en Caminos, Carga y ficha GPS** (cortes de color provisorios, por validar con Operaciones):
  - *Zonas*: el sector con más `horas_perdidas_semana` (no es siempre el #1: la cartera ordena por prioridad), el total de
    todos, los persistentes y la zona con más `horas_espera`. El mapa numera los 5 que más tiempo quitan. La columna Terreno
    aparece cuando algún sector deja de estar «pendiente».
  - *Pendiente y velocidad*: cada clase frente a la más rápida, con las medianas ponderadas de las celdas visibles.
  - *Carga*: la tabla va del camión con más viajes sobre 110 % al que menos; solo se colorea lo que pasa un límite.
  - *Ficha GPS*: enlaces lentos frente a la proporción de su modelo (naranja desde 10 puntos más), su enlace más lento (cortes
    85 y 90 %, los del mapa), la detención que más supera a su modelo y el consumo, en naranja solo si pasa lo esperable por azar.
- **Celdas visibles**: pendiente dentro del rango elegido (−15 a 15 %) y al menos 3 secciones de 100 m. Una celda sin
  pendiente válida se ve solo al colorear por velocidad o giro. Las velocidades por clase son medianas ponderadas por secciones.
- **Consumo**: tarjetas con los 3 camiones que más gastan, ranking y tabla en el mismo orden, según la medida elegida (L/h,
  L/km, L/ciclo o L/t). Se compara con la mediana del modelo (`*_rel`, redondeado a 1 %): rojo desde +8 %, naranjo desde +5 %,
  amarillo desde +2 %, celeste desde −2 % y azul desde −5 % (cortes provisionales). Los litros de más son
  `litros × (1 − 1 / rel)`, solo para L/h y L/km: por ciclo o tonelada la diferencia depende del largo de las rutas.
- **Desvío diario**: en patinaje, veces la flota; en temperatura de frenos, °C sobre la flota; en asimetría, los °C entre
  izquierda y derecha. `alto` y `tope` ya vienen calculados.
  Estado del camión en cada señal: **con días marcados** (3 días `alto` o más), **días aislados** (1 o 2), **sobre la flota** (la mitad
  de sus días o más sobre lo habitual: patinaje ≥ 1,25 veces, temperatura ≥ 5 °C, asimetría ≥ 6 °C) o **normal**; cortes
  provisionales. El mapa y la tabla van del que más se aparta al que menos. En la serie, los días con menos de 30 secciones
  quedan fuera de la línea.
- **L/km puede diferir** del scatter de Flota: `combustible/` es semanal y descarta más días dudosos. La página lo dice.
- **Umbrales provisionales**, por validar con Operaciones: índice de velocidad 0,95; 5 subidas; sector lento al 80 % con 3
  camiones; carga objetivo de ficha. Así se presentan en Supuestos y calidad.
- **Fuera de la página**: el ranking de causas, la red completa y los enlaces sin simplificar del tablero local.

**Rutas** (`operation_performance_hauls.py`) tampoco pide tablas nuevas. Arma los viajes de la semana con `detenciones` (dónde y
cuándo cargó o descargó cada camión), `periodo/areas` (qué lugar es) y `tramos` de plata (`t0`, `dist_m`, `lat`, `lon`: distancia y trazado):
- **Viaje**: del fin de una carga al inicio de la descarga siguiente (ida, cargado), o de una descarga a la carga siguiente (regreso,
  vacío). Varias cargas o descargas seguidas cuentan como una. Quedan fuera los de menos de 0,3 km, los de más de 120 min (la señal se
  cortó: Capstone no trae datos después de las 09:30) y los que salen y llegan a la misma área.
- **Ruta**: los viajes con la misma área de origen y destino, sin importar el camino. Áreas: C1, C2… (carga) y D1, D2… (descarga), por horas
  de uso; no son nombres de la faena. Como salen de las semanas comparables, en otra semana hay más viajes a «Otro lugar» (Capstone S43: 51 %
  de las descargas).
- **Tiempo frente a los demás**: minutos del camión contra la mediana de los otros en la misma ruta (5 viajes propios, 3 camiones con 5);
  el del camión se pondera por sus viajes y pide 10 comparados. Incluye las esperas del camino. Colores de consumo (5 % y 7,5 %),
  provisorios. No separa modelos: con varias flotas, filtrar una.

**Recorridos** no usa tablas del período para el movimiento: lee `senales`, `pasadas` y `detenciones` de la ventana pedida
(hasta 8 camiones), en hora local de faena. Al abrir la pestaña consulta sola: último día de la semana en que, de 04:00 a
06:00, hay señal de al menos la mitad de los camiones del día con más camiones; hasta 8, primero la unidad de la página y luego
los de más señales. **Detenido sin cargar ni descargar** suma espera, otras detenciones y detenido (< 2 km/h) sin clasificar,
como parte del tiempo con señal; ordena la tabla. Un camión con señal en menos de un cuarto de la ventana va al final y no se
compara. El tono de las celdas compara a los camiones elegidos: no es un umbral. El color de cada viaje usa las bandas de Carga
con la carga nominal de ficha.

## Reglas que aplica el dashboard

- **Subida cargada a fondo** (población con la que se decide cada camión):
  `sentido == "subida"`, `capacidad == True`, `estado == "cargado"`.
- **Decisión** (`camiones.decision`, ya viene calculada), por la mediana del IV relativo:
  Conforme ≥ 1,00 · Seguimiento 0,97–1,00 · Revisar < 0,97 · Sin datos suficientes con menos de
  10 subidas a fondo. El pipeline escribe la mejor decisión como "Fondo de mina"; `load_week` la
  renombra a **Conforme** al leer, así que todo el dashboard usa un solo nombre. Colores: escala única de severidad (`shared/severity.py`: bajo / atención / alto,
  neutro para Sin datos).
- **KPIs**, en este orden: minutos perdidos, índice de velocidad de la flota, horas de motor a carga
  alta, distancia subida cargado. Cada uno se compara con el promedio de hasta 4 semanas completas
  anteriores (misma flota, `kpi_baseline`); el chip (y el ícono) toman el color de ese cambio: verde =
  mejor, ámbar = peor, rojo = bastante peor, gris = parecido ("▲ 12 % vs S43–S46"). El número del IV
  de la flota toma además el color de su rango (bajo 0,97 rojo, bajo 1,00 ámbar, si no verde).
  Minutos y horas se comparan como **fracción del tiempo** (de subida a fondo; en rampa), porque crecen
  con cuánto operó la flota; el IV en % (±1 % parecido, −3 % rojo); minutos: ±5 %
  parecido, +20 % rojo; horas: ±5 %, +15 %. La distancia es volumen, no desempeño: muestra su cambio
  sin color. (No hay payload en Capstone, así que se ligan a distancia, viajes y tiempo):
  - *Minutos perdidos*: suma de `camiones.min_perdidos_flota`; leyenda = % del tiempo (`dur_s`) de las
    subidas cargadas a fondo.
  - *Horas de motor a carga alta*: suma de `dur_s` de las pasadas en rampa con
    `carga_motor_pct_media` ≥ 90 %; leyenda = % del tiempo en rampa, viajes y la unidad con más horas.
    **Viaje** = par distinto (`unidad`, `viaje`) con al menos una subida cargada
    (`sentido == "subida"`, `estado == "cargado"`, a fondo o no). La *pérdida por viaje*
    (min perdidos × 60 / viajes) queda en la tabla y en la ficha de la unidad.
  - *Índice de velocidad de la flota*: IV de la población base ponderado por `dist_m` (la mediana simple va en la leyenda).
  - *Distancia subida cargado*: suma de `dist_m` de las subidas cargadas; leyenda = horas y, con payload
    medido (CDA), kt movidas = suma por viaje de la mediana de `payload_t_media` de sus pasadas cargadas.
- **Semana incompleta** (`week_coverage`, por los días de `camion_dia`): la que termina antes del domingo. La página abre en la
  última que llega al domingo (`default_week`), el selector dice «n de 7 días» y un aviso indica hasta qué fecha hay datos. Lo que
  se acumula con los días (`VOLUME_KEYS`: distancia, viajes, horas y subidas) se compara con el mismo tramo de las semanas
  anteriores, desde el lunes hasta la hora de la última pasada (`t0`). Una semana incompleta no sirve de referencia, salvo que no haya otra.
- **Evidencia de las causas**: `telemetria` y `aceite` vienen con punto decimal y «(p0)»; `plain_evidence` los muestra con los
  decimales del idioma y como «percentil 0, de los más bajos» (hasta 10) o «de los más altos» (desde 90).
- **Ficha de la unidad**: cada cifra (`unit_figures`) se compara con el promedio de la misma unidad en
  hasta 4 semanas anteriores en que tuvo datos (`unit_baseline`), con un chip en la escala de severidad.
  Con juicio: IV relativo e IV contra la curva (mayor es mejor; ±0,01 parecido, −0,03 rojo), minutos
  perdidos (como fracción de su tiempo subiendo a fondo) y pérdida por viaje (menor es mejor; ±5 %
  parecido, +20 % rojo). Sin juicio (solo la flecha y el cambio): subidas, viajes, horas y carga de
  motor (en puntos), porque dicen cuánto operó, no cómo rindió. **Dos colores distintos**: el
  **número** toma el color de su propio rango (`kpi_level`): un IV (relativo, contra la curva o el de
  la flota) bajo 0,97 rojo, entre 0,97 y 1,00 ámbar, desde 1,00 verde; la pérdida por viaje y la
  fracción de tiempo perdida contra la mediana de su flota (≥ 1,2× ámbar, ≥ 1,5× rojo, ≤ 1× verde);
  las cifras de volumen no tienen rango. El **chip** toma solo el color de su cambio contra las semanas
  anteriores. Los IV muestran su cambio en % con un decimal (±1 % parecido, −3 % rojo); un cambio que
  redondea a 0 se muestra "0 %" (sin flecha). Sin semanas anteriores no hay chip, pero el número mantiene su color.
- **Por unidad** (`unit_operation`, tabla de fondo de mina y ficha): viajes, km y horas subiendo
  cargado, carga de motor mediana en la población base (`carga_motor_pct_media`) y pérdida por viaje
  (s). Carga alta con IV bajo apunta al motor/propulsión; carga baja con IV bajo, a operación o derrateo.
- **Qué revisar primero** (`operation_performance_priority.py`). Junta por camión las señales que ya muestran las
  otras pestañas, en cinco áreas; no lee archivos ni crea datos. Las señales de un área cuentan una vez:

  | Área | Señal | De dónde sale |
  |---|---|---|
  | Velocidad | decisión Revisar; bajo sus pares en todo el período (confirmado, o por confirmar); lento en su red ≥ 10 puntos más que su modelo | semana; `vista_camion`; `ficha_camion` |
  | Motor | causa Confirmada o Apoyada; hallazgo en aceite (preventiva) | `verificacion` de la semana |
  | Consumo | L/km ≥ +5 % sobre la mediana de su modelo | `consumo_camion` |
  | Carga | ≥ 20 % de sus viajes sobre 110 % de la carga de ficha (el doble de lo que admite 10/10/20) | `viajes` |
  | Patinaje y frenos | estado "marcado" (3 días marcados o más) | `tendencias` |

  Orden: más áreas; luego más áreas con una señal fuerte (no "por confirmar" ni preventiva); luego menor IV
  relativo. Un área sin datos del cliente no se muestra (Capstone: Carga ni Patinaje y frenos). Solo la decisión y
  el motor siguen la semana elegida; el resto es del período. **Umbrales y orden provisorios, por validar con
  Operaciones**: dice dónde mirar, no prueba una falla. La carga usa el objetivo de ficha, no el que se escriba en Carga.
- **Estrés operacional** (`unit_stress`: scatter y tabla de la pestaña Flota; las figuras de
  desempeño según la carga y de ranking de una variable quedan fuera de la página). Por unidad, solo las
  señales que el cliente tiene: viajes, km en rampa (toda pasada), carga (payload medio por viaje en
  CDA; **`masa_aparente_t`** mediana de las subidas cargadas en Capstone, una estimación del pipeline
  desde potencia, pendiente y velocidad), horas de motor ≥ 90 %, carga de motor en subida y rpm (y
  potencia en Capstone) ponderadas por tiempo, **carga de motor cargado** (`carga_motor_cargado`:
  `carga_motor_pct_media` de las subidas cargadas, a fondo o no, ponderada por tiempo; en la 830-E5 de
  Capstone "a fondo" se define con esa misma carga, por eso conviene leerla por flota), litros por km
  subido cargado y pendiente mediana de sus rutas. *Índice de estrés* = promedio de cada valor / mediana
  de su flota (sin `carga_motor_cargado`, que repite la carga de motor).
- **Ventana de la tarjeta Flota** (`fleet_window`, `FLEET_WINDOW_WEEKS`): en Capstone el scatter y la
  tabla leen **2 semanas** (la elegida y la anterior; las unidades de la elegida). Con las subidas
  cargadas a fondo de ambas se recalculan IV e IV relativo (medianas), subidas, minutos perdidos (suma) y
  la decisión con los cortes del pipeline (`decision_of`); los ids de viaje se hacen únicos por semana.
  Los indicadores, el mapa, las rampas y la evidencia por unidad siguen siendo de la semana elegida, así
  que la decisión de la tarjeta puede diferir de la de `camiones` de esa semana. CDA: 1 semana. "Desempeño según la carga"
  corta las subidas cargadas en 6 grupos de igual tamaño (cuantiles de la flota; una por valor si hay
  ≤ 6 valores distintos) y compara la mediana de la unidad (≥ 3 subidas en el grupo) con la de la flota.
- **Combustible del scatter** (`fuel_per_km`): `litros` / `km_con_dato` de
  `gps_analytics/combustible/WeekNNYearYYYY.parquet`, sumando las semanas de la tarjeta antes de dividir.
  Es todo el recorrido (cargado y vacío), no el `combustible_l_km` de `unit_stress`, que es solo subida
  cargada. Con menos de 2 días buenos (`MIN_FUEL_DAYS`) la unidad queda fuera y la nota la nombra. Lo
  publica `scripts/publicar_s3.py --tablas combustible` de GPS-Analytics.
- **Alertas del scatter** (`fleet_alert_counts`): alertas de la unidad en los 14 días que terminan el
  domingo de la semana elegida (hora de Chile). `alert_state`: 0–1 normal, 2–5 algunas, más de 5 anormal;
  radio 1×, 1,5× y 2×. El color sigue siendo el IV. Una unidad cuyas alertas el usuario no puede ver
  (`config/unit_filter.yaml`) va sin relleno, nunca como 0 alertas; un cliente sin alertas, todas del mismo
  tamaño y con aviso. Lee `alerts/golden/<cliente>/<lunes>/file.parquet`. Si las alertas terminan antes de los 14 días, mismo
  tamaño y aviso; si terminan dentro de ellos, se cuentan las que hay y la nota dice hasta cuándo (`alerts_until`).
- **Semanas anteriores**: `camion_dia` de cada semana completa hasta la elegida. Línea de la unidad =
  media móvil de 3 días calendario de su `iv_rel_p50` diario, cada día ponderado por sus `pasadas`;
  línea de la flota = media móvil de 3 días de la mediana diaria de su flota. Los ejes marcan cada
  semana; la leyenda cuenta las decisiones semanales (`camiones`).
- **IV por tramo** (mapa de la unidad): velocidad del tramo / velocidad que da la curva de propulsión
  del modelo para la fuerza `gvw_t × (pend_pct del tramo + RR) / 100`, con RR = `tr_pct − pend_pct` de
  la pasada (1,5 %). La velocidad esperada es la mayor velocidad a la que la curva aún entrega esa
  fuerza, interpolada (reproduce `v_esp_kmh` del pipeline con error < 0,5 %). Por tramo, mediana de
  las subidas de la unidad (≥ 3); también la carga de motor, rpm y potencia (Capstone) del tramo.
- **Rampas de la unidad**: sus rampas con ≥ 3 subidas cargadas a fondo y trazado en el mapa, por
  pendiente mediana de la flota descendente; cada una con su color de exigencia, largo, IV de la
  unidad, IV relativo y la marca "pierde" con IV relativo < 0,97.
- **Rampa principal**: el `rampa_id` con más subidas cargadas a fondo (selector con todas las rampas de subida).
- **Causa probable**: pasadas con `bajo_flota == True` y `causa` no nula, contadas por camión y causa.
  Las causas que no apuntan al motor ("Sin causa…", "Fuera del motor…") van en gris.
- **Escape**: las celdas con `sensor_sospechoso` (> ±150 °C) quedan fuera de la escala (±60 °C) y se
  marcan con ×; camiones ordenados por su mayor desvío sin contar sospechosos.
- **Dispersión** (curva, retardo): muestra aleatoria fija de 4.000 pasadas como máximo.
- **Orden de las unidades** en los selectores y en las cajas por rampa: letras y luego el número de
  menor a mayor (`CA-9` antes que `CA-30`; `11` antes que `101`).
- **Unidad en análisis**: abre en la peor unidad en Revisar (o la de menor IV relativo firme). La rampa
  inicial es la rampa donde esa unidad pierde más (mediana de su IV relativo, con ≥ 3 subidas).
- **Mapa**: las 30 rampas de subida con más subidas cargadas a fondo. Sus tramos de 100 m
  (`tramos.pasada_id` → `pasadas_eval`) se alinean por posición dentro de la subida (`k` = 0 los
  primeros 100 m); cada punto es la mediana de posición, pendiente y velocidad de las subidas que
  pasaron por ahí (≥ 3 y ≥ 20 % de las de la rampa). Mapa de la flota: banda bajo el trazado por
  pendiente media de cada par de tramos consecutivos (< 6 %, 6–8 %, 8–10 %, ≥ 10 %; más ancha y oscura
  = más exigente) y, encima, el trazado coloreado por la mediana del IV contra la curva en la rampa
  (también en la etiqueta: `S1F8C8 · 0,98`); la leyenda nombra las 3 rampas de mayor pendiente
  mediana. Mapa de la unidad: cada rampa con el color y ancho de su banda de exigencia (pendiente
  mediana) y, encima, los tramos de la unidad coloreados por su IV por tramo (rojo < 1 < azul) o por
  carga de motor / rpm / potencia; con una rampa elegida solo esa lleva datos y la vista se ajusta a
  ella. Sin tramos suficientes muestra un mensaje, nunca otro color. Mapa base satelital de Esri World Imagery (o calles de OpenStreetMap); ambos requieren internet.
  Las etiquetas de rampa llevan un marcador transparente: un trazo `Scattermap` solo de texto hace que
  MapLibre rechace la capa (`text-offset` NaN) y el mapa deja de responder a los selectores.

Glosario: **IV** (*índice de velocidad* en pantalla) = v real / v esperada por la curva (1 = rinde lo que dice la curva). **IV relativo** =
IV / mediana de la flota en la misma rampa (es el que decide). **HP en pendiente** = peso bruto (kg) ×
(pendiente + RR) × v (km/h) / 273,75, con RR = 1,5 %.

## Código

| Archivo | Qué hace |
|---|---|
| `src/data/operation_performance.py` | Semanas, lectura cacheada, filtro de flota, historia y reglas (sin Dash) |
| `dashboard/components/operation_performance_charts.py` | Una figura por panel |
| `dashboard/components/operation_performance_views.py` | Tarjetas de panel, KPIs, tabla de decisión, estados vacíos |
| `dashboard/tabs/tab_operation_performance.py` | Layout de la página |
| `dashboard/callbacks/operation_performance_callbacks.py` | Callbacks |
| `src/data/operation_performance_gps.py`, `operation_performance_routes.py` | Tablas del período de GPS Analytics y sus reglas; consulta de Recorridos |
| `dashboard/components/operation_performance_gps.py`, `_load.py`, `_routes.py` | Figuras y tablas de Caminos, ficha GPS y supuestos; de Carga; de Recorridos |
| `dashboard/tabs/tab_operation_performance_gps.py`, `dashboard/callbacks/operation_performance_gps_callbacks.py` | Layout y callbacks de esas pestañas; se llenan al abrirlas |
| `src/data/operation_performance_priority.py`, `dashboard/components/operation_performance_priority.py` | Qué revisar primero: reglas y tarjeta (`tests/test_operation_performance_priority.py`) |
| `src/data/operation_performance_hauls.py`, `dashboard/components/operation_performance_hauls.py` | Rutas: viajes, resúmenes, mapa y tablas (`tests/test_operation_performance_hauls.py`) |
| `tests/test_operation_performance_gps.py`, `tests/test_operation_performance_routes.py` | Pruebas de esas vistas |
| `tests/test_operation_performance.py` | Reglas, figuras, layout, callbacks y registro |

Acceso por cliente: `config/client_services.json` (habilitado para CDA y CAPSTONE). Fuentes del
popover: `op_pe_gold` y `op_pe_quality` (`config/service_data_sources.py`, `src/data/catalog.py`).
