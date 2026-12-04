# Guía de datos de Telemetría

Monitoreo: Telemetría ya no lee las salidas del pipeline anterior (`telemetry/golden/{cliente}/unit_health`,
`system_health`, `deviation`, `events`, `trends`, comentarios de IA ni la telemetría semanal de silver).
Lee las vistas de salud que publica el ETL de telemetría: ver `health_views_integration.md`.

`dashboard_proposal.md`, `ai_changes_v2.md`, `data_contracts.md` y
`telemetry_processing_documentation copy.md` describen esa versión anterior y quedan como historia.
