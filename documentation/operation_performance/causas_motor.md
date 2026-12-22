# Causas mecánicas del motor que evalúa la verificación

> **Copia** de `OP-PE/docs/causas_motor_evaluadas.md` (16-12-2026), que es el original y el único documento de
> la verificación de causas. Si cambia allá, se copia de nuevo acá; no se edita esta copia. El anexo técnico
> describe el código y las rutas de OP-PE (`verificacion/`, `data/oro/`).

**Para qué es este documento.** El módulo Operación y rendimiento detecta camiones que suben cargados
más lento de lo esperado. Para cada camión y semana, la verificación de la capa de oro revisa **8 causas
mecánicas del motor en CDA y 8 en Capstone** y les pone un veredicto. No son las mismas 8: el filtro de
aire solo se evalúa en CDA y la restricción de combustible solo en Capstone. Si el camión rinde bajo y
ninguna causa lo explica, lo dice: **la pérdida no se justifica en la mecánica del motor**.

**Qué le pedimos al mecánico.** Revisar cada causa y marcar si el mecanismo, las señales y los criterios
son correctos para el equipo (Cat 789C en CDA, Komatsu 830E en Capstone), y qué se revisa en terreno para
cerrarla. Cada causa termina con un recuadro **Validación del mecánico**.

Los umbrales son **estadísticos** (comparación contra la flota o contra la historia del propio camión),
no límites del fabricante: están para que el mecánico los corrija.

Este es el único documento de la verificación de causas: describe lo que hace hoy el código de
`verificacion/`. Reglas: versión `0.3-motor` (`reglas_version` en `verificacion.parquet`). El detalle para
quien mantiene el código (ejecución, ventanas, constantes, columnas de las tablas) está en el **anexo
técnico**, al final. Las rutas `data/...` de las secciones 1 a 4 son las del dashboard, espejo del prefijo
S3 `MultiTechnique Alerts/`. La columna `seccion` de `verificacion.parquet` es la sección de este
documento donde está la causa (2.1 a 2.9; 4 en la fila "sin causa mecánica").

---

## 1. Cómo se decide

### 1.1 Cuándo un camión rinde bajo

En cada subida cargada y a fondo se calcula el **índice de velocidad (IV)** = velocidad real / velocidad
que da la curva del fabricante (rimpull) para el peso y la pendiente. El **IV relativo** lo compara con
su flota en la misma rampa (1,00 = como la flota). Con la mediana semanal:

| Decisión | IV relativo |
|---|---|
| Conforme (el pipeline la llama "Fondo de mina") | ≥ 1,00 |
| Seguimiento | 0,97 a 1,00 |
| **Revisar** (rinde bajo) | < 0,97 |
| Sin datos suficientes | menos de 10 subidas a fondo en la semana |

### 1.2 Cuándo una señal está anormal

Cada señal se compara de una de dos formas.

**Contra la flota** (la mayoría de las señales):

- **Valor de la unidad:** mediana de sus medianas diarias en la semana, en condición comparable (1.4).
  Hacen falta al menos 3 días con dato de la unidad y 4 unidades de su flota con dato, contándola a ella.
- **Anormal:** percentil ≤ 10 en la flota si la causa espera un valor bajo (≥ 90 si espera uno alto)
  **y** al menos 3 % de diferencia con la mediana del resto de la flota.

**Contra la historia del propio camión** (señales que tienen un nivel fijo distinto en cada camión, por
configuración o por sensor; comparadas con la flota marcarían siempre a los camiones de nivel bajo o alto):

- Se compara la mediana de la semana con la mediana de su **base**: las 13 semanas antes de la ventana
  de correlación (semanas W−16 a W−4). Cada una necesita al menos 3 días con dato.
- **Anormal:** la semana se aleja de la base al menos el cambio mínimo de la tabla, en la dirección de
  la causa. El cambio mínimo es más o menos el p95 del cambio semanal en la flota (Capstone W40–W49 y 21
  semanas de CDA, 2026): un camión sano lo cruza 1 de cada 20 semanas.
- **Sin base** (camión nuevo o sensor que empezó a informar hace poco): la señal queda medida en la
  tabla, pero no se compara con nada y no cuenta como dato de la causa.
- En `crankcase_pressure_inh2o` y `fuel_pump_intake_pressure_psi`, un 0 exacto es "sin sensor" y no se
  usa.

| Señal | Cliente | Causa | Cambio mínimo |
|---|---|---|---|
| `CnkcasePres` | CDA | Desgaste / blow-by (2.6) | +0,3 kPa |
| `EngOilFltr` | CDA | Presión de aceite (2.8) | +3 kPa (provisional: la columna viene vacía en 2026) |
| `fuel_pump_intake_pressure_psi` | Capstone | Restricción de combustible (2.5) | −5 psi |
| `crankcase_pressure_inh2o` | Capstone | Desgaste / blow-by (2.6) | +1,5 inH2O |
| `coolant_pressure_psi` | Capstone | Derrateo por temperatura (2.7) | −7 psi |
| `oil_filter_dp_psi` | Capstone | Presión de aceite (2.8) | +0,6 psi |

### 1.3 Acompaña al IV, crónico y aceite

