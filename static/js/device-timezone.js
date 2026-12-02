/* Tell NexGen this device's time zone (main/timezones.py), in the nx_tz cookie: every page then shows dates and
 * times in it — unless the person chose a zone in Profile → Settings. Runs on the sign-in page and every page,
 * so a laptop that travels follows along. */
(function () {
    "use strict";
    try {
        var zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
        if (!zone) return;
        var value = encodeURIComponent(zone);
        if (document.cookie.split("; ").indexOf("nx_tz=" + value) !== -1) return;
        document.cookie = "nx_tz=" + value + "; path=/; max-age=31536000; SameSite=Lax" +
            (location.protocol === "https:" ? "; Secure" : "");
    } catch (e) { /* an old browser: India time, as before */ }
})();
