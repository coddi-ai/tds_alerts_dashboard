/* Análisis Histórico de Flota (EMIN): opening a unit from the ranking, in-place expanders and the
   week selection made from the weekly marks. Everything is delegated on `document`, so it survives
   the callbacks that re-render the page content. */
(function () {
    "use strict";

    const WEEK_SELECTS = ["emin-beta-milestones-week-select", "emin-beta-oil-week-select"];
    let origin;
    let activePage;
    let activeView;

    function scrollPositions(element) {
        const positions = [];
        for (let node = element.parentElement; node; node = node.parentElement) {
            if (node.scrollHeight > node.clientHeight || node.scrollWidth > node.clientWidth) {
                positions.push([node, node.scrollLeft, node.scrollTop]);
            }
        }
        return positions;
    }

    /* A button with data-eh-expand="key" shows/hides every [data-eh-expandable="key"] element. */
    function toggleExpand(button) {
        const key = button.dataset.ehExpand;
        const open = button.getAttribute("aria-expanded") !== "true";
        document.querySelectorAll(`[data-eh-expandable="${CSS.escape(key)}"]`).forEach((node) => {
            node.hidden = !open;
        });
        button.setAttribute("aria-expanded", String(open));
        const label = open ? button.dataset.labelOpen : button.dataset.labelClosed;
        if (label) button.textContent = label;
    }

    function markSelectedWeek(week) {
        document.querySelectorAll("[data-eh-week]").forEach((mark) => {
            mark.setAttribute("aria-pressed", String(Boolean(week) && mark.dataset.ehWeek === week));
        });
    }

    /* Selecting a week mark filters both supporting tables; selecting it again shows every week. */
    function selectWeek(mark) {
        const setProps = window.dash_clientside?.set_props;
        if (!setProps) return;
        const week = mark.getAttribute("aria-pressed") === "true" ? null : mark.dataset.ehWeek;
        WEEK_SELECTS.forEach((id) => setProps(id, {value: week || "__all__"}));
        markSelectedWeek(week);
    }

    document.addEventListener("click", (event) => {
        const expander = event.target.closest("[data-eh-expand]");
        if (expander) {
            toggleExpand(expander);
            return;
        }
        const mark = event.target.closest("[data-eh-week]");
        if (mark) {
            selectWeek(mark);
            return;
        }
        const action = event.target.closest("[data-emin-open-unit]");
        const setProps = window.dash_clientside?.set_props;
        if (!action || !activePage?.contains(action) || !setProps) return;
        event.preventDefault();
        origin = {action, positions: scrollPositions(action)};
        setProps("emin-history-unit", {value: action.dataset.eminOpenUnit});
        setProps("emin-history-view-tabs", {value: "unit"});
    });

    /* A change made in either week select (not by a mark) keeps the marks in step. */
    document.addEventListener("change", (event) => {
        if (WEEK_SELECTS.includes(event.target.id)) {
            markSelectedWeek(event.target.value === "__all__" ? null : event.target.value);
        }
    });

    /* The weekly marks start at the most recent weeks; older ones scroll inside their own container. */
    new MutationObserver(() => {
        document.querySelectorAll(".eh-lanes__scroll:not([data-eh-scrolled])").forEach((node) => {
            node.dataset.ehScrolled = "true";
            node.scrollLeft = node.scrollWidth;
        });
    }).observe(document.documentElement, {subtree: true, childList: true});

    window.dash_clientside = window.dash_clientside || {};
    window.dash_clientside.eminHistory = {
        switchView(value) {
            const page = document.querySelector(".emin-beta-page");
            if (page !== activePage) {
                activePage = page;
                activeView = undefined;
                if (!page?.contains(origin?.action)) origin = undefined;
            }
            const detail = value === "unit";
            if (value !== activeView) {
                activeView = value;
                requestAnimationFrame(() => requestAnimationFrame(() => {
                    if (!page?.isConnected || activeView !== value || !origin) return;
                    if (detail) {
                        const target = document.getElementById("emin-history-unit-banner")
                            || document.getElementById("emin-history-unit");
                        target?.focus({preventScroll: true});
                        target?.scrollIntoView({block: "start"});
                    } else {
                        origin.action.focus({preventScroll: true});
                        for (const [node, left, top] of origin.positions) {
                            if (node.isConnected) node.scrollTo(left, top);
                        }
                        origin = undefined;
                    }
                }));
            }
            return [{display: detail ? "none" : "block"}, {display: detail ? "block" : "none"}];
        },
    };
}());