- **Acompaña al IV:** en las últimas 4 semanas, los días en que la señal empeora el IV de la unidad baja
  (Spearman diario ≥ 0,3, con al menos 8 días de 5 o más subidas). Una señal anormal que no acompaña al
  IV puede ser real, pero **no explica** la pérdida.
- **Crónico:** la señal también estaba anormal en la base (las 13 semanas, W−16 a W−4). Solo aplica a
  las señales que se comparan contra la flota: un cambio contra la propia historia es nuevo por
  definición y queda como "solo en la semana".
- **Aceite:** hay hallazgo si algún elemento de la causa
  - está **fuera de límite** (Condenatorio o Crítico, en la dirección de la causa; Marginal no cuenta)
    en una muestra desde 60 días antes de la semana hasta su último día, o
  - está **alto (o bajo) contra la flota**: el promedio de las muestras de la unidad desde el inicio de
    la base queda ≤ p10 / ≥ p90 de las muestras de su flota en ese periodo.

  En las causas que solo se ven en el aceite, y en las demás cuando no hubo telemetría en la semana,
  cuenta **solo el límite superado**.

### 1.4 Fuentes y condición comparable

| Dato | CDA (Cat 789C) | Capstone (Komatsu 830E) |
|---|---|---|
| Telemetría por minuto | `data/telemetry/silver/cda/Telemetry_Wide_With_States/` | `data/telemetry/silver/capstone/Telemetry_Wide_With_States/` (UTC, se pasa a hora de Chile) |
| Condición comparable | en movimiento (`GroundSpd` ≥ 3, `EngSpd` ≥ 900), cargado (`EstadoCarga` Cargado/Sobrecarga) y a fondo (`ThrottlPos` ≥ 95) | `EstadoMaquina = Potencia` |
| Aceite de motor | `data/oil/golden/cda/classified.parquet`, componente `motor` | `data/oil/golden/capstone/classified.parquet`, componente `motor diesel` |
| IV diario | `data/operation-performance/cda/gold/WeekNNYearYYYY/camion_dia.parquet` | `data/operation-performance/capstone/gold/WeekNNYearYYYY/camion_dia.parquet` |

### 1.5 Tablas de salida (capa de oro)

En `data/operation-performance/<cliente>/gold/WeekNNYearYYYY/`:

| Tabla | Una fila por | Qué trae |
|---|---|---|
| `verificacion.parquet` | unidad × causa | `hipotesis`, `causa`, `seccion`, `veredicto`, `telemetria`, `aceite`, `acompana_iv`, `cronico`, `desde`, `nota` |
| `verificacion_senales.parquet` | unidad × causa × señal | `senal`, `direccion`, `referencia` (`flota` o `propia`), `valor_unidad`, `mediana_flota`, `valor_base`, `pct_semana`, `pct_base`, `r_iv`, `anormal` |
| `verificacion_aceite.parquet` | unidad × causa × elemento | `elemento`, `media_unidad`, `mediana_flota`, `pct`, `n_fuera_limite`, `primera_fuera_limite` |
| `evidencia_senales.parquet`, `evidencia_aceite.parquet` | unidad × señal × día / muestra | series que muestra la evidencia por unidad del dashboard |

---

## 2. Causas evaluadas

| Sección | Causa | `hipotesis` | CDA (789C) | Capstone (830E) |
|---|---|---|---|---|
| 2.1 | Filtro de aire restringido | `filtro` | Sí | No (sin sensor de restricción) |
| 2.2 | Turbo degradado | `turbo` | Sí | Sí |
| 2.3 | Aftercooler sucio o con fuga | `aftercooler` | Sí | Sí |
| 2.4 | Inyector defectuoso / válvulas | `inyeccion` (CDA), `combustion` (Capstone) | Sí | Sí |
| 2.5 | Restricción de combustible | `combustible` | No (sin señal de combustible) | Sí |
| 2.6 | Desgaste interno / blow-by | `desgaste` | Sí | Sí |
| 2.7 | Derrateo por temperatura / refrigeración (radiador, ventilador, termostato) | `temperatura` | Sí | Sí |
| 2.8 | Presión de aceite baja | `presion_aceite` | Sí | Sí |
| 2.9 | Refrigerante en el aceite | `refrigerante` | Sí (aceite) | Sí (aceite) |

Cada señal se usa en una sola causa: la temperatura del aire de admisión (`RAftrclrTemp`, `imt_*`) va al
aftercooler y no al derrateo.

### 2.1 Filtro de aire restringido (solo CDA)

- **Qué pasa.** Entra menos aire: menos boost, mezcla rica, más temperatura de escape, menos potencia.
- **Cómo se ve.** IV que baja de a poco (el filtro se tapa con las horas) y se recupera al cambiarlo.
- **Señales (CDA), contra la flota.**
  - `AirFltr`, restricción del filtro (kPa), **alta**;
  - `restriccion_admision_kPa` = `AtmosPres − TrboInPres`, restricción en la entrada del turbo (kPa),
    **alta**.
- **Aceite.** Motor: `Silicio` alto = entra polvo (filtro roto, mal sellado o ducto suelto).
- **Lo que la descarta.** Restricción normal con boost bajo: el problema está después del filtro.
- **Revisar en terreno.** Indicador de restricción, estado y sello del filtro, ductos y abrazaderas.

