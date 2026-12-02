/* The in-app guide: one section at a time, chosen by the address (#proctors…), so a link can open any of them.
 * Without this script every section shows, one after another.
 */
(() => {
    "use strict";

    const layout = document.getElementById("gdLayout");
    if (!layout) return;
    const sections = Array.from(layout.querySelectorAll("[data-section]"));
    const links = Array.from(layout.querySelectorAll(".gd-nav a"));
    layout.classList.add("gd-js");

    function show(scroll) {
        const wanted = location.hash.slice(1);
        const current = sections.find((s) => s.id === wanted) || sections[0];
        sections.forEach((s) => s.classList.toggle("is-on", s === current));
        links.forEach((a) => {
            const on = a.getAttribute("href") === `#${current.id}`;
            a.classList.toggle("is-on", on);
            a.toggleAttribute("aria-current", on);
            // On a phone the list is one sideways row: keep the open section in view.
            if (on && a.parentElement.scrollWidth > a.parentElement.clientWidth) {
                a.parentElement.scrollLeft = a.offsetLeft - (a.parentElement.clientWidth - a.offsetWidth) / 2;
            }
        });
        if (scroll) {
            const top = layout.getBoundingClientRect().top + window.scrollY - 90;
            if (window.scrollY > top) window.scrollTo({ top, behavior: "auto" });
        }
    }

    window.addEventListener("hashchange", () => show(true));
    show(false);
})();
