# Causas de pérdida de rendimiento en subida: catálogo y verificación con datos

**Para qué es este documento.** El módulo Operación y rendimiento detecta camiones que suben cargados
más lento de lo esperado, pero no dice por qué. Este catálogo lista las causas posibles de esa pérdida
y, para las que se pueden comprobar con los datos que ya tenemos, explica **qué señal mirar, de dónde
sale y qué valor la confirma o la descarta**.

**Qué le pedimos al mecánico.** Revisar cada causa y marcar:

- si el mecanismo descrito es correcto para el equipo (Cat 789C en CDA, Komatsu 830E en Capstone);
- si las señales elegidas son las que él miraría y si falta alguna;
- si los criterios (valores, direcciones) tienen sentido o hay límites del fabricante mejores;
- qué se revisa en terreno para cerrar el caso.

Cada causa verificable termina con un recuadro **Validación del mecánico** para dejar esas respuestas.

Los umbrales que aparecen son los de la **primera versión de las reglas** (prototipo en
`notebooks/preview_verificacion_unidad.ipynb`). Son estadísticos (comparación contra la flota), no
límites del fabricante: están para que el mecánico los corrija.

---

## 1. Cómo se mide la pérdida de rendimiento

### 1.1 Índice de velocidad (IV)

En cada subida **cargada y a fondo** (acelerador a fondo, motor exigido) el módulo calcula:

- la **fuerza que pide la subida**: peso bruto × (pendiente + resistencia a la rodadura);
- la **velocidad que da la curva del fabricante** (rimpull) para esa fuerza;
- el **IV = velocidad real / velocidad de la curva**. IV 1,00 = sube como dice el fabricante.

El **IV relativo** compara el IV del camión con el de su flota en la misma rampa (1,00 = como la
flota). Con él se decide: Conforme (≥ 1,00), Seguimiento (0,97–1,00), Revisar (< 0,97).

Como el IV ya corrige por peso y pendiente, **un IV bajo significa que el camión entrega menos de lo
que debería para la carga y la pendiente que tiene**, o que alguno de esos dos datos está mal.

### 1.2 Lógica de casos: de lo más simple a lo más caro

Un IV bajo no siempre es una falla del camión. El orden de revisión es:

1. **¿El dato está bien?** Payload, GPS o un sensor que lee mal pueden fabricar un IV bajo.
2. **¿Es la operación?** Sobrecarga, camino, tráfico u operador. Afectan sin que haya nada roto.
3. **¿Es el motor?** Aire, combustible, combustión, temperatura, desgaste.
4. **¿Es el tren de potencia o el chasis?** Transmisión/convertidor (CDA), propulsión eléctrica
   (Capstone), frenos, neumáticos.

Tres preguntas separan rápido los grupos:

| Pregunta | Si la respuesta es sí, apunta a |
|---|---|
| ¿Va lento **solo cargado**, y vacío va normal? | sobrecarga, o falta de potencia que solo se nota con carga |
| ¿Va lento **también vacío** con la potencia del motor normal? | pérdida aguas abajo del motor: propulsión, transmisión, freno arrastrando, neumáticos |
| ¿La potencia, el boost o la carga del motor están **bajos** contra la flota? | motor (aire, combustible, temperatura, protección) |
| ¿Va lento **en una sola rampa** y en las otras normal? | camino o tráfico en esa rampa, o dato de pendiente |
| ¿Toda la flota bajó **el mismo día**? | clima, camino, tráfico o cambio de operación, no el camión |

### 1.3 Cómo se compara contra la flota

Para cada señal se toma la **mediana diaria** de la unidad en condiciones comparables (motor exigido) y
se ubica su mediana de la ventana dentro de la flota:

- **Percentil**: p0 = la unidad más baja de su flota, p100 = la más alta.
- **Anormal** (regla actual): percentil ≤ 10 si la causa espera un valor bajo, ≥ 90 si espera uno
  alto, **y** al menos 3 % de diferencia con la mediana de la flota (para no marcar diferencias
  mínimas en una flota muy pareja).
- **Crónico**: también era anormal en los 3 meses previos.
- **Acompaña al IV**: los días en que la señal empeora, el IV de la unidad baja (correlación de
  Spearman diaria ≥ 0,3, con al menos 8 días). Si una señal está anormal pero no se mueve con el IV,
  puede ser real pero **no explica** la pérdida de rendimiento.

---

## 2. Inventario de causas

**Verificable**: Sí = hay señales que la confirman o descartan. Parcial = hay evidencia indirecta.
No = hoy no hay datos; se revisa solo en terreno.

