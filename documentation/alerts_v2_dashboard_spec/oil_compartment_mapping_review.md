# Alerts: oil compartment of each alert component - table for review

**Spec 1, change 4** · 2026-12-04 · status: **for review by the requirement owner before release**

The Vista Detallada of an alert now always shows an "Análisis de aceite" section. When the alert does not reference an oil sample, it shows the unit's **last sample of the oil compartment that belongs to the alert's component**. This document is the table that decides which compartment that is. The table lives in `config/alert_oil_compartments.yaml` (one row per alert `sistema` + `componente` pair); it is read when the file changes, so rows can be added or corrected without a release.

## What is asked of the reviewer

1. Confirm the **mapped** rows (Capstone, CDA and the EMIN rows in section 4.1).
2. Decide the **unmapped on purpose** rows (section 3.2): they are left without a compartment because one `sistema` + `componente` pair could belong to more than one.
3. For EMIN, fill the **pending** rows (section 4.2) gradually, starting from the ones with most alerts. Each row needs exactly one compartment from the list in section 5, or "none" when the component has no oil of its own (a sensor, a solenoid, a data link).

Until a pair has a compartment, its alerts show "Sin muestra: componente sin compartimento de aceite asociado". Nothing is guessed from similar names.

## 1. Summary

Counts are the alerts in the weekly partitions on disk (`alerts/golden/<client>/`), not an extract of production.

| Client | Alerts | Alert periods | Pairs | Mapped | Unmapped on purpose | Pending | Alerts that get a compartment |
|---|---|---|---|---|---|---|---|
| Capstone | 6,366 | 2025-07-12 to 2026-11-30 | 19 | 19 | 0 | 0 | 100% |
| CDA | 152 | 2025-01-02 to 2026-07-09 | 7 | 4 | 3 | 0 | 84% |
| EMIN | 782 | 2025-01-01 to 2026-12-04 | 118 | 8 | 0 | 110 | 15% |

## 2. Capstone - complete

One oil compartment (`MOTOR DIESEL`, 3,906 samples) and one system (`motor`). All 19 component values are engine parts, so every pair maps to it.

| sistema | componente | alerts | oil compartment |
|---|---|---|---|
| motor | admission_lbf | 1204 | MOTOR DIESEL |
| motor | admission_lbr | 394 | MOTOR DIESEL |
| motor | admission_rbf | 340 | MOTOR DIESEL |
| motor | admission_rbr | 265 | MOTOR DIESEL |
| motor | cooling | 448 | MOTOR DIESEL |
| motor | cylinder_01 | 29 | MOTOR DIESEL |
| motor | cylinder_02 | 2 | MOTOR DIESEL |
| motor | cylinder_03 | 67 | MOTOR DIESEL |
| motor | cylinder_05 | 5 | MOTOR DIESEL |
| motor | cylinder_10 | 4 | MOTOR DIESEL |
| motor | cylinder_11 | 2 | MOTOR DIESEL |
| motor | cylinder_14 | 10 | MOTOR DIESEL |
| motor | ecu | 234 | MOTOR DIESEL |
| motor | engine | 344 | MOTOR DIESEL |
| motor | engine_banks | 1276 | MOTOR DIESEL |
| motor | fan | 10 | MOTOR DIESEL |
| motor | lubrication | 973 | MOTOR DIESEL |
| motor | turbo | 119 | MOTOR DIESEL |
| motor | turbo_banks | 640 | MOTOR DIESEL |

Residual risk: a component value that appears in the future (for example `cylinder_04`) has no row until it is added.

## 3. CDA - complete, three pairs left unmapped on purpose

### 3.1 Mapped

The six component values are `MOTOR`, `TRANSMISION`, `CONVERTIDOR`, `DIFERENCIAL TRASERO`, `MANDO FINAL TRASERO DERECHO` and `MANDO FINAL TRASERO IZQUIERDO`. None is a brake or steering part, yet there are `Frenos` and `Direccion` alerts, so each pair was checked against the alerts that carry it.

| sistema | componente | alerts | oil compartment |
|---|---|---|---|
| Motor | MOTOR | 108 | `motor` |
| Tren de Fuerza | CONVERTIDOR | 2 | `convertidor` |
| Tren de Fuerza | DIFERENCIAL TRASERO | 4 | `diferencial trasero` |
| Tren de Fuerza | TRANSMISION | 13 | `transmision` |

### 3.2 Unmapped on purpose (decision needed)

