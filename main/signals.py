import time

from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

# Session key the landing page pops to decide whether to play the post-login
# whirlpool intro. Set on every login path (password and Zoho SSO both go
# through django.contrib.auth.login), so the intro plays once per sign-in and
# never on a plain revisit or refresh of the dashboard.
#
# It holds the moment of the sign-in, and only a dashboard opened within
# INTRO_WINDOW_SECONDS plays the intro. A sign-in that lands somewhere else
# first (a link to an app, say /3pl-consignment/) leaves the key behind, and a
# plain True would make the intro pop up whenever the dashboard is next opened,
# hours or days later.
DASHBOARD_INTRO_SESSION_KEY = "play_dashboard_intro"
INTRO_WINDOW_SECONDS = 60


@receiver(user_logged_in)
def flag_dashboard_intro(sender, request, user, **kwargs):
    if request is not None and hasattr(request, "session"):
        request.session[DASHBOARD_INTRO_SESSION_KEY] = time.time()


def intro_due(signed_in_at, now=None):
    """Whether a sign-in at `signed_in_at` (from the session key) still earns the intro: only right after it."""
    if isinstance(signed_in_at, bool) or not isinstance(signed_in_at, (int, float)):
        return False  # missing, or a flag from before sign-ins were timed: its age is unknown, so it's stale
    return 0 <= (now if now is not None else time.time()) - signed_in_at <= INTRO_WINDOW_SECONDS
