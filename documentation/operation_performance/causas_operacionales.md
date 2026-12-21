# Criterios operacionales para el dashboard OP-PE

> **Para qué es este documento.** El módulo Operación y rendimiento del dashboard (`tds_alerts_dashboard`, rama
> `dev`, pestaña *Monitoreo > Operación y rendimiento*) ya decide quién se **revisa** y verifica las **causas
> mecánicas del motor** (`causas_motor.md`, reglas `0.3-motor`). Cuando ninguna causa del motor explica la
> pérdida, la unidad queda en **«Sin causa mecánica»** y el dashboard no dice dónde seguir buscando. Este
> documento define ese paso: los **criterios operacionales** (camino, ruta, carga, conducción, detenciones), en
> qué orden se evalúan, con qué umbrales, de qué datos salen y qué tablas debería publicar OP-PE para que el
> dashboard solo los muestre, igual que con el motor.
>
> **Copia** de `GPS-Analytics/docs/causas_operacionales.md` (21-12-2026), que es el original. Si cambia allá, se
> copia de nuevo acá; no se edita esta copia. Es una **propuesta**: el dashboard todavía no muestra estos
> criterios, y la etapa de OP-PE que los publicaría (sección 7) no existe aún. Los criterios y umbrales son los
> del diagnóstico de GPS Analytics (`gps_analytics/diagnostico_iv.py`, regla `IV_BAJO = 0,95` acordada el
> 17-12-2026); las diferencias con OP-PE están en la sección 6.

---

## 1. Por qué hace falta

En la data local, en las semanas que ya tienen verificación del motor:

| Cliente | Camión-semanas en **Revisar** | El motor explica (Confirmada o Apoyada) | **Sin causa mecánica** |
|---|---:|---:|---:|
| Capstone (830E) | 46 | 1 | **45** |
| CDA (789C) | 8 | 7 | 1 |

En CDA el motor explica casi todo: el caso típico es la unidad 11 (turbo). En Capstone casi nunca lo hace. Por eso la mayoría de las unidades que el dashboard marca para revisar no tiene hoy una explicación en pantalla, y ahí entran los criterios operacionales.

## 2. El flujo completo

```mermaid
flowchart TD
  A["Unidad × semana<br/>subidas cargadas a fondo"] --> B{"≥ 10 subidas a fondo?"}
  B -- no --> SD["Sin datos suficientes"]
  B -- sí --> C{"IV relativo (mediana)<br/>vs su flota en la misma rampa"}
  C -- "≥ 1,00" --> CF["Conforme"]
  C -- "0,97 – 1,00" --> SG["Seguimiento"]
  C -- "< 0,97" --> RV["Revisar"]
  RV --> M{"1 · Motor (verificación 0.3-motor)<br/>¿alguna causa Confirmada o Apoyada?"}
  M -- sí --> MM["Causa del motor → mantención<br/>(los criterios operacionales se muestran como contexto)"]
  M -- no --> SCM["Sin causa mecánica"]
  SCM --> O["2 · Criterios operacionales de la unidad<br/>contra sus pares, en cada rampa"]
  O --> O1["2.1 Carga (solo con payload medido)"]
  O --> O2["2.2 Conducción"]
  O --> O3["2.3 Tramos difíciles"]
  O1 & O2 & O3 --> V{"¿Algún criterio Sí<br/>y que distinga al camión?"}
  V -- sí --> EX["Explica: causa operacional de la unidad"]
  V -- no --> SC["Sin causa identificada<br/>(motor ni operación) → propulsión / terreno"]
  EX & SC --> P["4 · Persistencia: ¿se repite en las semanas?<br/>confirmado / a confirmar"]

  subgraph R["3 · Contexto de camino (por rampa, no depende de la unidad)"]
    R1["3.1 Ruta lenta para todos<br/>IV de la flota en la rampa < 0,95 vs curva"]
    R2["3.2 Sector lento (cartera P08)<br/>tramo de 200 m lento para ≥ 3 camiones"]
    R3["3.3 Peor que sus pares en ruta lenta"]
  end
  RV -.-> R
  D["5 · Detenciones: productividad del ciclo<br/>(no baja el IV; va aparte)"]
  A -.-> D
```

Hay **tres preguntas distintas**, y el dashboard no debe mezclarlas:

