/* The proctor list of a proctorship request — A to Z — and the order to ask them in.
 *
 *   const picker = ProctorPicker(root, { rankUrl, query, initial, onChange });
 *
 *   root      where to draw; its hidden input[name=proctors] carries the chosen ids, in order
 *   query()   what to rank for: { first, last, country, series, language, cases, exclude }
 *   initial   ids already chosen (a form sent back with errors)
 *   onChange  called with (ids, candidates by id, the id marked already accepted) whenever the choice changes
 *   onRank    called with the server's answer ({ candidates, needs, days, congresses }) after each ranking
 *   max       how many may be chosen (recording the one proctor found: 1); none = no limit
 *   least     how many to suggest (the request form: 3) — fewer can still be sent; it only says so
 *   accepted  the request form: each chosen proctor can be marked "already accepted" — one at most; root's
 *             input[name=accepted_proctor] carries their id, and opts.initialAccepted is the one marked before
 *   retake    a proctor already on the request can be ticked again (choosing whom to ask after a drop-out)
 *   picker.refresh()  ranks again — call it when the visit's details change
 *
 * The server (matching.py) works out who can come; this only draws it. Ticking a proctor
 * puts them at the end of the order; ↑ ↓ move them, × takes them off. Anyone unavailable or booked
 * on a visit day is shown "(not available)" and can't be ticked; one already chosen when the dates
 * change is flagged in the order, for the form to stop on.
 */
