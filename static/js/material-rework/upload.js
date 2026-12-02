const selV = document.getElementById('verticalSelect');
const selD = document.getElementById('deptSelect');
const selC = document.getElementById('countrySelect');
const selL = document.getElementById('locationSelect');

/* Every dropdown the draft round-trips, in one place — saveDraft and
   clearDraft both read it, so a field added to the form cannot end up saved
   but never cleared (or the reverse). */
const DRAFT_FIELDS = [
    ['requested_by', 'requestedBySelect'],
    ['rework_type',  'reworkTypeSelect'],
    ['country',      'countrySelect'],
    ['location',     'locationSelect'],
    ['priority',     'prioritySelect'],
];

function saveDraft() {
    const data = new FormData();
    data.append('vertical',     selV.value);
    data.append('department',   selD.value);
    DRAFT_FIELDS.forEach(([name, id]) => {
        const el = document.getElementById(id);
        data.append(name, el ? el.value : '');
    });
    data.append('csrfmiddlewaretoken', CSRF_TOKEN);
    navigator.sendBeacon(SAVE_SESSION_URL, data);
}

function clearDraft(e) {
    e.preventDefault();
    const data = new FormData();
    data.append('vertical', '');
    data.append('department', '');
    DRAFT_FIELDS.forEach(([name]) => data.append(name, ''));
    data.append('csrfmiddlewaretoken', CSRF_TOKEN);
    fetch(SAVE_SESSION_URL, { method: 'POST', body: data })
        .then(() => window.location.reload());
}

function loadDepts(vid, preselectId) {
    selD.innerHTML = '<option value="">— Loading... —</option>';
    if (!vid) { selD.innerHTML = '<option value="">— Select Department —</option>'; return; }
    fetch(DEPT_URL + vid + '/')
        .then(r => r.json())
        .then(data => {
            selD.innerHTML = '<option value="">— Select Department —</option>';
            data.departments.forEach(d => {
                const opt = new Option(d.name, d.id);
                if (preselectId && String(d.id) === String(preselectId)) opt.selected = true;
                selD.appendChild(opt);
            });
            saveDraft();
        });
}

/* Locations hang off a country, the same way departments hang off a vertical.
   Narrowing the list is the point: a site belongs to one country, and offering
   every site invites pairing a batch with a place that is not in the country it
   is being reworked for. The server re-checks the pair on POST, so this only
   keeps the form honest about what is choosable. */
function loadLocations(cid, preselectId) {
    if (!selL) { return; }
    selL.innerHTML = '<option value="">— Loading... —</option>';
    if (!cid) { selL.innerHTML = '<option value="">— Select Country first —</option>'; return; }
    fetch(LOCATION_URL + cid + '/')
        .then(r => r.json())
        .then(data => {
            selL.innerHTML = data.locations.length
                ? '<option value="">— Select Location —</option>'
                : '<option value="">— No locations in this country —</option>';
            data.locations.forEach(l => {
                const opt = new Option(l.name, l.id);
                if (preselectId && String(l.id) === String(preselectId)) opt.selected = true;
                selL.appendChild(opt);
            });
            saveDraft();
        });
}

selV.addEventListener('change', () => loadDepts(selV.value, null));
selD.addEventListener('change', saveDraft);
// null, not the saved id: once the country changes the old site is in the wrong
// country, and silently keeping it selected is how a mismatched pair is posted.
if (selC) { selC.addEventListener('change', () => loadLocations(selC.value, null)); }
DRAFT_FIELDS.forEach(([, id]) => {
    const el = document.getElementById(id);
    if (el) { el.addEventListener('change', saveDraft); }
});
if (selV.value) loadDepts(selV.value, savedDept);
if (selC && selC.value) loadLocations(selC.value, savedLocation);

/* ── Preview logic ── */
const uploadForm    = document.getElementById('uploadForm');
const fileInput     = document.getElementById('excelFileInput');
const overlay       = document.getElementById('previewOverlay');
const previewBody   = document.getElementById('previewBody');
const previewMeta   = document.getElementById('previewMeta');
const previewWarn   = document.getElementById('previewWarn');
const confirmBtn    = document.getElementById('confirmBtn');
const footNote      = document.getElementById('previewFootNote');
let _confirmed = false;

uploadForm.addEventListener('submit', function(e) {
    if (_confirmed) return;
    e.preventDefault();
    const file = fileInput.files[0];
    if (!file) return;
    openPreview(file);
});

