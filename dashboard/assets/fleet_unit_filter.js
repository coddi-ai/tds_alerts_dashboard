/* Resumen de Máquinas > Unidades: tag the open list so fleet_filters.css can lay it out.

   Dash renders a dropdown's list in a popover appended to <body>, outside the control, so CSS cannot reach it
   from the filter row. While the Unidades control is expanded, the one popover that exists is its list: it gets
   the class `fleet-unit-menu`. Nothing else about the dropdown is touched (its state, search and ticking stay
   Dash's own). */
(function () {
    "use strict";

    var TRIGGER_ID = "fleet-unit-filter";
    var MENU_CLASS = "fleet-unit-menu";
    var pending = false;

    function sync() {
        pending = false;
        var trigger = document.getElementById(TRIGGER_ID);
        var open = !!trigger && trigger.getAttribute("aria-expanded") === "true";
        var menus = document.querySelectorAll(".dash-dropdown-content");
        for (var i = 0; i < menus.length; i += 1) {
            if (open) {
                menus[i].classList.add(MENU_CLASS);
            } else {
                menus[i].classList.remove(MENU_CLASS);
            }
        }
    }

    function schedule() {
        if (!pending) {
            pending = true;
            window.requestAnimationFrame(sync);
        }
    }

    function start() {
        new MutationObserver(schedule).observe(document.body, {
            childList: true,
            subtree: true,
            attributes: true,
            attributeFilter: ["aria-expanded"],
        });
    }

    if (document.body) {
        start();
    } else {
        document.addEventListener("DOMContentLoaded", start);
    }
})();