1. **¿La unidad va más lenta que sus pares?** Es la decisión que ya existe (IV relativo, sección 2 de `causas_motor.md`). Si va lenta, el motor y luego los **criterios de la unidad** (sección 3 de este documento) buscan por qué.
2. **¿La rampa es lenta para todos?** Es el **contexto de camino** (sección 4). El IV relativo ya descuenta la rampa: una rampa lenta baja el IV contra la curva de toda la flota, **no** el IV relativo de una unidad. Por eso el contexto de camino **no explica un «Revisar»**. Explica el IV de la flota contra la curva (el KPI «Índice de velocidad de la flota») y la cartera de inspección de caminos.
3. **¿La unidad pierde tiempo detenida?** Es la **productividad del ciclo** (sección 5). Una pasada de OP-PE se corta cuando el camión se detiene, así que las detenciones **no bajan el IV**. Se muestran aparte.

---

## 3. Criterios de la unidad (explican un «Revisar» sin causa mecánica)

Se evalúan **por rampa** (`rampa_id`, estable entre semanas) con las subidas cargadas a fondo de la semana:
`sentido == "subida"`, `capacidad == True`, `estado == "cargado"`. Es la misma población de la decisión.

**Paso 0 · Comparabilidad.** Una rampa se evalúa si la unidad tiene ahí **≥ 5 subidas** y hay **≥ 2 pares**: otros camiones del **mismo modelo**, en la misma rampa y semana, cada uno con **≥ 3 subidas**. Nunca se mezclan 830E-5, 830E-AC y 789C. Con menos datos, el criterio queda **Sin datos** en esa rampa.

La referencia de los pares es la **mediana de las medianas de cada par**: un par con muchas subidas no pesa más que otro.

### 3.1 Carga (sobrecarga)

- **Qué mira.** Si la unidad sube más cargada que sus pares.
- **Dato.** CDA: `pasadas_eval.payload_t_media`, el payload medido. Capstone: **no se evalúa**. La `masa_aparente_t` se estima desde la velocidad, igual que el IV: un camión lento «parece» más pesado y el criterio se probaría a sí mismo. Queda **Sin datos: falta payload medido**.
- **Sí.** La mediana de carga de la unidad supera el **p75 de sus pares** **y** está **≥ 5 % sobre su mediana**. El margen corresponde a la precisión del pesaje a bordo, ±5 %.
- **Constantes.** `CARGA_MARGEN = 0,05`.

### 3.2 Conducción (forma de manejar)

- **Qué mira.** Si la unidad varía más su velocidad a lo largo de la subida que sus pares: acelerar y frenar en vez de mantener.
- **Dato.** `pasadas_eval.v_std_tramos_kmh`, la desviación de la velocidad entre tramos de 100 m de la pasada.
- **Sí.** La mediana de la unidad supera la de sus pares en **≥ 0,5 km/h**, y el intervalo de 90 % de esa diferencia excluye el 0. El intervalo se calcula con un bootstrap que remuestrea días de cada camión.
- **Cuidado.** En la flota, «más variable» acompaña a un IV **mejor**, no peor. Un «Sí» se muestra, pero no se lee como falta.
- **Constantes.** `VARIABILIDAD_KMH = 0,5`, `BOOTSTRAP` (`soporte.py`).

### 3.3 Tramos difíciles

- **Qué mira.** Si la unidad recorrió más tramos exigentes que sus pares, por ejemplo una variante más empinada de la misma rampa, y a igual tipo de tramo va igual de rápido. En ese caso el IV bajo viene del recorrido, no del camión.
- **Dato.** Plata `tramos` (100 m): `pend_pct` y el cambio de rumbo, calculado desde `lat`/`lon`. Un tramo es **duro** si su pendiente es **≥ 10 %** o si es una **curva** (cambio de rumbo **≥ 15°**).
- **Sí.** Se deben cumplir las dos condiciones:
  - el % del tiempo de la unidad en tramos duros supera el **p75 de sus pares + 5 puntos**;
  - la velocidad de la unidad, a igual tipo de tramo, es **≥ 97 %** de la de sus pares.
- **Constantes.** `PEND_DURA = 10`, `CURVA_GRADOS = 15`, `EXPOSICION_PP = 5`, `VEL_REL_NORMAL = 0,97`.

### 3.4 De la rampa a la unidad

Cada criterio da un resultado por rampa. Para la unidad en la semana:

