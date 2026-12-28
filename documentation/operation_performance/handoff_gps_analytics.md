# Traspaso: vistas de GPS Analytics en Operación y rendimiento

Este documento cuenta qué hay en la rama `gps-analytics-dashboard`, cómo funciona y qué implica, en teoría, llevarla a `dev` y a `main`.
Es información para quien la tome, no un plan ni una lista de requisitos: cómo y cuándo integrarla lo decide esa persona.

Estado al 28-12-2026.

## En pocas palabras

- **Qué es.** Monitoreo > Operación y rendimiento comparaba cada camión con la curva de su fabricante. Esta rama suma lo que GPS Analytics
  mostraba en un tablero local aparte: por dónde van los camiones, dónde pierden tiempo, cuánto cargan y consumen, y qué hacen en cada momento.
- **Cómo está.** Las vistas están terminadas y revisadas en el navegador con CDA y Capstone. La rama está en GitHub y no tiene PR.
- **Lo que más importa al integrar.** Después de creada la rama, `dev` dejó esta página solo para administradores. Git une casi todo
  solo, pero no extiende esa protección al código nuevo. Está explicado en «Llevarla a `dev`».

## Qué ve el usuario

La página tiene seis pestañas:

| Pestaña | Qué responde | Qué aporta la rama |
|---|---|---|
| Flota | ¿Cómo va la flota y a quién miro primero? | «Qué revisar primero», aviso de semanas incompletas y de hasta qué fecha hay alertas |
| Evidencia por unidad | ¿Qué le pasa a este camión? | La ficha GPS del camión y la evidencia del motor en palabras simples |
| Rutas | ¿Desde dónde y hacia dónde van, y cuánto tardan? | Nueva |
| Caminos | ¿Qué tramos son lentos y dónde se detienen? | Nueva |
| Carga, combustible y frenos | ¿Quién carga de más, consume más o patina? | Nueva |
| Recorridos | ¿Qué hizo cada camión en este rato? | Nueva |

Flota, Evidencia y Rutas siguen la semana y la flota elegidas. Caminos y Carga muestran el período completo que analizó GPS Analytics.
Recorridos muestra una ventana de horas, con hasta ocho camiones.

## Cómo está hecho

La página no calcula el análisis: lee tablas ya preparadas, las resume y las dibuja. El código está repartido en cuatro capas:

- **Datos** (`src/data/operation_performance*.py`): leen los archivos y aplican las reglas, sin nada de interfaz.
- **Componentes** (`dashboard/components/operation_performance*.py`): dibujan gráficos, mapas y tablas.
- **Pestañas** (`dashboard/tabs/tab_operation_performance*.py`): ordenan la página.
- **Interacción** (`dashboard/callbacks/operation_performance*.py`): responden a filtros y clics.

Los nombres de archivo siguen el tema: `_gps` para Caminos y la ficha, `_load` para Carga, `_hauls` para Rutas, `_routes` para Recorridos y
`_priority` para «Qué revisar primero». `_hauls` y `_routes` se confunden fácil: Rutas son los viajes de la semana entre áreas; Recorridos es el
movimiento minuto a minuto.

Las pestañas nuevas se construyen al abrirlas por primera vez, para que la página cargue rápido aunque sus mapas sean pesados. Los textos están
en español e inglés en `src/i18n/locales`. No se agregaron dependencias ni se cambió la configuración o las imágenes de Docker.

El detalle de cada tabla, regla y umbral está en [data_contracts.md](data_contracts.md).

## De dónde vienen los datos

Los datos no están en Git. Participan tres proyectos:

1. **OP-PE** procesa las señales de los camiones y entrega el desempeño semanal, la posición GPS y las pasadas por rampa.
2. **GPS Analytics** (`coddi-ai/gps-analytics`) usa lo anterior para detectar áreas, detenciones, sectores lentos, consumo y tendencias.
3. **Este dashboard** recibe todo por la sincronización habitual con S3, en `data/operation-performance/<cliente>/`.

Las tablas que usan las vistas ya se publicaron en S3 una vez, así que un ambiente que sincroniza debería recibirlas. Si faltan, la pestaña
muestra un aviso en lugar de fallar.

Hay dos cosas que no se notan mirando solo este repositorio:

- **Actualizar estas vistas depende de un commit que no está en GitHub.** El exportador de las tablas de período es el commit `6b07645`, de la rama
  `ai/claude/exportar-vistas-tablero` de GPS Analytics, y existe solo en el computador de quien hizo la rama. Las vistas funcionan con lo ya
  publicado, pero nadie más puede regenerar esas tablas hasta que ese commit se comparta. La publicación además es manual.
- **Las alertas son otra fuente.** El tamaño de las burbujas de Flota sale de `data/alerts`. Sin esos archivos, todas se ven iguales y la
  página lo dice.

## Decisiones que conviene conocer

- **Toda la flota a la vista.** Esta página se hizo para mostrar todos los camiones, sin aplicar el filtro de unidades de Capstone
  (`config/unit_filter.yaml`). Fue una decisión tomada al construirla. Las alertas sí respetan ese filtro, por eso hay burbujas sin relleno.
- **Umbrales provisorios.** Los colores, el orden de «Qué revisar primero» y las comparaciones de tiempo no están validados con Operaciones.
  Indican dónde mirar; no prueban una falla.