| sistema | componente | alerts | what the alerts carry | why it is not mapped |
|---|---|---|---|---|
| Direccion | TRANSMISION | 3 | Direccion / ['StrgOilTemp'] (3) | Steering alerts recorded under the component `TRANSMISION`: the compartment could be `transmision` (what the component says) or `sistema de direccion` (what the alert is about). |
| Frenos | MANDO FINAL TRASERO DERECHO | 10 | Freno Delantero Derecho / ['RtFBrkTemp'] (7); Freno Trasero Derecho / ['RtRBrkTemp'] (3) | The component is a final drive, not a brake. Front-brake and rear-brake alerts carry the same component value, so it cannot name one compartment. |
| Frenos | MANDO FINAL TRASERO IZQUIERDO | 12 | Freno Delantero Izquierdo / ['LtFBrkTemp'] (10); Freno Trasero Izquierdo / ['LtRBrkTemp'] (2) | The component is a final drive, not a brake. Front-brake and rear-brake alerts carry the same component value, so it cannot name one compartment. |

Options for each: map it to one compartment, or keep it unmapped. A fix at the source (the component the pipeline writes for brake and steering alerts) would also settle it.

## 4. EMIN - partial, completed gradually

118 (sistema, componente) pairs over 117 distinct component values, against 23 oil compartments. Only the components that name the fluid or part of one compartment were mapped.

### 4.1 Mapped (to confirm)

| sistema | componente | alerts | oil compartment |
|---|---|---|---|
| Sistema de Frenado | Freno Estacionamiento | 3 | `freno de estacionamiento` |
| Sistema de Motor | Nivel Aceite Motor | 59 | `motor` |
| Sistema de Motor | Refrigerante | 22 | `refrigerante` |
| Sistema de Motor | Aceite Motor | 9 | `motor` |
| Tren de Fuerza | Aceite Transmisión | 14 | `transmision` |
| Tren de Fuerza | Retardador | 5 | `retardador` |
| Tren de Fuerza | Sensor Temperatura Aceite Transmisión | 2 | `transmision` |
| Tren de Fuerza | Temperatura Aceite Transmisión | 1 | `transmision` |

Points to confirm: `Aceite Transmisión` is mapped to `transmision`, not to `caja cambio` (some units have both compartments). `Refrigerante` under `Sistema de Motor` is mapped to `refrigerante`, not to `refrigerante inversor de corriente`.

### 4.2 Pending

110 pairs, 667 of 782 alerts (85%). Most are sensors, solenoids and data links with no oil of their own; the ones that may have a compartment are the fluids and mechanical parts (for example `Aceite Convertidor`, `Aceite Hidráulico`, `Temperatura Aceite Eje`, `Rotación`).