| # | Grupo | Causa | CDA (789C) | Capstone (830E) | Sección |
|---|---|---|---|---|---|
| 1 | Dato | Payload mal medido | Sí | No aplica (sin payload) | 3.1 |
| 2 | Dato | Termocupla o sensor con lecturas imposibles | Sí | Sí | 3.2 |
| 3 | Dato | Pendiente o GPS mal medido en la subida | Parcial | Parcial | 3.3 |
| 4 | Operación | Sobrecarga | Sí | **No descartable** (sin pesaje; masa estimada solo orienta) | 4.1 |
| 5 | Operación | Camino en mal estado (resistencia a la rodadura) | Parcial | Parcial | 4.2 |
| 6 | Operación | Tráfico, detenciones o cruces en la subida | Parcial | Parcial | 4.2 |
| 7 | Operación | Operador no acelera a fondo / modo de conducción | Parcial | Parcial | 4.3 |
| 8 | Operación | Asignación a rutas más exigentes | Sí | Sí | 4.4 |
| 9 | Operación | Limitador de velocidad o restricción de zona | No | No | 7 |
| 10 | Ambiente | Altura, temperatura ambiente (menos aire) | Parcial | Parcial | 4.5 |
| 11 | Motor – aire | Filtro de aire restringido | Sí | No (sin sensor de restricción) | 5.1 |
| 12 | Motor – aire | Turbo degradado | Sí | Sí | 5.2 |
| 13 | Motor – aire | Fuga de aire entre turbo y múltiple | Sí | Parcial | 5.3 |
| 14 | Motor – aire | Aftercooler sucio o con fuga | Sí | Sí | 5.4 |
| 15 | Motor – combustible | Inyector defectuoso | Sí | Sí | 5.5 |
| 16 | Motor – combustible | Restricción de combustible (filtros, bomba de transferencia) | No | Sí | 5.6 |
| 17 | Motor – combustible | Mala calidad de combustible | No | No | 7 |
| 18 | Motor – mecánico | Desgaste interno, blow-by, compresión baja | Parcial | Parcial | 5.7 |
| 19 | Motor – mecánico | Válvulas (reglaje, asiento quemado) | Parcial (vía escape) | Parcial (vía cilindro) | 5.5 |
| 20 | Motor – mecánico | Restricción de escape | No | No | 7 |
| 21 | Motor – control | Derrateo por temperatura | Sí | Sí | 5.8 |
| 22 | Motor – control | Derrateo por código activo del ECM | No (sin códigos) | No (sin códigos) | 7 |
| 23 | Motor – control | Presión de aceite baja (protección) | Sí | Sí | 5.9 |
| 24 | Refrigeración | Radiador sucio, ventilador, termostato | Parcial | Sí | 5.8 |
| 25 | Refrigeración | Refrigerante en el aceite (junta, enfriador) | Sí (aceite) | Sí (aceite) | 5.10 |
| 26 | Tren de potencia | Convertidor de torque | Sí | No aplica | 6.1 |
| 27 | Tren de potencia | Embrague de lock-up patinando | Sí | No aplica | 6.1 |
| 28 | Tren de potencia | Transmisión: embragues patinando, cambios tardíos | Sí | No aplica | 6.1 |
| 29 | Tren de potencia | Diferencial, mandos finales (fricción) | Parcial | No | 6.2 |
| 30 | Propulsión eléctrica | Alternador, inversores, motores de rueda | No aplica | Parcial (indirecta) | 6.3 |
| 31 | Propulsión eléctrica | Limitación por temperatura de motores de rueda / blowers | No aplica | No | 7 |
| 32 | Chasis | Freno arrastrando | Sí | Parcial (indirecta) | 6.4 |
| 33 | Chasis | Neumáticos: baja presión, medidas distintas | No | No | 7 |
| 34 | Chasis | Rodamientos de rueda | Parcial (aceite) | No | 6.2 |
| 35 | Dato | Curva del fabricante mal asignada al modelo | Parcial | Parcial | 3.3 |

---

## 3. Causas de dato

Van primero: si el dato está mal, el IV está mal y cualquier otra conclusión también.

### 3.1 Payload mal medido (CDA)

- **Qué pasa.** El sistema de pesaje (VIMS / celdas en suspensión) informa menos carga de la real. El
  módulo calcula que el camión sube "liviano" y por eso espera que vaya más rápido: el IV sale bajo
  aunque el camión esté sano.
- **Cómo se ve en el rendimiento.** Caída de IV súbita, desde un día concreto; boost y potencia normales.
- **Datos que la verifican.**
  - Telemetría CDA `Payload` (t): p90 diario del payload en movimiento = lectura cargado; p10 = lectura
    vacío. Fuente: `data/telemetry/silver/cda/Telemetry_Wide_With_States/WeekNNYearYYYY.parquet`.
  - Por subida: `payload_t_media` en `data/operation-performance/cda/gold/WeekNNYearYYYY/pasadas_eval.parquet`.
- **Regla actual.** Al menos 2 días en la ventana con payload cargado (p90 del día) bajo el **75 %** de
  la mediana de la flota ese día → **Dato malo**.
- **Lo que la descarta.** Payload cargado parecido a la flota todos los días.
- **Revisar en terreno.** Calibración del pesaje, presión de suspensiones (cilindros de suspensión
  descargados dan lecturas bajas), cambio reciente de componente.
- **Ejemplo.** Unidad 15: 7 días bajo el 75 % entre el 22-jun y el 16-jul (98–114 t cargado contra
  ~196 t de la flota), con el camión detenido el 21–22 jun justo antes.