> **Validación del mecánico**
> ¿Hay un valor de restricción del fabricante (kPa) para el 789C que reemplace la comparación con la
> flota? Respuesta: ______

### 2.2 Turbo degradado

- **Qué pasa.** Compresor sucio, álabes dañados, juego en el eje o turbina con depósitos: el turbo no
  comprime lo que debe.
- **Cómo se ve.** Boost bajo con restricción de admisión normal; escape más caliente; IV bajo en todas
  las rampas.
- **Señales CDA, contra la flota.** `BoostPres` (boost, kPa) **bajo** y `TrboOutPres` (salida del
  compresor, kPa) **baja**. En esta telemetría `BoostPres` = `TrboOutPres − AtmosPres`: las dos señales
  miden lo mismo con y sin la presión atmosférica.
- **Señales Capstone, contra la flota.** `turbo_speed_rpm` **baja**; `imp_media_psi`, presión de admisión
  (promedio de `imp_lb_psi` e `imp_rb_psi`), **baja**.
- **Aceite.** Motor: `Silicio` alto (polvo que erosiona el compresor).
- **Ejemplo.** Unidad 11 (CDA): boost 118 kPa contra 176 de la flota y salida del turbo 208 contra
  269 kPa (ambos p0), con admisión normal; bajo desde marzo; Silicio 12 en el aceite del 21-may →
  Confirmada.

> **Validación del mecánico**
> ¿Boost bajo con admisión normal deja solo el turbo, o puede ser una fuga en el circuito de admisión
> (que hoy no se puede separar en CDA)? ¿Qué se revisa primero (juego axial/radial, compresor)?
> Respuesta: ______

### 2.3 Aftercooler sucio o con fuga

- **Qué pasa.** El aire comprimido no se enfría: aire más caliente, menos denso, menos potencia y más
  temperatura en el motor; el ECM puede derratear.
- **Señales CDA, contra la flota.**
  - `RAftrclrTemp`, temperatura del posenfriador derecho (°C), **alta**;
  - `aftercooler_sobre_amb_C` = `RAftrclrTemp − AmbAirTemp`, cuánto queda sobre el ambiente (°C),
    **alta**. `AmbAirTemp` falta en varias unidades: entonces esta señal no tiene percentil y queda solo
    la primera.
- **Señales Capstone, contra la flota.**
  - `imt_media_c`, promedio de `imt_lbf_c`, `imt_lbr_c`, `imt_rbf_c`, `imt_rbr_c` (temperatura de
    admisión, °C), **alto**;
  - `imt_sobre_compresor_c`, ese promedio menos `compressor_intake_temp_c` (cuánto queda sobre la
    entrada del compresor, °C), **alto**.
- **Aceite.** No aplica.
- **Revisar en terreno.** Panal del aftercooler por fuera (barro, polvo), prueba de fuga.

> **Validación del mecánico**
> ¿Qué diferencia entre la admisión y el ambiente es normal en cada equipo? Respuesta: ______

### 2.4 Inyector defectuoso y válvulas

- **Qué pasa.** Un inyector que gotea, pulveriza mal o entrega de más o de menos desbalancea los
  cilindros: un cilindro más caliente o más frío, combustión incompleta, combustible que pasa al aceite.
  Una válvula que no asienta da un síntoma parecido; con estos datos no se separan.
- **Cómo se ve.** Diferencia de escape entre bancos o entre cilindros que aparece, se corrige con una
  intervención y vuelve si no se cambió la pieza correcta.
- **Señales CDA, contra la flota.** `dif_escape_abs_C`, diferencia de escape izquierda/derecha (°C):
  valor absoluto de la mediana diaria de `LtExhTemp − RtExhTemp`, **alta**. Solo hay temperatura por
  banco, no por cilindro.
- **Señales Capstone, contra la flota.** `egt_disp_c`, dispersión entre cilindros (máximo − mínimo de
  `egt_01_c` … `egt_16_c`, °C), **alta**. Las termocuplas bajo 50 °C se descartan como sensor muerto.
- **Aceite.** Motor: `Combustible` alto (CDA y Capstone) y `Viscocidad` baja (CDA) = dilución por
  combustible.
- **Cuidado con el sensor.** Una termocupla con lectura imposible (cientos de grados de diferencia, o un
  cambio de golpe de una semana a otra) infla la dispersión sin que haya falla. La verificación no la
  filtra: antes de intervenir, mirar la serie por cilindro (`escape.parquet`, `desv_vs_flota_c`).
  Ejemplo: CA-81 en W47, dispersión 317 °C contra 65 °C de la flota.
- **Revisar en terreno.** Prueba de corte de cilindros, inyector del banco caliente o frío, reglaje,
  continuidad de la termocupla.
- **Ejemplo.** Unidad 24 (CDA): diferencia de escape ~25 °C (flota ~4 °C); dilución por combustible el
  2-may (viscosidad 4,07); bajó tras una intervención en mayo y volvió desde el 8-jun.

