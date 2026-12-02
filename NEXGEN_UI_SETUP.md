# NexGen UI Setup — Project Recon

Read-only scan performed 2026-11-13 to support the `nexgen-module-builder` skill.
No templates, CSS, JS, views, models or settings were modified by this scan.

Items that could not be confirmed by reading a file are marked **unverified**.

---

## 1. Framework

| Item | Value | Source |
|---|---|---|
| Django | **5.1.4** | `requirements*.txt` (`Django==5.1.4`) and `.venv/Lib/site-packages/Django-5.1.4.dist-info` |
| Settings module | `core.settings` | `manage.py` |
| DRF | 3.14.0 | `.venv` dist-info |
| Other | `django-cors-headers` 4.3.1, `django-ratelimit` 4.1.0, `social_django`, WhiteNoise | `.venv`, `core/settings.py` |

> **unverified** — the version above is from the lockfile and the host virtualenv, not from
> `python -m django --version` executed inside the running container. Per project convention the
> container is the source of truth for runtime versions.

---

## 2. Base / shell template

- **Primary shell:** `templates/base.html` — 1071 lines. This is the platform shell that modules extend.
- **Secondary bases** (module-local, all extend or stand beside the primary):
  - `templates/vendorlink/base.html`
  - `templates/threepl_consignment/base.html`
  - `templates/ai_sales_agent_dashboard/base_dashboard.html`
  - `templates/admin/base_site.html` (Django admin override)

### Blocks exposed by `templates/base.html`

| Block | Line | Purpose |
|---|---|---|
| `title` | 9 | Page title, suffixed ` | Meril` |
| `css` | 15 | Wraps the whole shared stylesheet stack |
| `extra_css` | 44 | Per-page stylesheets — **the correct hook for module CSS** |
| `content` | 564 | Page body |
| `extra_modals` | 566 | Dialogs |
| `extra_js` | 884 | Per-page scripts |

---

## 3. Template configuration

```python
"DIRS": [BASE_DIR / "templates", BASE_DIR / "vendorlink" / "UI" / "templates"],
"APP_DIRS": True,
```

- Convention is a **central tree**: `templates/<app_label>/<page>.html`, not per-app `templates/`
  folders. All 25 modules follow this.
- `vendorlink/UI/templates` is the one deliberate exception (Geo Command Centre keeps its assets
  beside its code).
- **No explicit `loaders` key** is set. Django therefore enables `cached.Loader` automatically
  whenever `DEBUG` is False. `DEBUG` is env-driven: `DEBUG = os.environ.get("DJANGO_DEBUG", "False") == "True"`.
  Practical consequence: **template edits require a container restart** unless `DJANGO_DEBUG=True`
  is set *and* the cached loader is genuinely inactive.

### Context processors that inject UI assets

`ui.context_processors.ui_assets` supplies two lists consumed by `base.html`:

- `ui_css` → rendered at line 42 as `{% for f in ui_css %}<link rel="stylesheet" ...>`
- `ui_js` → rendered at line 881 as `{% for f in ui_js %}<script src="...">`

Also registered: `core.context_processors.app_settings`, `nav_access`, `lp_divisions`,
`lp_masters`, `feedback_fab`, and `main.timezones.context`.

---

## 4. Shared CSS / JS (already present — reuse these)

### The de-facto design system

| File | Size | Role |
|---|---|---|
| `static/css/modern-ui.css` | 40 KB | **Token source of truth.** Defines `:root` with the Meril brand palette, neutrals, backgrounds, text colours, borders, shadows, spacing. |
| `static/css/components.css` | 14.7 KB | **Shared component layer.** Forms, inputs, buttons, cards. Consumes the tokens above (`var(--spacing-6)`, `var(--text-primary)`, `var(--danger)`). |

Existing token names (brand is Meril blue, not the generic blue in the skill):

```css
--primary:#0076c8; --primary-light:#00a0e3; --primary-dark:#005a9e;
--accent:#00b5e2;  --success:#22c55e; --warning:#f59e0b; --danger:#ef4444; --info:#3b82f6;
--neutral-50 … --neutral-900
--bg-primary (a gradient) / --bg-secondary / --bg-tertiary / --bg-overlay
--text-primary / --text-secondary / --text-tertiary / --text-inverse
--border / --border-light / --divider
--shadow-xs / --shadow-sm / …
--spacing-2 / --spacing-6 / …
```

### Other shared stylesheets loaded by `base.html`

`sidebar-ocean.css`, `landing_page.css`, `dashboard-backdrop.css`, `dashboard-intro.css`,
`feedback.css`, `feedback-fab.css`, `datatable-custom.css`, `material-rework/md_responsive.css`.

### Shared JS

`static/js/app.js` (33 KB, main shared behaviour), `device-timezone.js`, `dashboard-backdrop.js`,
`dashboard-intro.js`, `feedback.js`, `feedback-fab.js`.
Vendored libraries: `jquery-3.7.1.min.js`, `datatables-2.0.8.min.js`, `html5-qrcode.min.js`.

### Reusable component registry

