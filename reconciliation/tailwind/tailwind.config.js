/*
 * Tailwind build for the reconciliation module — and only that module.
 * ===========================================================================
 * Compiled ahead of time into static/reconciliation/tailwind.css. From the
 * repository root (Node needed only on the machine that rebuilds):
 *
 *     npx tailwindcss@3.4.16 -c reconciliation/tailwind/tailwind.config.js \
 *         -i reconciliation/tailwind/input.css \
 *         -o static/reconciliation/tailwind.css --minify
 *
 * Run it after adding or changing a Tailwind class in a reconciliation
 * template or script, and commit the CSS with the change. Nothing checks this
 * automatically, so a forgotten rebuild ships that class unstyled.
 *
 * This replaces the in-browser compiler (tailwind-3.4.16.min.js) the module
 * used to load: 451 KB of script, synchronously, in <head>, generating the
 * stylesheet in the browser after the page had already painted — a flash of
 * unstyled content on every load. Tailwind documents that build as unsuitable
 * for production.
 *
 * The settings below are the ones the runtime config carried, unchanged:
 *
 *   preflight: false    Tailwind's global reset stays off; recon-tw.css puts
 *                       it back scoped to .rc-tw, so base.html's sidebar, top
 *                       bar and notification tray are untouched.
 *   important: '.rc-tw' Every utility is emitted as `.rc-tw .flex { … }`, so
 *                       no utility can reach the shared shell, and generic
 *                       names like .table or .border cannot collide with
 *                       components.css or modern-ui.css.
 *
 *   container: false    `.container` is a *component*, which `important` does
 *                       not scope: it would be emitted bare and restyle any
 *                       .container on the page. The module never uses it, but
 *                       this build scans raw text, so the word in a comment
 *                       was enough to emit it. The in-browser compiler only
 *                       read real class attributes and never did.
 *
 * `content` lists every file a class can come from. The runtime compiler saw
 * classes as they appeared in the DOM; this build only sees what it can read
 * in these files, so a class must appear whole in one of them — never built
 * by concatenation ('bg-' + tone). Paths are relative to this file.
 */
module.exports = {
  content: {
    relative: true,
    files: [
      '../../templates/reconciliation/**/*.html',
      '../../static/js/reconciliation/**/*.js',
    ],
  },
  important: '.rc-tw',
  corePlugins: { preflight: false, container: false },
  theme: {
    extend: {
      colors: {
        /* `brand` is the platform's own Meril blue, not a palette of this
           module's own. The values are read straight off the :root tokens in
           static/css/modern-ui.css — --primary, --primary-light and
           --primary-dark — so a brand change there and a brand change here
           are the same change. */
        brand: {
          50:  '#e8f4fd',   /* the tint in --bg-primary */
          100: '#d0e9fb',
          200: '#a6d4f5',
          500: '#00a0e3',   /* --primary-light */
          600: '#0076c8',   /* --primary       */
          700: '#005a9e',   /* --primary-dark  */
        },
        /* --accent, for the second half of the Meril gradient. */
        accent: { 500: '#00b5e2', 600: '#00a0e3' },
      },
      /* `shadow-xs` and `shadow-2xs` are Tailwind v4 names that v3.4 does not
         generate; the rest of the scale is re-pointed at the platform's own
         --shadow-* tokens so a card here casts the same shadow as anywhere
         else in NexGen. */
      boxShadow: {
        '2xs': '0 1px 2px 0 rgba(0, 0, 0, 0.05)',   /* --shadow-xs */
        'xs':  '0 2px 4px rgba(0, 0, 0, 0.06)',     /* --shadow-sm */
        sm:    '0 2px 4px rgba(0, 0, 0, 0.06)',     /* --shadow-sm */
        DEFAULT: '0 4px 12px rgba(0, 0, 0, 0.08)',  /* --shadow-md */
        md:    '0 4px 12px rgba(0, 0, 0, 0.08)',    /* --shadow-md */
        lg:    '0 10px 25px rgba(0, 0, 0, 0.1)',    /* --shadow-lg */
        xl:    '0 20px 40px rgba(0, 0, 0, 0.12)',   /* --shadow-xl */
      },
      /* Platform radii (--radius-*). `rounded-lg` is 12px and `rounded-xl`
         16px here, matching .btn and .card in modern-ui.css. */
      borderRadius: {
        DEFAULT: '0.375rem',
        sm: '0.375rem',
        md: '0.5rem',
        lg: '0.75rem',
        xl: '1rem',
        '2xl': '1.5rem',
      },
      fontFamily: {
        /* The platform face, not a second one loaded for this module. */
        sans: ['"Helvetica Neue"', 'system-ui', '-apple-system',
               'BlinkMacSystemFont', '"Segoe UI"', 'Roboto', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'SFMono-Regular', 'Consolas', 'monospace'],
      },
    },
  },
};