> **Validación del mecánico**
> ¿Desde qué diferencia de escape izquierda/derecha (°C) intervendría en un 789C? ¿Con 16 cilindros
> (830E), cuánto desvío de un cilindro es inyector y cuánto válvula? Respuesta: ______

### 2.5 Restricción de combustible (solo Capstone)

- **Qué pasa.** Filtros tapados, pre-filtro con agua o bomba de transferencia débil: el motor no recibe
  el caudal que pide a plena carga.
- **Cómo se ve.** La presión en la entrada de la bomba baja (más vacío) a medida que se tapan los
  filtros, y se recupera al cambiarlos.
- **Señales Capstone, contra su historia.** `fuel_pump_intake_pressure_psi`, presión en la entrada de la
  bomba de combustible (psi), **baja**: cae 5 psi o más bajo su base. No se compara con la flota porque
  en la 830-E5 hay dos niveles (~42–55 y ~67–80 psi), probablemente dos configuraciones de bomba o de
  sensor, y los camiones del nivel bajo no son más lentos. En la 830E-1 MCRS falta en la mayoría de las
  unidades.
- **Señales CDA.** No hay señal de combustible: no se evalúa.
- **Aceite.** No aplica.
- **Revisar en terreno.** Filtros y pre-filtro de combustible (agua), bomba de transferencia, líneas de
  succión.
- **Ejemplo.** CA-49: 49–50 psi en W45–W49 contra 70 psi en su base.

> **Validación del mecánico**
> ¿Qué presión mínima en la entrada de la bomba da el fabricante para el 830E? ¿Los dos niveles de la
> 830-E5 son dos configuraciones de bomba o de sensor? Respuesta: ______

### 2.6 Desgaste interno / blow-by

- **Qué pasa.** Anillos, camisas o pistones gastados, o válvulas que no sellan: pasan gases de
  combustión al cárter, cae la compresión y la potencia.
- **Cómo se ve.** Pérdida gradual, a lo largo de meses, con la presión del cárter subiendo.
- **Señales CDA, contra su historia.** `CnkcasePres`, presión del cárter (kPa), **alta**: sube 0,3 kPa o
  más sobre su base. Ronda 0 y cambia de signo, así que una diferencia en % no sirve.
- **Señales Capstone, contra su historia.** `crankcase_pressure_inh2o`, presión del cárter (inH2O),
  **alta**: sube 1,5 inH2O o más sobre su base.
- **Aceite.** Motor: `Hierro` (camisas), `Cromo` (anillos) y `Aluminio` (pistones) altos.
- **Revisar en terreno.** Prueba de blow-by, compresión, boroscopía.

> **Validación del mecánico**
> ¿Qué aumento de presión del cárter indica blow-by en el 789C y en el 830E? ¿Hierro, Cromo y Aluminio
> son los metales correctos, o se agregan Plomo y Cobre (metales de biela y bancada)? Respuesta: ______

### 2.7 Derrateo por temperatura / refrigeración

- **Qué pasa.** Si el refrigerante o el aceite superan cierto valor, el ECM reduce el combustible para
  proteger el motor: baja la carga del motor y el torque aunque el operador acelere a fondo. Detrás suele
  estar la refrigeración: radiador sucio, ventilador o su embrague, termostato, o un sistema que pierde
  presión.
- **Cómo se ve.** Peor en subidas largas y días calurosos; carga del motor bajo la flota estando a fondo.
- **Señales CDA, contra la flota.** `EngCoolTemp`, temperatura del refrigerante (°C), **alta**.
- **Señales Capstone.**
  - contra la flota: `coolant_temp_c`, refrigerante (°C), **alta**; `oil_temp_c`, aceite (°C),
    **alta**; `engine_load_pct`, carga del motor (%), **baja** (no llega a su carga máxima);
  - contra su historia: `coolant_pressure_psi`, presión del refrigerante (psi), **baja**: cae 7 psi o
    más bajo su base (fuga o tapa del radiador; con menos presión el refrigerante hierve antes).
  - `fan_speed_rpm` no se usa: toma tres valores fijos (0, ~430 y ~780 rpm) según el estado del embrague.
- **Aceite.** No aplica.
- **Revisar en terreno.** Panal del radiador, ventilador y su embrague, termostato, tapa del radiador y
  fugas.
- **Ejemplo.** CA-84: refrigerante +4 °C y aceite +6 °C sobre la flota; carga del motor 93 % contra 99 %;
  ya estaba así en los 3 meses previos.

> **Validación del mecánico**
> ¿A qué temperatura de refrigerante o aceite empieza el derrateo del 830E y del 789C? Con esos valores
> la regla puede usar el límite del fabricante y no solo la flota. Respuesta: ______

### 2.8 Presión de aceite baja

- **Qué pasa.** Bomba gastada, filtro tapado, metales con juego o aceite diluido: baja la presión. Algunos
  ECM protegen el motor reduciendo potencia; además es una falla grave en sí.
- **Señales CDA.**
  - contra la flota: `EngOilPres`, presión de aceite del motor (kPa), **baja** (cargado y a fondo, con
    rpm parecidas entre unidades);
  - contra su historia: `EngOilFltr`, diferencial del filtro de aceite (kPa), **alto**: sube 3 kPa o más
    sobre su base. La columna viene vacía en 2026, así que hoy no aporta; el umbral se calibra cuando
    llegue el dato.
