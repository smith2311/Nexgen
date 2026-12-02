/* A proctorship request's page: every dialog with a [data-picker] draws the ranked proctor list
 * (proctor_picker.js) for this request's dates and cases when it opens — to add proctors, to change
 * them before approving (data-max, data-initial), to record the one the approver found (data-max="1"), or
 * to choose whom to ask after the confirmed proctor dropped out (data-retake: those on the request can be ticked).
 * Its submit button (data-go) wakes once someone is chosen. Dialogs and confirmations come from dashboard.js.
 */
(() => {
    "use strict";

    const queryNode = document.getElementById("rd-rank-query");
    if (!queryNode) return;
    const query = JSON.parse(queryNode.textContent);
    const pickers = new Map();

    document.addEventListener("click", (e) => {
        const opener = e.target.closest("[data-dialog]");
        if (!opener) return;
        const dialog = document.getElementById(opener.dataset.dialog);
        const root = dialog && dialog.querySelector("[data-picker]");
        if (!root) return;
        if (!pickers.has(root)) {
            const go = document.getElementById(root.dataset.go);
            const label = root.dataset.goLabel || "Save";
            const initial = (root.dataset.initial || "").split(",").map(Number).filter(Boolean);
            pickers.set(root, window.ProctorPicker(root, {
                rankUrl: root.dataset.rankUrl,
                query: () => query,
                max: Number(root.dataset.max) || 0,
                retake: "retake" in root.dataset,  // whom to ask after a drop-out: those on the request too
                initial,
                onChange: (ids) => {
                    if (!go) return;
                    go.disabled = !ids.length;
                    go.textContent = "count" in root.dataset || "goCount" in root.dataset
                        ? (ids.length ? `${label} ${ids.length} proctor${ids.length === 1 ? "" : "s"}` : label)
                        : label;
                },
            }));
        }
        pickers.get(root).refresh();
    });
})();
