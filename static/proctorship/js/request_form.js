/* The Proctorship Request Form, in five steps: Visit → Cases → Site preparation → Proctors → Send.
 *
 *   • Short lists are one-tap buttons (.rq-chips): a hidden input carries the answer;
 *     a group marked .is-clearable unsets on a second tap. "+ Other" types in an answer
 *     that isn't on the list: used on this request, offered to everyone once an admin approves it.
 *   • The hospital and the clinical specialist are suggested from their lists as you type, or
 *     written in new; a hospital fills in its city and country, a contact their email - both still
 *     editable. The country is a dropdown of the Countries list only: it decides the time
 *     zone, holidays and country managers. Several requesting physicians and Meril contacts: "Add" puts in a row.
 *   • Urgent shows only when the first case is under a week away (Vishesh's review).
 *   • The visit is a first day and a length (1, 2, 3 days or other dates); on a longer
 *     visit each case card picks its own day.
 *   • The cases planned (1 to 8) cap the case cards: "Add a case" stops at the plan, and
 *     a plan lowered below the cards already filled in is flagged, never cut. Number
 *     boxes take digits only.
 *   • Case cards follow the programme's form: pathology options follow the valve, a
 *     prior valve only when the procedure isn't native, a box opens for "Not specified"
 *     or "Other", and the extra questions appear only when they apply.
 *   • "Next" checks the step and puts each problem next to its field; any step can be
 *     opened from the step bar. Sending checks everything, and the server checks again -
 *     its messages come back to the same places.
 *   • "This request" (the side panel) and the last step read the form back as it stands.
 *   • "Save draft" keeps the form as it is, unchecked, to finish later (Requests → My drafts).
 *     Leaving a changed form by any link on the page asks first: save it as a draft,
 *     discard it, or keep editing. A draft opens at the first step that still needs something.
 *
 * The field names are the ones RequestForm reads, so nothing here changes what is saved.
 */
