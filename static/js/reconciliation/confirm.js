(function () {
    'use strict';
    window.ReconUI = window.ReconUI || {};

    window.ReconUI.confirm = function (message, options) {
        options = options || {};
        return new Promise(function (resolve) {
            var dialog = document.createElement('dialog');
            dialog.className = 'rc-confirm-dialog';
            dialog.setAttribute('aria-labelledby', 'rcDynamicConfirmTitle');
            dialog.innerHTML =
                '<div class="rc-confirm-dialog__body">' +
                '<span class="rc-confirm-dialog__icon"><i class="fas fa-triangle-exclamation"></i></span>' +
                '<h2 id="rcDynamicConfirmTitle"></h2><p></p></div>' +
                '<footer><button type="button" class="rc-btn" data-cancel>Cancel</button>' +
                '<button type="button" class="rc-btn rc-btn-danger" data-confirm></button></footer>';
            dialog.querySelector('h2').textContent = options.title || 'Confirm this action';
            dialog.querySelector('p').textContent = message;
            dialog.querySelector('[data-confirm]').textContent = options.confirmLabel || 'Continue';
            document.body.appendChild(dialog);

            function finish(answer) {
                dialog.close();
                dialog.remove();
                resolve(answer);
            }
            dialog.querySelector('[data-cancel]').addEventListener('click', function () { finish(false); });
            dialog.querySelector('[data-confirm]').addEventListener('click', function () { finish(true); });
            dialog.addEventListener('cancel', function (event) { event.preventDefault(); finish(false); });
            dialog.addEventListener('click', function (event) {
                if (event.target === dialog) { finish(false); }
            });
            dialog.showModal();
        });
    };
}());
