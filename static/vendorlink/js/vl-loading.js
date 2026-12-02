(function () {
    'use strict';

    var pendingRequests = 0;
    var requestTimer = null;
    var requestGeneration = 0;
    var progress = document.createElement('div');
    progress.className = 'vl-loading-progress';
    progress.setAttribute('role', 'progressbar');
    progress.setAttribute('aria-label', 'Loading VendorLink data');
    progress.setAttribute('aria-valuetext', 'Loading');

    var screen = document.createElement('div');
    screen.className = 'vl-loading-screen';
    screen.hidden = true;
    screen.setAttribute('role', 'status');
    screen.setAttribute('aria-live', 'polite');
    screen.innerHTML =
        '<div class="vl-loading-panel">' +
            '<div class="vl-loading-title" aria-hidden="true"></div>' +
            '<div class="vl-loading-line" aria-hidden="true"></div>' +
            '<div class="vl-loading-line vl-loading-line--short" aria-hidden="true"></div>' +
            '<div class="vl-loading-cards" aria-hidden="true">' +
                '<div class="vl-loading-card"></div><div class="vl-loading-card"></div>' +
            '</div>' +
            '<p class="vl-loading-status">Loading VendorLink…</p>' +
        '</div>';

    document.addEventListener('DOMContentLoaded', function () {
        document.body.appendChild(progress);
        document.body.appendChild(screen);
    });

    function showScreen() {
        if (!screen.isConnected) { document.body.appendChild(screen); }
        screen.hidden = false;
        document.body.setAttribute('aria-busy', 'true');
    }

    function hideScreen() {
        screen.hidden = true;
        document.body.removeAttribute('aria-busy');
    }

    function isEligibleLink(event, link) {
        if (event.defaultPrevented || event.button !== 0 ||
            event.metaKey || event.ctrlKey || event.shiftKey || event.altKey ||
            link.hasAttribute('download') || link.target && link.target !== '_self' ||
            link.relList.contains('external')) {
            return false;
        }

        var destination;
        try {
            destination = new URL(link.href, window.location.href);
        } catch (error) {
            return false;
        }
        if (destination.origin !== window.location.origin) { return false; }
        if (destination.pathname === window.location.pathname &&
            destination.search === window.location.search &&
            destination.hash) {
            return false;
        }
        return true;
    }

    document.addEventListener('click', function (event) {
        var target = event.target;
        var link = target?.closest?.('a[href]');
        if (!link || !isEligibleLink(event, link)) { return; }

        window.setTimeout(function () {
            if (!event.defaultPrevented) { showScreen(); }
        }, 0);
    });

    document.addEventListener('submit', function (event) {
        var form = event.target;
        if (!form || event.defaultPrevented ||
            form.dataset.vlNoLoader !== undefined ||
            form.target && form.target !== '_self' ||
            String(form.method).toLowerCase() === 'dialog' ||
            (typeof form.checkValidity === 'function' &&
                !form.noValidate && !form.checkValidity())) {
            return;
        }
        window.setTimeout(function () {
            if (!event.defaultPrevented &&
                !document.querySelector('.vlx-ailoader--overlay')) {
                showScreen();
            }
        }, 0);
    });

    function isSameOriginRequest(input) {
        var requestUrl = input?.url || input;
        if (!requestUrl) { return false; }
        try {
            return new URL(requestUrl, window.location.href).origin === window.location.origin;
        } catch (error) {
            return false;
        }
    }

    function beginRequest() {
        pendingRequests += 1;
        var generation = requestGeneration;
        var finished = false;
        if (pendingRequests === 1) {
            requestTimer = window.setTimeout(function () {
                progress.classList.add('is-visible');
            }, 450);
        }
        return function () {
            if (finished || generation !== requestGeneration) { return; }
            finished = true;
            endRequest();
        };
    }

    function endRequest() {
        pendingRequests = Math.max(0, pendingRequests - 1);
        if (pendingRequests !== 0) { return; }
        window.clearTimeout(requestTimer);
        requestTimer = null;
        progress.classList.remove('is-visible');
    }

    if (window.fetch) {
        var originalFetch = window.fetch;
        window.fetch = function (input) {
            if (!isSameOriginRequest(input)) {
                return originalFetch.apply(this, arguments);
            }

            var finishRequest = beginRequest();
            var request;
            try {
                request = originalFetch.apply(this, arguments);
            } catch (error) {
                finishRequest();
                throw error;
            }
            return request.then(function (response) {
                finishRequest();
                return response;
            }, function (error) {
                finishRequest();
                throw error;
            });
        };
    }

    if (window.XMLHttpRequest) {
        var originalOpen = XMLHttpRequest.prototype.open;
        var originalSend = XMLHttpRequest.prototype.send;
        var sameOriginXhr = new WeakMap();

        XMLHttpRequest.prototype.open = function (method, url) {
            sameOriginXhr.set(this, isSameOriginRequest(url));
            return originalOpen.apply(this, arguments);
        };

        XMLHttpRequest.prototype.send = function () {
            if (!sameOriginXhr.get(this)) {
                return originalSend.apply(this, arguments);
            }
            var finishRequest = beginRequest();
            this.addEventListener('loadend', finishRequest, { once: true });
            try {
                return originalSend.apply(this, arguments);
            } catch (error) {
                finishRequest();
                throw error;
            }
        };
    }

    window.addEventListener('pageshow', function () {
        hideScreen();
        requestGeneration += 1;
        pendingRequests = 0;
        window.clearTimeout(requestTimer);
        requestTimer = null;
        progress.classList.remove('is-visible');
    });
}());
