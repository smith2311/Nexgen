/* Proctorship dashboard — dialogs, row menus, copy link, search, status filter, selection, quick dates.
 * Everything else is plain forms posted to the server.
 */
(() => {
    "use strict";

    const $ = (sel, root = document) => root.querySelector(sel);
    const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

    // ── Tabs: on a phone they are one row that scrolls; bring the open tab into view ──
    const tabs = $(".px-tabs");
    const onTab = tabs && $(".is-on", tabs);
    if (onTab && tabs.scrollWidth > tabs.clientWidth) {
        tabs.scrollLeft = onTab.offsetLeft - (tabs.clientWidth - onTab.offsetWidth) / 2;
    }

    // ── Dialogs: [data-dialog="id"] opens one; data-proctor / -holiday / -congress / -record fill it for editing ──
    function openDialog(id, record) {
        const dialog = document.getElementById(id);
        if (!dialog) return;
        const form = $("form", dialog);
        if (form) {
            form.reset();
            const title = $("[data-title-new]", dialog);
            if (title) title.textContent = record ? title.dataset.titleEdit : title.dataset.titleNew;
            const idField = form.elements.namedItem("id");
            if (idField) idField.value = "";
            if (record) {
                for (const [name, value] of Object.entries(record)) {
                    const field = form.elements.namedItem(name);
                    if (!field) continue;
                    if (Array.isArray(value)) {  // a group of checkboxes: tick the ones listed
                        const boxes = typeof field.length === "number" && !field.tagName ? Array.from(field) : [field];
                        boxes.forEach((box) => { box.checked = value.includes(box.value); });
                    } else if (field.type === "checkbox") field.checked = Boolean(value);
                    else field.value = value;
                }
            }
        }
        closeMenus();
        dialog.showModal();
        const first = $("input:not([type=hidden]):not([hidden]), select, textarea", dialog);
        if (first) first.focus();
    }

    document.addEventListener("click", (e) => {
        const opener = e.target.closest("[data-dialog]");
        if (opener) {
            e.preventDefault();
            const raw = opener.dataset.proctor || opener.dataset.holiday || opener.dataset.congress || opener.dataset.record;
            openDialog(opener.dataset.dialog, raw ? JSON.parse(raw) : null);
            return;
        }
        if (e.target.closest("[data-close]")) {
            e.target.closest("dialog").close();
            return;
        }
        const dismiss = e.target.closest(".px-msg-x");
        if (dismiss) dismiss.parentElement.remove();
    });
    // A click on the backdrop closes a dialog.
    document.addEventListener("click", (e) => {
        if (e.target.matches("dialog.px-dialog")) e.target.close();
    });

    // ── Row menus (⋯): one open at a time; outside click, Escape, scroll or resize closes ──
    function closeMenus(except) {
        $$("details.px-menu[open]").forEach((d) => { if (d !== except) d.open = false; });
    }

    // The table scrolls sideways, so it clips anything hanging out of it: a menu on the
    // last rows was cut off. The menu is placed against the window instead, and opens
    // upward whenever it would not fit inside the table below its button.
    const GAP = 4;
    const EDGE = 8;
    function placeMenu(details) {
        const list = $(".px-menu-list", details);
        const button = $("summary", details).getBoundingClientRect();
        Object.assign(list.style, { position: "fixed", top: "0px", left: "0px", right: "auto", visibility: "hidden" });
        const height = list.offsetHeight;
        const width = list.offsetWidth;
        const box = details.closest(".px-table-wrap")?.getBoundingClientRect();
        const floor = Math.min(box ? box.bottom : Infinity, window.innerHeight - EDGE);
        const fitsBelow = button.bottom + GAP + height <= floor;
        const roomAbove = button.top - GAP - EDGE;
        const roomBelow = window.innerHeight - EDGE - button.bottom - GAP;
        const up = !fitsBelow && (roomAbove >= height || roomAbove > roomBelow);
        const top = up ? button.top - height - GAP : button.bottom + GAP;
        const left = Math.min(Math.max(EDGE, button.right - width), window.innerWidth - width - EDGE);
        Object.assign(list.style, { top: `${Math.max(EDGE, top)}px`, left: `${left}px`, visibility: "" });
        details.classList.toggle("is-up", up);
    }

    document.addEventListener("toggle", (e) => {
        if (!e.target.matches?.("details.px-menu") || !e.target.open) return;
        closeMenus(e.target);
        placeMenu(e.target);
    }, true);
    document.addEventListener("click", (e) => {
        if (!e.target.closest("details.px-menu")) closeMenus();
    });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenus(); });
    // A placed menu doesn't follow the page, so it closes rather than drifting away from its row.
    window.addEventListener("scroll", (e) => {
        if (!e.target.closest?.(".px-menu-list")) closeMenus();
    }, true);
    window.addEventListener("resize", () => closeMenus());

    // ── Confirm before a destructive row action ──
    // On the submit button: data-confirm (the question), data-confirm-text (what happens),
    // data-confirm-go (the button's label, "Delete" if absent). Cancel is focused first.
    const confirmDialog = document.createElement("dialog");
    confirmDialog.className = "px-dialog px-dialog-sm";
    confirmDialog.setAttribute("aria-labelledby", "pxConfirmTitle");
    confirmDialog.innerHTML = `<div class="px-dialog-body">
        <header><h3 id="pxConfirmTitle"></h3></header>
        <p class="px-dialog-text" hidden></p>
        <footer><button type="button" class="px-btn px-btn-ghost" data-close>Cancel</button>
        <button type="button" class="px-btn px-btn-danger" data-go></button></footer></div>`;
    // Inside .px-page, where the dashboard's colours are defined — outside it the button has none.
    ($(".px-page") || document.body).appendChild(confirmDialog);
    let confirmed = null;
    $("[data-go]", confirmDialog).addEventListener("click", () => {
        confirmDialog.close();
        if (confirmed) { const btn = confirmed; confirmed = null; btn.dataset.confirmed = "1"; btn.click(); }
    });
    document.addEventListener("click", (e) => {
        const btn = e.target.closest("button[data-confirm]");
        if (!btn) return;
        if (btn.dataset.confirmed === "1") { delete btn.dataset.confirmed; return; }
        e.preventDefault();
        e.stopPropagation();
        confirmed = btn;
        closeMenus();
        $("h3", confirmDialog).textContent = btn.dataset.confirm;
        const text = $(".px-dialog-text", confirmDialog);
        text.textContent = btn.dataset.confirmText || "";
        text.hidden = !btn.dataset.confirmText;
        $("[data-go]", confirmDialog).textContent = btn.dataset.confirmGo || "Delete";
        confirmDialog.showModal();
        $("[data-close]", confirmDialog).focus();
    }, true);

    // ── A proctor's note to Meril: the note icon opens it in full ──
    const noteDialog = document.createElement("dialog");
    noteDialog.className = "px-dialog px-dialog-sm";
    noteDialog.setAttribute("aria-labelledby", "pxNoteTitle");
    noteDialog.innerHTML = `<div class="px-dialog-body">
        <header><h3 id="pxNoteTitle"></h3><button type="button" class="px-icon-btn" data-close aria-label="Close"><i class="fas fa-times"></i></button></header>
        <p class="px-note-text"></p>
        <footer><button type="button" class="px-btn" data-close>Close</button></footer></div>`;
    ($(".px-page") || document.body).appendChild(noteDialog);
    document.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-note]");
        if (!btn) return;
        closeMenus();
        $("h3", noteDialog).textContent = `Note from ${btn.dataset.noteFrom}`;
        $(".px-note-text", noteDialog).textContent = btn.dataset.note;
        noteDialog.showModal();
        $("footer [data-close]", noteDialog).focus();
    });

    // ── Requests: a whole row opens its request ──
    document.addEventListener("click", (e) => {
        const row = e.target.closest("tr[data-href]");
        if (!row || e.target.closest("a, button, input, label")) return;
        window.location.href = row.dataset.href;
    });

    // ── Masters: a search box filters its table's rows (data-filter="#table") ──
    document.addEventListener("input", (e) => {
        const box = e.target.closest("input[data-filter]");
        if (!box) return;
        const table = document.querySelector(box.dataset.filter);
        if (!table) return;
        const q = box.value.trim().toLowerCase();
        let shown = 0;
        $$("tbody tr[data-search]", table).forEach((row) => {
            row.hidden = !!q && !row.dataset.search.includes(q);
            if (!row.hidden) shown += 1;
        });
        const none = $(".px-noresults", table);
        if (none) none.hidden = shown > 0 || !q;
    });

    // ── Filters that apply straight away ──
    $$("[data-autosubmit]").forEach((field) => field.addEventListener("change", () => field.form.submit()));

    // ── "Who's available": quick ranges from today ──
    const rangeForm = $("#pxRangeForm");
    if (rangeForm) {
        $$("[data-range]", rangeForm).forEach((btn) => btn.addEventListener("click", () => {
            const today = new Date();
            const from = new Date(Date.UTC(today.getFullYear(), today.getMonth(), today.getDate()));
            const to = new Date(from);
            to.setUTCDate(to.getUTCDate() + Number(btn.dataset.range));
            rangeForm.elements.from.value = from.toISOString().slice(0, 10);
            rangeForm.elements.to.value = to.toISOString().slice(0, 10);
            rangeForm.submit();
        }));
    }

    // ── Proctors: copy link ──
    document.addEventListener("click", async (e) => {
        const btn = e.target.closest("[data-copy]");
        if (!btn) return;
        const text = btn.dataset.copy;
        try {
            await navigator.clipboard.writeText(text);
        } catch {
            const area = document.createElement("textarea");
            area.value = text;
            document.body.appendChild(area);
            area.select();
            document.execCommand("copy");
            area.remove();
        }
        const label = $("span", btn);
        btn.classList.add("is-done");
        label.textContent = "Copied";
        setTimeout(() => { btn.classList.remove("is-done"); label.textContent = "Copy link"; }, 1600);
    });

    // ── Proctors: search and status filter ──
    const search = $("#pxSearch");
    const stageBar = $("#pxStage");
    const rows = $$(".px-proctors tbody tr[data-search]");
    let stage = new URLSearchParams(location.search).get("stage") || "";
    if (stage === "sent" || stage === "opened") stage = "waiting";

    function rowMatchesStage(row) {
        if (stage === "inactive") return row.dataset.active === "0";
        if (row.dataset.active === "0") return false;
        if (!stage) return true;
        if (stage === "waiting") return row.dataset.stage === "sent" || row.dataset.stage === "opened";
        return row.dataset.stage === stage;
    }
    function filterRows() {
        const q = (search.value || "").trim().toLowerCase();
        let shownCount = 0;
        for (const row of rows) {
            const show = rowMatchesStage(row) && (!q || row.dataset.search.includes(q));
            row.hidden = !show;
            if (show) shownCount += 1;
            else { const pick = $(".px-pick", row); if (pick) pick.checked = false; }
        }
        const none = $(".px-noresults");
        if (none) none.hidden = shownCount > 0 || rows.length === 0;
        $$("button", stageBar).forEach((b) => b.classList.toggle("is-on", b.dataset.stage === stage));
        refreshSelection();
    }
    if (search) {
        search.addEventListener("input", filterRows);
        stageBar.addEventListener("click", (e) => {
            const btn = e.target.closest("button[data-stage]");
            if (!btn) return;
            stage = btn.dataset.stage;
            filterRows();
        });
    }

    // ── Proctors: selection → "Send links" bar ──
    const selectAll = $("#pxSelectAll");
    const selBar = $("#pxSelBar");
    const picks = () => $$(".px-pick").filter((p) => !p.closest("tr").hidden);
    function refreshSelection() {
        if (!selBar) return;
        const chosen = picks().filter((p) => p.checked).length;
        selBar.hidden = chosen === 0;
        $("#pxSelText").textContent = `${chosen} selected`;
        const all = picks();
        selectAll.checked = all.length > 0 && chosen === all.length;
        selectAll.indeterminate = chosen > 0 && chosen < all.length;
    }
    if (selectAll) {
        selectAll.addEventListener("change", () => { picks().forEach((p) => { p.checked = selectAll.checked; }); refreshSelection(); });
        document.addEventListener("change", (e) => { if (e.target.classList.contains("px-pick")) refreshSelection(); });
        $("#pxSelClear").addEventListener("click", () => { $$(".px-pick").forEach((p) => { p.checked = false; }); refreshSelection(); });
    }
    // First filter only now: filterRows → refreshSelection reads the selection controls declared above.
    if (search) filterRows();

    const emailDialog = $("#dlgEmail");
    const emailForm = $("#pxEmailForm");
    let emailIds = [];
    function askEmail(ids, title, text) {
        emailIds = ids;
        $("#pxEmailTitle").textContent = title;
        $("#pxEmailText").textContent = text;
        emailDialog.showModal();
    }
    if (emailDialog) {
        $("#pxEmailSelected").addEventListener("click", () => {
            const ids = picks().filter((p) => p.checked).map((p) => p.value);
            askEmail(ids, ids.length === 1 ? "Send link" : `Send ${ids.length} links`,
                     "Each proctor gets an email with their own personal link.");
        });
        document.addEventListener("click", (e) => {
            const btn = e.target.closest("[data-email-one]");
            if (btn) askEmail([btn.dataset.emailOne], "Send link", `${btn.dataset.name} gets an email with their personal link.`);
        });
        $("#pxEmailGo").addEventListener("click", () => {
            $$("input[name=ids]", emailForm).forEach((n) => n.remove());
            for (const id of emailIds) {
                const input = document.createElement("input");
                input.type = "hidden";
                input.name = "ids";
                input.value = id;
                emailForm.appendChild(input);
            }
            const go = $("#pxEmailGo");
            go.disabled = true;
            go.innerHTML = '<i class="fas fa-circle-notch fa-spin"></i> Sending…';
            emailForm.submit();
        });
    }

    // ── Proctors: new link ──
    const regenDialog = $("#dlgRegenerate");
    document.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-regenerate]");
        if (!btn || !regenDialog) return;
        closeMenus();
        $("form", regenDialog).action = btn.dataset.regenerate;
        $("[data-name]", regenDialog).textContent = btn.dataset.name;
        $("input[name=email]", regenDialog).checked = true;
        regenDialog.showModal();
    });

    // ── Proctors: email history ──
    const historyDialog = $("#dlgHistory");
    document.addEventListener("click", async (e) => {
        const btn = e.target.closest("[data-history]");
        if (!btn || !historyDialog) return;
        closeMenus();
        const body = $("#pxHistoryBody");
        body.innerHTML = '<p class="px-muted"><i class="fas fa-circle-notch fa-spin"></i> Loading…</p>';
        historyDialog.showModal();
        try {
            const response = await fetch(btn.dataset.history, { credentials: "same-origin" });
            body.innerHTML = response.ok ? await response.text() : '<p class="px-muted">Could not load the history.</p>';
        } catch {
            body.innerHTML = '<p class="px-muted">Could not load the history.</p>';
        }
    });
})();
