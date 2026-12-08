/* Keyboard access of the "Momento de la alerta" | "Largo plazo" tablist (spec_alerts_telemetry_evidence, change 1.2).
 *
 * The two options are real buttons with role="tab"; Left / Right (and Home / End) move to the other option and select it.
 * The selected state itself (class, aria-selected) is written by the clientside callback of the page. */
(function () {
    "use strict";

    document.addEventListener("keydown", function (event) {
        var target = event.target;
        if (!target || !target.closest) { return; }
        var tab = target.closest('.ev-view [role="tab"]');
        if (!tab) { return; }
        var keys = ["ArrowLeft", "ArrowRight", "Home", "End"];
        if (keys.indexOf(event.key) === -1) { return; }
        var tabs = Array.prototype.slice.call(tab.parentElement.querySelectorAll('[role="tab"]'));
        var index = tabs.indexOf(tab);
        var next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1
            : (index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
        event.preventDefault();
        tabs[next].focus();
        tabs[next].click();
    });
})();