- **Señales Capstone.**
  - contra la flota: `rifle_oil_pressure_psi`, presión en la galería principal (psi), **baja**;
  - contra su historia: `oil_filter_dp_psi`, diferencial del filtro de aceite (psi), **alto**: sube
    0,6 psi o más sobre su base. En la 830E-1 MCRS hay dos niveles (~0–3 y ~12–17 psi), por eso no se
    compara con la flota.
- **Aceite.** No se usa para confirmarla. La dilución por combustible (2.4) también baja la presión.
- **Revisar en terreno.** Manómetro de taller, filtro, bomba, nivel y viscosidad del aceite.

> **Validación del mecánico**
> ¿Qué presión mínima a plena carga da el fabricante para cada motor? ¿Desde qué diferencial el filtro
> de aceite está tapado? Respuesta: ______

### 2.9 Refrigerante en el aceite

- **Qué pasa.** Junta de culata, camisa o enfriador de aceite con fuga: el glicol degrada el aceite y
  puede dañar metales de biela y bancada. No siempre baja el rendimiento al principio.
- **Señales.** Ninguna de telemetría: solo aceite de motor, `Sodio` y `Potasio` (aditivos del
  refrigerante) **fuera de límite** en los 60 días antes de la semana. Estar alto contra la flota no basta.
- **Veredicto.** Con un límite superado queda **Hallazgo en aceite**: es un riesgo para el motor (una
  orden de trabajo), pero el aceite solo no dice si explica la pérdida de rendimiento.
- **Revisar en terreno.** Prueba de presión del sistema de refrigeración, enfriador de aceite, nivel de
  refrigerante.
- **Ejemplo.** CA-83: Sodio 29 y Potasio 24 el 25-oct, cambio de aceite el 26-oct, Potasio de nuevo sobre
  el límite el 18-nov. Su semana mala (W43) coincide, pero eso solo no prueba que la explique.

> **Validación del mecánico**
> ¿Sodio/Potasio sobre el límite sin glicol informado es suficiente para sospechar fuga, o puede venir
> del aceite nuevo o del agua de lavado? Respuesta: ______

---

## 3. Veredictos

Para cada causa se aplica la primera regla que se cumple. Una señal "se pudo comparar" si tuvo percentil
contra la flota o, en las de referencia propia, semana y base (1.2).

| # | Cuándo | Veredicto |
|---|---|---|
| 1 | Ninguna señal se pudo comparar y no hay muestras de aceite de la unidad | **Sin datos** |
| 2 | La causa tiene señales y ninguna se pudo comparar (sin telemetría, la causa no se descarta) | **Hallazgo en aceite** si una muestra superó un límite; si no, **Sin datos** |
| 3 | Alguna señal anormal **y** el aceite apunta a la misma causa | **Confirmada** |
| 4 | Alguna señal anormal que acompaña al IV | **Apoyada** |
| 5 | Refrigerante en el aceite: Sodio o Potasio fuera de límite | **Hallazgo en aceite** |
| 6 | Alguna señal anormal que no acompaña al IV: existe, pero no explica la pérdida | **Parcial** |
| 7 | Si no: las señales están normales. El aceite solo no basta para una causa que debería verse en la telemetría | **Descartada** |

**Confirmada** y **Apoyada** explican la pérdida de rendimiento. **Hallazgo en aceite** y **Parcial** no:
son algo real que revisar, pero nada lo liga a los días lentos. **Confirmada** significa que dos fuentes
de datos coinciden, no que la causa esté reparada: todas se cierran en terreno, con la orden de trabajo.

Orden en la tarjeta de la unidad: Confirmada, Apoyada, Sin causa mecánica (sección 4), Hallazgo en aceite,
Parcial, Descartada, Sin datos.

---

## 4. Pérdida de rendimiento sin causa mecánica

Si una unidad está en **Revisar** (IV relativo < 0,97) y **ninguna** causa de la sección 2 queda
**Confirmada** o **Apoyada**, se agrega a la unidad la fila:

- **Causa:** "Pérdida de rendimiento no justificada por la mecánica del motor" (`sin_causa_mecanica`).
- **Veredicto:** **Sin causa mecánica**. Va primera en la tarjeta de la unidad.
- **Texto:** cuántas causas del motor tenían datos y cómo quedaron, por ejemplo "8 de 8 causas del motor
  con datos y ninguna explica la pérdida (Confirmada o Apoyada): 7 descartada, 1 parcial".
- **Nota:** dónde seguir buscando, fuera del motor: dato (payload, pendiente), operación (carga, camino,
  operador) y tren de potencia o propulsión. Nombra las causas Parcial y los Hallazgos en aceite.
- Si **ninguna** causa tuvo datos, la fila queda **Sin datos**: no se puede decir si la mecánica la
  explica (pasa, por ejemplo, con una semana de telemetría incompleta).

Las unidades en Seguimiento, Conforme o Sin datos suficientes no llevan esta fila.

> **Validación del mecánico**
> ¿Son estas las causas del motor que revisaría primero ante un camión lento? ¿Falta alguna que se pueda
> medir con las señales disponibles? Respuesta: ______