| sistema | componente | alerts | oil compartment (owner) |
|---|---|---|---|
| Sistema de Frenado | Freno | 53 | |
| Equipo | Neumáticos | 41 | |
| Sistema de Motor | Tanque DEF | 39 | |
| Sistema de Frenado | EBS | 36 | |
| Implemento / Herramienta de Trabajo | Sensor Ángulo Brazo | 23 | |
| Tren de Fuerza | Voltaje Sistema Eléctrico | 23 | |
| Sistema de Motor | DEF | 22 | |
| Tren de Fuerza | Aceite Convertidor | 21 | |
| Sistema de Motor | Calentador Tanque 1 DEF Postratamiento No. 1 | 18 | |
| Sistema de Motor | Válvula EGR | 16 | |
| Sistema de Motor | Suministro Corriente Eléctrica CD 8 Voltios | 15 | |
| Sistema Electrónico y Comunicaciones | Enlace Datos | 13 | |
| Sistema Electrónico y Comunicaciones | Enlace Datos N.º 3 SAE J1939 | 13 | |
| Sistema de Motor | DPF | 13 | |
| Tren de Fuerza | Interruptor Freno Estacionamiento | 13 | |
| Sistema de Motor | Sensor Presión Refrigerante Circuito Separado | 12 | |
| Sistema de Motor | Sensor Presión Aire Entrada Turbocompresor | 11 | |
| Sistema de Frenado | ABS | 10 | |
| Sistema de Motor | Accionador Turbo VGT | 10 | |
| Sistema de Motor | Sistema Regeneración Postratamiento | 9 | |
| Sistema de Motor | Solenoide Válvula Retorno DEF Postratamiento No. 1 | 9 | |
| Tren de Fuerza | Solenoide Freno Secundario | 9 | |
| Sistema Electrónico y Comunicaciones | Enlace Datos SAE J1939 | 8 | |
| Sistema de Motor | Sensor Presión Diferencial DPF N.º 1 | 8 | |
| Sistema Electrónico y Comunicaciones | Enlace Despliegue Datos | 7 | |
| Sistema de Motor | ECM | 7 | |
| Tren de Fuerza | Sensor Posición Palanca Transmisión | 7 | |
| Equipo | Depósito Grasa | 6 | |
| Sistema de Motor | Bomba DEF | 6 | |
| Sistema de Motor | Sensor Nivel Refrigerante | 6 | |
| Tren de Fuerza | Control Electrónico Dirección | 6 | |
| Tren de Fuerza | Solenoide Embrague | 6 | |
| Sistema Hidráulico | Solenoide Levantamiento Pesado | 5 | |
| Sistema de Motor | Nivel Combustible | 5 | |
| Sistema de Motor | Sensor 5 Voltios Suministro Corriente CD | 5 | |
| Sistema de Motor | Sensor Temperatura Admisión DPF N.º 1 | 5 | |
| Sistema de Motor | Sensor Temperatura Gas Entrada Catalizador SCR Postratamiento N.º 1 | 5 | |
| Tren de Fuerza | Sensor N.º 1 Posición Control Dirección | 5 | |
| Sistema de Motor | PostEnfriador | 4 | |
| Sistema de Motor | Sistema SCR | 4 | |
| Tren de Fuerza | Indicador Voltaje Peligroso | 4 | |
| Tren de Fuerza | Sensor Presión Aceite Bomba Dirección N.º 2 | 4 | |
| Tren de Fuerza | Solenoide Freno Estacionamiento | 4 | |
| Estación del Operador - Cabina | Sensor En Asiento Operador | 3 | |
| Sistema Electrónico y Comunicaciones | Tablero Interruptores | 3 | |
| Sistema Hidráulico | Retorno Solenoide N.º 5 | 3 | |
| Sistema Hidráulico | Rotación | 3 | |
| Sistema Hidráulico | Solenoide Bomba Hidráulica Principal N.º 1 | 3 | |
| Sistema Hidráulico | Solenoide Bomba Hidráulica Principal N.º 2 | 3 | |
| Sistema de Frenado | Remolque | 3 | |
| Sistema de Motor | Bomba Combustible | 3 | |
| Sistema de Motor | Carga | 3 | |
| Sistema de Motor | Configuración | 3 | |
| Sistema de Motor | Postratamiento | 3 | |
| Sistema de Motor | Riel Dosificador Inyector | 3 | |
| Sistema de Motor | Sensor Calidad Fluidos Tanque DEF Postratamiento No. 1 | 3 | |
| Sistema de Motor | Sensor Posición Acelerador | 3 | |
| Sistema de Motor | Sensor Presión Admisión DPF N.º 1 | 3 | |
| Sistema de Motor | Válvula Mariposa Admisión | 3 | |
| Tren de Fuerza | Calado Transmisión | 3 | |
| Tren de Fuerza | Control N.º 1 Convertidor Potencia | 3 | |
| Tren de Fuerza | Sensor N.º 2 Posición Control Dirección | 3 | |
| Tren de Fuerza | Temperatura Aceite Eje | 3 | |
| Estación del Operador - Cabina | Control Crucero | 2 | |
| Sistema Electrónico y Comunicaciones | Módulo Entrada/salida N.º 1 | 2 | |
| Sistema de Motor | Conducto Combustible | 2 | |
| Sistema de Motor | Inyección | 2 | |
| Sistema de Motor | Múltiple | 2 | |
| Sistema de Motor | Presión Múltiple Admisión | 2 | |
| Sistema de Motor | Sensor EGR | 2 | |
| Sistema de Motor | Sensor Temperatura PostEnfriador | 2 | |
| Sistema de Motor | Sensor Temperatura Salida Turbina Turbocompresor No. 1 Motor | 2 | |
| Sistema de Motor | Suministro Voltaje | 2 | |
| Sistema de Motor | Válvula Control EGR | 2 | |
| Tren de Fuerza | C2 | 2 | |
| Tren de Fuerza | Embrague | 2 | |
| Tren de Fuerza | Sistema Eléctrico | 2 | |
| Equipo | Lámpara Advertencia Trasera | 1 | |
| Implemento / Herramienta de Trabajo | Sensor Paso Máquina | 1 | |
| Implemento / Herramienta de Trabajo | Sensor Ángulo Chasis | 1 | |
| Sistema Electrónico y Comunicaciones | TCU | 1 | |
| Sistema Hidráulico | Aceite Hidráulico | 1 | |
| Sistema Hidráulico | Bomba | 1 | |
| Sistema Hidráulico | Solenoide Rotación Derecha | 1 | |
| Sistema de Motor | Accionador Restrictor | 1 | |
| Sistema de Motor | Accionador Válvula Dosificación No. 1 DEF En Postratamiento No. 1 | 1 | |
| Sistema de Motor | Acelerador Deceleración | 1 | |
| Sistema de Motor | Calentador Tubería N.º 1 DEF Postratamiento N.º 1 | 1 | |
| Sistema de Motor | Calentador Tubería N.º 2 DEF Postratamiento N.º 1 | 1 | |
| Sistema de Motor | Calentador Tubería N.º 3 DEF Postratamiento N.º 1 | 1 | |
| Sistema de Motor | Cárter Sin Entrada Inyección | 1 | |
| Sistema de Motor | Luz Falla Motor (MIL) | 1 | |
| Sistema de Motor | Módulo Sensor Temperatura DPF Postratamiento | 1 | |
| Sistema de Motor | Sensor Presión Bomba DEF No. 1 Postratamiento No. 1 | 1 | |
| Sistema de Motor | Sensor Presión Carril Combustible | 1 | |
| Sistema de Motor | Sensor Temperatura DEF | 1 | |
| Sistema de Motor | Sensor Temperatura EGR | 1 | |
| Sistema de Motor | Sensor Velocidad Turbo | 1 | |
| Sistema de Motor | Temperatura Múltiple Admisión | 1 | |
| Sistema de Motor | Unidad Dosificación DEF | 1 | |
| Sistema de Motor | Voltaje Sistema Eléctrico | 1 | |
| Tren de Fuerza | C4 | 1 | |
| Tren de Fuerza | Interruptor Izquierdo Freno Secundario | 1 | |
| Tren de Fuerza | Módulo Control Convertidor Potencia | 1 | |
| Tren de Fuerza | Sensor N.º 1 Posición Selector Dirección | 1 | |
| Tren de Fuerza | Sensor N.º 1 Velocidad Motor Dirección | 1 | |
| Tren de Fuerza | Sensor N.º 2 Posición Selector Dirección | 1 | |
| Tren de Fuerza | Sensor Posición Pedal Derecho | 1 | |
| Tren de Fuerza | Sensor Posición Pedal Freno Servicio | 1 | |
| Tren de Fuerza | Sensor Presión Aceite Bomba Dirección N.º 1 | 1 | |

