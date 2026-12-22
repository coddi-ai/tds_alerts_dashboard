/* Evaluación IA (/evaluation/oil): the part that must react before the server does.

   completeness(): the "Guardar" button is enabled only when the form is complete (a grade 1-7, a justification, and every applicable
   Bien / Mal), and the line under it names what is still missing. Runs on every keystroke in the browser; the server checks the same
   rules again on save (src/data/ai_evaluation_store.py::validate_input), so this is a convenience, not the rule.

   `meta` is the store the server fills when it opens a report: {anomaly, tracking} say whether those two labels are asked at all
   (an empty anomalyType / trackingState is shown as "Sin dato" and not asked).
*/
window.dash_clientside = Object.assign({}, window.dash_clientside, {
    aie: {
        completeness: function (grade, justification, condition, anomaly, tracking, meta) {
            var tr = function (key, fallback) {
                var api = window.appI18n;
                return api && api.t ? api.t(key, fallback) : fallback;
            };
            if (!meta) {
                return [true, ""];
            }
            var missing = [];
            if (!grade) {
                missing.push(tr("js.ai_eval.m_grade", "la nota"));
            }
            if (!justification || !String(justification).trim()) {
                missing.push(tr("js.ai_eval.m_justification", "la justificación"));
            }
            if (!condition) {
                missing.push(tr("js.ai_eval.m_condition", "condición"));
            }
            if (meta.anomaly && !anomaly) {
                missing.push(tr("js.ai_eval.m_anomaly", "anomalía"));
            }
            if (meta.tracking && !tracking) {
                missing.push(tr("js.ai_eval.m_tracking", "seguimiento"));
            }
            if (missing.length === 0) {
                return [false, ""];
            }
            return [true, tr("js.ai_eval.missing_prefix", "Falta:") + " " + missing.join(", ") + "."];
        }
    }
});