(() => {
    "use strict";

    const read = (id) => JSON.parse(document.getElementById(id).textContent);
    const LISTS = read("rq-lists");
    const MEMORY = read("rq-memory");
    const INITIAL = read("rq-initial");
    const SERVER_ERRORS = read("rq-errors");
    const APPROVER = read("rq-approver");
    const LETTERS = "abcdefgh";
    // What else an answer makes the form ask - set per entry on the Masters tab ("when chosen").
    const how = (field, value) => ((LISTS.behaviour || {})[field] || {})[value] || "";
    const $ = (sel, root = document) => root.querySelector(sel);
    const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
    const form = $("#rqForm");
    const EDITING = !!form.dataset.editing;  // an admin editing a sent request (views_requests.request_edit)
    const field = (name) => form.elements.namedItem(name);
    const val = (name) => ((field(name) || {}).value || "").trim();
    const el = (tag, cls, text) => {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text !== undefined) node.textContent = text;
        return node;
    };
    const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
    // "Myval Octapro Plus" - never "Myval Myval …".
    const seriesLabel = () => { const s = val("series"); return !s ? "" : /^myval/i.test(s) ? s : `Myval ${s}`; };

    // ── Dates, as ISO strings handled in UTC so no time zone shifts a day ──
    const toDate = (iso) => { const [y, m, d] = iso.split("-").map(Number); return new Date(Date.UTC(y, m - 1, d)); };
    const toIso = (d) => d.toISOString().slice(0, 10);
    const addDays = (iso, n) => { const d = toDate(iso); d.setUTCDate(d.getUTCDate() + n); return toIso(d); };
    const dayLabel = (iso, opts = { weekday: "short", day: "numeric", month: "short" }) =>
        toDate(iso).toLocaleDateString("en-GB", { ...opts, timeZone: "UTC" });
    const validIso = (s) => /^\d{4}-\d{2}-\d{2}$/.test(s || "");

    // ── One-tap choices ──
    const chipValue = (group) => $("input[type=hidden]", group).value;
    function setChips(group, value, quiet) {
        $("input[type=hidden]", group).value = value;
        $$(".rq-chip[data-v]", group).forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === value)));
        if (!quiet) group.dispatchEvent(new Event("change", { bubbles: true }));
    }
    function chip(value, label, isNew) {
        const b = el("button", `rq-chip${isNew ? " is-new" : ""}`, label || value);
        b.type = "button";
        b.dataset.v = value;
        if (isNew) b.title = "New - used on this request; the proctorship team approves it for the list";
        return b;
    }
    function fillChips(group, options, quiet) {
        const keep = chipValue(group);
        $$(".rq-chip:not(.rq-chip-add), .rq-adder", group).forEach((b) => b.remove());
        const adder = $(".rq-chip-add", group);
        for (const o of options) group.insertBefore(chip(o.value || o, o.label), adder);
        setChips(group, options.some((o) => (o.value || o) === keep) ? keep : "", quiet);
    }
    form.addEventListener("click", (e) => {
        const picked = e.target.closest(".rq-chip[data-v]");
        if (!picked) return;
        const group = picked.closest(".rq-chips");
        if (group.classList.contains("is-locked")) return;
        const again = chipValue(group) === picked.dataset.v;
        setChips(group, again && group.classList.contains("is-clearable") ? "" : picked.dataset.v);
    });

    // "+ Other": type in an answer that isn't on the list. It is chosen at once, and joins the
    // list for everyone when the request is sent (the server keeps it - choices.remember).
    function openAdder(button) {
        const group = button.closest(".rq-chips");
        const box = el("span", "rq-adder");
        const input = el("input", "rq-adder-input");
        input.maxLength = 100;
        input.placeholder = `Type a new ${button.dataset.add}`;
        input.setAttribute("aria-label", `New ${button.dataset.add}`);
        const ok = el("button", "rq-chip rq-adder-ok", "Add");
        ok.type = "button";
        const cancel = el("button", "px-icon-btn rq-adder-x");
        cancel.type = "button";
        cancel.innerHTML = '<i class="fas fa-times"></i>';
        cancel.setAttribute("aria-label", "Cancel");
        box.append(input, ok, cancel);
        button.hidden = true;
        group.insertBefore(box, button);
        input.focus();
        const close = () => { box.remove(); button.hidden = false; };
        const add = () => {
            const value = input.value.trim().replace(/\s+/g, " ");
            close();
            if (!value) { button.focus(); return; }
            const same = $$(".rq-chip[data-v]", group).find((b) => b.dataset.v.toLowerCase() === value.toLowerCase());
            const target = same || group.insertBefore(chip(value, value, true), button);
            setChips(group, target.dataset.v);
            target.focus();
            if (!same) shareWithOtherCases(group, value);
        };
        ok.addEventListener("click", add);
        cancel.addEventListener("click", () => { close(); button.focus(); });
        input.addEventListener("keydown", (e) => {
            if (e.key === "Enter") { e.preventDefault(); add(); }
            if (e.key === "Escape") { e.preventDefault(); close(); button.focus(); }
        });
    }
    form.addEventListener("click", (e) => {
        const button = e.target.closest(".rq-chip-add");
        if (button) openAdder(button);
    });

    // A new answer on one case card is offered on the others too (not chosen), and on cards added later.
    // A pathology belongs to its valve, so it stays on its own card until the request is sent.
    function shareWithOtherCases(group, value) {
        const key = group.dataset.k;
        if (!key || key === "pathology" || key === "date" || !Array.isArray(LISTS[key])) return;
        LISTS[key].push(value);
        for (const other of $$(`.rq-chips[data-k="${key}"]`)) {
            if (other === group || $$(".rq-chip[data-v]", other).some((b) => b.dataset.v === value)) continue;
            other.insertBefore(chip(value, value, true), $(".rq-chip-add", other));
        }
    }

    // ── Step 1: the visit days ──
    const first = $("#rqFirst");
    const last = $("#rqLast");
    let length = (() => {
        if (!validIso(first.value) || !validIso(last.value)) return 1;
        const n = Math.round((toDate(last.value) - toDate(first.value)) / 864e5) + 1;
        return n >= 1 && n <= 3 ? n : "other";
    })();

    function visitDays() {
        const a = first.value;
        const b = last.value || a;
        if (!validIso(a) || !validIso(b) || b < a) return [];
        const days = [];
        for (let d = a; d <= b && days.length < 31; d = addDays(d, 1)) days.push(d);
        return days;
    }

    function syncLength() {
        $$("#rqLength .rq-chip").forEach((b) => b.setAttribute("aria-pressed", String(String(length) === b.dataset.days)));
        $("#rqLastField").hidden = length !== "other";
        if (validIso(first.value)) {
            if (length !== "other") last.value = addDays(first.value, length - 1);
            last.min = first.value;
        }
        const days = visitDays();
        const info = $("#rqRangeInfo");
        info.hidden = days.length < 2;
        if (days.length > 1) info.textContent = `${dayLabel(days[0])} to ${dayLabel(days[days.length - 1])} - ${days.length} days. Each case gets its own day in the next step.`;
        syncCaseDays();
    }
    $("#rqLength").addEventListener("click", (e) => {
        const b = e.target.closest("[data-days]");
        if (!b) return;
        length = b.dataset.days === "other" ? "other" : Number(b.dataset.days);
        if (length === "other" && !last.value && validIso(first.value)) last.value = first.value;
        syncLength();
        changed(true);
        if (length === "other") last.focus();
    });
    ["input", "change"].forEach((ev) => {
        first.addEventListener(ev, () => { syncLength(); syncUrgent(); changed(true); });
        last.addEventListener(ev, () => { syncCaseDays(); changed(true); });
    });

    const setValue = (input, value) => {
        if (!input || input.value === value) return;
        input.value = value;
        input.dispatchEvent(new Event("input", { bubbles: true }));
    };
    // ── The hospital and the clinical specialist: suggested from their lists as you type (Vishesh, 18 Nov) ──
    // A name on the list is written its way; one that isn't is used on this request and reviewed before it joins.
    const onList = (list, typed) => {
        const t = typed.trim().toLowerCase();
        return t ? list.find((x) => x.name.toLowerCase() === t) : undefined;
    };
    const hospital = field("hospital");
    function syncHospital(e) {
        const typed = hospital.value.trim();
        const known = onList(MEMORY.hospitals, typed);
        // Only once the typing is done: "CHU" on the way to "CHU de Rouen" isn't a new hospital.
        if (!e || e.type === "change") $("#rqHospitalNew").hidden = !typed || !!known;
        else if (known) $("#rqHospitalNew").hidden = true;
        if (!e || !known) return;
        if (e.type === "change" && hospital.value !== known.name) setValue(hospital, known.name);
        // Its city and country, where the list has them - both stay editable. The tracker's hospitals come
        // without (18 Nov): what's there is kept.
        if (known.city) setValue(field("city"), known.city);
        const country = (known.country || "").toLowerCase();
        const match = country && Array.from(field("country").options).find((o) => o.value && o.value.toLowerCase() === country);
        if (match) setValue(field("country"), match.value);
    }
    hospital.addEventListener("input", syncHospital);
    hospital.addEventListener("change", syncHospital);
    syncHospital();

    // The clinical specialist: their email filled in from the list (editable). A new one comes with their email
    // (Vishesh, 31 Oct) - and one on the list without an email gives it this once (the tracker's names, 18 Nov).
    const csName = field("cs_name"), csEmail = field("cs_email");
    let csFilled = "";  // the email the list put in, taken out again if the name changes to someone else
    function syncCs(e) {
        const typed = csName.value.trim();
        const known = onList(MEMORY.specialists, typed);
        if (e && known && known.email) {
            setValue(csEmail, known.email);
            csFilled = known.email;
        } else if (e && !known && csFilled && csEmail.value === csFilled) {
            setValue(csEmail, "");
            csFilled = "";
        }
        if (e && e.type === "change" && known && csName.value !== known.name) setValue(csName, known.name);
        const needsEmail = !!typed && !(known && known.email);
        $("#rqCsEmailField").hidden = !typed;
        if (!e || e.type === "change") $("#rqCsNew").hidden = !needsEmail;  // as for the hospital: once typed
        else if (!needsEmail) $("#rqCsNew").hidden = true;
        csEmail.toggleAttribute("data-req", needsEmail);
    }
    csName.addEventListener("input", syncCs);
    csName.addEventListener("change", syncCs);
    syncCs();

    // ── Several physicians and Meril contacts: the first row is physician / poc, the rest physician-1, poc-1 … ──
    const MAX_PEOPLE = LISTS.maxPeople || 5;
    function renumberPeople(box) {
        const kind = box.dataset.people;
        $$(".rq-person", box).forEach((row, i) => {
            const suffix = i ? `-${i}` : "";
            $$("input", row).forEach((input) => {
                const base = input.hasAttribute("data-poc-email") ? "poc_email" : kind;
                input.name = base + suffix;
            });
        });
        $(".rq-person-add", box).hidden = $$(".rq-person", box).length >= MAX_PEOPLE;
    }
    $$("[data-people]").forEach((box) => {
        renumberPeople(box);
        box.addEventListener("click", (e) => {
            if (e.target.closest(".rq-person-add")) {
                const row = $(".rq-person", box).cloneNode(true);
                $$("input", row).forEach((input) => { input.value = ""; input.removeAttribute("data-req"); input.removeAttribute("id"); input.classList.remove("is-invalid"); });
                $$(".rq-err", row).forEach((n) => n.remove());
                if (!$(".rq-person-x", row)) {
                    const x = el("button", "rq-person-x");
                    x.type = "button";
                    x.setAttribute("aria-label", "Remove this row");
                    x.innerHTML = '<i class="fas fa-times"></i>';
                    row.appendChild(x);
                }
                $(".rq-people-rows", box).appendChild(row);
                renumberPeople(box);
                $("input", row).focus();
                changed();
                return;
            }
            const x = e.target.closest(".rq-person-x");
            if (x) {
                x.closest(".rq-person").remove();
                renumberPeople(box);
                changed();
            }
        });
    });
    // A Meril contact from the employee list fills in their email - still editable. A new name needs their email,
    // this once: they join the list (Vishesh, 13 Nov).
    form.addEventListener("change", (e) => {
        const name = e.target.closest("[data-poc-name]");
        if (!name) return;
        const typed = name.value.trim().toLowerCase();
        const known = MEMORY.pocs.find((p) => p.name.toLowerCase() === typed);
        const email = $("[data-poc-email]", name.closest(".rq-person"));
        if (known && known.email) setValue(email, known.email);
        email.toggleAttribute("data-req", !!typed && !(known && known.email));
    });
    const people = (kind) => $$(`[data-people="${kind}"] .rq-person`).map((row) => $$("input", row).map((i) => i.value.trim()));

    // ── The date of the request: the requester's own, not the server's (Vishesh, 18 Nov) ──
    const urgentBox = $("#rqUrgentBox");
    if (!EDITING) {
        const now = new Date();
        const local = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
        field("request_date").value = local;
        urgentBox.dataset.today = local;
    }

    // ── Urgent, and the reason for the short notice: only when the first case is less than a week away ──
    function syncUrgent() {
        const today = urgentBox.dataset.today;
        const soon = validIso(first.value) && validIso(today)
            && (toDate(first.value) - toDate(today)) / 86400000 < Number(urgentBox.dataset.urgentDays || 7);
        urgentBox.hidden = !soon;
        if (!soon) field("urgent").checked = false;
    }

    // ── Step 2: the case cards ──
    const casesHost = $("#rqCases");
    const addCase = $("#rqAddCase");
    const planned = $("#rqPlanned");
    const MAX = LISTS.maxCases;
    const plannedValue = () => (/^\d+$/.test(planned.value.trim()) ? Number(planned.value) : NaN);
    const cardCount = () => $$(".rq-case", casesHost).length;

    function plannedProblem() {
        const n = plannedValue();
        if (!planned.value.trim()) return `Give the number of cases planned, from 1 to ${MAX}.`;
        if (!Number.isInteger(n) || n < 1) return `Plan at least 1 case - from 1 to ${MAX}.`;
        if (n > MAX) return `At most ${MAX} cases can be planned for one visit.`;
        if (cardCount() > n) return `${cardCount()} cases are filled in below - more than the ${n} planned. Remove a case, or plan ${cardCount()}.`;
        if (cardCount() < n) return `${n} cases are planned - describe each one below.`;
        return "";
    }

    // One card per case planned: more planned opens more cards; fewer drops empty cards from the end - never one
    // with answers in it, which stays for the plan's message to point at.
    const isBlank = (card) => $$("[data-c]", card).every((input) => input.dataset.c === "date" || !input.value);
    function syncCardsToPlan() {
        const n = plannedValue();
        if (!Number.isInteger(n) || n < 1 || n > MAX) return;
        while (cardCount() < n) newCase();
        const cards = $$(".rq-case", casesHost);
        while (cards.length > n && isBlank(cards[cards.length - 1])) cards.pop().remove();
        renumber();
    }

    // "Add a case" plans one more, up to the most; − and + within 1 and the most; the plan's own message.
    function syncPlanned() {
        const n = plannedValue();
        const cards = cardCount();
        addCase.disabled = cards >= MAX;
        $("span", addCase).textContent = cards >= MAX ? `${MAX} of ${MAX} - the most one visit can have` : "Add a case";
        $('[data-planned="-1"]').disabled = !(n > 1);
        $('[data-planned="1"]').disabled = Number.isInteger(n) && n >= MAX;
        const holder = planned.closest(".rq-field");
        const text = planned.value.trim() || document.activeElement !== planned ? plannedProblem() : "";
        $$(".rq-err", holder).forEach((e) => e.remove());
        planned.classList.toggle("is-invalid", !!text);
        if (text) holder.appendChild(el("p", "rq-err", text));
    }
    planned.addEventListener("input", () => { syncCardsToPlan(); syncPlanned(); });
    planned.addEventListener("blur", syncPlanned);
    document.addEventListener("click", (e) => {
        const b = e.target.closest("[data-planned]");
        if (!b) return;
        const n = Number.isInteger(plannedValue()) ? plannedValue() : 1;
        planned.value = String(Math.min(Math.max(n + Number(b.dataset.planned), 1), MAX));
        planned.dispatchEvent(new Event("input", { bubbles: true }));
    });

    // Number boxes take digits only: no letters, signs or decimals, typed or pasted.
    form.addEventListener("keydown", (e) => {
        if (e.target.matches('input[type="number"]') && ["e", "E", "+", "-", ".", ","].includes(e.key)) e.preventDefault();
    });
    form.addEventListener("paste", (e) => {
        if (!e.target.matches('input[type="number"]')) return;
        const text = (e.clipboardData || window.clipboardData).getData("text");
        if (/\D/.test(text.trim())) {
            e.preventDefault();
            e.target.value = text.replace(/\D/g, "");
            e.target.dispatchEvent(new Event("input", { bubbles: true }));
        }
    });

    const ADD = '<button type="button" class="rq-chip rq-chip-add" data-add="NAME"><i class="fas fa-plus" aria-hidden="true"></i> Other</button>';
    const ADD_NAME = { valveType: "valve type", access: "access route" };  // "Type a new …"
    function chipRow(key, label, optional, extra = "") {
        return `<div class="rq-row" data-row="${key}">
            <span class="rq-label">${label}${optional ? " <small>optional</small>" : ""}</span>
            <div class="rq-row-body">
                <div class="rq-chips${optional ? " is-clearable" : ""}" role="group" aria-label="${label}" data-k="${key}" data-rank${optional ? "" : " data-req"}>
                    <input type="hidden" data-c="${key}">${ADD.replace("NAME", ADD_NAME[key] || label.toLowerCase())}</div>
                ${extra}
            </div></div>`;
    }
    const freeBox = (key, placeholder) => `<input class="rq-free" data-c="${key}" maxlength="300" placeholder="${placeholder}" hidden>`;

    function caseCard(values) {
        const card = el("article", "rq-case");
        card.innerHTML = `
            <header class="rq-case-head">
                <h3></h3><span class="rq-case-when"></span>
                <button type="button" class="px-icon-btn rq-case-remove"><i class="fas fa-trash-alt"></i></button>
            </header>
            <div class="rq-case-body">
                <div class="rq-row" data-row="date"><span class="rq-label">Day</span>
                    <div class="rq-row-body"><div class="rq-chips" role="group" aria-label="Day of this case" data-k="date"><input type="hidden" data-c="date"></div></div></div>
                ${chipRow("valveType", "Valve", false)}
                ${chipRow("pathology", "Pathology", true, freeBox("pathologyFree", "Describe the pathology"))}
                ${chipRow("procedureType", "Procedure", true, `
                    <div class="rq-sub" data-sub="prior" hidden><span class="rq-sublabel">Prior valve</span>
                        <div class="rq-chips is-clearable" role="group" aria-label="Prior valve" data-k="priorValve"><input type="hidden" data-c="priorValve">${ADD.replace("NAME", "prior valve")}</div></div>
                    ${freeBox("vivDetail", "Failing prosthesis - make, model and size, e.g. Mitroflow 23 mm, implanted 2014")}`)}
                ${chipRow("access", "Access", true)}
                ${chipRow("complexity", "Complexity", true, `
                    ${freeBox("complexityFree", "Describe the complexity")}
                    ${freeBox("complexJust", "Why it isn't standard, in one line the proctor can act on - e.g. type 1 bicuspid, heavy raphe calcification")}
                    ${freeBox("annulus", "Annulus or reference dimension, e.g. perimeter 92 mm")}`)}
            </div>`;
        const group = (key) => $(`.rq-chips[data-k="${key}"]`, card);
        fillChips(group("valveType"), LISTS.valveType, true);
        fillChips(group("procedureType"), LISTS.procedureType, true);
        fillChips(group("priorValve"), LISTS.priorValve.filter((v) => v !== "N/A"), true);
        fillChips(group("access"), LISTS.access, true);
        fillChips(group("complexity"), LISTS.complexity, true);
        if (values) {
            const choose = (key, value) => {
                if (!value || (key === "priorValve" && value === "N/A")) return;
                const g = group(key);
                if (!$$(".rq-chip[data-v]", g).some((b) => b.dataset.v === value)) g.insertBefore(chip(value, value, true), $(".rq-chip-add", g));
                setChips(g, value, true);
            };
            for (const key of ["valveType", "procedureType", "priorValve", "access", "complexity"]) choose(key, values[key]);
            fillChips(group("pathology"), LISTS.pathology[values.valveType] || [], true);
            choose("pathology", values.pathology);
            for (const key of ["pathologyFree", "vivDetail", "complexityFree", "complexJust", "annulus"]) {
                if (values[key]) $(`[data-c="${key}"]`, card).value = values[key];
            }
            if (values.date) $('[data-c="date"]', card).value = values.date;
        }
        $(".rq-case-remove", card).addEventListener("click", () => {
            card.remove();
            planned.value = String(Math.max(1, cardCount()));  // one case fewer planned
            renumber();
            changed(true);
            ($(".rq-case:last-child .rq-chip", casesHost) || addCase).focus();
        });
        card.addEventListener("change", (e) => {
            if (e.target.closest('[data-k="valveType"]')) {
                fillChips(group("pathology"), LISTS.pathology[chipValue(group("valveType"))] || [], true);
            }
            if (e.target.closest('[data-k="date"]')) syncCaseDays();  // the card's header names its day
            syncCase(card);
        });
        return card;
    }

    function syncCase(card) {
        const v = (key) => $(`[data-c="${key}"]`, card).value;
        const row = (key) => $(`[data-row="${key}"]`, card);
        const box = (key) => $(`.rq-free[data-c="${key}"]`, card);
        row("pathology").hidden = !v("valveType");
        box("pathologyFree").hidden = how("pathology", v("pathology")) !== "details";
        const procedure = v("procedureType");
        $('[data-sub="prior"]', card).hidden = !procedure || how("procedureType", procedure) === "native";
        box("vivDetail").hidden = how("procedureType", procedure) !== "viv";
        const complexity = v("complexity");
        const kind = how("complexity", complexity);
        box("complexityFree").hidden = kind !== "details";
        box("complexJust").hidden = !complexity || kind === "standard" || kind === "details";
        box("annulus").hidden = !(kind === "sizing" || v("annulus"));
    }

    function syncCaseDays() {
        const days = visitDays();
        for (const card of $$(".rq-case", casesHost)) {
            const group = $('[data-k="date"]', card);
            const input = $('[data-c="date"]', group);
            const multi = days.length > 1;
            $('[data-row="date"]', card).hidden = !multi;
            if (!days.length) { input.value = ""; continue; }
            if (!days.includes(input.value)) input.value = days[0];
            if (multi) {
                const keep = input.value;
                fillChips(group, days.map((d, i) => ({ value: d, label: `Day ${i + 1} · ${dayLabel(d)}` })), true);
                setChips(group, keep, true);
            }
            const i = days.indexOf(input.value);
            $(".rq-case-when", card).textContent = multi ? `Day ${i + 1} · ${dayLabel(input.value)}` : dayLabel(input.value);
        }
    }

    function renumber() {
        const cards = $$(".rq-case", casesHost);
        cards.forEach((card, i) => {
            $("h3", card).textContent = `Case ${LETTERS[i]}`;
            const remove = $(".rq-case-remove", card);
            remove.hidden = cards.length === 1;
            remove.setAttribute("aria-label", `Remove case ${LETTERS[i]}`);
            remove.title = `Remove case ${LETTERS[i]}`;
            $$("[data-c]", card).forEach((input) => { input.name = `case-${i}-${input.dataset.c}`; });
        });
        $("#rqCount").value = String(cards.length);
        syncPlanned();
        syncCaseDays();
    }

    function newCase(values) {
        const card = caseCard(values);
        casesHost.appendChild(card);
        renumber();
        syncCase(card);
        return card;
    }
    addCase.addEventListener("click", () => {
        if (addCase.disabled) return;
        const card = newCase();
        planned.value = String(cardCount());  // one case more planned
        syncPlanned();
        changed(true);
        $(".rq-chip", $('[data-k="valveType"]', card)).focus();
    });

    function cases() {
        return $$(".rq-case", casesHost).map((card) => {
            const out = {};
            $$("[data-c]", card).forEach((input) => {
                if (input.value && !(input.classList.contains("rq-free") && input.hidden)) out[input.dataset.c] = input.value;
            });
            if (how("procedureType", out.procedureType) === "native") out.priorValve = "N/A";
            return out;
        });
    }

    // ── Step 3: questions that apply only sometimes ──
    function syncOperator() {
        // A new site has done 5 Myval series cases or fewer - set, not asked; the operator is always asked
        // on their own (Vishesh, 18 Nov).
        const done = parseInt(val("cases_done"), 10);
        const site = $('[data-chips="new_site"]');
        const want = Number.isFinite(done) && done >= 0 ? (done <= LISTS.newSiteMax ? "Yes" : "No") : "";
        if (chipValue(site) !== want) setChips(site, want, true);
        const isNew = want === "Yes" || val("new_operator") === "Yes";
        $("#rqNewBlock").hidden = !isNew;
        $("#rqOrientationDate").hidden = !(isNew && val("orientation") === "Yes");
        $("#rqOrientationWhy").hidden = !(isNew && ["No", "Scheduled"].includes(val("orientation")));
        $("#rqCtWhy").hidden = !["No", "Pending"].includes(val("ct_available"));
        // A Yes brings up its upload; any other answer drops the files chosen for it.
        for (const [box, answer] of [["#rqCtFiles", "ct_available"], ["#rq3mFiles", "three_mensio"]]) {
            const shown = val(answer) === "Yes";
            $(box).hidden = !shown;
            if (!shown) clearUpload($("input[type=file]", $(box)));
        }
    }

    // ── The CT, the 3mensio report and other documents: what's chosen, and how big ──
    const UPLOAD_MAX = Number(form.dataset.uploadMax || 95) * 1024 * 1024;
    const uploads = () => $$("input[type=file][data-upload]", form);
    const fmtSize = (n) => n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(n >= 10 * 1024 * 1024 ? 0 : 1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
    const chosenFiles = (input) => Array.from(input.files || []).filter((f) => f.size);
    const uploadTotal = () => uploads().filter((i) => isShown(i)).reduce((sum, i) => sum + chosenFiles(i).reduce((a, f) => a + f.size, 0), 0);

    // Choosing files again adds them to those already chosen - a browser's file box would replace them, so a
    // requester picking documents one at a time ended up sending only the last. Each can be taken off again.
    const kept = new Map();  // input name → the files chosen so far
    const canKeep = (() => { try { return !!new DataTransfer(); } catch (e) { return false; } })();
    const fileKey = (f) => `${f.name}|${f.size}|${f.lastModified}`;
    function setFiles(input, files) {
        kept.set(input.name, files);
        if (!canKeep) return;  // an old browser: the box keeps its last choice, as before
        const dt = new DataTransfer();
        files.forEach((f) => dt.items.add(f));
        input.files = dt.files;
    }
    function addPicked(input) {
        const before = canKeep ? (kept.get(input.name) || []) : [];
        const have = new Set(before.map(fileKey));
        setFiles(input, before.concat(Array.from(input.files || []).filter((f) => f.size && !have.has(fileKey(f)))));
        listUpload(input);
    }
    function listUpload(input) {
        const list = $(`[data-upload-list="${input.name}"]`);
        const files = chosenFiles(input);
        list.replaceChildren(...files.map((f, i) => {
            const li = el("li", "", `${f.name} · ${fmtSize(f.size)}`);
            if (canKeep) {
                const x = el("button", "rq-upload-x");
                x.type = "button";
                x.innerHTML = '<i class="fas fa-times" aria-hidden="true"></i>';
                x.setAttribute("aria-label", `Remove ${f.name}`);
                x.title = "Remove";
                x.addEventListener("click", () => {
                    setFiles(input, chosenFiles(input).filter((_, j) => j !== i));
                    listUpload(input);
                    changed(false);
                });
                li.appendChild(x);
            }
            return li;
        }));
        if (files.length) {
            const clear = el("button", "px-link-sm rq-upload-clear", "Clear");
            clear.type = "button";
            clear.addEventListener("click", () => { clearUpload(input); changed(false); });
            list.appendChild(el("li", "rq-upload-sum", `${files.length} file${files.length === 1 ? "" : "s"}, ${fmtSize(files.reduce((a, f) => a + f.size, 0))}${canKeep ? " - choose more to add them" : ""}`)).appendChild(clear);
        }
        list.hidden = !files.length;
    }
    function clearUpload(input) {
        if (!input || !input.value) return;
        input.value = "";
        kept.set(input.name, []);
        listUpload(input);
    }
    uploads().forEach((input) => input.addEventListener("change", () => addPicked(input)));

    // ── Step 4: the proctors ──
    let rankData = { needs: [] };
    let chosen = [];
    let accepted = 0;
    let byId = new Map();
    let rankTimer = null;
    const picker = window.ProctorPicker($("#rqPicker"), {
        rankUrl: $("#rqPicker").dataset.rankUrl,
        initial: INITIAL.proctors,
        max: Number($("#rqPicker").dataset.max) || 3,
        accepted: !EDITING,
        initialAccepted: INITIAL.accepted,
        query: () => ({
            first: first.value, last: last.value || first.value, country: val("country"),
            series: val("series"), language: val("language"), cases: cases(),
        }),
        onRank: (data) => {
            rankData = data;
            ticket();
            // A public holiday at the hospital on a visit day: worth knowing before the dates are fixed.
            const note = $("#rqSiteHolidays");
            const found = data.site_holidays || [];
            note.hidden = !found.length;
            note.textContent = found.length ? `Public holiday in ${data.site_country}: ${found.join(" · ")}` : "";
        },
        onChange: (ids, map, acceptedId) => {
            chosen = ids;
            byId = map;
            accepted = acceptedId || 0;
            syncAccepted();
            if (ids.length) clearProblems($('.rq-step[data-step="4"]'));
            ticket();
            if (current === 5) review();
        },
    });
    // "This proctor has already accepted": the approver needs to know why they were reached directly.
    function syncAccepted() {
        const box = $("#rqDirect");
        if (!box) return;
        const who = accepted && byId.get(accepted);
        box.hidden = !who;
        $$("[data-accepted-name]", box).forEach((node) => { node.textContent = who ? who.name : "the proctor"; });
    }
    const rankSoon = () => { clearTimeout(rankTimer); rankTimer = setTimeout(picker.refresh, 400); };

    // ── Checking a step ──
    // Shown within its step: a question tucked away doesn't count, but a step not on screen right now
    // still does - "Send" checks every step while only the last is visible.
    const isShown = (node) => {
        const hidden = node.closest("[hidden]");
        return !hidden || hidden.classList.contains("rq-step");
    };

    function problems(n) {
        const step = $(`.rq-step[data-step="${n}"]`);
        const found = [];
        for (const node of $$("[data-req]", step)) {
            if (!isShown(node)) continue;
            const chips = node.classList.contains("rq-chips");
            const empty = chips ? !chipValue(node) : !node.value.trim();
            if (empty) found.push({ node, text: chips ? "Choose one." : node.type === "date" ? "Pick a date." : node.tagName === "SELECT" ? "Choose one." : "Fill this in." });
        }
        for (const node of $$('input[type="email"]', step)) {
            if (isShown(node) && node.value && !node.checkValidity()) found.push({ node, text: "That isn't an email address." });
        }
        if (n === 1 && validIso(first.value) && validIso(last.value) && last.value < first.value) {
            found.push({ node: last, text: "The last day is before the first." });
        }
        if (n === 2 && plannedProblem()) found.push({ node: planned, text: plannedProblem() });
        if (n === 3) {
            const done = parseInt(val("cases_done"), 10);
            const proctored = parseInt(val("cases_proctored"), 10);
            if (Number.isFinite(done) && Number.isFinite(proctored) && proctored > done) {
                found.push({ node: field("cases_proctored"), text: `That's more than the ${done} cases done.` });
            }
        }
        if (n === 4) {
            const out = chosen.map((id) => byId.get(id)).filter((c) => c && !c.possible && c.availability.key !== "unknown");
            if (out.length) {
                found.push({ node: $("#rqPicker"), text: `${out.map((c) => c.name).join(" and ")} can't come on these dates - take them off, or change the dates.` });
            }
        }
        const big = uploads().find((i) => isShown(i) && step.contains(i) && chosenFiles(i).length);
        if (big && uploadTotal() > UPLOAD_MAX) {
            found.push({ node: big, text: `These files come to ${fmtSize(uploadTotal())} - at most ${fmtSize(UPLOAD_MAX)} can be sent at once. Send the rest from the request's page afterwards.` });
        }
        return found;
    }

    function clearProblems(step) {
        $$(".rq-err", step).forEach((n) => n.remove());
        $$(".is-invalid", step).forEach((n) => n.classList.remove("is-invalid"));
        const alert = $(".rq-alert", step);
        alert.hidden = true;
        alert.textContent = "";
        $(`.rq-steps [data-goto="${step.dataset.step}"]`).classList.remove("has-error");
    }

    function showProblems(step, list, extra = []) {
        clearProblems(step);
        for (const { node, text } of list) {
            node.classList.add("is-invalid");
            const holder = node.closest(".rq-row-body, .rq-field") || node.parentElement;
            if ($(".rq-err", holder)) continue;
            const p = el("p", "rq-err", text);
            holder.appendChild(p);
        }
        const count = list.length + extra.length;
        const alert = $(".rq-alert", step);
        alert.hidden = !count;
        if (count) {
            alert.replaceChildren(el("b", "", `${count === 1 ? "One thing" : `${count} things`} to fix on this step.`));
            for (const text of extra) alert.appendChild(el("p", "", text));
        }
        $$(".rq-steps [data-goto]").forEach((b) => {
            if (Number(b.dataset.goto) === Number(step.dataset.step)) b.classList.toggle("has-error", count > 0);
        });
    }

    form.addEventListener("input", (e) => {
        if (e.target === planned) return;  // the cases planned keeps its own message (syncPlanned)
        const bad = e.target.closest(".is-invalid");
        if (!bad) return;
        bad.classList.remove("is-invalid");
        const err = $(".rq-err", bad.closest(".rq-row-body, .rq-field") || bad.parentElement);
        if (err) err.remove();
    });
    form.addEventListener("change", (e) => {
        const group = e.target.closest(".rq-chips.is-invalid");
        if (!group) return;
        group.classList.remove("is-invalid");
        const err = $(".rq-err", group.closest(".rq-row-body, .rq-field"));
        if (err) err.remove();
    });

    // ── Moving between steps ──
    const steps = $$(".rq-step");
    const backBtn = $("#rqBack");
    const nextBtn = $("#rqNext");
    const sendBtn = $("#rqSend");
    const visited = new Set();
    let current = 1;

    // The first step with something still to fill in (steps.length when none): no step after it can be opened yet.
    function firstUnfinished(upTo = steps.length) {
        for (let k = 1; k < upTo; k++) if (problems(k).length) return k;
        return upTo;
    }

    function markSteps() {
        const open = firstUnfinished();
        $$(".rq-steps [data-goto]").forEach((b) => {
            const n = Number(b.dataset.goto);
            b.classList.toggle("is-current", n === current);
            b.toggleAttribute("aria-current", n === current);
            b.classList.toggle("is-done", n !== current && n < steps.length && visited.has(n) && !problems(n).length);
            const locked = n > open;  // finish the steps before it first
            b.classList.toggle("is-locked", locked);
            b.setAttribute("aria-disabled", locked ? "true" : "false");
            b.title = locked ? `Finish step ${open} first` : "";
        });
    }

    // Stop on step k, showing what's missing there.
    function stopAt(k, list) {
        if (k !== current) show(k, false);
        showProblems(steps[k - 1], list);
        list[0].node.scrollIntoView({ block: "center", behavior: "smooth" });
        (list[0].node.matches("input, select, textarea") ? list[0].node : $(".rq-chip, input", list[0].node) || list[0].node).focus?.({ preventScroll: true });
    }

    function show(n, focus = true) {
        current = n;
        visited.add(n);
        steps.forEach((s) => { s.hidden = Number(s.dataset.step) !== n; });
        const step = steps[n - 1];
        backBtn.hidden = n === 1;
        nextBtn.hidden = n === steps.length;
        sendBtn.hidden = n !== steps.length;
        if (n < steps.length) nextBtn.textContent = `Next: ${step.dataset.next}`;
        $("#rqStepNow").textContent = `Step ${n} of ${steps.length} - ${$("h2", step).textContent}`;
        $(".rq-layout").classList.toggle("is-wide", n === 4);  // the picker shows the order itself
        if (n === 4) picker.refresh();
        if (n === 5) review();
        markSteps();
        if (focus) {
            const top = $(".rq-steps").getBoundingClientRect().top + window.scrollY - 90;
            if (window.scrollY > top) window.scrollTo({ top, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
            $("h2", step).focus({ preventScroll: true });
        }
    }

    // Forward - Next, or a later step's name - only once every step before it is complete; back is always open.
    function goTo(n) {
        if (n > current) {
            const k = firstUnfinished(n);
            if (k < n) { stopAt(k, problems(k)); return; }
            clearProblems(steps[current - 1]);
        }
        show(n);
    }
    nextBtn.addEventListener("click", () => goTo(current + 1));
    backBtn.addEventListener("click", () => show(current - 1));
    $(".rq-steps").addEventListener("click", (e) => {
        const b = e.target.closest("[data-goto]");
        if (b) goTo(Number(b.dataset.goto));
    });

    // Enter in a field goes to the next step instead of sending the request half-filled.
    form.addEventListener("keydown", (e) => {
        if (e.key !== "Enter" || e.target.matches("textarea, button, [type=submit], .rq-adder-input")) return;
        e.preventDefault();
        if (current < steps.length) nextBtn.click();
    });

    // ── Sending ──
    let dirty = false;
    let sending = false;
    function changed(rank) {
        dirty = true;
        ticket();
        if (rank) rankSoon();
        markSteps();
    }
    form.addEventListener("input", (e) => changed(!!e.target.closest("[data-rank]")));
    form.addEventListener("change", (e) => {
        syncOperator();
        changed(!!e.target.closest("[data-rank]"));
    });
    window.addEventListener("beforeunload", (e) => {
        if (dirty && !sending) { e.preventDefault(); e.returnValue = ""; }
    });

    form.addEventListener("submit", (e) => {
        if (e.submitter && e.submitter.hasAttribute("data-skip-check")) {  // "Save draft": kept as it is
            sending = true;
            uploads().forEach((i) => { i.disabled = true; });  // a draft doesn't keep files: don't send them
            return;
        }
        const k = firstUnfinished();  // nothing goes out with a step left to fill in
        if (k < steps.length) {
            e.preventDefault();
            stopAt(k, problems(k));
            return;
        }
        sending = true;
        sendBtn.disabled = true;
        sendBtn.innerHTML = '<i class="fas fa-circle-notch fa-spin"></i> Sending…';
    });

    // ── Leaving an unfinished request: save it as a draft, discard it, or stay ──
    const leaveDialog = $("#rqLeave");
    let leaveTo = "";
    document.addEventListener("click", (e) => {
        const link = e.target.closest("a[href]");
        if (EDITING || !link || !dirty || sending || e.defaultPrevented) return;  // editing: no draft to keep
        if ((link.target && link.target !== "_self") || link.hasAttribute("download")) return;
        if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;  // a new tab loses nothing
        const href = link.getAttribute("href") || "";
        if (!href || href.startsWith("#") || href.startsWith("javascript:")) return;
        e.preventDefault();
        leaveTo = link.href;
        leaveDialog.showModal();
        $('[data-leave="save"]', leaveDialog).focus();
    }, true);
    leaveDialog.addEventListener("click", (e) => {
        if (e.target === leaveDialog || e.target.closest("[data-close]")) { leaveDialog.close(); return; }
        const choice = e.target.closest("[data-leave]");
        if (!choice) return;
        sending = true;  // no "leave site?" prompt on top of this one
        if (choice.dataset.leave === "save") {
            $("#rqDraftAction").value = "draft";
            $("#rqGoTo").value = leaveTo;
            uploads().forEach((i) => { i.disabled = true; });
            choice.disabled = true;
            choice.innerHTML = '<i class="fas fa-circle-notch fa-spin"></i> Saving…';
            form.submit();
        } else {
            window.location.href = leaveTo;
        }
    });
    const deleteDraft = $("#rqDraftDelete");
    if (deleteDraft) deleteDraft.addEventListener("submit", () => { sending = true; });

    // ── "This request" ──
    function ticket() {
        const box = $("#rqTicket");
        box.replaceChildren();
        box.appendChild(el("h2", "", "This request"));
        const place = el("div", "rq-t-place");
        place.appendChild(el("b", val("hospital") ? "" : "rq-t-empty", val("hospital") || "No hospital yet"));
        const where = [val("city"), val("country")].filter(Boolean).join(", ");
        if (where) place.appendChild(el("span", "", where));
        box.appendChild(place);

        const days = visitDays();
        const daysBox = el("div", "rq-t-days");
        if (days.length) days.forEach((d) => daysBox.appendChild(el("span", "rq-t-day", dayLabel(d))));
        else daysBox.appendChild(el("span", "rq-t-empty", "No dates yet"));
        if (val("start_time") && days.length) daysBox.appendChild(el("span", "rq-t-time", `from ${val("start_time")}`));
        box.appendChild(daysBox);

        const n = cardCount();
        const plan = plannedValue();
        const caseText = Number.isInteger(plan) ? `${plural(plan, "case")} planned${n < plan ? ` (${n} filled in)` : ""}` : plural(n, "case");
        box.appendChild(el("p", "rq-t-line", [caseText, seriesLabel()].filter(Boolean).join(", ")));

        const skills = (rankData.needs || []).filter((need) => need !== val("series"));
        if (skills.length) {
            const needs = el("div", "rq-t-block");
            needs.appendChild(el("span", "rq-t-label", "Proctor needs"));
            const tags = el("div", "rq-t-tags");
            skills.forEach((s) => tags.appendChild(el("span", "rq-tag t-info", s)));
            needs.appendChild(tags);
            box.appendChild(needs);
        }

        const queue = el("div", "rq-t-block");
        queue.appendChild(el("span", "rq-t-label", "Ask in this order"));
        if (chosen.length) {
            const ol = el("ol", "rq-t-queue");
            chosen.forEach((id) => {
                const c = byId.get(id);
                if (!c) return;
                const li = el("li");
                li.appendChild(el("b", "", c.name));
                li.appendChild(el("span", `rq-pk-av a-${c.availability.key}`, c.availability.label));
                ol.appendChild(li);
            });
            queue.appendChild(ol);
        } else {
            queue.appendChild(el("p", "rq-t-empty", "Nobody chosen yet"));
        }
        box.appendChild(queue);
    }

    // ── Step 5: reading it back ──
    function review() {
        const host = $("#rqReview");
        host.replaceChildren();
        const section = (title, step, rows) => {
            const s = el("section", "rq-rv");
            const head = el("div", "rq-rv-head");
            head.appendChild(el("h3", "", title));
            const edit = el("button", "px-link-sm", "Change");
            edit.type = "button";
            edit.setAttribute("aria-label", `Change ${title.toLowerCase()}`);
            edit.addEventListener("click", () => show(step));
            head.appendChild(edit);
            s.appendChild(head);
            const dl = el("dl", "rq-rv-list");
            for (const [label, value] of rows) {
                if (!value) continue;
                dl.appendChild(el("dt", "", label));
                dl.appendChild(el("dd", "", value));
            }
            s.appendChild(dl);
            host.appendChild(s);
        };
        const days = visitDays();
        const withYear = (d) => `${dayLabel(d)} ${d.slice(0, 4)}`;
        const when = !days.length ? "" : days.length > 1
            ? `${dayLabel(days[0])} to ${withYear(days[days.length - 1])} (${days.length} days)` : withYear(days[0]);
        section("The visit", 1, [
            ["Urgent", form.elements.namedItem("urgent").checked ? `Yes - email ${APPROVER.name}, so it's approved first` : ""],
            ["Reason for the short notice", urgentBox.hidden ? "" : val("short_notice_reason")],
            ["Hospital", [val("hospital"), val("city"), val("country")].filter(Boolean).join(", ")],
            ["Days", when + (val("start_time") ? `, starting ${val("start_time")}` : "")],
            ["Myval series", seriesLabel()],
            ["Requesting physician", people("physician").map(([name]) => name).filter(Boolean).join(", ")],
            ["Meril contact", people("poc").filter(([name]) => name).map(([name, email]) => (email ? `${name} · ${email}` : name)).join(", ")],
        ]);
        const plan = plannedValue();
        const planRow = [["Planned", Number.isInteger(plan) ? `${plural(plan, "case")}${cardCount() < plan ? `, ${cardCount()} filled in` : ""}` : ""]];
        section("The cases", 2, planRow.concat(cases().map((c, i) => {
            const day = c.date && days.length > 1 ? `Day ${days.indexOf(c.date) + 1}` : "";
            const parts = [c.valveType, c.pathology && (c.pathologyFree ? `${c.pathology}: ${c.pathologyFree}` : c.pathology),
                c.procedureType, c.priorValve && c.priorValve !== "N/A" ? `prior ${c.priorValve}` : "", c.vivDetail,
                c.access,
                c.complexity && (c.complexityFree ? `${c.complexity}: ${c.complexityFree}` : c.complexity),
                c.complexJust, c.annulus].filter(Boolean);
            return [[`Case ${LETTERS[i]}`, day].filter(Boolean).join(", "), parts.join(" · ") || "Valve not chosen"];
        })));
        const isNew = val("new_site") === "Yes" || val("new_operator") === "Yes";
        section("Site preparation", 3, [
            ["Myval series cases at this hospital", val("cases_done") !== "" ? `${val("cases_done")} done, ${val("cases_proctored") || 0} proctored` : ""],
            ["New site", val("new_site")],
            ["New operator", val("new_operator")],
            ["TAVI a year", isNew ? [val("vol_site") && `site ${val("vol_site")}`, val("vol_operator") && `operator ${val("vol_operator")}`].filter(Boolean).join(", ") : ""],
            ["Orientation", isNew ? [val("orientation"), val("orientation") === "Yes" ? val("orientation_date") : val("orientation_note")].filter(Boolean).join(" - ") : ""],
            ["CT for the proctor", [val("ct_available"), ["No", "Pending"].includes(val("ct_available")) ? val("ct_note") : ""].filter(Boolean).join(" - ")],
            ["CT link", val("ct_available") === "Yes" ? val("ct_link") : ""],
            ["CT link access", val("ct_available") === "Yes" && val("ct_link") && (val("ct_access") || val("ct_patient_dob")) ? "Given - for the confirmed proctor only" : ""],
            ["3mensio report", val("three_mensio")],
            ["Files to attach", uploads().filter((i) => isShown(i) && chosenFiles(i).length)
                .map((i) => `${{ three_mensio_files: "3mensio" }[i.name] || "Other"}: ${chosenFiles(i).length} (${fmtSize(chosenFiles(i).reduce((a, f) => a + f.size, 0))})`).join(" · ")],
            ["Language", val("language")],
            ["Clinical specialist", [val("cs_name"), val("cs_email")].filter(Boolean).join(" · ") || "-"],
            ["Notes", val("notes")],
        ]);
        section("Proctors to ask", 4, chosen.map((id, i) => {
            const c = byId.get(id);
            return c ? [`${i + 1}.`, `${c.name} - ${id === accepted ? "already accepted" : c.availability.label.toLowerCase()}`] : null;
        }).filter(Boolean).concat(accepted && byId.get(accepted) ? [["Contacted directly because", val("direct_reason")]] : [])
            .concat([["How the proctor was identified", val("proctor_source")]]));

        const names = chosen.map((id) => (byId.get(id) || {}).name).filter(Boolean);
        const what = $("#rqWhatNext");
        what.replaceChildren();
        const test = form.dataset.test;
        if (EDITING) {
            what.appendChild(el("li", "", "Saving changes the request as you see it here - whatever stage it's at."));
            what.appendChild(el("li", "", "What changed is kept on the request, and the proctors holding it and the requester are emailed it."));
            if (test) what.appendChild(el("li", "", `While testing, every email goes to ${test} instead.`));
            $("span", sendBtn).textContent = "Save changes";
            return;
        }
        // Vishesh's wording (review of 28 Oct).
        const urgent = form.elements.namedItem("urgent").checked;
        what.appendChild(el("li", "", `The proctorship team gets it to approve now.${urgent ? " Flagged urgent, so it is approved first." : ""}`));
        const acceptedName = accepted && (byId.get(accepted) || {}).name;
        if (acceptedName) {
            what.appendChild(el("li", "", `${acceptedName} already accepted, so once it's approved they're confirmed straight away - no availability request is sent. Their calendar is booked, and you, the sales rep, the clinical specialist and the country managers get an email.`));
        } else {
            what.appendChild(el("li", "", names.length
                ? `Then the proctors are asked in your order - ${names.join(", then ")} - to answer by the same time the next working day (a Friday request runs to Monday).`
                : "You didn't choose a proctor, so the proctorship team chooses."));
            what.appendChild(el("li", "", "When one is available, the visit is confirmed, their calendar is booked, and you, the sales rep, the clinical specialist and the country managers get an email."));
        }
        if (test) what.appendChild(el("li", "", `While testing, every email goes to ${test} instead.`));
        const added = $$(".rq-chip.is-new[aria-pressed=true]", form).map((b) => b.dataset.v);
        if (added.length) {
            what.appendChild(el("li", "", `${[...new Set(added)].join(", ")} ${added.length === 1 ? "is" : "are"} used on this request, and the proctorship team approves ${added.length === 1 ? "it" : "them"} for the form's lists.`));
        }
        $("span", sendBtn).textContent = "Send for approval";
    }

    $("#rqDone").addEventListener("input", syncOperator);  // New site follows the cases done (18 Nov)

    // ── Start ──
    (INITIAL.cases && INITIAL.cases.length ? INITIAL.cases : [null]).forEach((c) => newCase(c));
    syncCardsToPlan();  // a draft or a form sent back: a card for every case planned
    syncLength();
    syncUrgent();
    syncOperator();
    ticket();
    picker.refresh();

    // A form sent back by the server: put its messages in place and open the first step they are on.
    const stepOf = (node) => Number((node.closest(".rq-step") || steps[0]).dataset.step);
    const byStep = new Map();
    for (const [name, messages] of Object.entries(SERVER_ERRORS)) {
        let node;
        let n;
        if (name === "__all__") {
            for (const text of messages) {
                // "Case b: choose the valve type." goes on case b's valve; "Case b: the date…" on its day.
                const m = /^Case ([a-h]):/.exec(text);
                const card = m && $$(".rq-case", casesHost)[LETTERS.indexOf(m[1])];
                const target = card && (/valve/.test(text) ? $('[data-k="valveType"]', card) : /date/.test(text) ? $('[data-k="date"]', card) : null);
                n = m ? 2 : 1;
                if (!byStep.has(n)) byStep.set(n, { list: [], extra: [] });
                if (target && isShown(target)) byStep.get(n).list.push({ node: target, text: text.slice(m[0].length).trim().replace(/^./, (c) => c.toUpperCase()) });
                else byStep.get(n).extra.push(text);
            }
            continue;
        }
        node = name === "proctors" ? $("#rqPicker") : field(name);
        if (node && node.type === "hidden" && node.closest(".rq-chips")) node = node.closest(".rq-chips");
        if (!node || !node.closest) continue;
        if (node.closest("[hidden]") && name === "last_date") { length = "other"; syncLength(); }
        n = stepOf(node);
        if (!byStep.has(n)) byStep.set(n, { list: [], extra: [] });
        byStep.get(n).list.push({ node, text: messages[0] });
    }
    const firstBad = Math.min(...byStep.keys(), Infinity);
    if (Number.isFinite(firstBad)) {
        dirty = true;
        for (const [n, { list, extra }] of byStep) showProblems(steps[n - 1], list, extra);
        steps.forEach((s, i) => visited.add(i + 1));
        show(firstBad, false);
    } else if (form.dataset.draft) {
        // Carrying on with a draft: open the first step that still needs something.
        let n = 1;
        while (n < steps.length - 1 && !problems(n).length) visited.add(n++);
        show(n, false);
    } else {
        show(1, false);
    }
})();
