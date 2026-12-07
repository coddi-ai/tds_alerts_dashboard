// Monitor de Telemetría: arrow keys on the radio rows of the group's signal list and on the evidence tabs
// (spec_telemetry_evidence_v2 R1.9, R3.2). The controls are buttons with role="radio" / role="tab"; Dash redraws
// them on a click, so the focus is given back to the chosen one afterwards.
(function () {
    var GROUPS = [
        { root: '.tg-sigs', item: '[role="radio"]', checked: '[role="radio"][aria-checked="true"]', keys: ['ArrowDown', 'ArrowUp', 'ArrowRight', 'ArrowLeft'] },
        { root: '.tg-tablist', item: '[role="tab"]', checked: '[role="tab"][aria-selected="true"]', keys: ['ArrowRight', 'ArrowLeft'] }
    ];

    document.addEventListener('keydown', function (event) {
        GROUPS.forEach(function (group) {
            if (group.keys.indexOf(event.key) < 0) { return; }
            var root = event.target.closest && event.target.closest(group.root);
            if (!root) { return; }
            var items = Array.prototype.slice.call(root.querySelectorAll(group.item));
            var index = items.indexOf(event.target.closest(group.item));
            if (index < 0) { return; }
            var step = (event.key === 'ArrowDown' || event.key === 'ArrowRight') ? 1 : -1;
            var next = items[(index + step + items.length) % items.length];
            event.preventDefault();
            next.click();
            next.focus();
            window.setTimeout(function () {
                var current = document.querySelector(group.root + ' ' + group.checked);
                if (current) { current.focus(); }
            }, 400);
        });
    });
})();