function openPreview(file) {
    overlay.classList.add('open');
    previewBody.innerHTML = '<div class="prev-loading"><i class="fas fa-spinner fa-spin" style="font-size:1.5rem;margin-bottom:10px;display:block;"></i>Reading file…</div>';
    previewMeta.innerHTML = '';
    previewWarn.style.display = 'none';
    confirmBtn.disabled = true;
    footNote.textContent = '';

    const reader = new FileReader();
    reader.onload = function(ev) {
        try {
            const data = new Uint8Array(ev.target.result);
            const wb   = XLSX.read(data, { type: 'array' });
            const ws   = wb.Sheets[wb.SheetNames[0]];
            const rows = XLSX.utils.sheet_to_json(ws, { header: 1, defval: '' });

            if (!rows || rows.length < 2) {
                previewBody.innerHTML = '<div class="prev-err"><i class="fas fa-exclamation-circle"></i> The file appears to be empty or has no data rows.</div>';
                return;
            }

            const headers  = rows[0];
            const dataRows = rows.slice(1).filter(r => r.some(c => c !== ''));
            const total    = dataRows.length;
            const preview  = dataRows.slice(0, 100);

            previewMeta.innerHTML = `
                <span class="prev-meta-chip"><i class="fas fa-file-excel" style="color:#16a34a"></i> <strong>${escHtml(file.name)}</strong></span>
                <span class="prev-meta-chip"><i class="fas fa-columns"></i> <strong>${headers.length}</strong> column${headers.length !== 1 ? 's' : ''}</span>
                <span class="prev-meta-chip"><i class="fas fa-list-ol"></i> <strong>${total}</strong> data row${total !== 1 ? 's' : ''}</span>
                <span class="prev-meta-chip"><i class="fas fa-hdd"></i> <strong>${(file.size / 1024).toFixed(1)} KB</strong></span>
            `;

            if (total > 100) previewWarn.style.display = 'block';

            let html = '<table class="prev-table"><thead><tr><th>#</th>';
            headers.forEach(h => { html += `<th>${escHtml(String(h))}</th>`; });
            html += '</tr></thead><tbody>';
            preview.forEach((row, i) => {
                html += `<tr><td>${i + 1}</td>`;
                headers.forEach((_, ci) => {
                    const value = formatMaterialReworkPreviewCell(row[ci], headers[ci]);
                    html += `<td title="${escHtml(String(value))}">${escHtml(String(value))}</td>`;
                });
                html += '</tr>';
            });
            html += '</tbody></table>';
            previewBody.innerHTML = html;

            footNote.textContent = total > 100
                ? `Previewing 100 of ${total} rows`
                : `${total} row${total !== 1 ? 's' : ''} ready to upload`;
            confirmBtn.disabled = false;

        } catch (err) {
            previewBody.innerHTML = `<div class="prev-err"><i class="fas fa-exclamation-circle"></i> Could not read file: ${escHtml(err.message)}</div>`;
        }
    };
    reader.onerror = function() {
        previewBody.innerHTML = '<div class="prev-err"><i class="fas fa-exclamation-circle"></i> Failed to read the file.</div>';
    };
    reader.readAsArrayBuffer(file);
}

function closePreview() {
    overlay.classList.remove('open');
    _confirmed = false;
}

function confirmUpload() {
    _confirmed = true;
    overlay.classList.remove('open');
    const loader = document.getElementById('uploadLoader');
    loader.style.display = 'flex';

    const file = fileInput.files[0];
    const chunkUrl = uploadForm.dataset.chunkUrl;
    if (!file || !window.ChunkedUpload || !chunkUrl) {
        uploadForm.submit();
        return;
    }

    // The file goes up in 25 MB pieces with a progress bar; the form then
    // posts only the upload_id, so the file is not sent a second time.
    const bar = document.getElementById('uploadProgressBar');
    const track = document.getElementById('uploadProgressTrack');
    const text = document.getElementById('uploadProgressText');
    const fmt = window.ChunkedUpload.formatBytes;
    window.ChunkedUpload.send(file, {
        url: chunkUrl,
        onProgress: function (sent, total) {
            const percent = total ? Math.floor(sent / total * 100) : 100;
            bar.style.width = percent + '%';
            track.setAttribute('aria-valuenow', String(percent));
            text.textContent = 'Uploaded ' + fmt(sent) + ' of ' + fmt(total) + ' (' + percent + '%)';
        }
    }).then(function (uploadId) {
        text.textContent = 'Upload complete — checking the file…';
        document.getElementById('uploadIdInput').value = uploadId;
        fileInput.disabled = true;      // not sent again with the form
        uploadForm.submit();
    }).catch(function (error) {
        loader.style.display = 'none';
        bar.style.width = '0%';
        text.textContent = '';
        _confirmed = false;
        alert(error.message);
    });
}

function escHtml(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

overlay.addEventListener('click', function(e) {
    if (e.target === overlay) closePreview();
});