| Resultado por rampa | Veredicto del criterio para la unidad |
|---|---|
| «Sí» en rampas que suman **≥ 50 % de las subidas evaluadas** de la unidad | **Sí** |
| «Sí» en alguna rampa, pero bajo el 50 % | **Parcial** (se muestra, no explica) |
| Evaluado y «No» en todas | **No** |
| Ninguna rampa evaluable (paso 0) o falta el dato | **Sin datos** (con el motivo) |

> El 50 % es una **propuesta** de este documento. GPS Analytics evalúa cada rampa por separado y no agrega a la unidad.

### 3.5 ¿El criterio distingue al camión? (tasa base)

Un criterio que aparece igual de seguido en camiones **sin** IV bajo no explica nada. Por eso a cada criterio se le mide la **tasa base** en el período: con qué frecuencia da «Sí» entre los camiones con IV bajo frente a los demás, **dentro de la misma rampa y semana**.

| Lectura | Cuándo |
|---|---|
| **Distingue al camión** | Aparece **≥ 1,5 veces** más con IV bajo, dentro de la rampa-semana, con **≥ 5** casos en «Sí» |
| **Distingue la ruta** | Aparece más con IV bajo en total, pero no dentro de la misma rampa-semana |
| **No distingue** | Aparece igual con o sin IV bajo |
| **Poca muestra** | Menos de 5 casos en «Sí» |

**Veredicto final de un criterio de la unidad:** es **Explica** si el criterio da **Sí** (3.4) **y** su lectura es «distingue al camión». Si da Sí con otra lectura, queda **Parcial**, igual que en el motor: es real, pero no explica la pérdida.

**Estado actual** (GPS Analytics, Capstone W44–W48 y CDA W25–W28):

| Criterio | Con IV bajo | Sin IV bajo | Cociente dentro de la rampa-semana | Lectura |
|---|---:|---:|---:|---|
| Carga | 0 % | 0 % | — | poca muestra (solo CDA) |
| Conducción | 1 % | 3 % | 0,0 | poca muestra |
| Tramos difíciles | 6 % | 3 % | 0,41 | no distingue |
| Detenciones (sección 5) | 5 % | 3 % | 1,93 | no distingue |

**Hoy ningún criterio de la unidad distingue al camión dentro de su rampa.** En la práctica, una unidad en «Revisar» sin causa mecánica termina casi siempre en **«Sin causa identificada»**. Esa es la lectura correcta con los datos actuales, no una falla del método: lo que queda por revisar es la propulsión o el tren de potencia, que el motor no cubre, y la validación en terreno. El dashboard debe decirlo así y no inventar una causa.

### 3.6 Fila resumen de la unidad

Igual que «Sin causa mecánica» en el motor, se agrega una fila a la unidad en «Revisar»:

| Situación | Fila | Texto |
|---|---|---|
| El motor explica (Confirmada o Apoyada) | (no se agrega) | Los criterios operacionales se muestran como contexto, debajo |
| Algún criterio de la unidad es **Explica** | **Causa operacional** | «La pérdida se explica por <criterio> en <n> de <m> rampas» |
| Ninguno explica | **Sin causa identificada** | «Ni el motor (<k> de 8 causas con datos) ni la operación (<j> de 3 criterios con datos) explican la pérdida. Revisar propulsión y validar en terreno.» Se nombran los criterios «Parcial» |
| Ningún criterio tuvo datos | **Sin datos** | Se indica qué falta, por ejemplo payload en Capstone o pares en la rampa |

Orden en la tarjeta de la unidad: causas del motor Confirmada y Apoyada, Causa operacional, Sin causa mecánica / Sin causa identificada, Parcial (motor y operación), Hallazgo en aceite, Descartada, Sin datos.

---

## 4. Contexto de camino (por rampa; no explica un «Revisar»)

Se calcula por **rampa y semana**, con los camiones de un mismo modelo. Se muestra en el mapa, en la ficha de la rampa y, para una unidad, como contexto de sus rampas.

### 4.1 Ruta lenta para todos

- **Sí.** La **mediana del IV contra la curva** de los pares en la rampa es **< 0,95** (`IV_BAJO`). Todos van bajo la curva en esa rampa: es la condición de la ruta (camino, tráfico) o la curva del modelo, no un camión.
- **Uso.** Explica el **IV de la flota** bajo la curva y los minutos perdidos frente a la curva. Es la parte de la pérdida que no recuperaría ningún camión por sí solo.

