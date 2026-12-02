"""
feedback_registry.py
─────────────────────────────────────────────────────────────────────────────
Self-registering module registry for the NexGen Feedback system.

How it works
  Each app registers itself once in its AppConfig.ready():

      from product_scanning.feedback_registry import register_module

      class MyAppConfig(AppConfig):
          def ready(self):
              register_module(
                  value  = "my_app",       # stored in DB
                  label  = "My App Name",  # shown in the dropdown
                  icon   = "🚀",
                  groups = {"My Group A", "My Group B"},  # who can see it
                  order  = 50,             # position in dropdown (lower = first)
              )

  • groups=set()  (empty)  → visible to ALL authenticated users.
  • groups={'A','B'}       → visible only to members of group A or B (or superuser).
  • order                  → controls sort order in the dropdown; defaults to 100.

  "Other / General" and "Login / Access" are always present (registered by
  product_scanning itself) and are visible to everyone.

Every app is listed automatically
  Any project app in INSTALLED_APPS that serves pages (it has a urls.py) and
  didn't register itself is added on first use, under its AppConfig's
  verbose_name ("Logistics_Performance" reads "Logistics Performance"),
  visible to everyone. So a new app shows up in the dropdown the moment it
  is in INSTALLED_APPS. Give its AppConfig a verbose_name for a proper name.

  Register explicitly (above) only to do more than that: sub-modules (SA
  Product Scanning), a different name, or limiting it to some groups. An app
  that registers anything is never listed a second time automatically.
"""

import importlib.util
import logging
import os
import sys
import threading

logger = logging.getLogger(__name__)

_lock     = threading.Lock()
_registry = []   # list of dicts, ordered by insertion
_discovered = False

AUTO_ORDER = 60  # with the other whole apps, alphabetically


# ── Public API ───────────────────────────────────────────────────────────────

def register_module(value, label, icon="📌", groups=None, order=100, app=None):
    """
    Register an application module so it appears in the feedback form.

    Parameters
    ----------
    value  : str   – stored in the DB field (max 30 chars, lower_snake_case)
    label  : str   – human-readable name shown in the dropdown
    icon   : str   – emoji or character shown next to the label (optional)
    groups : set   – Django group names whose members can see this module.
                     Pass an empty set (or omit) to make it visible to everyone.
    order  : int   – lower = appears earlier in the dropdown (default 100)
    app    : str   – the registering app's label; worked out from the caller
                     (its AppConfig.ready()) when omitted. That app is then not
                     also listed automatically.
    """
    if not isinstance(value, str) or len(value) > 30:
        raise ValueError(f"register_module: 'value' must be a string ≤ 30 chars, got {value!r}")

    groups = set(groups) if groups else set()
    if app is None:
        app = _calling_app(sys._getframe(1).f_globals.get("__name__", ""))

    with _lock:
        _add(value, label, icon, groups, order, app)


def _add(value, label, icon, groups, order, app):
    """Add one entry; the caller holds _lock."""
    # Prevent duplicate registration (e.g. on dev server double-reload)
    if any(m["value"] == value for m in _registry):
        return
    _registry.append({
        "value":  value,
        "label":  label,
        "icon":   icon,
        "groups": groups,
        "order":  order,
        "app":    app,
    })
    _registry.sort(key=lambda m: (m["order"], m["label"].casefold()))
    logger.debug("feedback_registry: registered module %r (%s)", value, label)


def _calling_app(module_name):
    """The label of the installed app a module belongs to, or None."""
    try:
        from django.apps import apps
        config = apps.get_containing_app_config(module_name)
    except Exception:  # registries not ready, or not inside any app
        return None
    return config.label if config else None


def _app_name(config):
    """An app's dropdown name: its verbose_name, with Django's default underscores read as spaces."""
    return " ".join(config.verbose_name.replace("_", " ").split())


def _discover():
    """
    Add every project app that didn't register itself (see the module doc).
    Runs once, on first use, when every app has had its ready() — so it
    sees all their registrations.
    """
    global _discovered
    if _discovered:
        return
    from django.apps import apps
    if not apps.ready:
        return  # still starting up: the next call tries again
    from django.conf import settings

    base = os.path.realpath(str(settings.BASE_DIR)) + os.sep
    with _lock:
        if _discovered:
            return
        taken_apps = {m["app"] for m in _registry if m["app"]}
        taken_values = {m["value"] for m in _registry}
        for config in apps.get_app_configs():
            path = os.path.realpath(config.path) + os.sep
            # The project's own apps: not Django's, not installed packages (even a venv inside the repo).
            if not path.startswith(base) or "site-packages" in path or "dist-packages" in path:
                continue
            if config.label in taken_apps or config.label in taken_values:
                continue
            # Only apps people use: ones with pages. Shared plumbing (ui) has none.
            try:
                has_pages = importlib.util.find_spec(f"{config.name}.urls") is not None
            except ImportError:  # a single-module app: no urls.py beside it
                has_pages = False
            if not has_pages:
                continue
            if len(config.label) > 30:  # the Feedback.module column
                logger.warning("feedback_registry: app label %r is over 30 characters; not listed", config.label)
                continue
            _add(config.label, _app_name(config), "📌", set(), AUTO_ORDER, config.label)
        _discovered = True


def get_all_choices():
    """Return all registered modules as [(value, label), …] tuples."""
    _discover()
    with _lock:
        return [(m["value"], m["label"]) for m in list(_registry)]


def get_choices_for_user(user):
    """
    Return [(value, label), …] filtered to this user's accessible modules.
    Superusers and staff always receive all modules.
    """
    if user.is_superuser or user.is_staff:
        return get_all_choices()

    _discover()
    user_groups = set(user.groups.values_list("name", flat=True))

    with _lock:
        result = []
        for m in _registry:
            # Empty groups set → visible to everyone
            if not m["groups"] or m["groups"] & user_groups:
                result.append((m["value"], m["label"]))
        return result


def get_label(value):
    """Return the human-readable label for a stored module value."""
    _discover()
    with _lock:
        for m in _registry:
            if m["value"] == value:
                return m["label"]
    return value.replace("_", " ").title()


def get_icon(value):
    """Return the icon for a stored module value."""
    _discover()
    with _lock:
        for m in _registry:
            if m["value"] == value:
                return m["icon"]
    return "📌"


def get_all_modules():
    """Return the full registry list (for admin/debug use)."""
    _discover()
    with _lock:
        return list(_registry)


def is_registered(value):
    """Return True if the value is already in the registry."""
    _discover()
    with _lock:
        return any(m["value"] == value for m in _registry)
