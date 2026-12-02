/* ═══════════════════════════════════════════════════════════════════════
   re_upload.js — the Excel import modal, shared by both screens.

   Four steps: download the template, choose a file, review the parsed preview,
   confirm. The server keeps the parsed rows against a token between the upload
   and the confirm, so the user commits exactly the rows they were shown rather
   than a second parse of the same file.

   Invalid rows are never silently dropped: they are tinted, carry their
   reasons in the last column, and are counted in the confirmation summary.
═══════════════════════════════════════════════════════════════════════ */
window.REUpload = (function () {
  'use strict';

  var U = window.REUtil;

  /**
   * open({ title, columns, urls:{template,upload,confirm}, onDone })
   * `columns` are [{key, header}] used only to render the preview table.
   */
  function open(config) {
    var host = U.$('reModalHost');
    var state = { step: 1, token: null, rows: [], summary: null, filename: '' };

    function steps() {
      var labels = ['Template', 'Upload', 'Review', 'Confirm'];
      return '<div class="re-steps">' + labels.map(function (label, i) {
        var n = i + 1;
        var cls = state.step === n ? ' is-on' : (state.step > n ? ' is-done' : '');
        return '<div class="re-step' + cls + '">' +
               '<span class="re-step-num">' +
               (state.step > n ? '<i class="fas fa-check"></i>' : n) +
               '</span>' + label + '</div>' +
               (n < labels.length ? '<span class="re-step-sep"></span>' : '');
      }).join('') + '</div>';
    }

    function chooseView() {
      return steps() +
        '<div class="re-banner is-info">' +
        '<i class="fas fa-circle-info"></i>' +
        '<span>Start from the template — its headings are what the importer ' +
        'reads. Existing spreadsheets work too, as long as the column names ' +
        'match. Nothing is saved until you confirm.</span></div>' +

        '<div style="margin-bottom:14px">' +
        '<a class="re-btn re-btn-primary" href="' + config.urls.template + '">' +
        '<i class="fas fa-download"></i> Download Template</a></div>' +

        '<div class="re-drop" id="reDrop">' +
        '<i class="fas fa-cloud-arrow-up"></i>' +
        '<b>Drag an .xlsx file here, or click to browse</b>' +
        '<span>Maximum 10 MB, up to 2,000 rows per file</span>' +
        '<input type="file" id="reFile" accept=".xlsx,.xlsm" hidden>' +
        '</div>' +
        '<div id="reUploadMsg"></div>';
    }

    function previewView() {
      var s = state.summary;
      var cols = config.columns;

      var head = '<tr><th style="width:56px">Row</th>' +
        cols.map(function (c) { return '<th>' + U.esc(c.header) + '</th>'; }).join('') +
        '<th style="min-width:220px">Problems</th></tr>';

      var body = state.rows.map(function (r) {
        var bad = r.status !== 'ok';
        return '<tr class="' + (bad ? 're-row-bad' : '') + '">' +
          '<td class="re-cell-muted">' + r.row_no + '</td>' +
          cols.map(function (c) {
            var v = r.data[c.key];
            return '<td>' + (v === null || v === undefined || v === ''
              ? '<span class="re-cell-muted">—</span>' : U.esc(v)) + '</td>';
          }).join('') +
          '<td>' + (bad
            ? '<ul class="re-row-errs">' + r.errors.map(function (e) {
                return '<li>' + U.esc(e) + '</li>';
              }).join('') + '</ul>'
            : '<span class="re-badge re-badge-green">Ready</span>') +
          '</td></tr>';
      }).join('');

      return steps() +
        '<div class="re-preview-stats">' +
        '<div class="re-pstat"><b>' + s.total + '</b><span>Rows in file</span></div>' +
        '<div class="re-pstat is-ok"><b>' + s.valid + '</b><span>Will be imported</span></div>' +
        '<div class="re-pstat is-bad"><b>' + s.invalid + '</b><span>Will be skipped</span></div>' +
        '</div>' +

        (s.invalid
          ? '<div class="re-banner"><i class="fas fa-triangle-exclamation"></i>' +
            '<span>' + s.invalid + ' row(s) cannot be imported. Fix them in the ' +
            'spreadsheet and upload again, or continue and import only the ' +
            valid() + '.</span></div>'
          : '') +

        '<div class="re-tbl-wrap"><div class="re-preview-scroll">' +
        '<table class="re-tbl"><thead>' + head + '</thead><tbody>' + body +
        '</tbody></table></div></div>';
    }

    function valid() {
      return state.summary.valid + ' valid row' +
             (state.summary.valid === 1 ? '' : 's');
    }

    function footer() {
      if (state.step === 1) {
        return '<button class="re-btn" data-act="close">Cancel</button>';
      }
      return '<span class="re-foot-note">' + U.esc(state.filename) + '</span>' +
        '<button class="re-btn" data-act="back">Back</button>' +
        '<button class="re-btn re-btn-green" data-act="confirm"' +
        (state.summary.valid ? '' : ' disabled') + '>' +
        '<i class="fas fa-check"></i> Import ' + valid() + '</button>';
    }

    function render() {
      host.innerHTML =
        '<div class="re-modal-back" id="reUploadBack">' +
        '<div class="re-modal re-modal-lg">' +
        '<div class="re-modal-hdr">' +
        '<i class="fas fa-file-import"></i><h3>' + U.esc(config.title) + '</h3>' +
        '<button class="re-modal-close" data-act="close"><i class="fas fa-times"></i></button>' +
        '</div>' +
        '<div class="re-modal-body">' +
        (state.step === 1 ? chooseView() : previewView()) +
        '</div>' +
        '<div class="re-modal-foot">' + footer() + '</div>' +
        '</div></div>';

      bind();
    }

    function close() { host.innerHTML = ''; }

    function message(text, isError) {
      var box = U.$('reUploadMsg');
      if (!box) { return; }
      box.innerHTML = '<div class="re-banner' + (isError ? '' : ' is-info') +
        '" style="margin-top:14px"><i class="fas fa-' +
        (isError ? 'circle-exclamation' : 'circle-info') + '"></i><span>' +
        U.esc(text) + '</span></div>';
    }

    async function send(file) {
      if (!/\.(xlsx|xlsm)$/i.test(file.name)) {
        message('Please choose an .xlsx file created from the template.', true);
        return;
      }

      message('Reading ' + file.name + '…');
      var form = new FormData();
      form.append('file', file);

      try {
        var res = await U.api(config.urls.upload, { method: 'POST', body: form });
        state.token = res.token;
        state.rows = res.rows;
        state.summary = res.summary;
        state.filename = res.filename;
        state.step = 3;
        render();
      } catch (e) {
        message(U.errorMessage(e, 'That file could not be read.'), true);
      }
    }

    async function confirm(button) {
      button.disabled = true;
      button.innerHTML = '<span class="re-spinner"></span> Importing…';

      try {
        var res = await U.api(config.urls.confirm, {
          method: 'POST',
          body: JSON.stringify({ token: state.token }),
        });

        // Rows the database rejected after passing validation. Rare, but the
        // user must see which ones rather than just a smaller success count.
        var failures = res.failures || [];
        if (failures.length) {
          state.step = 3;
          state.rows = state.rows.map(function (r) {
            var hit = failures.filter(function (f) {
              return f.row_no === r.row_no;
            })[0];
            return hit
              ? { row_no: r.row_no, data: r.data, status: 'error',
                  errors: ['rejected on save — ' + hit.error] }
              : r;
          });
          state.summary = {
            total: state.rows.length,
            valid: res.imported,
            invalid: state.rows.length - res.imported,
          };
          render();
          U.toast(res.message, true);
          if (config.onDone) { config.onDone(res); }
          return;
        }

        close();
        U.toast(res.message);
        if (config.onDone) { config.onDone(res); }
      } catch (e) {
        button.disabled = false;
        button.innerHTML = '<i class="fas fa-check"></i> Import ' + valid();
        U.toast(U.errorMessage(e, 'The import failed.'), true);
      }
    }

    function bind() {
      host.querySelectorAll('[data-act]').forEach(function (b) {
        b.addEventListener('click', function () {
          var act = b.dataset.act;
          if (act === 'close') { close(); }
          if (act === 'back') { state.step = 1; render(); }
          if (act === 'confirm') { confirm(b); }
        });
      });

      // Click outside the panel closes it; clicks inside must not bubble out.
      var back = U.$('reUploadBack');
      back.addEventListener('click', function (e) {
        if (e.target === back) { close(); }
      });

      var drop = U.$('reDrop');
      if (!drop) { return; }

      var input = U.$('reFile');
      drop.addEventListener('click', function () { input.click(); });
      input.addEventListener('change', function () {
        if (input.files.length) { send(input.files[0]); }
      });

      ['dragenter', 'dragover'].forEach(function (evt) {
        drop.addEventListener(evt, function (e) {
          e.preventDefault();
          drop.classList.add('is-over');
        });
      });
      ['dragleave', 'drop'].forEach(function (evt) {
        drop.addEventListener(evt, function (e) {
          e.preventDefault();
          drop.classList.remove('is-over');
        });
      });
      drop.addEventListener('drop', function (e) {
        var files = e.dataTransfer && e.dataTransfer.files;
        if (files && files.length) { send(files[0]); }
      });
    }

    render();
  }

  return { open: open };
})();