### 4.2 Sector lento (cartera de caminos, P08)

- **Qué es.** Un tramo de **200 m** (`sector_uid`, grilla fija del registro de red) donde los camiones van lentos **para su propia ruta**.
- **Sector lento en la semana.** Deben cumplirse cuatro condiciones:
  - la velocidad mediana en el sector está **< 80 %** de la referencia de su ruta, modelo y tipo de tramo (pendiente y curva);
  - **≥ 3 camiones distintos** van lentos ahí;
  - el sector tiene **≥ 5 pasadas**;
  - la ruta tiene **≥ 3 sectores** de referencia.
- **Para una unidad.** La rampa «pasa por un sector lento» si **≥ 10 %** de la distancia de la unidad cae en sectores lentos para los **otros** camiones, sin contarla a ella. Si no, un camión lento haría lento el sector que después lo explica.
- **Cartera.** La cartera junta las semanas comparables. Cada sector queda como **persistente** (lento en ≥ 4 semanas, o en todas si hay hasta 4), **intermitente** (≥ 2 semanas) o **una semana**, y se ordena por horas perdidas por semana. Hoy: **89 sectores, 14 persistentes**; 8,4 h perdidas por semana en total.
- **Lectura actual.** El sector lento **distingue la ruta** (cociente 2,26 en total), **no** al camión dentro de la ruta (0,95). Es una lista de lugares a inspeccionar, no una causa de unidad.
- **Constantes.** `RAZON_LENTA = 0,8`, `MIN_EQUIPOS_COMPARTIDO = 3`, `SECTOR_PASADAS = 5`, `SECTOR_TIEMPO = 0,10`.

### 4.3 Peor que sus pares en ruta lenta

- **Sí.** La ruta es lenta para todos (4.1) **y** además la unidad va **≥ 0,03** bajo sus pares en IV (`MARGEN_MIXTO`).
- **Uso.** Es la frase que une las dos lecturas en la ficha de la unidad: «la rampa es lenta para todos, y además esta unidad va bajo sus pares». Así se evita que el camino tape un problema de la unidad.

---

## 5. Detenciones (productividad del ciclo; aparte del IV)

- **Detención.** Al menos **30 s** a **≤ 2 km/h**, con posición válida. Se descarta la velocidad de relleno, es decir, la que se repite sin GPS nuevo.
- **Clasificación.**
  - La detención más larga entre una pasada vacía y una cargada es **carga**, y entre una cargada y una vacía es **descarga** (confianza alta).
  - Las detenciones se agrupan en zonas de 75 m. Una zona con mayoría de cargas o de descargas le da su tipo a las demás detenciones que ocurren en ella (confianza media). El resto queda como **otra**.
  - **Espera** es la parte de una detención de carga o descarga en que otro camión ya estaba detenido en la misma zona. Es candidata a cola, pero sin datos de despacho no se puede confirmar.
- **Criterio por unidad.** Se marca si el % del tiempo detenido en la semana supera el **p75 de la flota del mismo modelo + 5 puntos** (`DETENCION_PP = 5`).
- **Por qué va aparte.** La pasada de OP-PE termina cuando el camión se detiene, así que detenerse **no baja el IV**. Afecta los ciclos por turno, no la velocidad en la rampa. Se muestra junto al presupuesto de tiempo de la unidad (movimiento, carga, descarga, espera, otras detenciones, sin GPS), no como causa de un «Revisar».
- **Dato.** Sale de plata `senales.parquet`, que el dashboard **no** lee (75–115 MB). Por eso tiene que llegar precalculado (sección 7).

---

## 6. Diferencias con OP-PE que hay que acordar antes de integrar