(() => {
    "use strict";

    const el = (tag, cls, text) => {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text !== undefined) node.textContent = text;
        return node;
    };
    const ordinal = (n) => {  // 1st, 2nd, 3rd, 4th … 11th, 12th, 13th, 21st
        const s = ["th", "st", "nd", "rd"];
        const v = n % 100;
        return n + (s[(v - 20) % 10] || s[v] || s[0]);
    };
    const fmtDay = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });

    window.ProctorPicker = function (root, opts) {
        const input = root.querySelector("input[name=proctors]");
        let chosen = (opts.initial && opts.initial.length ? opts.initial : (input.value || "").split(","))
            .map(Number).filter(Boolean);
        // The proctor the requester reached directly, who already accepted (Vishesh, 29 Oct): one at most.
        const acceptedInput = root.querySelector("input[name=accepted_proctor]");
        let accepted = opts.accepted ? Number(opts.initialAccepted || (acceptedInput && acceptedInput.value)) || 0 : 0;
        let candidates = [];
        let byId = new Map();
        let needs = [];
        let congresses = [];
        const MAX = Number(opts.max) || 0;
        const LEAST = Number(opts.least) || 0;
        const blocked = (c) => !c.possible && c.availability.key !== "unknown";
        let find = "";
        let controller = null;
        let loaded = false;

        root.insertAdjacentHTML("beforeend", `
            <div class="rq-pk-head">
                <p class="rq-pk-needs"></p>
                <label class="px-search rq-pk-find"><i class="fas fa-search"></i>
                    <input type="search" placeholder="Find a proctor" aria-label="Find a proctor"></label>
            </div>
            <div class="rq-pk-cols">
                <div class="rq-pk-listwrap">
                    <ul class="rq-pk-list"></ul>
                    <p class="rq-pk-empty" hidden></p>
                </div>
                <aside class="rq-pk-chosen" aria-label="Ask in this order">
                    <h3>Ask in this order</h3>
                    <ol></ol>
                    <p class="rq-pk-none">Tick proctors in the list to choose them.</p>
                </aside>
            </div>`);
        const list = root.querySelector(".rq-pk-list");
        const empty = root.querySelector(".rq-pk-empty");
        const order = root.querySelector(".rq-pk-chosen ol");
        const none = root.querySelector(".rq-pk-none");
        const needsLine = root.querySelector(".rq-pk-needs");
        const full = el("p", "rq-pk-full");
        full.hidden = true;
        root.querySelector(".rq-pk-chosen").appendChild(full);
        const few = el("p", "rq-pk-least");
        few.hidden = true;
        root.querySelector(".rq-pk-chosen").appendChild(few);

        root.querySelector(".rq-pk-find input").addEventListener("input", (e) => {
            find = e.target.value.trim().toLowerCase();
            drawList();
        });

        // ── Asking the server ──
        async function refresh() {
            const q = opts.query();
            const params = new URLSearchParams();
            for (const key of ["first", "last", "country", "series", "language", "exclude"]) {
                if (q[key]) params.set(key, q[key]);
            }
            params.set("cases", JSON.stringify(q.cases || []));
            if (controller) controller.abort();
            controller = new AbortController();
            root.classList.add("is-loading");
            try {
                const response = await fetch(`${opts.rankUrl}?${params}`, { credentials: "same-origin", signal: controller.signal });
                if (!response.ok) throw new Error(`Error ${response.status}`);
                const data = await response.json();
                candidates = data.candidates;
                needs = data.needs;
                congresses = data.congresses || [];
                byId = new Map(candidates.map((c) => [c.id, c]));
                loaded = true;
                chosen = chosen.filter((id) => byId.has(id));  // a proctor deactivated meanwhile drops out
                if (!chosen.includes(accepted)) accepted = 0;
                drawNeeds(q);
                draw();
                if (opts.onRank) opts.onRank(data);
            } catch (err) {
                if (err.name === "AbortError") return;
                empty.hidden = false;
                empty.textContent = `Could not load the proctors (${err.message}). Change a field to try again.`;
            } finally {
                root.classList.remove("is-loading");
            }
        }

        function drawNeeds(q) {
            const parts = [];
            if (q.first) parts.push(q.last && q.last !== q.first ? `${fmtDay(q.first)} – ${fmtDay(q.last)}` : fmtDay(q.first));
            else parts.push("no dates yet");
            parts.push(...needs);
            if (q.country) parts.push(q.country);
            if (q.language) parts.push(q.language);
            needsLine.replaceChildren(el("span", "rq-pk-needs-label", "For "), document.createTextNode(parts.join(" · ")));
        }

        // ── Drawing ──
        function tag(cls, text, title) {
            const t = el("span", `rq-tag ${cls}`, text);
            if (title) t.title = title;
            return t;
        }

        function tags(c) {
            // One word for the visit's dates (the worst day); the team also gets what's behind it.
            const out = [tag(`t-${c.availability.key}`, c.availability.label, c.availability.detail || "")];
            if (c.specialty) out.push(tag("t-info", c.specialty));
            const x = c.expertise;
            if (!x) return out;  // a requester: no expertise, ranking or other requests (Vishesh's review)
            if (c.availability.detail) out.push(tag("t-muted", c.availability.detail));
            if (x.on_file && x.total && !x.missing.length) out.push(tag("t-good", `✓ Expertise ${x.have.length}/${x.total}`, x.have.join(", ")));
            else if (x.on_file && x.total) out.push(tag("t-warn", `Missing: ${x.missing.join(", ")}`));
            if (c.same_country) out.push(tag("t-info", "Same country"));
            if (c.languages.length) out.push(tag("t-info", `Speaks ${c.languages.join(", ")}`));
            if (c.asked_elsewhere) out.push(tag("t-warn", `Also asked: ${c.asked_elsewhere}`));
            for (const h of c.holidays.slice(0, 2)) out.push(tag("t-muted", `Holiday ${h}`));
            for (const name of congresses.slice(0, 2)) out.push(tag("t-muted", `Congress: ${name}`));
            if (c.taken) out.push(tag("t-muted", "Already on this request"));
            if (c.has_email === false) out.push(tag("t-warn", "No email yet", "They can't be emailed yet — reach them another way"));
            return out;
        }

        function drawList() {
            // Redrawing replaces the checkboxes; keep the keyboard on the one just ticked.
            const focused = list.contains(document.activeElement) ? document.activeElement.value : null;
            list.replaceChildren();
            let shown = 0;
            const full = MAX && chosen.length >= MAX;
            for (const c of candidates) {
                const hay = `${c.name} ${c.country} ${c.hospital} ${c.city}`.toLowerCase();
                if (find && !hay.includes(find)) continue;
                shown += 1;
                const at = chosen.indexOf(c.id);
                const li = el("li", "rq-pk-item");
                li.classList.toggle("is-chosen", at >= 0);
                li.classList.toggle("is-out", !c.possible);
                const label = el("label");
                const box = el("input");
                box.type = "checkbox";
                box.value = c.id;
                box.checked = at >= 0;
                // Not available, or the most already chosen: can't be ticked (a chosen one can always come off).
                box.disabled = (!!c.taken && !opts.retake) || (at < 0 && (blocked(c) || full));
                box.setAttribute("aria-label", `Ask ${c.name}`);
                box.addEventListener("change", () => toggle(c.id, box.checked));
                label.appendChild(box);
                const main = el("span", "rq-pk-main");
                const name = el("span", "rq-pk-name", c.name);
                if (blocked(c)) name.appendChild(el("span", "rq-pk-na", "(not available)"));
                if (at >= 0) name.appendChild(el("span", "rq-pk-pos", `${ordinal(at + 1)} to ask`));
                main.appendChild(name);
                main.appendChild(el("span", "rq-pk-where", [c.country, c.hospital, c.city].filter(Boolean).join(" · ") || "No details on file"));
                const t = el("span", "rq-pk-tags");
                tags(c).forEach((node) => t.appendChild(node));
                main.appendChild(t);
                label.appendChild(main);
                li.appendChild(label);
                list.appendChild(li);
            }
            if (focused) list.querySelector(`input[value="${focused}"]`)?.focus();
            empty.hidden = shown > 0;
            if (!shown) empty.textContent = loaded ? (find ? "No proctor matches that search." : "No active proctors yet — add them on the Proctors tab.") : "Loading proctors…";
        }

        function drawChosen() {
            order.replaceChildren();
            chosen.forEach((id, i) => {
                const c = byId.get(id);
                if (!c) return;
                const li = el("li");
                li.appendChild(el("span", "rq-pk-num", String(i + 1)));
                const who = el("span", "rq-pk-who");
                who.appendChild(el("b", "", c.name));
                who.appendChild(el("small", `rq-pk-av a-${c.availability.key}`, c.availability.label));
                if (blocked(c)) {  // the dates changed under them
                    li.classList.add("is-blocked");
                    who.appendChild(el("small", "rq-pk-warn", "Not available on these dates — take them off, or change the dates."));
                }
                if (opts.accepted) {  // "This proctor has already accepted" — ticking one unticks any other
                    const mark = el("label", "rq-pk-accepted");
                    const tick = el("input");
                    tick.type = "checkbox";
                    tick.checked = accepted === id;
                    tick.addEventListener("change", () => {
                        accepted = tick.checked ? id : 0;
                        draw();
                    });
                    mark.appendChild(tick);
                    mark.appendChild(document.createTextNode(" This proctor has already accepted"));
                    who.appendChild(mark);
                    li.classList.toggle("is-accepted", accepted === id);
                }
                li.appendChild(who);
                const btns = el("span", "rq-pk-move");
                const mk = (icon, label, fn, off) => {
                    const b = el("button", "px-icon-btn");
                    b.type = "button";
                    b.innerHTML = `<i class="fas ${icon}"></i>`;
                    b.setAttribute("aria-label", `${label} ${c.name}`);
                    b.title = label;
                    b.disabled = !!off;
                    b.addEventListener("click", fn);
                    btns.appendChild(b);
                };
                mk("fa-arrow-up", "Ask earlier", () => move(i, -1), i === 0);
                mk("fa-arrow-down", "Ask later", () => move(i, 1), i === chosen.length - 1);
                mk("fa-times", "Don't ask", () => toggle(id, false));
                li.appendChild(btns);
                order.appendChild(li);
            });
            none.hidden = chosen.length > 0;
            if (MAX > 1) {
                full.hidden = chosen.length < MAX;
                full.textContent = `That's ${MAX} — the most one request can name; the proctorship team can add more. Take one off to choose another.`;
            }
            // At least three, so there's someone to fall back on — a suggestion, never a stop.
            few.hidden = !LEAST || !chosen.length || chosen.length >= LEAST;
            few.textContent = `${chosen.length} chosen — at least ${LEAST} are asked for, so there's someone to fall back on. You can still send it with fewer.`;
        }

        function draw() {
            if (!chosen.includes(accepted)) accepted = 0;
            drawList();
            drawChosen();
            input.value = chosen.join(",");
            if (acceptedInput) acceptedInput.value = accepted ? String(accepted) : "";
            if (opts.onChange) opts.onChange(chosen.slice(), byId, accepted);
        }

        function toggle(id, on) {
            chosen = chosen.filter((x) => x !== id);
            if (on) chosen.push(id);
            draw();
        }

        function move(i, by) {
            const j = i + by;
            if (j < 0 || j >= chosen.length) return;
            [chosen[i], chosen[j]] = [chosen[j], chosen[i]];
            draw();
        }

        drawList();
        drawChosen();
        return { refresh, chosen: () => chosen.slice(), byId: () => byId, accepted: () => accepted };
    };
})();