## 5. Oil compartments per client

`componentName` as the oil report stores it; samples and units are from `oil/golden/<client>/classified.parquet`.

**Capstone** (oil samples reported 2023-12-31 to 2026-12-01)

| compartment | samples | units |
|---|---|---|
| `MOTOR DIESEL` | 3906 | 50 |

**CDA** (oil samples reported 2021-07-03 to 2026-08-09)

| compartment | samples | units |
|---|---|---|
| `motor` | 1083 | 11 |
| `transmision` | 720 | 11 |
| `diferencial trasero` | 708 | 11 |
| `sistema hidraulico` | 686 | 11 |
| `convertidor` | 670 | 11 |
| `rueda delantera derecha` | 434 | 11 |
| `mando final trasero izquierdo` | 358 | 11 |
| `mando final trasero derecho` | 351 | 11 |
| `rueda delantera izquierda` | 277 | 11 |
| `sistema de direccion` | 241 | 11 |

**EMIN** (oil samples reported 2023-06-06 to 2026-12-02)

| compartment | samples | units |
|---|---|---|
| `motor` | 422 | 50 |
| `refrigerante` | 315 | 47 |
| `transmision` | 264 | 35 |
| `hidraulico` | 235 | 35 |
| `mando final izquierdo` | 115 | 22 |
| `mando final derecho` | 88 | 18 |
| `mando de giro` | 33 | 6 |
| `diferencial trasero primer puente` | 30 | 15 |
| `diferencial trasero segundo puente` | 23 | 14 |
| `diferencial trasero` | 13 | 3 |
| `direccion` | 13 | 13 |
| `motor de giro` | 7 | 1 |
| `diferencial delantero` | 7 | 3 |
| `freno de estacionamiento` | 7 | 2 |
| `caja cambio` | 6 | 6 |
| `mando rotacion` | 6 | 3 |
| `cubo reductor delantero derecho` | 5 | 5 |
| `cubo reductor delantero izquierdo` | 4 | 4 |
| `retardador` | 4 | 4 |
| `hidraulico levante` | 3 | 3 |
| `cubo reductor trasero derecho` | 2 | 2 |
| `cubo reductor trasero izquierdo` | 1 | 1 |
| `refrigerante inversor de corriente` | 1 | 1 |