| # | Tema | OP-PE / dashboard hoy | GPS Analytics | Propuesta |
|---|---|---|---|---|
| 1 | Qué dispara la revisión | IV **relativo** < 0,97, por unidad y semana, con ≥ 10 subidas a fondo | IV **contra la curva** < 0,95, por unidad, ruta y semana, con ≥ 5 subidas | La entrada al flujo es la decisión de OP-PE (IV relativo). El 0,95 contra la curva se usa **solo** para «ruta lenta para todos» (4.1) |
| 2 | Paso del motor | `verificacion.parquet`, reglas `0.3-motor` | `pasadas_eval.causa` (la causa probable antigua) | Usar `verificacion`. La causa probable ya no está en la página |
| 3 | Rampas entre semanas | `rampa_id` estable (grilla de 100 m de inicio y fin) | Rutas reconocidas por sectores en común, porque antes los nombres cambiaban cada semana | Usar el `rampa_id` estable de OP-PE |
| 4 | Ventana de comparación | 1 semana (Capstone: 2 semanas en la tarjeta Flota) | Semanas comparables con la misma ventana horaria. Capstone W43 (24 h) y W49 (1 día), y CDA W29 quedan fuera | Los criterios de la unidad, por semana. La tasa base y la persistencia, sobre semanas comparables |
| 5 | Carga en Capstone | `masa_aparente_t` en la tabla de estrés | No evaluable (circular con el IV) | Mantener «Sin datos» en el criterio de carga. La masa aparente puede seguir en la tabla de estrés como estimación |
| 6 | Persistencia | Decisión semanal | Vista por camión en todas las semanas: «confirmado» si queda en revisar en el total y en las dos mitades del período | Mostrar el estado de persistencia en la ficha (sección 7, `operacion_periodo`) |

---

## 7. Qué debería publicar OP-PE (contrato de datos propuesto)

El dashboard **no recalcula el método**: lee las tablas de oro. Para los criterios operacionales se propone una etapa nueva de OP-PE, `verificacion_operacional/`, con reglas versionadas (`0.1-operacion`). Debe escribir en `gold/WeekNNYearYYYY/`:

| Tabla | Una fila por | Columnas | Dibuja |
|---|---|---|---|
| `operacion.parquet` | unidad × criterio | `semana`, `unidad`, `flota`, `criterio` (`carga`, `conduccion`, `tramos_dificiles`, `resumen`), `seccion`, `veredicto` (Explica, Parcial, No, Sin datos, Causa operacional, Sin causa identificada), `valor_unidad`, `valor_pares`, `umbral`, `rampas_evaluadas`, `rampas_si`, `subidas_si_pct`, `lectura_base`, `nota`, `reglas_version`, `generado` | Tabla «Causas operacionales» de la evidencia por unidad, junto a las del motor |
| `operacion_rampas.parquet` | unidad × rampa × criterio | `rampa_id`, `estado` (Sí, No, Sin datos), `valor_unidad`, `valor_pares`, `subidas`, `pares`, `detalle` | Detalle al hacer clic en un criterio: en qué rampas se cumplió |
| `camino_rampas.parquet` | rampa × flota | `rampa_id`, `flota`, `iv_flota_p50`, `ruta_lenta`, `pct_distancia_sector_lento`, `sectores_lentos`, `min_perdidos_camino` | Color de la rampa en el mapa, ficha de la rampa, contexto de camino en la ficha de la unidad |
| `sectores_lentos.parquet` | sector | `sector_uid`, `lat`, `lon`, `poligono_lats`, `poligono_lons`, `razon_velocidad`, `camiones_lentos`, `pasadas`, `horas_perdidas`, `rampas`, `semanas_lento`, `prioridad`, `confirmacion_terreno` | Polígonos de la cartera de caminos en el mapa y en la tabla de inspección |
| `detenciones_unidad.parquet` | unidad | `pct_detenido`, `horas_detenido`, `horas_carga`, `horas_descarga`, `horas_espera`, `horas_otra`, `marcado` | Presupuesto de tiempo y la marca de detenciones en la ficha |
| `operacion_periodo.parquet` | unidad (todas las semanas comparables) | `dif_contraida`, `semanas_bajo`, `semanas`, `estado` (confirmado, a confirmar) | Persistencia en la ficha |
| `operacion_fuentes.json` | semana | versión de reglas, constantes, semanas comparables, archivos leídos | Trazabilidad (no se muestra) |

Todas se calculan con lo que OP-PE ya tiene: oro `pasadas_eval`, plata `tramos`, `senales` y `pasadas`, y `verificacion`. La tasa base (3.5) y la persistencia (`operacion_periodo`) usan **todas** las semanas comparables. Se recalculan con cada semana nueva, como hoy la tendencia.

### 7.1 Dónde va en la página (propuesta)