`ui/registry.py` is an explicit single source of truth mapping a component name to its static
files under `static/components/<name>/`. Registered today:
`adv_filter`, `data_table`, `modal`, `master_page`, `user_master`.
**New shared components belong here**, loaded via `ui_css` / `ui_js`.

### Precedent for module-scoped tokens

`static/merilv/css/tokens.css` defines a full token set **scoped to `.mv` rather than `:root`**,
with an explicit comment that this prevents the module from restyling its sibling modules.
`static/merilv/css/components.css` sits beside it. This is the pattern to copy for any new
module that needs its own visual language.

---

## 5. Icon library

Two icon sets are loaded globally in `base.html`:

- **Bootstrap Icons** — `static/css/bootstrap-icons.min.css` (`<i class="bi bi-...">`)
- **Font Awesome** — `static/css/font-awesome.min.css` (`<i class="fas fa-...">`)

Both are used inside `base.html` itself (41 icon elements). Both are served locally — no CDN.
**unverified** — which set is preferred for new work. Both are in active use; pick per-module by
matching the surrounding page rather than introducing a third set.

### Fonts

Served locally, no internet dependency: `helvetica-neue-fonts.css`, `jetbrains-mono-fonts.css`,
`manrope-fonts.css`, `google-fonts.css`. Inter is **not** currently vendored.

---

## 6. How static files are served

```python
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static", BASE_DIR / "vendorlink" / "UI" / "static"]
STATICFILES_STORAGE = "django.contrib.staticfiles.storage.StaticFilesStorage"
```

- `whitenoise.middleware.WhiteNoiseMiddleware` is in `MIDDLEWARE`.
- Storage is **plain**, not `ManifestStaticFilesStorage` — there is **no content hashing**, so
  static filenames are stable but browser cache-busting is not automatic.
- A stale `static/staticfiles.json` (13.7 KB) exists from a previous manifest-storage
  configuration; it is inert under the current storage backend.
- All templates use `{% load static %}` / `{% static %}`.

---

## 7. Modules / apps and their templates

25 Django apps; 25 template directories under `templates/`. HTML file counts:

| Module | Templates | Module | Templates |
|---|---:|---|---:|
| vendorlink | 87 | product_scanning | 13 |
| merilv | 55 | export_e2c | 11 |
| proctorship | 53 | reconciliation | 11 |
| material_rework | 29 | pr_tracker | 10 |
| epcg_license | 26 | ai_sales_agent_dashboard | 8 |
| visa_management | 26 | grocery_stock | 7 |
| meritrack | 24 | vat_reconciliation | 7 |
| warehouse_inspection | 19 | main | 6 |
| global_service_procurement | 13 | real_estate | 6 |
| logistics_performance | 13 | payment_tracker | 5 |
| subsidiary_logistic | 5 | billing_dashboard | 4 |
| admin (override) | 4 | threepl_consignment | 3 |
| rs2t | 1 | | |

Apps with code but **no** `templates/` directory of their own: `ui` (asset registry only).

---

## 8. Where shared `tokens.css` and `components.css` should live

**A shared stylesheet already exists, so per the brief these files were NOT created.**

The skill's section 2 asks for `static/shared/tokens.css` + `static/shared/components.css`.
This project already satisfies that role with different filenames:

| Skill expects | This project already has |
|---|---|
| `static/shared/tokens.css` | `static/css/modern-ui.css` (`:root` token block) |
| `static/shared/components.css` | `static/css/components.css` |
| `static/shared/components.js` | `static/js/app.js` + `ui/registry.py` components |

### Recommendation

**Do not create `static/shared/`.** Creating a second token file would produce exactly the
duplicate-CSS and `!important` conflicts the skill's section 11 forbids. Instead:

1. Treat `static/css/modern-ui.css` as the canonical `tokens.css`.
2. Add any genuinely missing token (the skill's `--control-h`, `--focus-ring`, `--radius-*`,
   `--fs-*` scale) into the **existing** `:root` block in `modern-ui.css`.
3. Map the skill's generic names onto the existing Meril names rather than redefining them —
   e.g. the skill's `--brand-600` is this project's `--primary` (`#0076c8`).
4. For a module needing its own visual language, follow the **merilv precedent**: a scoped
   `static/<module>/css/tokens.css` under a class selector, never `:root`.

### If you still want a separate shared layer

Should you decide to add one anyway, the correct location is `static/shared/` (it resolves via
`STATICFILES_DIRS[0]`). The exact one-line `<link>` to add to `templates/base.html` — place it at
**line 29, immediately before the existing `components.css` link on line 30**, so tokens load
first and module CSS can still override:

```html
<link rel="stylesheet" href="{% static 'shared/tokens.css' %}">
```

Nothing has been linked into any template. This remains your call.

---

## 9. Summary of unverified items

- Runtime Django version inside the container (read from lockfile/venv only).
- Whether WhiteNoise or the web server serves static assets in production.
- Which of the two icon sets (Bootstrap Icons vs Font Awesome) is the intended standard.
- Effective `DEBUG` value and therefore whether `cached.Loader` is active in your environment.
