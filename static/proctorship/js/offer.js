/* A request offered to a proctor (public/offer.html): the answer chosen (from the email's button, or here)
 * brings up what goes with it, and the button says what it will send. Without JavaScript all of it shows. */
(() => {
    "use strict";

    const form = document.getElementById("poAnswer");
    if (!form) return;
    const send = document.getElementById("poSend");
    const LABELS = { available: "Send: I'm available", not_available: "Send: I'm not available", tentative: "Send: tentative" };

    function sync() {
        const picked = form.querySelector('input[name="answer"]:checked');
        const answer = picked ? picked.value : "";
        form.querySelectorAll(".po-extra").forEach((box) => {
            const on = box.dataset.for === answer;
            box.hidden = !on;
            // Both boxes post "reason"; only the one shown is sent.
            box.querySelectorAll("textarea, select, input").forEach((field) => { field.disabled = !on; });
        });
        form.classList.toggle("is-picked", !!answer);
        form.dataset.answer = answer;
        send.disabled = !answer;
        send.textContent = LABELS[answer] || "Choose an answer";
    }

    form.addEventListener("change", sync);
    form.addEventListener("submit", () => { send.disabled = true; send.textContent = "Sending…"; });
    sync();
})();
