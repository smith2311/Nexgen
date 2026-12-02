(function () {
    'use strict';

    var pendingForm = null;
    var confirmDialog = document.getElementById('rcRevokeConfirm');
    var role = document.getElementById('rcUserRole');
    var allVerticals = document.getElementById('rcAllVerticals');
    var upload = document.querySelector('.rc-users-add input[name="can_upload"]');

    function syncRoleDefaults() {
        var isAdmin = role && role.value === 'Recon-Admin';
        if (allVerticals) {
            allVerticals.checked = isAdmin;
            allVerticals.closest('label').hidden = !isAdmin;
        }
        if (upload) { upload.checked = isAdmin; }
    }

    if (role) {
        role.addEventListener('change', syncRoleDefaults);
        syncRoleDefaults();
    }

    document.querySelectorAll('[data-open-access]').forEach(function (button) {
        button.addEventListener('click', function () {
            var dialog = document.getElementById(button.dataset.openAccess);
            if (dialog) { dialog.showModal(); }
        });
    });

    document.querySelectorAll('[data-close-dialog]').forEach(function (button) {
        button.addEventListener('click', function () {
            var dialog = button.closest('dialog');
            if (dialog) { dialog.close(); }
        });
    });

    document.querySelectorAll('[data-confirm-form]').forEach(function (button) {
        button.addEventListener('click', function () {
            pendingForm = document.getElementById(button.dataset.confirmForm);
            document.getElementById('rcRevokeText').textContent =
                'Revoke access for ' + button.dataset.confirmName +
                '? They will immediately lose every reconciliation page and API.';
            confirmDialog.showModal();
        });
    });

    document.querySelector('[data-cancel-confirm]')?.addEventListener('click', function () {
        pendingForm = null;
        confirmDialog.close();
    });

    document.getElementById('rcConfirmRevoke')?.addEventListener('click', function () {
        if (pendingForm) { pendingForm.submit(); }
    });

    document.querySelectorAll('dialog').forEach(function (dialog) {
        dialog.addEventListener('click', function (event) {
            if (event.target === dialog) { dialog.close(); }
        });
    });
}());

/* ── Admin Panel: the shared access dialog and the verticals expander ───────
   Both exist because the page used to render one dialog per member — role
   select, permission boxes and the whole vertical grid, about 13 KB each.
   With 62 members that was an 875 KB page for a dialog only ever open once.
   The dialog is now single and the Edit button carries the member's values. */
(function () {
    'use strict';

    var dialog = document.getElementById('accessDialog');
    var form = document.getElementById('accessForm');

    function fill(button) {
        form.action = button.dataset.action;
        document.getElementById('accessTitle').textContent = button.dataset.email || '';

        var role = document.getElementById('accessRole');
        if (role) { role.value = button.dataset.role || ''; }

        document.getElementById('accessView').checked = button.dataset.view === '1';
        document.getElementById('accessUpload').checked = button.dataset.upload === '1';
        document.getElementById('accessExport').checked = button.dataset.export === '1';

        // An empty data-verticals must clear every box, so start from none and
        // tick only what this member holds — never leave the previous member's
        // selection behind in a dialog that is now reused.
        var held = (button.dataset.verticals || '').split(',')
                     .map(function (n) { return n.trim(); })
                     .filter(Boolean);
        // Scoped to the dialog on purpose: the add-a-user form on the same
        // page now uses the identical picker markup, so an unscoped query
        // would wipe whatever the admin had ticked there.
        dialog.querySelectorAll('.js-access-vertical').forEach(function (box) {
            box.checked = held.indexOf(box.value) !== -1;
        });
        if (dialog.rcPicker) { dialog.rcPicker.refresh(true); }

        var note = document.getElementById('accessAdminNote');
        if (note) { note.hidden = button.dataset.role !== 'Recon-Admin'; }
    }

    if (dialog && form) {
        document.querySelectorAll('[data-edit-access]').forEach(function (button) {
            button.addEventListener('click', function () {
                fill(button);
                if (typeof dialog.showModal === 'function') { dialog.showModal(); }
            });
        });
    }

    // The verticals count on each row opens that member's full list.
    document.querySelectorAll('.rc-uvtoggle').forEach(function (button) {
        button.addEventListener('click', function () {
            var panel = document.getElementById(button.getAttribute('aria-controls'));
            if (!panel) { return; }
            var open = button.getAttribute('aria-expanded') !== 'true';
            panel.hidden = !open;
            button.setAttribute('aria-expanded', open ? 'true' : 'false');
            var chev = button.querySelector('.rc-uvchevron');
            if (chev) { chev.style.transform = open ? 'rotate(90deg)' : ''; }
        });
    });
}());

/* ── Parent-vertical picker ─────────────────────────────────────────────────
   A code is the permission boundary. States are deliberately not shown or
   stored: MHPL automatically covers every MHPL state, including future ones. */
(function () {
    'use strict';

    function init(root) {
        var chosen = root.querySelector('.rc-vpicker-chosen');
        var chips = root.querySelector('.rc-vpicker-chips');
        var count = root.querySelector('.rc-vpicker-count');
        if (!chips) { return null; }

        function boxes() {
            return Array.prototype.slice.call(root.querySelectorAll('.rc-vpicker-box'));
        }

        function refresh() {
            var picked = boxes().filter(function (b) { return b.checked; });
            chips.innerHTML = '';
            picked.forEach(function (box) {
                var chip = document.createElement('span');
                chip.className = 'inline-flex items-center gap-1.5 pl-3 pr-1.5 py-1 rounded-lg ' +
                    'text-[14px] font-medium border bg-white text-gray-800 border-gray-300';
                var label = document.createElement('span');
                label.textContent = box.value;          // textContent, never HTML
                var remove = document.createElement('button');
                remove.type = 'button';
                remove.className = 'w-5 h-5 inline-flex items-center justify-center rounded-full ' +
                    'text-gray-400 hover:text-red-600 hover:bg-red-50 transition';
                remove.setAttribute('aria-label', 'Remove ' + box.value);
                remove.textContent = '×';
                remove.addEventListener('click', function () {
                    box.checked = false;
                    refresh();
                });
                chip.appendChild(label);
                chip.appendChild(remove);
                chips.appendChild(chip);
            });
            if (chosen) { chosen.hidden = picked.length === 0; }
            if (count) { count.textContent = '(' + picked.length + ')'; }

        }

        root.addEventListener('change', function (event) {
            if (event.target.classList.contains('rc-vpicker-box')) { refresh(); }
        });

        var clear = root.querySelector('.rc-vpicker-clear');
        if (clear) {
            clear.addEventListener('click', function () {
                boxes().forEach(function (b) { b.checked = false; });
                refresh();
            });
        }

        refresh();
        return { refresh: refresh };
    }

    document.querySelectorAll('.rc-vpicker').forEach(function (root) {
        var api = init(root);
        var dialog = root.closest('dialog');
        if (dialog && api) { dialog.rcPicker = api; }
    });
}());