- **Nombres de áreas propios.** C1, C2… y D1, D2… son áreas de carga y descarga detectadas por GPS, no los nombres de la faena.
- **Los clientes no tienen los mismos datos.** Capstone no trae pesaje ni señales de patinaje y frenos, y sus semanas desde la 44 solo cubren de
  00:00 a 09:30. No es un error de la página.

## Llevarla a `dev`

La rama tiene 16 commits de código propios, más este documento. A `dev` le falta solo eso, y a la rama le falta un commit de `dev`: `d111177`, que restringe la página a administradores.
Al unirlas se encuentran dos ideas distintas, y ahí está casi todo el trabajo.

**Los choques de texto son pequeños.** Git se detiene en tres archivos: los dos catálogos de idioma y `operation_performance_callbacks.py`. En
los tres, cada lado agregó algo distinto en el mismo lugar, así que en teoría se conservan ambos.

**El permiso de administrador no llega solo a lo nuevo.** En `dev`, cada función que responde al navegador vuelve a comprobar en el servidor que
el usuario sea administrador (`_admin_gate`). Las funciones de esta rama se escribieron antes y no lo hacen: son `open_priority_unit` y las del
archivo `operation_performance_gps_callbacks.py`. Si se une sin más, la página parece restringida, pero esas consultas podrían pedirse sin ser administrador.
Conceptualmente, hay que extenderles la misma comprobación. Atención: la prueba de `dev` que vigila esto revisa solo el archivo principal; detecta
`open_priority_unit`, pero no las demás.

**La visibilidad de camiones pasa a ser distinta en cada parte.** El mismo commit hizo que las tablas originales respeten el filtro de unidades,
mientras que las vistas nuevas muestran toda la flota. Con la página solo para administradores casi no se nota, porque ellos ven todo salvo las
unidades excluidas, y hoy no hay ninguna excluida en CDA ni Capstone. Si algún día se abre a clientes, las vistas nuevas mostrarían camiones que el
resto oculta. Es una decisión de negocio que habrá que tomar antes de abrirla, porque contradice la decisión de mostrar toda la flota.

Relacionado con eso, `tests/test_unit_filter_coverage.py` pide declarar qué archivos leen datos sin filtrar. Reclama por `_hauls` y `_routes`; no
reclama por `_gps`, que tampoco filtra, porque lee a través de otra función.

## Llevarla a `main`

`main` recibe versiones completas desde `dev`, no ramas sueltas. Esta rama nació de `dev`, así que unirla directo a `main` no traería solo
estas vistas: arrastraría también trabajo de `dev` que aún no se ha liberado, y dejaría fuera la restricción a administradores.
Git lo aceptaría sin conflictos, por lo que no avisaría de nada de esto.

Por eso el camino natural es que llegue a `dev`, se vea funcionando allí y pase a `main` con la siguiente versión. En ese momento viaja junto
con todo lo que `dev` tenga pendiente. El número de versión visible está en `config/settings.py` y se cambia a mano.

Lo que cambia para la operación es poco: el código no necesita variables nuevas. Los datos de los dos clientes ocupan unos 2,3 GB en disco,
algo que conviene tener presente en el servidor. Los mapas usan imágenes de Esri y OpenStreetMap, así que el navegador necesita internet.

## Qué está comprobado y qué no

- **Comprobado:** las pruebas de la página pasan en la rama, y las vistas se revisaron en el navegador con ambos clientes, en escritorio y en
  tamaño de teléfono.
- **Ensayado:** se simuló la unión con `dev` del 23-12-2026 en una carpeta temporal, sin tocar ninguna rama. De ahí salen los puntos anteriores.
  Con los textos unidos y el permiso extendido a las funciones nuevas, las pruebas de la página pasaron sobre `dev`
  (227 pasan y 4 se omiten). Las pruebas nuevas también tuvieron que actuar como administrador, porque llaman a esas funciones directamente.
  El ensayo no se guardó en ninguna rama.
- **Fallos ajenos:** en ese ensayo fallaron otras 150 pruebas del repositorio, de alertas, correos e informes, entre otras. Son exactamente las
  mismas que fallan en `dev` sin esta rama en ese mismo entorno, que no tenía datos ni configuración; muchas fallan por archivos que no están.
- **No comprobado:** la página dentro de la aplicación completa, con inicio de sesión y usuarios reales; un despliegue; y la descarga desde S3 en un
  ambiente limpio. La revisión se hizo con un servidor local que muestra solo esta página.

El repositorio no tiene pruebas automáticas en GitHub: un PR no avisará si algo falla.

## Lo que queda abierto

- Quién comparte el commit de GPS Analytics y cada cuánto se actualizarán las tablas.
- Si la página seguirá solo para administradores y, si se abre, qué camiones verá cada cliente.
- La validación de los umbrales con Operaciones.
- Los nombres reales de las áreas de carga y descarga.

## Dónde seguir leyendo

- [data_contracts.md](data_contracts.md): tablas, reglas, umbrales y archivos de código.
- [causas_motor.md](causas_motor.md): las causas de motor de la evidencia por unidad.
- En GPS Analytics, `docs/handoff_dashboard.md` y `docs/causas_operacionales.md`: cómo se producen y publican las tablas.
- Las pruebas `tests/test_operation_performance*.py`: muestran cada regla con un ejemplo pequeño.