> **Validación del mecánico**
> ¿La causa del payload bajo puede ser suspensión y no el pesaje? ¿Qué se calibra y cada cuánto?
> ¿75 % de la flota es un buen corte? Respuesta: ______

### 3.2 Termocupla o sensor con lecturas imposibles

- **Qué pasa.** Un sensor cortado o en corto lee valores fuera de lo físico (escape bajo 50 °C con el
  motor a plena carga, o cientos de grados de diferencia con los otros cilindros). No baja el
  rendimiento, pero **genera alertas y diagnósticos falsos** (un cilindro "frío" parece un inyector).
- **Datos que la verifican.**
  - Capstone, por cilindro y semana: `desv_vs_flota_c` y `sensor_sospechoso` en
    `data/operation-performance/capstone/gold/WeekNNYearYYYY/escape.parquet`.
  - Capstone, por minuto: `egt_01_c` … `egt_16_c` en la telemetría silver.
  - CDA: `LtExhTemp`, `RtExhTemp` (no hay temperatura por cilindro).
- **Regla actual.** `sensor_sospechoso` del pipeline, **o** desvío del cilindro contra la flota de
  **100 °C o más** → **Dato malo**. El pipeline no marca todos los casos (CA-62 cilindro 16 a −127 °C
  en W47 quedó como alerta, no como sensor sospechoso), por eso la segunda condición.
- **Lo que la diferencia de un inyector.** El sensor dañado cambia de golpe (de una semana a otra) y
  lee valores imposibles; un inyector cambia de a poco y queda dentro de lo físico (±20–60 °C).
- **Revisar en terreno.** Continuidad de la termocupla y el conector.
- **Ejemplos.** CA-83 cilindro 07 (−348 °C en W43) y cilindro 14 (+287 °C en W44–45); CA-62 cilindro 16.

> **Validación del mecánico**
> ¿Desde cuántos °C de diferencia una lectura es imposible y no un cilindro real? Respuesta: ______

### 3.3 Pendiente, GPS o curva mal asignada

- **Qué pasa.** Si la pendiente medida de la subida es menor que la real, o se aplicó la curva de otro
  modelo, el IV sale bajo sin falla.
- **Datos (parcial).** `saltos_gps` y `tramos_pend_invalida` por subida en `pasadas_eval`; la curva
  usada por modelo en `curvas.parquet`. El síntoma típico es que **toda la flota** tenga IV bajo en la
  misma rampa: se ve en el mapa de la vista Flota (rampa roja para todos).
- **Revisar.** Que el modelo de la unidad sea el correcto en el maestro de equipos.

> **Validación del mecánico**
> ¿Hay unidades con motor, rueda o relación de mando distinta al resto de su flota (repotenciadas,
> otra versión)? Respuesta: ______

---

## 4. Causas de operación y ambiente

### 4.1 Sobrecarga

- **Qué pasa.** Más masa pide más fuerza: el camión sube en una marcha más baja o a menos velocidad.
  No hay falla; el motor entrega lo normal.
- **Cómo se ve.** Lento **solo cargado**; vacío normal; potencia, boost y carga del motor normales. El
  IV baja en las semanas en que sube la masa.
- **Revisar en terreno.** Carguío (pala, operador de carguío), tolva con material adherido (carga
  muerta que se acumula).

**CDA (con pesaje).**

- **Datos.** `payload_t_media` por subida (`pasadas_eval`) y `Payload` en la telemetría.
- **Regla actual.** Payload por viaje (mediana) ≥ p90 de la flota y ≥ 3 % sobre su mediana. **Apoyada**
  si además el IV baja los días con más carga y el motor está normal (boost no bajo). Con el payload
  normal se puede **descartar**, siempre que el dato de payload esté bien (ver 3.1).

**Capstone (sin pesaje): la sobrecarga nunca se descarta.**

- **Por qué.** Capstone no tiene payload. La **masa aparente** `masa_aparente_t` (por subida en
  `pasadas_eval`) no es un pesaje: el pipeline la despeja de la potencia del motor, la pendiente y la
  velocidad. Eso tiene dos consecuencias:
  - una masa aparente normal **no prueba** que el camión vaya con la carga normal;
  - una masa aparente alta **no distingue** sobrecarga de pérdida en la propulsión: si el sistema
    eléctrico, un freno o los neumáticos se comen parte de la potencia, el camión va más lento con la
    misma potencia del motor, y el cálculo lo interpreta como más masa.
- **Cómo se muestra.** Siempre como **causa abierta** (veredicto **No descartable**), con la masa
  aparente como orientación: "masa aparente +18 t sobre la flota (p91)" o "masa aparente normal, sin
  pesaje para descartar".
- **Cómo se separa de la propulsión.** Con la velocidad **vacío**: la sobrecarga solo afecta cargado;
  si la unidad también va lenta vacía con el motor normal, pesa más la propulsión (6.3). Si va normal
  vacía y lenta cargada, pesa más la sobrecarga.
- **Para cerrarla.** Una fuente de carga independiente: báscula, tonelaje del despacho / sistema de
  flota por viaje, o el tonelaje de la pala por carguío.
