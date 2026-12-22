/* Seguimiento de alertas: the parts that must react before the server does.

   1. Unsaved-changes guard (spec §4.3): a click on any element marked data-fu-guard (unit / alert / system / tab /
      Cerrar / Cancelar buttons) while the response form has user input opens "¿Descartar los cambios?". "Descartar"
      repeats the click, "Seguir editando" drops it. Nothing is asked when the form was not edited.
   2. Character counters of the form's text areas (shown near the 2,000-character limit).
   3. The "edited" flag is cleared whenever the server (re)fills the form: it bumps the text of #fu-form-version.
*/
(function () {
    "use strict";

    var FORM_ID = "fu-form-wrap";
    var VERSION_ID = "fu-form-version";
    var MODAL_ID = "fu-discard-modal";
    var NEAR_LIMIT = 0.9;

    var dirty = false;
    var pending = null;
    var lastVersion = null;

    function byId(id) {
        return document.getElementById(id);
    }

    function insideForm(node) {
        var form = byId(FORM_ID);
        return !!(form && node && form.contains(node));
    }

    function refreshCounters() {
        var counters = document.querySelectorAll(".fu-counter[data-for]");
        for (var i = 0; i < counters.length; i++) {
            var counter = counters[i];
            var area = byId(counter.getAttribute("data-for"));
            if (!area) continue;
            var max = parseInt(area.getAttribute("maxlength") || "2000", 10);
            var length = area.value.length;
            var near = length >= max * NEAR_LIMIT;
            counter.textContent = near ? length + " / " + max : "";
            counter.classList.toggle("fu-counter--near", near && length < max);
            counter.classList.toggle("fu-counter--full", length >= max);
        }
    }

    function onEdit(event) {
        // Only what the user typed or clicked: values the server writes into the form never come through here.
        if (!event.isTrusted || !insideForm(event.target)) return;
        dirty = true;
        if (event.target.tagName === "TEXTAREA") refreshCounters();
    }

    document.addEventListener("input", onEdit, true);
    document.addEventListener("change", onEdit, true);

    function showModal() {
        var modal = byId(MODAL_ID);
        if (!modal) return;
        modal.hidden = false;
        var keep = byId("fu-discard-keep");
        if (keep) keep.focus();
    }

    function hideModal() {
        var modal = byId(MODAL_ID);
        if (modal) modal.hidden = true;
    }

    document.addEventListener("click", function (event) {
        var target = event.target;
        if (!target || !target.closest) return;

        if (target.closest("#fu-discard-keep")) {
            pending = null;
            hideModal();
            return;
        }
        if (target.closest("#fu-discard-yes")) {
            var element = pending;
            pending = null;
            dirty = false;
            hideModal();
            if (element && document.body.contains(element)) element.click();
            return;
        }

        if (!dirty) return;
        var guarded = target.closest("[data-fu-guard]");
        if (!guarded || guarded.disabled) return;
        event.preventDefault();
        event.stopPropagation();
        event.stopImmediatePropagation();
        pending = guarded;
        showModal();
    }, true);

    document.addEventListener("keydown", function (event) {
        var modal = byId(MODAL_ID);
        if (event.key === "Escape" && modal && !modal.hidden) {
            pending = null;
            hideModal();
        }
    });

    // The server announces a (re)filled form by changing the text of #fu-form-version.
    window.setInterval(function () {
        var marker = byId(VERSION_ID);
        if (!marker) return;
        var version = marker.textContent;
        if (version !== lastVersion) {
            lastVersion = version;
            dirty = false;
            refreshCounters();
        }
    }, 250);
})();
