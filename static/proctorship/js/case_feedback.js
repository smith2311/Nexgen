/* The programme's Clinical Specialist - Case Feedback (public/case_feedback.html), after a visit.
 *
 * Ported from the programme's own form. The lists come from the server (cf-lists): the request form's
 * (Masters, with their "when chosen" rules) and the tracker's adverse-event vocabulary. The form starts from
 * cf-payload - the request's details, or what was sent - and goes back as one JSON payload, which
 * case_feedback.py checks again. "Check and send" marks what's missing first.
 */
(() => {
    "use strict";

    const LISTS = JSON.parse(document.getElementById("cf-lists").textContent);
    const START = JSON.parse(document.getElementById("cf-payload").textContent) || {};
    const LETTERS = "abcdefgh";
    const $ = (id) => document.getElementById(id);
    const el = (tag, attrs = {}) => {
        const node = document.createElement(tag);
        for (const key in attrs) {
            if (key === "class") node.className = attrs[key];
            else if (key === "html") node.innerHTML = attrs[key];
            else node.setAttribute(key, attrs[key]);
        }
        return node;
    };
    const how = (field, value) => ((LISTS.behaviour || {})[field] || {})[value] || "";
    const FREE_ACCESS = ["Other", "Not specified"];
    const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

    function fillSelect(sel, opts, blank = "- select -") {
        const cur = sel.value || sel.dataset.want || "";
        sel.innerHTML = "";
        if (blank !== null) { const o = el("option", { value: "" }); o.textContent = blank; sel.appendChild(o); }
        const all = cur && !opts.includes(cur) ? opts.concat([cur]) : opts;  // a value no longer listed stays
        all.forEach((v) => { const o = el("option", { value: v }); o.textContent = v; sel.appendChild(o); });
        sel.value = cur;
    }
    function setSeg(node, value) {
        node.dataset.value = value || "";
        [...node.children].forEach((c) => c.classList.toggle("on", c.textContent === node.dataset.value));
    }
    function buildSeg(node) {
        node.innerHTML = "";
        node.setAttribute("role", "radiogroup");
        node.dataset.seg.split(",").forEach((o) => {
            const b = el("button", { type: "button" });
            b.textContent = o;
            b.onclick = () => {
                setSeg(node, node.dataset.value === o ? "" : o);
                node.classList.remove("missing");
                node.dispatchEvent(new Event("change", { bubbles: true }));
                onChange();
            };
            node.appendChild(b);
        });
        setSeg(node, node.dataset.value);
    }
    const segVal = (id) => ($(id) && $(id).dataset.value) || "";
    const segValNode = (n) => (n && n.dataset.value) || "";

    // ── Cases ──
    function buildCases(data) {
        const n = Math.max(0, Math.min(LISTS.maxCases, parseInt($("nCases").value, 10) || 0));
        const host = $("cases");
        while (host.children.length > n) host.removeChild(host.lastChild);
        for (let i = host.children.length; i < n; i++) host.appendChild(makeCase(i, (data || [])[i] || {}));
        [...host.children].forEach((b, i) => {
            b.querySelector(".head").innerHTML = `<span class="pill">Case ${LETTERS[i]}</span><span>Case ${i + 1} of ${n}</span>`;
        });
    }

    function makeCase(i, data) {
        const blk = el("div", { class: "caseblk", "data-idx": i });
        blk.innerHTML = `
          <div class="head"></div>
          <div class="body">
            <div class="subhead">Case detail <span>- what was actually done</span></div>
            <div class="grid g3">
              <div class="f"><label>Case date<span class="req">*</span></label><input type="date" data-c="date"></div>
              <div class="f"><label>Valve type<span class="req">*</span></label><select data-c="valveType"></select></div>
              <div class="f"><label>Pathology<span class="req">*</span><span class="hint">Options follow the valve</span></label><select data-c="pathology"></select></div>
            </div>
            <div class="f cond hide" data-cond="pathologyFree" style="background:none;border:none;padding:0;margin-top:12px">
              <label>Describe the pathology<span class="req">*</span></label><input type="text" data-c="pathologyFree"></div>
            <div class="grid g3" style="margin-top:14px">
              <div class="f"><label>Procedure type<span class="req">*</span></label><select data-c="procedureType"></select></div>
              <div class="f"><label>Prior valve type<span class="req">*</span><span class="hint">Locked to N/A for native</span></label><select data-c="priorValve"></select></div>
              <div class="f"><label>Access and technique<span class="req">*</span></label><select data-c="access"></select></div>
            </div>
            <div class="f cond hide" data-cond="accessFree" style="background:none;border:none;padding:0;margin-top:12px">
              <label>Specify the access route<span class="req">*</span></label><input type="text" data-c="accessFree" placeholder="e.g. transcaval"></div>
            <div class="f cond hide" data-cond="vivDetail" style="background:none;border:none;padding:0;margin-top:12px">
              <label>Failing prosthesis - make, model and size<span class="req">*</span></label>
              <input type="text" data-c="vivDetail" placeholder="e.g. Mitroflow 23 mm, implanted 2014"></div>
            <div class="grid g2" style="margin-top:14px">
              <div class="f"><label>Case complexity<span class="req">*</span><span class="hint">Programme tag, not a risk score</span></label><select data-c="complexity"></select></div>
              <div class="f"><label>Annulus / reference dimension<span class="hint">Optional, supports the XL and XXL tags</span></label>
                <input type="text" data-c="annulus" placeholder="e.g. perimeter 92 mm"></div>
            </div>
            <div class="f cond hide" data-cond="complexityFree" style="background:none;border:none;padding:0;margin-top:12px">
              <label>Describe the complexity<span class="req">*</span></label><input type="text" data-c="complexityFree"></div>
            <div class="cond hide" data-cond="complexJust">
              <div class="f"><label>What made this case non-standard?<span class="req">*</span><span class="hint">One line</span></label>
                <input type="text" data-c="complexJust" placeholder="e.g. type 1 bicuspid, heavy raphe calcification"></div></div>

            <div class="subhead">Outcome</div>
            <div class="grid g2">
              <div class="f"><span class="lbl">Procedural success<span class="req">*</span></span>
                <div class="seg" data-cseg="success" data-seg="${LISTS.success.join(",")}"></div></div>
              <div class="f"><span class="lbl">CORE technique followed<span class="req">*</span></span>
                <div class="seg" data-cseg="core" data-seg="${LISTS.yesNoNa.join(",")}"></div></div>
            </div>
            <div class="cond hide" data-cond="successWhy">
              <div class="f"><label>What did not succeed, and what was done?<span class="req">*</span></label><input type="text" data-c="successWhy"></div></div>
            <div class="cond hide" data-cond="corePillars">
              <div class="f"><label>Which CORE pillars were followed?<span class="req">*</span><span class="hint">Tick each one that was worked through</span></label>
                <div class="obs row" data-pillars>${LISTS.corePillars.map((p) => `<label><input type="checkbox" data-cpillar value="${esc(p)}"${(data.corePillars || []).includes(p) ? " checked" : ""}><span>${esc(p)}</span></label>`).join("")}</div></div></div>
            <div class="cond hide" data-cond="coreWhy">
              <div class="f"><label>Which CORE step was not followed, and why?<span class="req">*</span></label>
                <input type="text" data-c="coreWhy" placeholder="e.g. no pre-deployment aortography, contrast limit reached"></div></div>

            <div class="subhead">Adverse events</div>
            <div class="f"><span class="lbl">Adverse event(s) occurred?<span class="req">*</span><span class="hint">Any deviation from the expected course, however minor</span></span>
              <div class="seg" data-cseg="ae" data-seg="${LISTS.yesNo.join(",")}"></div></div>
            <div class="cond hide" data-cond="aeBlock">
              <div class="f" style="max-width:220px"><label>How many events?<span class="req">*</span><span class="hint">Log each separately, up to ${LISTS.maxEvents}</span></label>
                <select data-c="nEvents"></select></div>
              <div data-events></div>
            </div>
          </div>`;
        const q = (s) => blk.querySelector(`[data-c="${s}"]`);
        for (const key of ["date", "pathologyFree", "accessFree", "vivDetail", "annulus", "complexityFree", "complexJust",
            "successWhy", "coreWhy"]) {
            q(key).value = data[key] || "";
        }
        for (const key of ["valveType", "pathology", "procedureType", "priorValve", "access", "complexity"]) {
            q(key).dataset.want = data[key] || "";
        }
        q("nEvents").dataset.want = data.nEvents && data.nEvents !== "0" ? String(data.nEvents) : "";
        fillSelect(q("valveType"), LISTS.valveType);
        fillSelect(q("pathology"), LISTS.pathology[q("valveType").value] || []);
        fillSelect(q("procedureType"), LISTS.procedureType);
        fillSelect(q("priorValve"), LISTS.priorValve);
        fillSelect(q("complexity"), LISTS.complexity);
        fillSelect(q("access"), LISTS.access);
        fillSelect(q("nEvents"), Array.from({ length: LISTS.maxEvents }, (_, k) => String(k + 1)));
        blk.querySelectorAll("[data-c]").forEach((n) => { delete n.dataset.want; });
        if (!q("date").value && $("visitDate").value) q("date").value = $("visitDate").value;
        blk.querySelectorAll("[data-cseg]").forEach((n) => { n.dataset.value = data[n.dataset.cseg] || ""; buildSeg(n); });
        blk.dataset.events = JSON.stringify(data.events || []);
        blk.addEventListener("change", () => { syncCase(blk); onChange(); });
        blk.addEventListener("input", onChange);
        syncCase(blk);
        return blk;
    }

    function makeEvent(caseIdx, evIdx, data) {
        const b = el("div", { class: "evblk", "data-ev": evIdx });
        b.innerHTML = `
          <div class="head"><span class="pill ev">Event ${evIdx + 1}</span><span>Case ${LETTERS[caseIdx]} - adverse event ${evIdx + 1}</span></div>
          <div class="body">
            <div class="grid g3">
              <div class="f"><label>Category<span class="req">*</span></label><select data-e="category"></select></div>
              <div class="f"><label>Timing<span class="req">*</span><span class="hint">When in the procedure it happened</span></label><select data-e="timing"></select></div>
              <div class="f"><label>Severity<span class="req">*</span><span class="hint" data-sevhint>Programme definition may set this</span></label><select data-e="severity"></select></div>
            </div>
            <div class="f cond hide" data-econd="pvlGrade" style="margin-top:12px">
              <label>Paravalvular leak / AR grade<span class="req">*</span><span class="hint">Moderate or severe is Major by programme definition</span></label>
              <select data-e="pvlGrade"></select></div>
            <div class="f cond hide" data-econd="categoryOther" style="margin-top:12px">
              <label>Describe the category<span class="req">*</span></label><input type="text" data-e="categoryOther"></div>
            <div class="note warn cond hide" data-econd="autoMajor" style="margin-top:12px">
              Tagged <strong>Major (IRF required)</strong> automatically - <span data-automajorwhy></span> is Major by programme definition, whatever the outcome.</div>
            <div class="cond hide" data-econd="irf" style="margin-top:12px">
              <div class="grid g2">
                <div class="f"><span class="lbl">IRF completed?<span class="req">*</span></span><div class="seg" data-eseg="irf" data-seg="${LISTS.irf.join(",")}"></div></div>
                <div class="f"><label>IRF reference / date submitted</label><input type="text" data-e="irfRef"></div>
              </div>
              <div class="note warn" style="margin-top:11px">Notify the programme office and compliance the same day.</div>
            </div>
            <div class="grid g3" style="margin-top:14px">
              <div class="f"><label>Relationship to other events<span class="req">*</span></label><select data-e="relationship"></select></div>
              <div class="f"><label>Attributed to<span class="req">*</span><span class="hint">Best single explanation</span></label><select data-e="attributedTo"></select></div>
              <div class="f"><label>Management<span class="req">*</span></label><select data-e="management"></select></div>
            </div>
            <div class="f cond hide" data-econd="causedBy" style="margin-top:12px">
              <label>Caused by which event?<span class="req">*</span></label><select data-e="causedBy"></select></div>
            <div class="grid g2" style="margin-top:14px">
              <div class="f"><label>Outcome<span class="req">*</span></label><select data-e="outcome"></select></div>
              <div class="f"><label>Narrative<span class="req">*</span><span class="hint">One or two factual sentences - what happened, what was done, how it ended</span></label>
                <textarea data-e="narrative"></textarea></div>
            </div>
            <div class="note warn cond hide" data-econd="deathFlag" style="margin-top:12px">
              A death must be reported to the programme office and to compliance immediately, before this form is submitted.</div>
          </div>`;
        const q = (s) => b.querySelector(`[data-e="${s}"]`);
        const lists = { category: LISTS.aeCategory, timing: LISTS.timing, severity: LISTS.severity, pvlGrade: LISTS.pvlGrade,
            relationship: LISTS.relationship, attributedTo: LISTS.attributedTo, management: LISTS.management,
            outcome: LISTS.outcome,
            causedBy: Array.from({ length: LISTS.maxEvents }, (_, k) => `Event ${k + 1}`).filter((_, k) => k !== evIdx) };
        for (const key in lists) { q(key).dataset.want = data[key] || ""; fillSelect(q(key), lists[key]); delete q(key).dataset.want; }
        q("categoryOther").value = data.categoryOther || "";
        q("irfRef").value = data.irfRef || "";
        q("narrative").value = data.narrative || "";
        const irf = b.querySelector('[data-eseg="irf"]');
        irf.dataset.value = data.irf || "";
        buildSeg(irf);
        return b;
    }

    function autoMajorReason(ev) {
        const q = (s) => ev.querySelector(`[data-e="${s}"]`);
        const cat = q("category").value;
        if (LISTS.autoMajor[cat]) return LISTS.autoMajor[cat];
        if (cat === "PVL / AR" && LISTS.pvlMajor.includes(q("pvlGrade").value)) return `${q("pvlGrade").value.toLowerCase()} paravalvular leak`;
        return LISTS.autoMajorManagement[q("management").value] || "";
    }

    function syncEvent(ev) {
        const q = (s) => ev.querySelector(`[data-e="${s}"]`);
        const c = (s) => ev.querySelector(`[data-econd="${s}"]`);
        const cat = q("category").value;
        c("categoryOther").classList.toggle("hide", cat !== "Other");
        c("pvlGrade").classList.toggle("hide", cat !== "PVL / AR");
        if (cat !== "PVL / AR") q("pvlGrade").value = "";
        const why = autoMajorReason(ev);
        const sev = q("severity");
        if (why) {
            sev.value = LISTS.major;
            sev.disabled = true;
            c("autoMajor").classList.remove("hide");
            c("autoMajor").querySelector("[data-automajorwhy]").textContent = why;
            ev.querySelector("[data-sevhint]").textContent = "Set automatically";
        } else {
            sev.disabled = false;
            c("autoMajor").classList.add("hide");
            ev.querySelector("[data-sevhint]").textContent = "Programme definition may set this";
            if (cat === "PVL / AR" && q("pvlGrade").value && !LISTS.pvlMajor.includes(q("pvlGrade").value)) sev.value = "Minor";
        }
        c("irf").classList.toggle("hide", sev.value !== LISTS.major);
        c("causedBy").classList.toggle("hide", q("relationship").value !== "Consequence of");
        c("deathFlag").classList.toggle("hide", !(q("outcome").value === "Death" || cat === "Death"));
    }

    function syncCase(blk) {
        const q = (s) => blk.querySelector(`[data-c="${s}"]`);
        const cs = (s) => blk.querySelector(`[data-cseg="${s}"]`);
        const cond = (s) => blk.querySelector(`[data-cond="${s}"]`);
        const idx = parseInt(blk.dataset.idx, 10);

        const want = LISTS.pathology[q("valveType").value] || [];
        fillSelect(q("pathology"), want);
        if (!want.includes(q("pathology").value)) q("pathology").value = "";
        const procedure = how("procedureType", q("procedureType").value);
        if (procedure === "native") { q("priorValve").value = "N/A"; q("priorValve").disabled = true; }
        else { q("priorValve").disabled = false; if (q("priorValve").value === "N/A" && q("procedureType").value) q("priorValve").value = ""; }
        cond("vivDetail").classList.toggle("hide", procedure !== "viv");
        cond("pathologyFree").classList.toggle("hide", how("pathology", q("pathology").value) !== "details");
        cond("accessFree").classList.toggle("hide", !FREE_ACCESS.includes(q("access").value));
        const complexity = q("complexity").value;
        const kind = how("complexity", complexity);
        cond("complexityFree").classList.toggle("hide", kind !== "details");
        cond("complexJust").classList.toggle("hide", !(complexity && kind !== "standard" && kind !== "details"));

        cond("successWhy").classList.toggle("hide", segValNode(cs("success")) !== "No");
        cond("coreWhy").classList.toggle("hide", segValNode(cs("core")) !== "No");
        // CORE followed: which pillars (Vishesh, 18 Nov); No keeps its question, N/A asks neither.
        cond("corePillars").classList.toggle("hide", segValNode(cs("core")) !== "Yes");
        const hasAE = segValNode(cs("ae")) === "Yes";
        cond("aeBlock").classList.toggle("hide", !hasAE);
        const host = blk.querySelector("[data-events]");
        if (!hasAE) { host.innerHTML = ""; }
        else {
            if (!q("nEvents").value) q("nEvents").value = "1";
            const n = parseInt(q("nEvents").value, 10) || 1;
            const saved = JSON.parse(blk.dataset.events || "[]");
            while (host.children.length > n) host.removeChild(host.lastChild);
            for (let e = host.children.length; e < n; e++) host.appendChild(makeEvent(idx, e, saved[e] || {}));
            [...host.children].forEach(syncEvent);
        }
        syncAttrs();
    }

    // ── What the clinical specialist saw the proctor do ──
    function buildAttrs(obs) {
        const host = $("attrs");
        host.innerHTML = "";
        LISTS.observations.forEach((a) => {
            const got = (obs || {})[a.id] || {};
            const ticked = got.ticked || [];
            const items = a.items.map((t) => `<label><input type="checkbox" data-obs="${a.id}" value="${esc(t)}"${ticked.includes(t) ? " checked" : ""}><span>${esc(t)}</span></label>`).join("");
            const d = el("div", { class: "attr", "data-attr": a.id });
            if (a.ae_only) d.dataset.aeOnly = "1";
            d.innerHTML = `<h3>${esc(a.title)}</h3><span class="hint">Tick what you observed</span>
              <div class="obs">${items}</div>
              <div class="f"><label>Comment<span class="hint">Specifics beat adjectives - what was said or done</span></label>
                <textarea data-comment="${a.id}"></textarea></div>`;
            d.querySelector("textarea").value = got.comment || "";
            host.appendChild(d);
        });
    }
    function syncAttrs() {
        const anyAE = [...$("cases").children].some((b) => segValNode(b.querySelector('[data-cseg="ae"]')) === "Yes");
        document.querySelectorAll("[data-ae-only]").forEach((n) => n.classList.toggle("hide", !anyAE));
    }

    // ── The whole form ──
    // ── Fewer cases performed than the request planned: what happened to each one not done ──
    const PLANNED = parseInt(START.planned, 10) || 0;
    let missingSaved = Array.isArray(START.missing) ? START.missing.slice() : [];
    function buildMissing() {
        const list = $("missingList");
        [...list.querySelectorAll("input")].forEach((n, i) => { missingSaved[i] = n.value; });
        const done = Math.max(0, parseInt($("nCases").value, 10) || 0);
        const count = Math.max(0, PLANNED - done);
        list.replaceChildren();
        for (let i = 0; i < count; i++) {
            const f = document.createElement("div");
            f.className = "f";
            const lab = document.createElement("label");
            lab.htmlFor = `missing${i}`;
            lab.append(`Case ${LETTERS[done + i] || done + i + 1} - planned, not done: what happened?`);
            const star = document.createElement("span");
            star.className = "req";
            star.textContent = "*";
            lab.append(star);
            const input = document.createElement("input");
            input.type = "text";
            input.id = `missing${i}`;
            input.dataset.missing = "";
            input.placeholder = "e.g. patient deferred by the heart team; valve size not available";
            input.value = missingSaved[i] || "";
            f.append(lab, input);
            list.append(f);
        }
        $("missingNote").textContent = count
            ? `The request planned ${PLANNED} case${PLANNED === 1 ? "" : "s"}; ${done} ${done === 1 ? "was" : "were"} performed. Say what happened to each one not done.`
            : "";
        $("missingBlk").classList.toggle("hide", !count);
    }

    function onChange() {
        $("cancelBlk").classList.toggle("hide", (parseInt($("nCancelled").value, 10) || 0) <= 0);
        $("declineBlk").classList.toggle("hide", (parseInt($("nDeclined").value, 10) || 0) <= 0);
        $("deliveryOtherBlk").classList.toggle("hide", $("delivery").value !== "Other");
        $("imagesWhyBlk").classList.toggle("hide", segVal("images") !== "No");
        $("prepWhyBlk").classList.toggle("hide", !["ctShared", "onlineDisc", "onsiteDisc"].some((id) => segVal(id) === "No"));
        $("barState").textContent = "";
        $("barState").className = "status";
    }

    function label(n) {
        const f = n.closest(".f");
        const lab = f && f.querySelector("label, .lbl");
        return lab ? lab.childNodes[0].textContent.trim() : (n.id || "field");
    }
    const shown = (n) => !n.closest(".hide");

    function checkForm() {
        const bad = [];
        document.querySelectorAll(".missing").forEach((n) => n.classList.remove("missing"));
        const mark = (n, text) => { if (n) n.classList.add("missing"); bad.push({ n, text }); };
        document.querySelectorAll("#cfForm > section [data-req]").forEach((n) => {
            if (n.classList.contains("seg")) { if (!n.dataset.value) mark(n, label(n)); }
            else if (!n.value) mark(n, label(n));
        });
        if (shown($("cancelWhy")) && !$("cancelWhy").value) mark($("cancelWhy"), "Why cases were not done");
        if (shown($("deliveryOther")) && !$("deliveryOther").value) mark($("deliveryOther"), "Which sheath was used");
        if (shown($("declineReason")) && !$("declineReason").value) mark($("declineReason"), "Reason the proctor declined");
        if (shown($("declineWhat")) && !$("declineWhat").value) mark($("declineWhat"), "What was agreed instead");
        if (shown($("prepWhy")) && !$("prepWhy").value) mark($("prepWhy"), "What prevented the preparation step(s)");
        if (shown($("imagesWhy")) && !$("imagesWhy").value) mark($("imagesWhy"), "Why the fluoroscopic images weren't shared");
        document.querySelectorAll("[data-missing]").forEach((n) => { if (!n.value.trim()) mark(n, "What happened to a planned case not done"); });
        [...$("cases").children].forEach((blk, i) => {
            const L = `Case ${LETTERS[i]}`;
            const q = (s) => blk.querySelector(`[data-c="${s}"]`);
            const cs = (s) => blk.querySelector(`[data-cseg="${s}"]`);
            [["date", "case date"], ["valveType", "valve type"], ["pathology", "pathology"], ["procedureType", "procedure type"],
                ["priorValve", "prior valve type"], ["access", "access and technique"], ["complexity", "complexity"]]
                .forEach(([f, t]) => { if (!q(f).value) mark(q(f), `${L} - ${t}`); });
            [["pathologyFree", "pathology detail"], ["accessFree", "access detail"], ["complexityFree", "complexity detail"],
                ["complexJust", "complexity reason"], ["vivDetail", "failing prosthesis"], ["successWhy", "what did not succeed"],
                ["coreWhy", "CORE step not followed"]]
                .forEach(([k, t]) => { if (shown(q(k)) && !q(k).value) mark(q(k), `${L} - ${t}`); });
            [["success", "procedural success"], ["core", "CORE technique"], ["ae", "adverse events"]]
                .forEach(([s, t]) => { if (!segValNode(cs(s))) mark(cs(s), `${L} - ${t}`); });
            if (segValNode(cs("core")) === "Yes" && !blk.querySelector("[data-cpillar]:checked")) {
                mark(blk.querySelector("[data-pillars]"), `${L} - CORE pillars followed`);
            }
            blk.querySelectorAll(".evblk").forEach((ev, e) => {
                const eq = (s) => ev.querySelector(`[data-e="${s}"]`);
                const E = `${L} event ${e + 1}`;
                ["category", "timing", "severity", "relationship", "attributedTo", "management", "outcome", "narrative"]
                    .forEach((f) => { if (!eq(f).value) mark(eq(f), `${E} - ${label(eq(f)).toLowerCase()}`); });
                for (const [k, t] of [["categoryOther", "category detail"], ["pvlGrade", "PVL grade"], ["causedBy", "caused by"]]) {
                    if (shown(eq(k)) && !eq(k).value) mark(eq(k), `${E} - ${t}`);
                }
                const irf = ev.querySelector('[data-eseg="irf"]');
                if (shown(irf) && !segValNode(irf)) mark(irf, `${E} - IRF status`);
            });
        });
        const state = $("barState");
        if (bad.length) {
            state.className = "status bad";
            state.textContent = `${bad.length} required answer${bad.length === 1 ? "" : "s"} missing: ${bad.slice(0, 3).map((b) => b.text).join("; ")}${bad.length > 3 ? "…" : ""}`;
            bad[0].n.scrollIntoView({ block: "center", behavior: "smooth" });
        }
        return bad.length === 0;
    }

    function collect() {
        const v = (id) => $(id).value;
        const out = { hospital: v("hospital"), visitDate: v("visitDate"), operator: v("operator"), proctor: v("proctor"),
            cs: v("cs"), series: v("series"), delivery: v("delivery"), deliveryOther: v("deliveryOther"),
            nCases: v("nCases"), nCancelled: v("nCancelled"), cancelWhy: v("cancelWhy"),
            nDeclined: v("nDeclined"), declineReason: v("declineReason"), declineWhat: v("declineWhat"),
            ctShared: segVal("ctShared"), onlineDisc: segVal("onlineDisc"), onsiteDisc: segVal("onsiteDisc"), prepWhy: v("prepWhy"),
            wentWell: v("wentWell"), challenges: v("challenges"), suggestions: v("suggestions"), siteFeedback: v("siteFeedback"),
            images: segVal("images"), imagesWhere: v("imagesWhere"), imagesWhy: v("imagesWhy"), changes: v("changes"),
            other: v("other"), missing: [...document.querySelectorAll("[data-missing]")].map((n) => n.value), cases: [], obs: {} };
        [...$("cases").children].forEach((blk) => {
            const c = {};
            blk.querySelectorAll("[data-c]").forEach((n) => { c[n.dataset.c] = n.value; });
            blk.querySelectorAll("[data-cseg]").forEach((n) => { c[n.dataset.cseg] = segValNode(n); });
            c.corePillars = [...blk.querySelectorAll("[data-cpillar]:checked")].map((n) => n.value);
            c.events = [...blk.querySelectorAll(".evblk")].map((ev) => {
                const e = {};
                ev.querySelectorAll("[data-e]").forEach((n) => { e[n.dataset.e] = n.value; });
                e.irf = segValNode(ev.querySelector('[data-eseg="irf"]'));
                return e;
            });
            out.cases.push(c);
        });
        document.querySelectorAll("[data-attr]").forEach((a) => {
            if (a.classList.contains("hide")) return;
            out.obs[a.dataset.attr] = { ticked: [...a.querySelectorAll("input:checked")].map((n) => n.value),
                comment: a.querySelector("textarea").value };
        });
        return out;
    }

    // ── Start: the request's details, or what was sent ──
    for (const id of ["hospital", "visitDate", "operator", "proctor", "cs", "nCases", "nCancelled", "cancelWhy",
        "deliveryOther", "nDeclined", "declineWhat", "prepWhy",
        "wentWell", "challenges", "suggestions", "siteFeedback", "imagesWhere", "imagesWhy", "changes", "other"]) {
        if (START[id] !== undefined && START[id] !== null) $(id).value = START[id];
    }
    $("series").dataset.want = START.series || "";
    fillSelect($("series"), LISTS.series);
    $("delivery").dataset.want = START.delivery || "";
    fillSelect($("delivery"), LISTS.delivery);
    $("declineReason").dataset.want = START.declineReason || "";
    fillSelect($("declineReason"), LISTS.declineReason);
    for (const id of ["ctShared", "onlineDisc", "onsiteDisc", "images"]) { $(id).dataset.value = START[id] || ""; buildSeg($(id)); }
    buildAttrs(START.obs);
    buildCases(START.cases);
    buildMissing();
    $("nCases").addEventListener("input", () => { buildCases(); buildMissing(); syncAttrs(); onChange(); });
    $("visitDate").addEventListener("change", () => {
        [...$("cases").children].forEach((b) => { const d = b.querySelector('[data-c="date"]'); if (!d.value) d.value = $("visitDate").value; });
    });
    document.addEventListener("input", (e) => { if (!e.target.closest(".bar")) onChange(); });
    onChange();
    syncAttrs();
    document.querySelectorAll(".missing").forEach((n) => n.classList.remove("missing"));

    $("btnSend").addEventListener("click", () => {
        if (!checkForm()) return;
        $("cfPayload").value = JSON.stringify(collect());
        $("btnSend").disabled = true;
        $("btnSend").textContent = "Sending…";
        $("cfForm").submit();
    });
})();
