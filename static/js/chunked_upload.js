/*
 * chunked_upload.js — send a file in 25 MB pieces with a byte-level progress bar.
 *
 *   ChunkedUpload.send(file, {
 *       url: '/module/upload/chunk/',
 *       onProgress: function (sentBytes, totalBytes) { ... }
 *   }).then(function (uploadId) { ... post the normal form with uploadId ... });
 *
 * Pieces go one at a time, in order, and each is retried a few times on a
 * network error before giving up. The server side is core/chunked_upload.py;
 * the piece size here must match its CHUNK_BYTES.
 */
(function () {
    'use strict';

    var CHUNK_BYTES = 25 * 1024 * 1024;
    var RETRIES = 3;

    function csrfToken() {
        var field = document.querySelector('input[name="csrfmiddlewaretoken"]');
        if (field && field.value) { return field.value; }
        var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return match ? decodeURIComponent(match[1]) : '';
    }

    function newId() {
        var bytes = new Uint8Array(16);
        (window.crypto || window.msCrypto).getRandomValues(bytes);
        return Array.prototype.map.call(bytes, function (b) {
            return ('0' + b.toString(16)).slice(-2);
        }).join('');
    }

    function postPiece(url, form, onBytes) {
        return new Promise(function (resolve, reject) {
            var xhr = new XMLHttpRequest();
            xhr.open('POST', url);
            xhr.setRequestHeader('X-CSRFToken', csrfToken());
            xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
            xhr.upload.onprogress = function (event) {
                if (event.lengthComputable) { onBytes(event.loaded); }
            };
            xhr.onload = function () {
                var data = null;
                try { data = JSON.parse(xhr.responseText); } catch (ignore) { /* not JSON */ }
                if (xhr.status >= 200 && xhr.status < 300 && data && data.ok) {
                    resolve(data);
                } else {
                    var error = new Error((data && data.error) ||
                        'The upload was refused (' + xhr.status + '). Please try again.');
                    error.fatal = xhr.status >= 400 && xhr.status < 500;
                    reject(error);
                }
            };
            xhr.onerror = function () {
                reject(new Error('The connection dropped while uploading. Please try again.'));
            };
            xhr.send(form);
        });
    }

    function send(file, options) {
        var url = options.url;
        var onProgress = options.onProgress || function () {};
        var uploadId = newId();
        var total = file.size;
        var pieces = Math.max(1, Math.ceil(total / CHUNK_BYTES));

        function sendPiece(index, attempt) {
            var start = index * CHUNK_BYTES;
            var blob = file.slice(start, Math.min(total, start + CHUNK_BYTES));
            var form = new FormData();
            form.append('upload_id', uploadId);
            form.append('index', String(index));
            form.append('total_chunks', String(pieces));
            form.append('size', String(total));
            form.append('filename', file.name);
            form.append('chunk', blob, file.name);
            return postPiece(url, form, function (loaded) {
                onProgress(Math.min(total, start + loaded), total);
            }).catch(function (error) {
                if (error.fatal || attempt >= RETRIES) { throw error; }
                return new Promise(function (wait) { setTimeout(wait, 1000 * attempt); })
                    .then(function () { return sendPiece(index, attempt + 1); });
            });
        }

        var chain = Promise.resolve();
        for (var i = 0; i < pieces; i += 1) {
            (function (index) {
                chain = chain.then(function () { return sendPiece(index, 1); });
            }(i));
        }
        return chain.then(function () {
            onProgress(total, total);
            return uploadId;
        });
    }

    function formatBytes(bytes) {
        if (bytes < 1024 * 1024) { return Math.max(1, Math.round(bytes / 1024)) + ' KB'; }
        return (bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0) + ' MB';
    }

    window.ChunkedUpload = { send: send, formatBytes: formatBytes, CHUNK_BYTES: CHUNK_BYTES };
}());
