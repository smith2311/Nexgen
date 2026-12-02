/* Proctor availability — the proctor's own calendar (opened by their personal link).
 *
 * Tap days to select them, then choose Available / Tentative / Unavailable in
 * the sheet that rises. With a mouse, drag across days or Shift-click to
 * select a span; on a phone, two taps offer "select every day between".
 * Every change saves automatically and can be undone from the toast.
 * A day not marked shows as tentative from today on; nothing is saved for it.
 * Holidays and congresses are markers only and never block a day.
 * Below the calendar, a summary lists the days marked available and unavailable.
 */
(() => {
    "use strict";

    const data = JSON.parse(document.getElementById("pc-data").textContent);
    const csrf = document.querySelector("[name=csrfmiddlewaretoken]").value;
    const $ = (id) => document.getElementById(id);

    const LABELS = { available: "available", tentative: "tentative", unavailable: "unavailable" };
    const STATUS_TEXT = { available: "Available", tentative: "Tentative", unavailable: "Unavailable", booked: "Booked" };
    const MONTHS = ["January", "February", "March", "April", "May", "June", "July",
                    "August", "September", "October", "November", "December"];
    const DOW = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"];
    const SAVE_DELAY = 500;
    const TOAST_MS = 10000;
    // Two months side by side on a tablet or desktop, and on a phone held sideways.
    const wide = window.matchMedia("(min-width: 720px), (min-width: 640px) and (max-height: 500px)");

    const marks = new Map(Object.entries(data.marks));   // date → status
    const selected = new Set();                          // dates chosen, waiting for a status
    const pending = new Map();                           // date → status | null, not yet sent

    let view = data.today.slice(0, 7);                   // "YYYY-MM" of the first month shown
    let anchor = null;                                   // last day tapped, for Shift-click spans
    let drag = null;                                     // {add, last} while a mouse drags
    let mouseHandled = false;
    let undo = null;
    let toastTimer = null;
    let saveTimer = null;
    let inFlight = false;

    // ── Dates as ISO strings — compared and stepped in UTC, never shifted by time zones ──
    const iso = (y, m, d) => `${y}-${String(m + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
    const parse = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(Date.UTC(y, m - 1, d || 1)); };
    const fmt = (s, opts = { day: "numeric", month: "short" }) =>
        parse(s).toLocaleDateString("en-GB", { ...opts, timeZone: "UTC" });
    function* between(a, b) {
        if (a > b) [a, b] = [b, a];
        const day = parse(a);
        const end = parse(b);
        while (day <= end) {
            yield day.toISOString().slice(0, 10);
            day.setUTCDate(day.getUTCDate() + 1);
        }
    }
    const shiftMonth = (ym, n) => {
        const d = parse(`${ym}-01`);
        d.setUTCMonth(d.getUTCMonth() + n);
        return d.toISOString().slice(0, 7);
    };
    const editable = (d) => d >= data.editableFrom && d <= data.end;
    const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
    // What a day shows: its mark, or tentative when it has none and is still ahead.
    // A visit they said yes to: shown on its days, which are locked — a change goes through Meril.
    const BOOKED = data.booked || {};
    const booked = (d) => Object.prototype.hasOwnProperty.call(BOOKED, d);
    const isDefault = (d) => !booked(d) && !marks.has(d) && d >= data.today && d <= data.end;
    const shownStatus = (d) => (booked(d) ? "booked" : marks.get(d) || (isDefault(d) ? "tentative" : ""));

    const congressesOn = new Map();
    for (const c of data.congresses) {
        for (const d of between(c.start, c.end)) {
            if (!congressesOn.has(d)) congressesOn.set(d, []);
            congressesOn.get(d).push(c.name);
        }
    }

    // ── Months in the window: the year ribbon ──
    const windowMonths = [];
    for (let m = data.start.slice(0, 7); m <= data.end.slice(0, 7); m = shiftMonth(m, 1)) windowMonths.push(m);
    const shown = () => (wide.matches ? 2 : 1);
    const lastView = () => windowMonths[Math.max(0, windowMonths.length - shown())];

    function renderRibbon() {
        const ribbon = $("pcRibbon");
        ribbon.replaceChildren();
        const visible = new Set([view, shiftMonth(view, 1)].slice(0, shown()));
        for (const ym of windowMonths) {
            const [y, m] = ym.split("-").map(Number);
            const btn = el("button", "pc-rib");
            btn.type = "button";
            btn.dataset.month = ym;
            if (visible.has(ym)) { btn.classList.add("is-on"); btn.setAttribute("aria-current", "true"); }
            const label = el("span", "", MONTHS[m - 1].slice(0, 3));
            if (m === 1 || ym === windowMonths[0]) label.appendChild(el("small", "", String(y)));
            btn.appendChild(label);
            const ticks = el("span", "pc-ticks");
            const days = new Date(Date.UTC(y, m, 0)).getUTCDate();
            let marked = 0;
            for (let d = 1; d <= days; d++) {
                const date = iso(y, m - 1, d);
                const status = shownStatus(date);
                const tick = el("i", status ? `t-${status}` : "");
                if (date < data.today) tick.classList.add("t-past");
                if (marks.has(date) && date >= data.today) marked += 1;
                ticks.appendChild(tick);
            }
            btn.appendChild(ticks);
            btn.setAttribute("aria-label", `${MONTHS[m - 1]} ${y}, ${plural(marked, "day")} marked`);
            ribbon.appendChild(btn);
        }
        // Bring the month on show into the ribbon's view — sideways only, never scrolling the page.
        const on = ribbon.querySelector(".is-on");
        if (on && (on.offsetLeft < ribbon.scrollLeft || on.offsetLeft + on.offsetWidth > ribbon.scrollLeft + ribbon.clientWidth)) {
            ribbon.scrollLeft = on.offsetLeft - 8;
        }
    }

    $("pcRibbon").addEventListener("click", (e) => {
        const btn = e.target.closest(".pc-rib");
        if (!btn) return;
        view = btn.dataset.month > lastView() ? lastView() : btn.dataset.month;
        render();
    });

    // ── The month(s) on show ──
    function render() {
        if (view < windowMonths[0]) view = windowMonths[0];
        if (view > lastView()) view = lastView();
        const months = $("pcMonths");
        months.replaceChildren();
        for (let i = 0; i < shown(); i++) months.appendChild(monthCard(shiftMonth(view, i)));
        const cal = months.closest(".pc-cal");
        cal.classList.toggle("is-one", shown() === 1);
        cal.classList.toggle("is-two", shown() === 2);
        const [y, m] = view.split("-").map(Number);
        $("pcNavTitle").textContent = `${MONTHS[m - 1]} ${y}`;
        $("pcPrev").disabled = view <= windowMonths[0];
        $("pcNext").disabled = view >= lastView();
        renderRibbon();
    }

    function monthCard(ym) {
        const [year, month] = ym.split("-").map(Number);
        const card = el("section", "pc-month");
        card.appendChild(el("h2", "pc-month-title", `${MONTHS[month - 1]} ${year}`));
        const grid = el("div", "pc-grid");
        for (const d of DOW) grid.appendChild(el("div", "pc-dow", d));

        const lead = (new Date(Date.UTC(year, month - 1, 1)).getUTCDay() + 6) % 7;   // Monday first
        for (let i = 0; i < lead; i++) grid.appendChild(el("div"));
        const days = new Date(Date.UTC(year, month, 0)).getUTCDate();
        for (let n = 1; n <= days; n++) {
            const d = iso(year, month - 1, n);
            const btn = el("button", "pc-day");
            btn.type = "button";
            btn.dataset.date = d;
            btn.appendChild(el("span", "pc-num", String(n)));
            if ((lead + n - 1) % 7 >= 5) btn.classList.add("is-weekend");
            if (d === data.today) btn.classList.add("is-today");
            if (data.holidays[d]) btn.classList.add("is-holiday");
            if (booked(d)) btn.classList.add("is-booked");
            if (congressesOn.has(d)) btn.appendChild(el("span", "pc-congress-bar"));
            if (!editable(d)) { btn.classList.add("is-past"); btn.disabled = true; }
            paint(btn);
            grid.appendChild(btn);
        }
        card.appendChild(grid);

        // What falls in this month: holidays, then congresses.
        const first = iso(year, month - 1, 1);
        const last = iso(year, month - 1, days);
        const refs = [];
        for (const d of between(first, last)) {
            if (data.holidays[d]) refs.push({ when: fmt(d), text: data.holidays[d], kind: "holiday", sort: d });
        }
        for (const run of bookedRuns(first, last)) {
            refs.push({ when: run.from === run.to ? fmt(run.from) : `${parse(run.from).getUTCDate()}–${fmt(run.to)}`,
                        text: `Booked: ${run.label}`, kind: "booked", sort: run.from });
        }
        for (const c of data.congresses) {
            if (c.start > last || c.end < first) continue;
            const when = c.start === c.end ? fmt(c.start)
                : `${parse(c.start).getUTCDate()}–${fmt(c.end)}`;
            refs.push({ when, text: [c.name, c.place].filter(Boolean).join(", "), kind: "congress", sort: c.start });
        }
        if (refs.length) {
            refs.sort((a, b) => a.sort.localeCompare(b.sort));
            const list = el("ul", "pc-refs");
            for (const r of refs) {
                const li = el("li", `r-${r.kind}`);
                li.appendChild(el("time", "", r.when));
                li.appendChild(el("span", "", r.text));
                list.appendChild(li);
            }
            card.appendChild(list);
        }
        return card;
    }

    // Booked days in a span, joined into runs of the same visit: [{from, to, label}].
    function bookedRuns(first, last) {
        const runs = [];
        for (const d of between(first, last)) {
            if (!booked(d)) continue;
            const prev = runs[runs.length - 1];
            if (prev && prev.label === BOOKED[d] && between(prev.to, d).length === 2) prev.to = d;
            else runs.push({ from: d, to: d, label: BOOKED[d] });
        }
        return runs;
    }

    // At the top: the visits they're booked for, and who to write to for a change.
    function renderBooked() {
        const box = $("pcBooked");
        if (!box) return;
        const runs = bookedRuns(data.today, data.end);
        box.hidden = !runs.length;
        if (!runs.length) return;
        box.replaceChildren(el("b", "", runs.length === 1 ? "You're booked for a Meril visit" : "You're booked for Meril visits"));
        const list = el("ul");
        for (const run of runs) {
            list.appendChild(el("li", "", `${run.from === run.to ? fmt(run.from) : `${fmt(run.from)} – ${fmt(run.to)}`}: ${run.label}`));
        }
        box.appendChild(list);
        const note = el("span", "", "Those days are locked. To change anything, write to ");
        const contact = data.contact || {};
        if (contact.email) {
            const link = el("a", "", contact.name || contact.email);
            link.href = `mailto:${contact.email}`;
            note.appendChild(link);
            note.appendChild(document.createTextNode("."));
        } else {
            note.appendChild(document.createTextNode("Meril."));
        }
        box.appendChild(note);
    }

    function paint(btn) {
        const d = btn.dataset.date;
        const status = shownStatus(d);
        btn.classList.remove("s-available", "s-tentative", "s-unavailable", "s-booked");
        if (status) btn.classList.add(`s-${status}`);
        btn.classList.toggle("is-selected", selected.has(d));
        btn.setAttribute("aria-pressed", String(selected.has(d)));
        const label = booked(d) ? `Booked: ${BOOKED[d]} — locked`
            : isDefault(d) ? "Tentative (not marked)" : status ? STATUS_TEXT[status] : "Not marked";
        const parts = [fmt(d, { weekday: "long", day: "numeric", month: "long" }), label];
        if (data.holidays[d]) parts.push(`Public holiday: ${data.holidays[d]}`);
        if (congressesOn.has(d)) parts.push(`Congress: ${congressesOn.get(d).join(", ")}`);
        btn.title = parts.join("\n");
        btn.setAttribute("aria-label", parts.join(", "));
    }

    const cell = (d) => document.querySelector(`.pc-day[data-date="${d}"]`);
    const repaint = (d) => { const btn = cell(d); if (btn) paint(btn); };

    function el(tag, cls, text) {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    // ── Selecting days ──
    function select(d, on) {
        if (!editable(d) || booked(d)) return;
        if (on) selected.add(d); else selected.delete(d);
        repaint(d);
    }

    function tap(d, shift) {
        hideToast();
        if (booked(d) && !shift) {
            showToast(`Booked for ${BOOKED[d]}. To change it, please contact ${(data.contact || {}).name || "Meril"}.`);
            return;
        }
        if (shift && anchor) {
            for (const day of between(anchor, d)) select(day, true);
        } else {
            select(d, !selected.has(d));
        }
        anchor = d;
        updateSheet();
        keepAboveSheet(d);
    }

    // On a short screen the sheet can cover the day just tapped; scroll it back into sight.
    function keepAboveSheet(d) {
        const sheet = $("pcSheet");
        const btn = cell(d);
        if (sheet.hidden || !btn) return;
        // Where the sheet will rest once it has risen — its height is known straight away,
        // even while it is still sliding in.
        const limit = window.innerHeight - sheet.offsetHeight - 12;
        const bottom = btn.getBoundingClientRect().bottom;
        const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        if (bottom > limit) window.scrollBy({ top: bottom - limit, behavior: calm ? "auto" : "smooth" });
    }

    const dayFrom = (target) => {
        const btn = target.closest(".pc-day");
        return btn && !btn.disabled ? btn.dataset.date : null;
    };

    // A mouse selects on press and keeps selecting while it drags; touch and keyboard select on click.
    const monthsEl = $("pcMonths");
    monthsEl.addEventListener("pointerdown", (e) => {
        if (e.pointerType !== "mouse" || e.button !== 0) return;
        const d = dayFrom(e.target);
        if (!d) return;
        e.preventDefault();
        mouseHandled = true;
        if (e.shiftKey) { tap(d, true); return; }
        drag = { add: !selected.has(d), last: d };
        hideToast();
        select(d, drag.add);
        anchor = d;
        updateSheet();
    });
    monthsEl.addEventListener("pointerover", (e) => {
        if (!drag) return;
        const d = dayFrom(e.target);
        if (!d) return;
        // A quick drag skips cells; cover every day since the last one.
        for (const day of between(drag.last, d)) select(day, drag.add);
        drag.last = d;
        updateSheet();
    });
    window.addEventListener("pointerup", () => { drag = null; });
    monthsEl.addEventListener("click", (e) => {
        if (mouseHandled) { mouseHandled = false; return; }
        const d = dayFrom(e.target);
        if (d) tap(d, e.shiftKey);
    });

    // A sideways swipe across the calendar turns the month, as in a phone's own calendar.
    const calEl = document.querySelector(".pc-cal");
    let swipe = null;
    calEl.addEventListener("touchstart", (e) => {
        swipe = e.touches.length === 1 ? { x: e.touches[0].clientX, y: e.touches[0].clientY } : null;
    }, { passive: true });
    calEl.addEventListener("touchend", (e) => {
        if (!swipe || drag) return;
        const dx = e.changedTouches[0].clientX - swipe.x;
        const dy = e.changedTouches[0].clientY - swipe.y;
        swipe = null;
        if (Math.abs(dx) < 60 || Math.abs(dx) < 1.5 * Math.abs(dy)) return;
        const to = shiftMonth(view, dx < 0 ? 1 : -1);
        if (to < windowMonths[0] || to > lastView()) return;
        view = to;
        render();
    }, { passive: true });

    $("pcPrev").addEventListener("click", () => { view = shiftMonth(view, -1); render(); });
    $("pcNext").addEventListener("click", () => { view = shiftMonth(view, 1); render(); });
    $("pcToday").addEventListener("click", () => { view = data.today.slice(0, 7); render(); });
    wide.addEventListener("change", render);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") clearSelection(); });

    // ── The sheet ──
    function sortedSelection() { return [...selected].sort(); }

    function gap() {
        // With two or more days picked, offer every day between the first and the last.
        if (selected.size < 2) return null;
        const days = sortedSelection();
        const span = [...between(days[0], days[days.length - 1])].filter(editable);
        return span.length > selected.size ? { from: days[0], to: days[days.length - 1], count: span.length } : null;
    }

    function updateSheet() {
        const sheet = $("pcSheet");
        document.body.classList.toggle("has-sheet", selected.size > 0);
        if (!selected.size) { sheet.hidden = true; return; }
        sheet.hidden = false;
        $("pcSheetCount").textContent = `${plural(selected.size, "day")} selected`;
        const g = gap();
        const fill = $("pcFill");
        fill.hidden = !g;
        if (g) fill.textContent = `Select all ${g.count} days from ${fmt(g.from)} to ${fmt(g.to)}`;
        const statuses = new Set(sortedSelection().map(shownStatus));
        const same = statuses.size === 1 ? [...statuses][0] : null;
        document.querySelectorAll(".pc-choice").forEach((b) => b.classList.toggle("is-current", b.dataset.status === same));
    }

    function clearSelection() {
        const days = [...selected];
        selected.clear();
        days.forEach(repaint);
        anchor = null;
        updateSheet();
    }

    $("pcFill").addEventListener("click", () => {
        const g = gap();
        if (g) for (const d of between(g.from, g.to)) select(d, true);
        updateSheet();
    });
    $("pcDeselect").addEventListener("click", clearSelection);
    document.querySelectorAll(".pc-choice").forEach((b) => b.addEventListener("click", () => apply(b.dataset.status)));

    function apply(status) {
        const days = sortedSelection();
        if (!days.length) return;
        const before = days.map((d) => [d, marks.get(d) || null]);
        for (const d of days) setDay(d, status);
        selected.clear();
        anchor = null;
        days.forEach((d) => { const btn = cell(d); if (btn) { paint(btn); flash(btn); } });
        updateSheet();
        renderRibbon();
        renderSummary();
        undo = before;
        showToast(status ? `${plural(days.length, "day")} marked ${LABELS[status]}` : `Marks removed from ${plural(days.length, "day")}`);
    }

    function setDay(d, status) {
        if ((marks.get(d) || null) === status) return;
        if (status) marks.set(d, status); else marks.delete(d);
        pending.set(d, status);
        scheduleSave();
    }

    function flash(btn) {
        btn.classList.remove("is-flash");
        void btn.offsetWidth;  // restart the animation
        btn.classList.add("is-flash");
    }

    // ── Toast with Undo ──
    function showToast(text) {
        $("pcToastText").textContent = text;
        $("pcUndo").hidden = !undo;
        $("pcToast").hidden = false;
        clearTimeout(toastTimer);
        toastTimer = setTimeout(hideToast, TOAST_MS);
    }
    function hideToast() {
        $("pcToast").hidden = true;
        undo = null;
    }
    // The toast stays while the pointer rests on it, so Undo can't vanish under the cursor.
    $("pcToast").addEventListener("pointerenter", () => clearTimeout(toastTimer));
    $("pcToast").addEventListener("pointerleave", () => { toastTimer = setTimeout(hideToast, TOAST_MS / 2); });
    $("pcUndo").addEventListener("click", () => {
        if (!undo) return;
        const restore = undo;
        undo = null;
        for (const [d, status] of restore) { setDay(d, status); repaint(d); }
        renderRibbon();
        renderSummary();
        showToast("Change undone");
    });

    // ── Summary: per month, the days marked available and unavailable from today on ──
    const SUMMED = ["available", "unavailable"];
    // Day numbers as ranges: [3, 4, 5, 9, 11, 12] → "3–5, 9, 11–12"
    function dayRanges(days) {
        const parts = [];
        for (let i = 0; i < days.length; i++) {
            let j = i;
            while (j + 1 < days.length && days[j + 1] === days[j] + 1) j++;
            parts.push(i === j ? String(days[i]) : `${days[i]}–${days[j]}`);
            i = j;
        }
        return parts.join(", ");
    }

    function renderSummary() {
        const months = new Map();   // "YYYY-MM" → { available: [day numbers], unavailable: [...], booked: [...] }
        const total = { available: 0, unavailable: 0 };
        const month = (ym) => {
            if (!months.has(ym)) months.set(ym, { available: [], unavailable: [], booked: [] });
            return months.get(ym);
        };
        for (const [d, status] of marks) {
            if (d < data.today || booked(d) || !SUMMED.includes(status)) continue;
            month(d.slice(0, 7))[status].push(Number(d.slice(8)));
            total[status] += 1;
        }
        for (const d of Object.keys(BOOKED)) if (d >= data.today) month(d.slice(0, 7)).booked.push(Number(d.slice(8)));
        const rows = $("pcSumRows");
        rows.replaceChildren();
        for (const ym of [...months.keys()].sort()) {
            const [y, m] = ym.split("-").map(Number);
            const row = el("button", "pc-sum-row");
            row.type = "button";
            row.dataset.month = ym;
            row.title = `Show ${MONTHS[m - 1]} ${y}`;
            row.appendChild(el("span", "pc-sum-m", `${MONTHS[m - 1]} ${y}`));
            for (const status of [...SUMMED, "booked"]) {
                const days = months.get(ym)[status].sort((a, b) => a - b);
                if (!days.length) continue;
                const line = el("span", `pc-sum-line l-${status}`);
                line.appendChild(el("span", "pc-sum-label", STATUS_TEXT[status]));
                line.appendChild(el("span", "pc-sum-days", dayRanges(days)));
                line.appendChild(el("span", "pc-sum-n", plural(days.length, "day")));
                row.appendChild(line);
            }
            rows.appendChild(row);
        }
        for (const cell of document.querySelectorAll(".pc-sum-total [data-total]")) {
            cell.textContent = String(total[cell.dataset.total]);
        }
        $("pcSumGrid").hidden = months.size === 0;
        $("pcSumEmpty").hidden = months.size > 0;
    }

    // A month jumps the calendar to it.
    document.querySelector(".pc-summary").addEventListener("click", (e) => {
        const row = e.target.closest(".pc-sum-row");
        if (!row) return;
        view = row.dataset.month > lastView() ? lastView() : row.dataset.month;
        render();
        const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        document.querySelector(".pc-cal").scrollIntoView({ behavior: calm ? "auto" : "smooth", block: "start" });
    });

    // ── Saving ──
    function scheduleSave() {
        setSave("saving");
        clearTimeout(saveTimer);
        saveTimer = setTimeout(flush, SAVE_DELAY);
    }

    async function post(body) {
        const response = await fetch(data.saveUrl, {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
            body: JSON.stringify(body),
            credentials: "same-origin",
        });
        const json = await response.json().catch(() => ({}));
        if (!response.ok || !json.ok) throw new Error(json.error || `Error ${response.status}`);
        return json;
    }

    async function flush() {
        if (inFlight || pending.size === 0) return;
        const batch = Object.fromEntries(pending);
        pending.clear();
        inFlight = true;
        try {
            const saved = await post({ changes: batch });
            setSave(pending.size ? "saving" : "saved");
            // "Last updated on …" follows the save, so Meril can tell a fresh calendar from a stale one.
            if (saved.updatedOn) {
                $("pcUpdated").hidden = false;
                $("pcUpdated").querySelector("b").textContent = saved.updatedOn;
            }
        } catch (err) {
            // Put the batch back under anything changed since, and offer a retry.
            for (const [d, s] of Object.entries(batch)) if (!pending.has(d)) pending.set(d, s);
            setSave("error", err.message);
        } finally {
            inFlight = false;
            if (pending.size && $("pcSave").dataset.state !== "error") scheduleSave();
        }
    }

    function setSave(state, message) {
        const box = $("pcSave");
        box.dataset.state = state;
        const icon = { saved: "fa-check-circle", saving: "fa-circle-notch fa-spin", error: "fa-exclamation-circle" }[state];
        const text = { saved: "Saved", saving: "Saving…", error: "Not saved — tap to retry" }[state];
        box.innerHTML = `<i class="fas ${icon}"></i><span></span>`;
        box.querySelector("span").textContent = text;
        box.title = message || "";
    }
    $("pcSave").addEventListener("click", () => { if ($("pcSave").dataset.state === "error") flush(); });
    window.addEventListener("beforeunload", (e) => {
        if (pending.size || inFlight) { e.preventDefault(); e.returnValue = ""; }
    });

    // ── The note to Meril ──
    const noteBtn = $("pcCommentSave");
    let savedNote = $("pcComment").value;
    async function saveNote() {
        const text = $("pcComment").value;
        await post({ comment: text });
        savedNote = text;
    }
    noteBtn.addEventListener("click", async () => {
        noteBtn.disabled = true;
        try {
            await saveNote();
            noteBtn.textContent = "Note saved";
        } catch {
            noteBtn.textContent = "Not saved — try again";
        } finally {
            noteBtn.disabled = false;
            setTimeout(() => { noteBtn.textContent = "Save note"; }, 2500);
        }
    });

    // ── Close: every tap is already saved; this saves anything still on its way, then shows the summary ──
    const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

    async function saveEverything() {
        clearTimeout(saveTimer);
        for (let tries = 0; (pending.size || inFlight) && tries < 100; tries++) {
            if (inFlight) { await pause(100); continue; }
            await flush();
            if ($("pcSave").dataset.state === "error") return false;
        }
        if ($("pcComment").value !== savedNote) {
            try { await saveNote(); } catch (err) { setSave("error", err.message); return false; }
        }
        return pending.size === 0 && !inFlight;
    }

    function summary() {
        const counts = { available: 0, unavailable: 0 };
        for (const [d, status] of marks) if (d >= data.today && !booked(d) && status in counts) counts[status] += 1;
        const parts = Object.entries(counts).filter(([, n]) => n).map(([s, n]) => `${plural(n, "day")} ${LABELS[s]}`);
        if (!parts.length) return "You haven't marked any days available or unavailable, so every day stays tentative.";
        return `You've marked ${parts.join(" and ")}. Every other day stays tentative.`;
    }

    const doneBtn = $("pcDone");
    doneBtn.addEventListener("click", async () => {
        clearSelection();
        hideToast();
        doneBtn.disabled = true;
        doneBtn.textContent = "Saving…";
        const ok = await saveEverything();
        doneBtn.disabled = false;
        doneBtn.textContent = "Close";
        if (!ok) {
            showToast("Your last changes aren't saved yet. Check your connection and tap Close again.");
            return;
        }
        $("pcFinishSummary").textContent = summary();
        $("pcFinish").hidden = false;
        ($("pcClose") || $("pcBack")).focus();
    });

    function closeFinish() {
        $("pcFinish").hidden = true;
        doneBtn.focus();
    }
    $("pcBack").addEventListener("click", closeFinish);
    $("pcFinish").addEventListener("keydown", (e) => { if (e.key === "Escape") closeFinish(); });

    // A page can close itself only when it was opened as a fresh tab (as an email link
    // usually is). If the browser refuses, say how to close it instead.
    const closeBtn = $("pcClose");
    if (closeBtn) {
        closeBtn.addEventListener("click", () => {
            window.close();
            setTimeout(() => {
                closeBtn.hidden = true;
                $("pcCloseHint").hidden = false;
            }, 300);
        });
    }

    render();
    renderSummary();
    renderBooked();
    setSave("saved");
})();
