"""Alerts V2: the data layer of the new Monitoreo > Alertas page.

Where things live: ``config/alerts_v2.yaml`` (:mod:`src.data.alerts_v2.config`) is the only place that
names a V2 folder or says which alert set a client reads. Everything else here works on tables:

* :mod:`~src.data.alerts_v2.store`      reads the alert, evidence, analysis and pre-alert tables
                                         (single file or month partitions);
* :mod:`~src.data.alerts_v2.systems`    Sistema / Subsistema of an alert;
* :mod:`~src.data.alerts_v2.analysis_text` splits the AI text into Diagnóstico / Comprobaciones;
* :mod:`~src.data.alerts_v2.frame`      the alert frame every consumer of the page reads;
* :mod:`~src.data.alerts_v2.telemetry`  minute signals, limits, events and component status;
* :mod:`~src.data.alerts_v2.oil`        the oil sample of an alert;
* :mod:`~src.data.alerts_v2.status`     the two badges (oil and telemetry) of an alert.
"""
