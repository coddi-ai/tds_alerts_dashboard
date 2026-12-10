/* Posición en la Flota: unit names, the three zone names with their counts, and the level filter buttons.
   Plotly draws the dots; this overlay adds what it cannot lay out well (names that avoid each other,
   two-line zone labels anchored to a corner). Names show for the top-ranked units only, or for all
   of them with "Mostrar todos los nombres". */
(() => {
    "use strict";

    const svgNS = "http://www.w3.org/2000/svg";
    const measure = document.createElement("canvas").getContext("2d");
    const rowHeight = 16;
    let active;

    function svgNode(tag, attributes, text) {
        const node = document.createElementNS(svgNS, tag);
        Object.entries(attributes).forEach(([name, value]) => node.setAttribute(name, value));
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function clamp(value, low, high) {
        return Math.max(low, Math.min(high, value));
    }

    function labelSlots(points, width, height, zoneBoxes, allPoints) {
        measure.font = "700 11px Arial, sans-serif";
        const cellWidth = Math.ceil(Math.max(...points.map(point => measure.measureText(point.unit).width))) + 12;
        const cols = Math.max(1, Math.floor((width - 4) / cellWidth));
        const rows = Math.max(1, Math.floor((height - 4) / rowHeight));
        const stride = (width - 4) / cols;
        const rowStride = (height - 4) / rows;
        const slots = [];
        for (let row = 0; row < rows; row++) {
            for (let col = 0; col < cols; col++) {
                slots.push({left: 2 + col * stride, right: 2 + (col + 1) * stride, y: 2 + (row + .5) * rowStride});
            }
        }
        return points.map(point => {
            const half = Math.min(stride / 2 - 2, Math.ceil(measure.measureText(point.unit).width) / 2 + 3);
            let bestIndex = -1;
            let bestCost = Infinity;
            let best;
            slots.forEach((slot, index) => {
                if (slot.used) return;
                const minX = slot.left + half + 1;
                const maxX = slot.right - half - 1;
                const right = clamp(point.px + half + 7, minX, maxX);
                const left = clamp(point.px - half - 7, minX, maxX);
                const options = [right, left, (slot.left + slot.right) / 2];
                for (const x of options) {
                    const occluded = allPoints.some(other =>
                        Math.abs(other.px - x) < half + 5 && Math.abs(other.py - slot.y) < 10);
                    const coversZone = zoneBoxes.some(zone =>
                        Math.abs(zone.cx - x) < half + zone.half + 2 && Math.abs(zone.cy - slot.y) < 22);
                    const dx = Math.max(0, Math.abs(x - point.px) - half);
                    const dy = slot.y - point.py;
                    const cost = (coversZone ? 10000000 : 0) + (occluded ? 50000 : 0) + dx * dx + dy * dy;
                    if (cost < bestCost) {
                        bestCost = cost;
                        bestIndex = index;
                        best = {x, y: slot.y, half};
                    }
                }
            });
            if (bestIndex < 0) return null;
            slots[bestIndex].used = true;
            return {...point, ...best};
        });
    }

    function pressedLevels(host) {
        const buttons = host.closest(".eh-position")?.querySelectorAll("[data-eh-level-filter]") || [];
        return new Set([...buttons].filter(button => button.getAttribute("aria-pressed") === "true")
            .map(button => button.dataset.ehLevelFilter));
    }

    function draw(state) {
        const {graph, host, overlay} = state;
        const meta = graph.layout?.meta;
        const plot = graph.querySelector(".draglayer .xy .nsewdrag");
        if (!plot || !meta?.fleetLabels?.length || !meta.xLimit || !meta.yLimit) return;
        const bounds = plot.getBoundingClientRect();
        if (bounds.width < 45 || bounds.height < 30) return;
        const panel = host.getBoundingClientRect();
        const left = bounds.left - panel.left;
        const top = bounds.top - panel.top;
        const toggle = host.parentElement.querySelector(".emin-beta-label-toggle input");
        const showAll = Boolean(toggle?.checked);
        const levels = pressedLevels(host);
        const geometry = [bounds.width, bounds.height, left, top, showAll, [...levels].sort().join()];
        if (meta === state.meta && geometry.every((value, index) => value === state.geometry?.[index])) return;
        state.meta = meta;
        state.geometry = geometry;
        Object.assign(overlay.style, {left: left + "px", top: top + "px",
                                      width: bounds.width + "px", height: bounds.height + "px"});
        overlay.setAttribute("viewBox", `0 0 ${bounds.width} ${bounds.height}`);
        overlay.setAttribute("aria-label", meta.labelTitle);
        const shown = meta.fleetLabels.filter(point => levels.has(point.level)).map(point => ({...point,
            px: point.x / meta.xLimit * bounds.width,
            py: (1 - point.y / meta.yLimit) * bounds.height,
        }));
        const named = shown.filter(point => showAll || point.top);
        const guides = svgNode("g", {"aria-hidden": "true"});
        const labels = svgNode("g", {});
        const zones = svgNode("g", {});
        const zoneBoxes = (meta.zones || []).map(zone => {
            measure.font = "700 12px Arial, sans-serif";
            const width = Math.max(measure.measureText(zone.label).width, measure.measureText(zone.count).width);
            const edge = zone.anchor === "left" ? zone.x0 : zone.x1;
            const x = edge / meta.xLimit * bounds.width + (zone.anchor === "left" ? 10 : -10);
            const y = (1 - zone.y1 / meta.yLimit) * bounds.height + 15;
            return {...zone, x, y, half: width / 2 + 2,
                    cx: zone.anchor === "left" ? x + width / 2 : x - width / 2, cy: y + 8};
        });
        for (const zone of zoneBoxes) {
            const anchor = zone.anchor === "left" ? "start" : "end";
            zones.append(
                svgNode("text", {x: zone.x, y: zone.y, fill: zone.color, "font-weight": 700, "font-size": 12,
                    "text-anchor": anchor, class: "emin-beta-zone-name"}, zone.label),
                svgNode("text", {x: zone.x, y: zone.y + 15, fill: zone.color, "font-size": 12,
                    "text-anchor": anchor, class: "emin-beta-zone-name"}, zone.count),
            );
        }
        if (named.length) {
            for (const label of labelSlots(named, bounds.width, bounds.height, zoneBoxes, shown)) {
                if (!label) continue;
                const x2 = clamp(label.px, label.x - label.half, label.x + label.half);
                const y2 = clamp(label.py, label.y - 7, label.y + 7);
                if (Math.hypot(x2 - label.px, y2 - label.py) > 5) {
                    guides.append(svgNode("line", {x1: label.px, y1: label.py, x2, y2,
                        stroke: "#475569", "stroke-width": .8, opacity: .6}));
                }
                labels.append(
                    svgNode("rect", {x: label.x - label.half, y: label.y - 7, width: label.half * 2, height: 14,
                        rx: 2, fill: "white", opacity: .85, "aria-hidden": "true"}),
                    svgNode("text", {x: label.x, y: label.y, "text-anchor": "middle", "dominant-baseline": "central",
                        fill: label.color, "font-weight": 700, class: "emin-beta-unit-name"}, label.unit)
                );
            }
        }
        overlay.replaceChildren(zones, guides, labels);
    }

    function schedule(state) {
        if (state.frame) return;
        state.frame = requestAnimationFrame(() => {
            state.frame = 0;
            if (active === state) draw(state);
        });
    }

    /* Opening the ranking row of a clicked dot: expand its group first when it is collapsed. */
    function revealRow(row) {
        const key = row.dataset.ehExpandable;
        if (key && row.hidden) document.querySelector(`[data-eh-expand="${CSS.escape(key)}"]`)?.click();
    }

    function connect() {
        const host = document.querySelector(".emin-beta-fleet-plot");
        const graph = host?.querySelector(".js-plotly-plot");
        if (graph && active?.graph === graph) {
            if (!active.hasListener && typeof graph.on === "function") {
                graph.on("plotly_afterplot", active.afterPlot);
                graph.on("plotly_click", active.onClick);
                active.hasListener = true;
                schedule(active);
            }
            return;
        }
        if (active) {
            active.resize.disconnect();
            active.graph.removeListener?.("plotly_afterplot", active.afterPlot);
            active.graph.removeListener?.("plotly_click", active.onClick);
            active.overlay.remove();
            active = null;
        }
        if (!graph) return;
        const overlay = svgNode("svg", {class: "emin-beta-scatter-labels", role: "group"});
        host.append(overlay);
        const state = {graph, host, overlay};
        active = state;
        state.afterPlot = () => schedule(state);
        state.onClick = (event) => {
            const unit = event?.points?.[0]?.customdata?.[0];
            if (!unit) return;
            const page = host.closest(".emin-beta-page");
            const row = page?.querySelector(`[data-emin-fleet-unit="${CSS.escape(unit)}"]`);
            const status = page?.querySelector(".emin-beta-plot-status");
            if (status) status.textContent = row ? "" : `${unit} · ${status.dataset.missingText}`;
            if (!row) return;
            revealRow(row);
            page.querySelector(".emin-beta-fleet-selected")?.classList.remove("emin-beta-fleet-selected");
            row.classList.add("emin-beta-fleet-selected");
            row.querySelector("a")?.focus({preventScroll: true});
            row.scrollIntoView({block: "center", inline: "nearest"});
        };
        state.resize = new ResizeObserver(state.afterPlot);
        state.resize.observe(graph);
        if (typeof graph.on === "function") {
            graph.on("plotly_afterplot", state.afterPlot);
            graph.on("plotly_click", state.onClick);
            state.hasListener = true;
        }
        schedule(state);
    }

    /* A level filter button shows or hides the dots of that level and its names. */
    document.addEventListener("click", event => {
        const button = event.target.closest("[data-eh-level-filter]");
        if (!button) return;
        const pressed = button.getAttribute("aria-pressed") !== "true";
        button.setAttribute("aria-pressed", String(pressed));
        if (!active) return;
        const index = active.graph.layout?.meta?.levels?.indexOf(button.dataset.ehLevelFilter);
        if (index >= 0 && window.Plotly) window.Plotly.restyle(active.graph, {visible: pressed}, [index]);
        schedule(active);
    });

    document.addEventListener("change", event => {
        if (active && event.target.matches(".emin-beta-label-toggle input")) schedule(active);
    });
    new MutationObserver(connect).observe(document.documentElement, {subtree: true, childList: true});
    connect();
})();