- **Ejemplo.** CA-55: masa aparente +13 a +19 t sobre la flota todas las semanas, motor normal y
  velocidad vacío casi como la flota (0,97): la sobrecarga es la causa más probable, pero sigue
  abierta hasta tener el tonelaje real.

> **Validación del mecánico**
> ¿Material adherido en la tolva es común en esta faena? ¿El despacho o la pala registran tonelaje por
> viaje para Capstone? ¿Qué otra pérdida (neumáticos, freno) inflaría la masa aparente? Respuesta: ______

### 4.2 Camino y tráfico

- **Qué pasa.** Barro, ripio suelto o baches aumentan la resistencia a la rodadura (el módulo asume un
  valor fijo de 1,5 %). Tráfico o cruces obligan a frenar y reacelerar en la subida.
- **Datos (parcial).**
  - Velocidad por tramo de 100 m de cada rampa: mapa de la vista Flota, coloreado por velocidad
    (`tramos.parquet` en `data/operation-performance/<cliente>/silver/`).
  - Variabilidad de velocidad dentro de la subida: `v_std_tramos_kmh` en `pasadas_eval`.
  - Comparar la unidad con la flota **en la misma rampa y el mismo día**: si todos bajan, es el camino.
- **Lo que la descarta para una unidad.** La unidad es lenta en todas las rampas, no en una.

### 4.3 Operador o modo de conducción

- **Qué pasa.** Si no acelera a fondo, el camión no usa toda su potencia.
- **Datos (parcial).** El módulo ya filtra solo subidas "a fondo" (`capacidad`, desde
  `exigencia_pct_media` y en CDA `ThrottlPos`). Una unidad con pocas subidas a fondo contra la flota
  sugiere conducción distinta. Turno (`turno`) para ver si la pérdida es de un turno.
- **Revisar.** Operadores asignados, modo económico o de carga activado.

### 4.4 Asignación a rutas más exigentes