---

## 5. Checklist de validación con el mecánico

- [ ] ¿Las 8 causas de cada cliente son las correctas para empezar?
- [ ] ¿Las señales de cada causa son las que miraría? ¿Falta alguna?
- [ ] ¿Qué causas deberían usar un límite del fabricante en vez de la comparación con la flota? (anotar valor)
- [ ] ¿Los cambios mínimos contra la historia del camión (tabla de 1.2) son razonables?
- [ ] ¿Qué se revisa en terreno para cerrar cada causa, y cuánto tarda?
- [ ] Unidades con "Sin causa mecánica" repetida (CA-55, CA-93 en Capstone): ¿coincide con lo que se ve en el camión?

---

## Anexo técnico (para quien mantiene el código)

Lo que hace hoy el código de `verificacion/`. Si cambia una regla, se corrige aquí y se sube
`REGLAS_VERSION` en `catalogo.py`.

### A.1 Cómo corre

```powershell
python -m verificacion.cda                                   # las 2 últimas semanas presentes en oro
python -m verificacion.capstone --semanas 2026-W46 2026-W47 --force
python -m pipeline                                           # la corre después de oro, antes del respaldo
python -m pytest tests/test_verificacion.py tests/test_evidencia.py
```

- **Lugar en el pipeline:** `bronce → plata → oro → verificacion → respaldo S3`. Oro reemplaza la carpeta
  de la semana al reprocesar, así que la verificación corre siempre después. El pipeline la omite, sin
  fallar, si no encuentra los datos externos (A.2).
- **Opciones:** `--semanas AAAA-WNN …`, `--ultimas N` (por defecto 2) y `--force`, que recalcula las
  señales diarias de las semanas evaluadas (la última suele venir parcial).
- **Módulos:**
  - `catalogo.py`: causas, constantes y etiquetas de las señales;
  - `senales.py`: lectura de la wide y señales diarias;
  - `reglas.py`: reglas y veredictos, sin leer archivos, para probarlos con datos sintéticos;
  - `evidencia.py`: series que grafica el dashboard y traza de las fuentes;
  - `comun.py`: carga de fuentes y línea de comandos.
- **Salida:** en la carpeta de la semana de oro de este repositorio, `data/oro/<cliente>/WeekNNYearYYYY/`.
  El respaldo la sube con oro a S3 (`MultiTechnique Alerts/operation-performance/<cliente>/gold/`, que el
  dashboard ve como `data/operation-performance/<cliente>/gold/`) y copia la traza en el `manifest.json`.
- **Caché:** `data/verificacion/<cliente>/senales_dia_v3/WeekNNYearYYYY.parquet` (`[verificacion].cache`),
  una fila por unidad, día y grupo. La carpeta lleva versión; las anteriores ya no se leen.

### A.2 Fuentes

`[verificacion].datos_externos` en `config.toml` es la raíz `<ext>`: en local, la carpeta `data/` del
dashboard, espejo de `MultiTechnique Alerts/` en S3. Leer `<ext>` directo desde S3 no está implementado:
en el contenedor la etapa se omite. La verificación nunca escribe en `<ext>`.

| Dato | Para qué | Ruta |
|---|---|---|
| Telemetría wide (1 minuto) | Señales del motor | `<ext>/telemetry/silver/<cliente>/Telemetry_Wide_With_States/WeekNNYearYYYY.parquet` |
| Aceite | Confirmar causas; refrigerante en el aceite | `<ext>/oil/golden/<cliente>/classified.parquet` (componente: `componentNameNormalized`) |
| `camiones` (oro) | Unidades de la semana, su flota, `decision` e `iv_rel_p50` | `data/oro/<cliente>/WeekNNYearYYYY/camiones.parquet` |
| `camion_dia` (oro) | IV diario para la correlación | `data/oro/<cliente>/WeekNNYearYYYY/camion_dia.parquet` |
| `pasadas_eval`, `escape` (oro, Capstone) | Solo las hipótesis excluidas (A.7) | `data/oro/capstone/WeekNNYearYYYY/` |

Las señales salen de la wide y no del bronce: la wide tiene todas las señales (al bronce de CDA le faltan
12) y la historia que pide la base de 13 semanas. Su costo es el atraso: una semana sin wide deja las
causas en "Sin datos" hasta reprocesarla con `--force`.

**Nombres de unidad.** CDA escribe la unidad distinto en cada fuente (`11` en oro, `T_11` en la wide y el
aceite): por dentro todo se lleva a `T_<n>` y las tablas de salida usan el formato de oro (`11`).
Capstone usa `CA-NN` en todas. La flota de cada unidad es la última que trae `camiones`; CDA tiene una
sola.

### A.3 Ventanas

Para la semana evaluada **W** (semana ISO, lunes a domingo, hora de Chile):

| Ventana | Días | Para qué |
|---|---|---|
| Semana | W | Valor de la unidad y percentil |
| Correlación | W−3 a W (28 días) | Spearman entre señal e IV; series de la evidencia |
| Base | W−16 a W−4 (13 semanas) | Crónico; referencia propia (1.2) |
| Aceite, límite | del lunes de W − 60 días al domingo de W | Muestras fuera de límite |
| Aceite, flota | del inicio de la base al domingo de W | Promedio de la unidad contra la flota; evidencia de aceite |