- **Flota.** Un chip junto a «Revisar» con la causa: motor, operación o sin causa identificada. Mismo tono de severidad.
- **Evidencia por unidad.** Debajo de «Posibles causas» (motor), una tabla **«Causas operacionales»** con el mismo formato:
  - veredicto teñido;
  - al hacer clic se gira y muestra la unidad frente a sus pares en cada rampa (`operacion_rampas`).
  - Debajo, el **contexto de camino** de sus rampas: «2 de sus 4 rampas son lentas para toda la flota; pasa 18 % de su distancia por sectores lentos».
- **Mapa de exigencia y desempeño.** Capa con los polígonos de `sectores_lentos`, coloreados por semanas lento y con borde grueso los persistentes, como en el prototipo de GPS Analytics.
- **Textos para el usuario.** Sin nombres de columnas ni de reglas, igual que en el motor. Por ejemplo: «sube 8 % más cargado que sus pares», «varía más su velocidad que sus pares (esto en la flota no empeora el IV)», «recorre más pendiente fuerte que sus pares y a igual tramo va igual de rápido».

---

## 8. Checklist para validar con Operaciones

- [ ] ¿La entrada al flujo es la decisión de OP-PE (IV relativo < 0,97) y el 0,95 contra la curva solo marca rutas lentas? (6.1)
- [ ] ¿El 50 % de las subidas para pasar de la rampa a la unidad es razonable? (3.4)
- [ ] ¿Se acepta que la carga en Capstone quede «Sin datos» hasta tener payload medido? (3.1)
- [ ] ¿Tramo duro = pendiente ≥ 10 % o curva ≥ 15°? (3.3)
- [ ] ¿Sector lento = < 80 % de la referencia con ≥ 3 camiones lentos? (4.2)
- [ ] ¿Detención = ≥ 30 s a ≤ 2 km/h, y la espera como candidata a cola sin despacho? (5)
- [ ] Capstone tiene 45 camión-semanas en «Revisar» sin causa mecánica: ¿coincide con lo que se ve en terreno? ¿Qué se revisa de la propulsión?
- [ ] Las reglas siguen pendientes de validar: IV 0,95, curva y pares, 5 subidas, sector al 80 % con 3 camiones.

---

## Anexo · Dónde está cada regla hoy

| Regla | Constante | Archivo (GPS Analytics) |
|---|---|---|
| IV bajo contra la curva | `IV_BAJO = 0,95` | `gps_analytics/soporte.py` |
| Subidas y pares mínimos | `MIN_PASADAS = 5`, `MIN_PASADAS_PAR = 3`, `MIN_PARES = 2` | `gps_analytics/soporte.py` |
| Margen bajo los pares | `MARGEN_MIXTO = 0,03` | `gps_analytics/soporte.py` |
| Sector lento | `RAZON_LENTA = 0,8`, `MIN_EQUIPOS_COMPARTIDO = 3`, `SECTOR_PASADAS = 5`, `SECTOR_TIEMPO = 0,10` | `soporte.py`, `diagnostico_iv.py` (`mark_slow`) |
| Tramos difíciles | `PEND_DURA = 10`, `CURVA_GRADOS = 15`, `EXPOSICION_PP = 5`, `VEL_REL_NORMAL = 0,97` | `diagnostico_iv.py`, `soporte.py` |
| Detenciones | `DETENCION_V_KMH = 2`, ≥ 30 s, `DETENCION_PP = 5` | `detenciones.py`, `diagnostico_iv.py` |
| Carga | `CARGA_MARGEN = 0,05` | `diagnostico_iv.py` |
| Conducción | `VARIABILIDAD_KMH = 0,5`, `BOOTSTRAP` | `soporte.py` |
| Tasa base | `LIFT_MINIMO = 1,5`, `LIFT_MIN_SI = 5`, `REMUESTREOS_LIFT = 500` | `diagnostico_iv.py` (`base_rates`) |
| Persistencia | `dif_contraida ≤ −0,03` y ≥ 2 semanas bajo; confirmado = también en las dos mitades | `diagnostico_iv.py` (`truck_view`, `truck_view_checked`) |
| Motor | reglas `0.3-motor` | OP-PE `verificacion/` (`causas_motor.md`) |

Datos de este documento: OP-PE rama `roro_performativo` en `ed659a5`, la última copia local; el repositorio no se pudo actualizar porque es privado para la credencial local. Dashboard en `dev` `8d59c57`. GPS Analytics en `main` `4106c67`.