- **Datos.** Pendiente mediana de sus subidas cargadas (`pend_pct` en `pasadas_eval`; "Pendiente
  mediana de subida" en la tabla de la vista Flota). El IV corrige por pendiente, pero un camión que
  sube siempre la rampa más dura trabaja más caliente y se le notan antes las fallas.

### 4.5 Altura y temperatura ambiente

- **Datos (parcial).** CDA: `AtmosPres`, `AmbAirTemp`. Capstone: `compressor_intake_temp_c`. Afectan
  a toda la flota igual; sirven para descartar que la caída sea de un día caluroso.

---

## 5. Motor

Fuentes comunes a esta sección:

| Dato | CDA (Cat 789C) | Capstone (Komatsu 830E) |
|---|---|---|
| Telemetría por minuto | `data/telemetry/silver/cda/Telemetry_Wide_With_States/` | `data/telemetry/silver/capstone/Telemetry_Wide_With_States/` (UTC, se pasa a hora de Chile) |
| Condición comparable | en movimiento (`GroundSpd` ≥ 3, `EngSpd` ≥ 900) y a plena carga (`EstadoCarga` Cargado/Sobrecarga, `ThrottlPos` ≥ 95) | `EstadoMaquina = Potencia` |
| % del tiempo en alerta por señal y día | `data/telemetry/golden/cda/motor/signal_daily_status/` | `data/telemetry/golden/capstone/motor/signal_daily_status/` |
| Aceite de motor | `data/oil/golden/cda/classified.parquet`, componente `motor` | `data/oil/golden/capstone/classified.parquet`, componente `motor diesel` |

### 5.1 Filtro de aire restringido

- **Qué pasa.** Entra menos aire: menos boost, mezcla rica, más temperatura de escape, menos potencia.
- **Cómo se ve.** IV que baja de a poco (el filtro se tapa con las horas) y se recupera al cambiarlo.
- **Datos CDA.** `AirFltr` (restricción del filtro, kPa); restricción en la entrada del turbo =
  `AtmosPres − TrboInPres` (alta = filtro tapado); `BoostPres` bajo como consecuencia.
- **Datos Capstone.** No hay sensor de restricción; solo efectos indirectos (`imp_*`, `turbo_speed_rpm`).
- **Aceite.** `Silicio` alto = entra polvo: filtro roto, mal sellado o ducto suelto (no tapado).
- **Regla actual.** `AirFltr` o restricción ≥ p90 de la flota → anormal.
- **Lo que la descarta.** Restricción normal con boost bajo → el problema está después del filtro.
- **Revisar en terreno.** Indicador de restricción, estado y sello del filtro, ductos y abrazaderas.

> **Validación del mecánico**
> ¿Hay un valor de restricción del fabricante (kPa) para el 789C que reemplace la comparación con la
> flota? Respuesta: ______

### 5.2 Turbo degradado

- **Qué pasa.** Compresor sucio, álabes dañados, juego en el eje o turbina con depósitos: el turbo no
  comprime lo que debe.
- **Cómo se ve.** Boost bajo con restricción de admisión normal; escape más caliente; IV bajo en todas
  las rampas.
- **Datos CDA.** `BoostPres` (kPa) y `TrboOutPres` (salida del compresor, kPa) bajos;
  `TrboOutPres / TrboInPres` (relación de compresión) baja. Por subida: `boost_kpa_media`.
- **Datos Capstone.** `turbo_speed_rpm` bajo; `imp_lb_psi`, `imp_rb_psi` (presión de múltiple) bajos.
  Por subida: `turbo_rpm_media`, `imp_psi_media`.
- **Aceite.** `Silicio` alto (polvo que erosiona el compresor); `Hierro`/`Aluminio` si hay roce.
- **Regla actual.** Boost o salida del turbo (CDA), o rpm del turbo o IMP (Capstone), ≤ p10 de la
  flota y ≥ 3 % bajo su mediana. **Confirmada** si además el aceite tiene Silicio fuera de límite en los
  60 días antes de la ventana.
- **Ejemplo.** Unidad 11 (CDA): boost 118 kPa contra 176 de la flota y salida del turbo 208 contra
  269 kPa (ambos p0), con admisión normal; bajo desde marzo; Silicio 12 en el aceite del 21-may.

> **Validación del mecánico**
> ¿Boost bajo con salida de turbo baja y admisión normal descarta fuga y deja solo el turbo?
> ¿Qué se revisa primero (juego axial/radial, compresor)? Respuesta: ______

### 5.3 Fuga de aire entre turbo y múltiple

- **Qué pasa.** Manguera, abrazadera o aftercooler con fuga: el turbo comprime, pero el aire no llega.
- **Datos CDA.** `TrboOutPres` normal con `BoostPres` bajo → la pérdida está entre ambos puntos.
- **Datos Capstone (parcial).** Diferencia entre bancos `imp_lb_psi − imp_rb_psi` (señal `delta_imp_psi`
  en el estado diario): un banco con menos presión.
- **Revisar en terreno.** Prueba de presión del circuito de admisión, mangueras y abrazaderas.

### 5.4 Aftercooler sucio o con fuga

- **Qué pasa.** El aire comprimido no se enfría: aire más caliente, menos denso, menos potencia y más
  temperatura en el motor; el ECM puede derratear.
- **Datos CDA.** `RAftrclrTemp` alto; `RAftrclrTemp − AmbAirTemp` alto (no enfría respecto del ambiente).
- **Datos Capstone.** `imt_lbf_c`, `imt_lbr_c`, `imt_rbf_c`, `imt_rbr_c` (temperatura de múltiple)
  altas; `IMT − compressor_intake_temp_c` alta.
- **Revisar en terreno.** Panal del aftercooler por fuera (barro, polvo), prueba de fuga.

### 5.5 Inyector defectuoso (y válvulas)

- **Qué pasa.** Un inyector que gotea, pulveriza mal o entrega de más/de menos desbalancea los
  cilindros: un cilindro más caliente o más frío, combustión incompleta, combustible que pasa al aceite.
  Una válvula que no asienta da un síntoma parecido en un cilindro.
- **Cómo se ve.** Diferencia de escape entre bancos o entre cilindros que aparece, se corrige con una
  intervención y vuelve si no se cambió la pieza correcta.
- **Datos CDA.** `LtExhTemp − RtExhTemp` (diferencia izquierda/derecha); señal `DeltaExh` en el estado
  diario (`% del tiempo en alerta`). Solo hay temperatura por banco, no por cilindro.
- **Datos Capstone.** Temperatura por cilindro `egt_01_c` … `egt_16_c`; dispersión entre cilindros
  (máx − mín); desvío de cada cilindro contra el promedio del motor; por semana en `escape.parquet`
  (`desv_vs_flota_c`).
- **Aceite.** `Combustible` alto y `Viscocidad` baja = dilución por combustible (inyector que gotea);
  `Hollín` alto = combustión incompleta.
- **Regla actual.** CDA: |diferencia izquierda/derecha| ≥ p90 de la flota. Capstone: dispersión entre
  cilindros ≥ p90. **Confirmada** si además hay dilución (combustible fuera de límite o viscosidad baja)
  en los 60 días antes de la ventana.
- **Lo que la diferencia de un sensor.** Ver 3.2: el sensor da valores imposibles y cambia de golpe.
- **Revisar en terreno.** Prueba de corte de cilindros, inyector del banco caliente/frío, reglaje.
- **Ejemplo.** Unidad 24 (CDA): diferencia de escape ~25 °C (flota ~4 °C), 84 % del tiempo en alerta
  `DeltaExh`; dilución por combustible el 2-may (viscosidad 4,07); bajó tras una intervención en mayo y
  volvió desde el 8-jun.

> **Validación del mecánico**
> ¿Desde qué diferencia de escape izquierda/derecha (°C) intervendría en un 789C? ¿Con 16 cilindros
> (830E), cuánto desvío de un cilindro es inyector y cuánto válvula? Respuesta: ______

### 5.6 Restricción de combustible

- **Qué pasa.** Filtros tapados, pre-filtro con agua o bomba de transferencia débil: el motor no recibe
  el caudal que pide a plena carga.
- **Datos Capstone.** `fuel_pump_intake_pressure_psi` (presión en la entrada de la bomba; más vacío =
  más restricción); está en el estado diario.
- **Datos CDA.** No hay señal de combustible: no verificable.
- **Aceite.** No la muestra (salvo `Agua` si es agua en el combustible).

### 5.7 Desgaste interno, blow-by, compresión baja

- **Qué pasa.** Anillos, camisas o pistones gastados: pasan gases al cárter, cae la compresión y la
  potencia.
- **Cómo se ve.** Pérdida gradual, a lo largo de meses.
- **Datos CDA.** `CnkcasePres` (presión de cárter) alta; en el estado diario.
- **Datos Capstone.** `crankcase_pressure_inh2o` alta; en el estado diario.
- **Aceite.** `Hierro`, `Cromo` (anillos), `Aluminio` (pistones), `Plomo`/`Cobre` (metales de biela y
  bancada), `Hollín` alto. Tendencia contra las horas del aceite (`oilMeter`).
- **Revisar en terreno.** Prueba de blow-by, boroscopía.

### 5.8 Derrateo por temperatura y refrigeración

- **Qué pasa.** Si refrigerante, aire de admisión o aceite superan cierto valor, el ECM reduce el
  combustible para proteger el motor: baja la carga del motor y el torque aunque el operador acelere a
  fondo. Causas: radiador sucio, ventilador o embrague del ventilador, termostato, aftercooler.
- **Cómo se ve.** Peor en subidas largas y días calurosos; carga del motor bajo la flota estando a fondo.
- **Datos CDA.** `EngCoolTemp`, `RAftrclrTemp` altos.
- **Datos Capstone.** `coolant_temp_c`, `imt_*` (múltiple), `oil_temp_c` altos; `engine_load_pct` bajo
  (el motor no llega a su carga máxima); `fan_speed_rpm` (ventilador); `coolant_pressure_psi`. Por
  subida: `refrigerante_c_media`, `torque_pct_media`, `carga_motor_pct_media`.
- **Regla actual.** Alguna temperatura ≥ p90 (o carga del motor ≤ p10) y ≥ 3 % de diferencia.
  **Apoyada** si el IV baja los días más calientes.
- **Revisar en terreno.** Panal del radiador, aftercooler, ventilador y su embrague, termostato.
- **Ejemplo.** CA-84: IMT +6 °C, refrigerante +4 °C, aceite +6 °C sobre la flota; carga del motor 93 %
  contra 99 %; ya estaba así en los 3 meses previos.

> **Validación del mecánico**
> ¿A qué temperatura de refrigerante/IMT empieza el derrateo del motor del 830E y del 789C?
> Con esos valores la regla puede usar el límite del fabricante y no solo la flota. Respuesta: ______

### 5.9 Presión de aceite baja

- **Datos.** CDA `EngOilPres`; Capstone `rifle_oil_pressure_psi`, `oil_filter_dp_psi` (filtro tapado).
  Ambos en el estado diario.
- **Por qué está.** Algunos ECM protegen el motor con presión baja; además es una falla grave en sí.

### 5.10 Refrigerante en el aceite

- **Qué pasa.** Junta de culata, camisa o enfriador de aceite con fuga: el glicol degrada el aceite y
  puede dañar metales de biela y bancada. No siempre baja el rendimiento al principio.
- **Datos.** Solo aceite: `Sodio` y `Potasio` (aditivos del refrigerante), `Refrigerante` (glicol)
  cuando el laboratorio lo informa, `Cobre` (enfriador). Fuera de límite en `breached_essays`, estado
  en `report_status` (Normal / Alerta / Anormal).
- **Regla actual.** Sodio o Potasio fuera de límite en los 60 días antes de la ventana → **Apoyada**
  (una sola fuente).
- **Revisar en terreno.** Prueba de presión del sistema de refrigeración, enfriador de aceite, nivel de
  refrigerante.
- **Ejemplo.** CA-83: Sodio 29 y Potasio 24 el 25-oct, cambio de aceite el 26-oct, Potasio de nuevo
  sobre el límite el 18-nov (el pipeline levantó una alerta ese día). Su semana mala (W43) coincide.

> **Validación del mecánico**
> ¿Sodio/Potasio sobre el límite sin glicol informado es suficiente para sospechar fuga, o puede venir
> del aceite nuevo o del agua de lavado? Respuesta: ______

---

## 6. Tren de potencia y chasis

### 6.1 Transmisión, convertidor y lock-up (CDA, 789C)

- **Qué pasa.** Embragues de transmisión o de lock-up patinando, convertidor con daño: la potencia del
  motor no llega entera a las ruedas, se transforma en calor.
- **Cómo se ve.** Motor normal (boost y rpm normales), camión lento; temperatura de salida del
  convertidor alta; puede verse también vacío.
- **Datos.** `TrnSlip`, `LckupSlip` (patinaje), `TCOutTemp` (salida del convertidor), `TrnLubeTemp`,
  `TrnGear` contra la marcha esperada por la curva (`marcha_esp` en `pasadas_eval`). Estado diario:
  `data/telemetry/golden/cda/transmision/signal_daily_status/`. Por subida: `slip_trn_media`,
  `slip_lockup_media`.
- **Aceite.** Componentes `transmision` y `convertidor`: `Hierro`, `Cobre` (discos), `Índice PQ`
  (partículas ferrosas), `Silicio`.
- **Regla actual.** Slip de transmisión o lock-up ≥ p90 de la flota. Solo **Confirmada** con aceite de
  transmisión anormal.
- **Lo que la descarta.** Slip normal; o slip alto estable desde hace meses que no se mueve con el IV
  (caso de la unidad 10: 1,6× la flota desde marzo, sin desgaste en el aceite → parcial).
- **Revisar en terreno.** Presiones de embragues, calibración de la transmisión, stall test.

> **Validación del mecánico**
> ¿Qué slip es normal en un 789C a plena carga? ¿Un slip alto estable sin desgaste en el aceite puede
> ser calibración del sensor? Respuesta: ______

### 6.2 Diferencial, mandos finales y rodamientos (CDA)

- **Datos (parcial).** `DiffTemp`, `DiffLubePres`; aceite de `diferencial`, `mando final`, `rueda`
  (`Hierro`, `Índice PQ`). Una fricción anormal calienta el componente; difícil de separar del resto.

### 6.3 Propulsión eléctrica (Capstone, 830E)

- **Qué pasa.** Alternador, inversores o motores de rueda entregan menos de lo que el motor diésel les
  da. Es la causa típica de "motor sano, camión lento".
- **Datos (parcial, indirecta).** La telemetría de Capstone es **solo de motor**: no hay señales de
  motores de rueda, inversores ni grid. Se verifica por descarte:
  - potencia del motor `power_hp` normal contra la flota;
  - camión **lento también vacío**: velocidad de la unidad / mediana de la flota en el mismo tramo de
    pendiente y estado (`v_kmh`, `pend_pct`, `estado` en `pasadas_eval`).
- **Regla actual.** Velocidad vacío ≤ p10 de la flota y ≥ 3 % bajo su mediana, con potencia del motor
  normal → anormal. Solo **Apoyada** si el IV baja los mismos días; nunca Confirmada (no hay una
  segunda fuente).
- **Lo que la descarta.** Velocidad vacío normal (caso CA-62: 1,00 de la flota).
- **Cuidado con la masa aparente.** Una pérdida en la propulsión sube la masa aparente (4.1): una
  unidad con masa aparente alta **y** lenta vacía puede ser cualquiera de las dos, o ambas.
- **Revisar en terreno.** Datos del sistema de propulsión (descarga del sistema del fabricante:
  KOMTRAX Plus / registros de eventos de propulsión), temperatura de motores de rueda.
- **Ejemplo.** CA-56: velocidad vacío 0,95 de la flota con potencia normal.

> **Validación del mecánico**
> ¿Qué evento o dato del sistema de propulsión pediría para confirmarlo? ¿Se puede obtener la descarga
> periódica de esos datos? Respuesta: ______

### 6.4 Freno arrastrando

- **Qué pasa.** Un freno de servicio que no suelta del todo frena al camión siempre.
- **Datos CDA.** `LtFBrkTemp`, `RtFBrkTemp`, `LtRBrkTemp`, `RtRBrkTemp` (una rueda más caliente que
  las otras y que la flota, incluso subiendo, donde no se frena). Por subida: `freno_*_c_media`.
- **Datos Capstone.** No hay temperaturas de freno; solo el síntoma indirecto "lento también vacío" (6.3).
- **Revisar en terreno.** Temperatura de la rueda con pirómetro tras una subida, retracción de pistones.

---

## 7. Causas sin datos para verificarlas hoy

Se listan para no olvidarlas en terreno. Al lado, el dato que permitiría verificarlas.

| Causa | Qué se revisa en terreno | Dato que la haría verificable |
|---|---|---|
| Limitador de velocidad o restricción de zona | configuración del limitador, zonas del sistema de despacho | eventos de limitación del ECM / despacho |
| Mala calidad de combustible | muestra de combustible, filtros | análisis de combustible por estanque |
| Restricción de escape | contrapresión de escape | sensor de contrapresión |
| Derrateo por código activo del ECM | códigos activos e historial | descarga de códigos de falla con fecha |
| Limitación por temperatura de motores de rueda (830E) | registros del sistema de propulsión | telemetría de propulsión |
| Neumáticos con baja presión o medidas distintas | presión y medida en las 6 posiciones | TPMS o registro de neumáticos |
| Restricción de combustible en CDA | filtros, bomba de transferencia | señal de presión de combustible |
| Sobrecarga en Capstone (cerrarla) | báscula, material adherido en la tolva | tonelaje por viaje del despacho o de la pala |

---

## 8. Antecedentes de mantención

Todas las causas se cierran con la orden de trabajo: qué se encontró y qué se cambió.

- **Fuente.** `data/mantentions/golden/<cliente>/` (consultas de mantención del ERP). La fecha confiable
  es `change_date` de la consulta 3; el nombre del archivo semanal no sirve como fecha.
- **Limitaciones conocidas.**
  - Capstone no tiene vínculo entre alertas y mantenciones.
  - Los nombres de sistema del ERP no coinciden con los de las alertas ("Tren de Fuerza" vs
    "Transmisión"); falta una tabla de equivalencias definida por mantenimiento.
- **Uso en la verificación.** Marcar en la línea de tiempo de la unidad cada OT del sistema sospechoso:
  si el IV se recupera después de la OT, la causa queda confirmada en terreno.

---

## 9. Veredictos

| Veredicto | Regla actual |
|---|---|
| **Confirmada** | la telemetría está anormal **y** el aceite (o una segunda fuente) apunta a la misma causa |
| **Apoyada** | una fuente está anormal y la señal acompaña al IV en el tiempo; o, para causas que solo se ven en el aceite, el aceite fuera de límite |
| **Parcial** | la señal está anormal pero no acompaña al IV, o el motor tampoco está normal |
| **Descartada** | las señales de la causa están normales contra la flota (el aceite solo no basta para una causa que debería verse en la telemetría) |
| **Dato malo** | el hallazgo es una lectura imposible: falla del sensor o del pesaje, no del camión |
| **No descartable** | causa que los datos disponibles no pueden descartar y que es probable por la operación: hoy, la sobrecarga en Capstone (sin pesaje). Se muestra siempre junto a las causas activas, con la evidencia indirecta que haya |
| **Sin datos** | no hay señal ni aceite para verificarla |

Ningún veredicto automático reemplaza la revisión en terreno: **Confirmada** significa que dos fuentes
de datos coinciden, no que la causa esté reparada.

---

## 10. Datos: dónde está cada cosa

| Dato | Ruta | Granularidad | Cobertura actual | Notas |
|---|---|---|---|---|
| Rendimiento por subida | `data/operation-performance/<cliente>/gold/WeekNNYearYYYY/pasadas_eval.parquet` | una fila por subida/bajada | CDA W25–W29, Capstone W43–W47 | IV, velocidad, pendiente, masa/payload, señales medias de la subida |
| Rendimiento por camión y semana | `.../camiones.parquet` | camión × semana | idem | decisión, IV, causa principal del pipeline |
| Rendimiento por camión y día | `.../camion_dia.parquet` | camión × día | idem | IV diario (para la línea de tiempo) |
| Escape por cilindro (Capstone) | `.../escape.parquet` | camión × cilindro × semana | Capstone | desvío contra la flota, sensor sospechoso |
| Velocidad y posición por 100 m | `data/operation-performance/<cliente>/silver/WeekNNYearYYYY/tramos.parquet` | subida × tramo de 100 m | idem | mapa de rampas |
| Telemetría por minuto | `data/telemetry/silver/<cliente>/Telemetry_Wide_With_States/WeekNNYearYYYY.parquet` | camión × minuto | CDA hasta W29; Capstone hasta W46 | Capstone en UTC; valores ≤ −1000 son centinela (sin dato); escape < 50 °C = sensor muerto |
| % del tiempo en alerta por señal | `data/telemetry/golden/<cliente>/<sistema>/signal_daily_status/year=/week=` | camión × señal × día | CDA motor y transmisión; Capstone motor | `pct_time_alert`, `pct_time_critical` |
| Aceite | `data/oil/golden/<cliente>/classified.parquet` | una fila por muestra | CDA hasta 26-jul (8 componentes); Capstone hasta 23-nov (solo motor diésel) | ensayos, `report_status`, `breached_essays` (qué ensayo pasó el límite) |
| Alertas del pipeline | `data/alerts/<cliente>/gold/alerts/alerts.parquet` | una fila por alerta | — | componente, severidad, fecha, título |
| Mantenciones | `data/mantentions/golden/<cliente>/` | una fila por acción | — | ver sección 8 |

**Nombres de unidad.** Cada fuente escribe la unidad distinto en CDA: `11` (módulo), `T_11`
(telemetría y aceite), `T_09` (estado diario). Se normalizan a `T_<n>`. Capstone usa `CA-NN` en todas.

**Unidad sin estado de máquina.** En CDA la unidad 10 tiene `Estado = ND` en toda la telemetría y no
tiene estado diario de señales; por eso el filtro de "en movimiento" se hace con velocidad y rpm para
toda la flota, no con `Estado`.

---

## 11. Checklist de validación con el mecánico

- [ ] ¿Falta alguna causa en el inventario (sección 2)?
- [ ] ¿Las señales de cada causa verificable son las correctas? ¿Falta alguna?
- [ ] ¿Qué causas deberían usar un límite del fabricante en vez de la comparación con la flota? (anotar valor)
- [ ] ¿El orden de revisión (dato → operación → motor → tren de potencia) es el que usaría?
- [ ] ¿Qué se revisa en terreno para cerrar cada causa, y cuánto tarda?
- [ ] ¿Qué dato de la sección 7 vale la pena conseguir primero?
- [ ] Casos ya analizados (`peores_unidades_verificacion.md`): ¿coinciden con lo que se encontró en el camión?