Cada corrida necesita 17 semanas de señales diarias (W−16 a W) y 4 de `camion_dia`. Con menos de 8 días
de IV en la correlación, ninguna causa puede quedar Apoyada.

### A.4 Señales diarias

1. **Limpieza al leer la wide:** los valores ≤ −1000 pasan a nulo; en Capstone también las termocuplas
   `egt_NN_c` bajo 50 °C y un 0 exacto en `crankcase_pressure_inh2o` y `fuel_pump_intake_pressure_psi`.
   La hora de Capstone (UTC) se pasa a `America/Santiago` antes de sacar el día. Se lee también el
   comienzo del archivo de la semana siguiente, por el cambio de hora.
2. **Condición comparable** (1.4): grupo `plena` en CDA (en movimiento, cargado y a fondo) y `pot` en
   Capstone (`EstadoMaquina = Potencia`). CDA agrega además el grupo `oper` (solo en movimiento), que usan
   las hipótesis excluidas.
3. **Derivadas, por minuto:** `restriccion_admision_kPa`, `aftercooler_sobre_amb_C` y
   `dif_escape_izq_der_C` (CDA); `imp_media_psi`, `imt_media_c`, `imt_sobre_compresor_c` y `egt_disp_c`
   (Capstone). Las fórmulas están en la sección 2.
4. **Agregado:** mediana diaria por unidad, día y grupo, más los minutos. Después, en CDA,
   `dif_escape_abs_C` = |mediana diaria de `dif_escape_izq_der_C`|.

### A.5 Constantes (`catalogo.py`)

| Constante | Valor | Uso |
|---|---|---|
| `UMBRAL_IV` | 0,97 | Rinde bajo cuando falta la decisión de oro (4) |
| `MIN_PASADAS` | 5 | Subidas para que un día de IV cuente |
| `PCT_BAJO` / `PCT_ALTO` | 10 / 90 | Anormal contra la flota; aceite contra la flota |
| `MIN_DESVIO` | 0,03 | Anormal contra la flota |
| `MIN_UNIDADES` | 4 | Unidades con dato para dar percentil, contando la evaluada |
| `MIN_DIAS_SEMANA` | 3 | Días con dato de la unidad en un periodo |
| `MIN_DIAS_R` / `MIN_R` | 8 / 0,3 | Acompaña al IV |
| `SEMANAS_CORRELACION` / `SEMANAS_BASE` | 4 / 13 | Ventanas (A.3) |
| `ACEITE_DIAS` | 60 | Aceite fuera de límite |
| `NIVELES_LIMITE` | Condenatorio, Crítico | Límites de aceite que cuentan |
| `REFERENCIA_PROPIA` | tabla de 1.2 | Cambio mínimo contra la historia de la unidad |
| `CERO_SIN_DATO` | `crankcase_pressure_inh2o`, `fuel_pump_intake_pressure_psi` | Un 0 exacto es "sin sensor" |
| `EGT_MIN_C` | 50 °C | Termocupla muerta |
| `CENTINELA` | ≤ −1000 | Sin dato |
| `MIN_BANDA_UNIDADES` | 3 | Banda de la flota en la evidencia |

### A.6 Tablas de salida

Se evalúan **todas las unidades de `camiones` de la semana**, no solo las que están en Revisar, para que el
dashboard muestre la tarjeta de cualquier unidad. Los números de los textos usan punto decimal
(`118.4 vs 176.1 kPa`).

**`verificacion.parquet`**: una fila por unidad y causa, más la fila `sin_causa_mecanica` (sección 4).

| Columna | Contenido |
|---|---|
| `semana`, `unidad`, `flota` | Como en oro |
| `hipotesis`, `causa`, `seccion` | Id de la causa, su nombre y su sección en este documento |
| `veredicto`, `orden` | Veredicto (sección 3) y su orden en la tarjeta |
| `telemetria` | Señales anormales en palabras ("Presión de sobrealimentación 118 vs 176 kPa (p0)", "… vs … (su historia)"), "normal contra la flota", "normal contra su historia" o "—" |
| `aceite` | "Silicio 12.0 fuera de límite (21-may)", "Silicio p95 de la flota", "normal (N muestras)", "sin muestras de motor" o "—" |
| `acompana_iv`, `dias_correlacion` | Si alguna señal anormal acompaña al IV (nulo sin señal anormal) y los días de la correlación |
| `cronico`, `desde` | Crónico (nulo sin señal anormal o sin historia); "crónico (ya en los 3 meses previos)", "solo en la semana", "sin historia" o "aceite DD-mmm" |
| `nota` | "anormal, pero no acompaña al IV", "riesgo para el motor; …" o, en la fila sin causa, dónde seguir buscando |
| `fecha_aceite` | Primera muestra fuera de límite |
| `iv_rel_semana`, `decision` | Copiados de `camiones`, para filtrar sin unir |
| `reglas_version`, `generado` | Versión de las reglas y fecha de cálculo (UTC) |

