/* ═══════════════════════════════════════════════════════════════════════
   Reason rules master — add, edit and delete portal-authored rules.

   The row carries every field as a data- attribute so the editor opens
   without a second request; after save or delete the page reloads so no
   derived chip or active-styling can drift from the database.
   ═══════════════════════════════════════════════════════════════════════ */
(function () {
    'use strict';

    var editing = null;
    var conditionExtras = {};

    function $(id) { return document.getElementById(id); }

    function csrf() {
        var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }

    function toast(message, kind) {
        var el = document.createElement('div');
        el.className = 'rc-toast ' + (kind || 'ok');
        el.innerHTML = '<i class="fas fa-circle-check"></i><div></div>';
        el.querySelector('div').textContent = message;
        $('rcToasts').appendChild(el);
        setTimeout(function () { el.remove(); }, 7000);
    }

    var search = $('rcRrSearch');
    if (search) {
        search.addEventListener('input', function () {
            var needle = search.value.trim().toLowerCase();
            document.querySelectorAll('#rcRrBody tr[data-id]').forEach(function (row) {
                row.hidden = needle !== '' &&
                    row.textContent.toLowerCase().indexOf(needle) === -1;
            });
        });
    }

    var modal = $('rcRrModal');
    if (!modal) { return; }      // read-only for this role

    function close() { modal.hidden = true; editing = null; }

    function loadConditionOptions(text) {
        var conditions = {};
        conditionExtras = {};
        if (text) {
            try { conditions = JSON.parse(text); }
            catch (ignore) { conditions = {}; }
        }
        conditionExtras = Object.assign({}, conditions);

        if (conditions.source_presence && !$('rrPresenceMask').value) {
            $('rrPresenceMask').value = conditions.source_presence;
            delete conditionExtras.source_presence;
        } else if (conditions.source_presence &&
                   conditions.source_presence === $('rrPresenceMask').value) {
            delete conditionExtras.source_presence;
        }

        var amounts = Array.isArray(conditions.amount_without_evidence)
            ? conditions.amount_without_evidence : [];
        $('rrCondGstMissingEvidence').checked = amounts.indexOf('GST') >= 0;
        $('rrCondEinvMissingEvidence').checked = amounts.indexOf('EINV') >= 0;
        $('rrCondEwbMissingEvidence').checked = amounts.indexOf('EWB') >= 0;
        if (Array.isArray(conditions.amount_without_evidence)) {
            delete conditionExtras.amount_without_evidence;
        }

        $('rrCondAllSourcesPresent').checked = conditions.all_sources_present === true;
        if (conditions.all_sources_present === true) {
            delete conditionExtras.all_sources_present;
        }
        $('rrCondAllThreeMatch').checked =
            conditions.all_three_values_within_tolerance === true;
        if (conditions.all_three_values_within_tolerance === true) {
            delete conditionExtras.all_three_values_within_tolerance;
        }

        if (conditions.ewb_transaction_type === 'OTH' &&
                conditions.billing_code_blank === true) {
            $('rrCondGatepass').checked = true;
            delete conditionExtras.ewb_transaction_type;
            delete conditionExtras.billing_code_blank;
        } else {
            $('rrCondGatepass').checked = false;
        }
    }

    function buildConditionExpr() {
        var conditions = Object.assign({}, conditionExtras);
        var missingEvidence = [];
        if ($('rrCondGstMissingEvidence').checked) { missingEvidence.push('GST'); }
        if ($('rrCondEinvMissingEvidence').checked) { missingEvidence.push('EINV'); }
        if ($('rrCondEwbMissingEvidence').checked) { missingEvidence.push('EWB'); }
        if (missingEvidence.length) {
            conditions.amount_without_evidence = missingEvidence;
        } else {
            delete conditions.amount_without_evidence;
        }
        if ($('rrCondAllSourcesPresent').checked) {
            conditions.all_sources_present = true;
        } else {
            delete conditions.all_sources_present;
        }
        if ($('rrCondAllThreeMatch').checked) {
            conditions.all_three_values_within_tolerance = true;
        } else {
            delete conditions.all_three_values_within_tolerance;
        }
        if ($('rrCondGatepass').checked) {
            conditions.ewb_transaction_type = 'OTH';
            conditions.billing_code_blank = true;
        } else {
            delete conditions.ewb_transaction_type;
            delete conditions.billing_code_blank;
        }
        return JSON.stringify(conditions);
    }

    document.querySelectorAll('[data-rr-close]').forEach(function (el) {
        el.addEventListener('click', close);
    });
    modal.addEventListener('click', function (e) { if (e.target === modal) { close(); } });
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && !modal.hidden) { close(); }
    });

    function open(options) {
        editing = options.pk || null;
        $('rcRrTitle').textContent = options.title;
        $('rrName').value = options.name || '';
        $('rrPriority').value = options.priority != null ? options.priority : 100;
        $('rrActive').checked = options.isActive !== false;
        $('rrBillingTypeCode').value = options.billingTypeCode || '';
        $('rrDocumentType').value = options.documentType || '';
        $('rrPresenceMask').value = options.presenceMask || '';
        $('rrGstTxnType').value = options.gstTxnType || '';
        $('rrGstr1SectionIn').value = options.gstr1SectionIn || '';
        $('rrIsCreditNote').value = options.isCreditNote || 'any';
        $('rrGstValueSign').value = options.gstValueSign || '';
        $('rrSegment').value = options.segment || 'GST';
        $('rrHealth').value = options.health || 'ok';
        $('rrGstr1Section').value = options.gstr1Section || '';
        $('rrReasonRemark').value = options.reasonRemark || '';
        loadConditionOptions(options.conditionExpr || '');
        modal.hidden = false;
        $('rrName').focus();
    }

    $('rcRrBody').addEventListener('click', function (event) {
        var editBtn = event.target.closest('[data-edit]');
        if (editBtn) {
            var row = editBtn.closest('tr');
            open({
                pk: row.dataset.id,
                title: 'Edit ' + row.dataset.name,
                name: row.dataset.name,
                priority: row.dataset.priority,
                isActive: row.dataset.active === '1',
                billingTypeCode: row.dataset.billingTypeCode,
                documentType: row.dataset.documentType,
                presenceMask: row.dataset.presenceMask,
                gstr1SectionIn: row.dataset.gstr1SectionIn,
                gstTxnType: row.dataset.gstTxnType,
                isCreditNote: row.dataset.isCreditNote,
                gstValueSign: row.dataset.gstValueSign,
                conditionExpr: row.dataset.conditionExpr,
                segment: row.dataset.segment,
                gstr1Section: row.dataset.gstr1Section,
                reasonRemark: row.dataset.reasonRemark,
                health: row.dataset.health
            });
            return;
        }
        var delBtn = event.target.closest('[data-delete]');
        if (delBtn) {
            var r = delBtn.closest('tr');
            window.ReconUI.confirm(
                'Delete rule "' + r.dataset.name + '"? Existing records keep their current verdict until rules are re-run.',
                { title: 'Delete reason rule?', confirmLabel: 'Delete rule' }
            ).then(function (confirmed) {
                if (!confirmed) { return; }
                fetch('/reconciliation/api/reason-rule/' + r.dataset.id + '/delete/', {
                    method: 'POST', credentials: 'same-origin',
                    headers: { 'X-CSRFToken': csrf() }
                }).then(function (resp) { return resp.json(); }).then(function (data) {
                    if (data.ok === false) { throw new Error(data.error); }
                    toast(data.message);
                    setTimeout(function () { window.location.reload(); }, 500);
                }).catch(function (err) { toast(err.message || 'Could not delete.', 'bad'); });
            });
        }
    });

    var addButton = $('rcRrAdd');
    if (addButton) {
        addButton.addEventListener('click', function () {
            open({ title: 'Add reason rule', segment: 'GST', isActive: true,
                   priority: 100, health: 'ok', isCreditNote: 'any' });
        });
    }

    $('rrSave').addEventListener('click', function () {
        var url = editing
            ? '/reconciliation/api/reason-rule/' + editing + '/'
            : '/reconciliation/api/reason-rule/new/';

        var cnValue = $('rrIsCreditNote').value;
        var payload = {
            name: $('rrName').value,
            priority: $('rrPriority').value,
            is_active: $('rrActive').checked,
            billing_type_code: $('rrBillingTypeCode').value,
            document_type: $('rrDocumentType').value,
            presence_mask: $('rrPresenceMask').value,
            gstr1_section_in: $('rrGstr1SectionIn').value,
            gst_txn_type: $('rrGstTxnType').value,
            is_credit_note: cnValue === 'any' ? null : cnValue === '1',
            gst_value_sign: $('rrGstValueSign').value,
            condition_expr: buildConditionExpr(),
            segment: $('rrSegment').value,
            gstr1_section: $('rrGstr1Section').value,
            reason_remark: $('rrReasonRemark').value,
            health: $('rrHealth').value
        };

        fetch(url, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
            body: JSON.stringify(payload)
        }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.ok === false) { throw new Error(data.error); }
            toast(data.message);
            close();
            setTimeout(function () { window.location.reload(); }, 700);
        }).catch(function (err) { toast(err.message || 'Could not save.', 'bad'); });
    });
}());