**`verificacion_senales.parquet`**: una fila por unidad, causa y señal.

| Columna | Contenido |
|---|---|
| `semana`, `unidad`, `hipotesis` | Llave hacia `verificacion` |
| `senal`, `direccion`, `unidad_medida` | Código de la wide o derivada; `alto` o `bajo`; kPa, °C, … |
| `referencia` | `flota` o `propia` (1.2) |
| `valor_unidad` | Mediana de la unidad en la semana |
| `mediana_flota`, `pct_semana` | Mediana del resto de su flota y percentil de la unidad. En `propia` son solo informativos, y nulos con menos de 4 unidades |
| `valor_base` | En `propia`: mediana de la unidad en su base; nula sin historia |
| `pct_base` | En `flota`: percentil en la base (crónico) |
| `r_iv`, `dias_r` | Correlación orientada (> 0 = el IV baja cuando la señal empeora) y sus días |
| `anormal` | Regla de 1.2 |
| `umbral_pct` | En `flota`: valor que la unidad debe cruzar para quedar en el p10 (bajo) o p90 (alto) del resto de la flota |
| `umbral_desvio` | En `flota`: mediana del resto × (1 − 0,03) si es bajo, × (1 + 0,03) si es alto. En `propia`: `valor_base` ∓ el cambio mínimo |
| `grupo`, `condicion` | Condición comparable con que se midió, en código y en palabras |

Como la regla contra la flota exige los dos umbrales, la línea que decide es la más exigente: la menor si
es bajo y la mayor si es alto. Son umbrales de rendimiento, no los límites de alerta de la telemetría.

**`verificacion_aceite.parquet`**: una fila por unidad, causa y elemento: `componente`, `elemento`,
`media_unidad`, `mediana_flota`, `pct` (contra las muestras de la flota, 1.3), `n_fuera_limite` (muestras
fuera de límite en la ventana de 60 días) y `primera_fuera_limite`.

**`evidencia_senales.parquet`**: una fila por unidad, señal y día de la ventana de correlación, con cada
señal del catálogo del cliente y el IV (`iv_rel_p50`). La mediana de `valor` en los días `en_semana` es
`valor_unidad`.

| Columna | Contenido |
|---|---|
| `semana`, `unidad`, `flota`, `senal`, `dia` | |
| `grupo` | `plena`, `pot` o `iv` |
| `en_semana` | El día cae en la semana evaluada |
| `valor`, `n` | Mediana diaria de la unidad; minutos de la wide o subidas del IV que la sostienen |
| `cuenta` | El día entra a la regla: IV con 5 o más subidas; el resto, con valor |
| `flota_p10`, `flota_p25`, `flota_p50`, `flota_p75`, `flota_p90`, `flota_n` | Distribución del resto de su flota ese día; nulos con menos de 3 camiones más |
| `referencia` | Hoy siempre nula: era la línea del payload, que está excluido (A.7) |
| `fuente` | Archivo de origen, relativo a `<ext>` (`datos_externos/...`) o a `data/` (`oro/...`) |

**`evidencia_aceite.parquet`**: una fila por unidad, elemento y muestra, desde el inicio de la base:
`componente`, `elemento`, `fecha_muestra`, `numero_muestra`, `valor`, `nivel_limite`, `valor_limite` y
`sentido` (el límite superado, nulos si no superó ninguno), `cuenta` (Condenatorio o Crítico, en la
dirección de la causa y dentro de los 60 días: su suma por elemento es `n_fuera_limite`) y `fuente`.

Las dos tablas de evidencia van ordenadas por unidad, con un *row group* por unidad: el dashboard lee
solo la unidad del clic con un filtro.

**`verificacion_fuentes.json`**: `reglas_version`, `generado_utc`, `especificacion`, `ventanas`
(semana, correlación, base y desde cuándo cuenta el aceite), `condiciones`, `tablas` (filas de cada
tabla) y `fuentes` (cada archivo leído, con su tamaño y fecha). El respaldo la copia en la sección
`verificacion` del `manifest.json`.

### A.7 Hipótesis excluidas

`catalogo.EXCLUIDAS` guarda 5 hipótesis ya programadas que no son mecánica del motor: transmisión y
payload erróneo (CDA); sobrecarga, propulsión/freno y termocupla (Capstone). Sus reglas siguen en
`reglas.py` y en los tests, pero `verificar()` no las evalúa. Por ellas la verificación todavía arma el
grupo `oper` en CDA y lee `pasadas_eval` y `escape` en Capstone. Sin la de termocupla, una termocupla con
lectura imposible puede dejar `combustion` Apoyada (2.4).

### A.8 Pendientes

- Validación con el mecánico (sección 5).
- Leer los datos externos desde S3: hasta entonces, en el contenedor la etapa se omite.
- Atraso de la wide: la semana se publica con "Sin datos" en las causas de telemetría y se reprocesa con
  `--force` cuando llega.
- Archivos de Capstone cortados (PLAN.md, Pendientes 4): días con datos solo hasta ~09:15 sesgan la
  mediana diaria hacia el turno de noche. Afecta igual a toda la flota.
- Mantenciones: no se cruzan; la causa se cierra en terreno, con la orden de trabajo.
