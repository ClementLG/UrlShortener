'use strict';

const HISTORY_KEY = 'url_history';
const MAX_HISTORY = 10;

function isSafeHttpUrl(value) {
    if (typeof value !== 'string') {
        return false;
    }
    try {
        const parsed = new URL(value);
        return parsed.protocol === 'http:' || parsed.protocol === 'https:';
    } catch {
        return false;
    }
}

function getHistory() {
    try {
        const raw = localStorage.getItem(HISTORY_KEY);
        const parsed = JSON.parse(raw);
        return Array.isArray(parsed) ? parsed : [];
    } catch {
        return [];
    }
}

function saveUrlToHistory(longUrl, shortUrl, shortCode) {
    if (!isSafeHttpUrl(shortUrl)) {
        return;
    }
    const history = getHistory().filter((item) => item && item.short_url !== shortUrl);
    history.unshift({ long_url: longUrl, short_url: shortUrl, short_code: shortCode });
    if (history.length > MAX_HISTORY) {
        history.length = MAX_HISTORY;
    }
    try {
        localStorage.setItem(HISTORY_KEY, JSON.stringify(history));
    } catch {
        // Ignore storage quota errors
    }
}

function clearHistory() {
    try {
        localStorage.removeItem(HISTORY_KEY);
    } catch {
        // Ignore storage errors
    }
    displayHistory();
}

async function copyToClipboard(text, button) {
    const originalText = button.textContent;
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(text);
        } else {
            const ta = document.createElement('textarea');
            ta.value = text;
            ta.className = 'visually-hidden';
            document.body.appendChild(ta);
            ta.select();
            document.execCommand('copy');
            ta.remove();
        }
        button.textContent = 'Copied!';
        button.classList.add('btn-success');
        button.classList.remove('btn-soft');
    } catch {
        button.textContent = 'Failed';
    }
    setTimeout(() => {
        button.textContent = originalText;
        button.classList.remove('btn-success');
        button.classList.add('btn-soft');
    }, 1500);
}

function renderError(container, message) {
    container.replaceChildren();
    const box = document.createElement('div');
    box.className = 'result-box result-box-error small';
    box.setAttribute('role', 'alert');

    const strong = document.createElement('strong');
    strong.textContent = 'Error: ';
    box.appendChild(strong);
    box.appendChild(document.createTextNode(message));
    container.appendChild(box);
}

function renderSuccess(container, shortUrl, shortCode, warningPage) {
    container.replaceChildren();
    if (!isSafeHttpUrl(shortUrl)) {
        renderError(container, 'Received an invalid short URL from the server.');
        return;
    }

    const box = document.createElement('div');
    box.className = 'result-box result-box-success';
    box.setAttribute('role', 'status');

    const row = document.createElement('div');
    row.className = 'd-flex justify-content-between align-items-center flex-wrap gap-2';

    const infoDiv = document.createElement('div');
    infoDiv.className = 'min-w-0';

    const label = document.createElement('div');
    label.className = 'small text-muted mb-1';
    label.textContent = 'Your short link is ready';
    infoDiv.appendChild(label);

    const link = document.createElement('a');
    link.href = shortUrl;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.className = 'fw-semibold long-url text-decoration-none';
    link.textContent = shortUrl;
    infoDiv.appendChild(link);

    const actionsDiv = document.createElement('div');
    actionsDiv.className = 'd-flex gap-2';

    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'btn btn-soft btn-sm';
    copyBtn.textContent = 'Copy';
    copyBtn.addEventListener('click', () => copyToClipboard(shortUrl, copyBtn));

    const statsLink = document.createElement('a');
    statsLink.href = '/stats/' + encodeURIComponent(shortCode);
    statsLink.className = 'btn btn-soft btn-sm';
    statsLink.textContent = 'Stats';

    actionsDiv.appendChild(copyBtn);
    actionsDiv.appendChild(statsLink);

    row.appendChild(infoDiv);
    row.appendChild(actionsDiv);
    box.appendChild(row);

    if (warningPage) {
        const note = document.createElement('div');
        note.className = 'small text-muted mt-2 pt-2 border-top';
        note.textContent = 'Note: visitors will see a destination preview page before being redirected.';
        box.appendChild(note);
    }

    container.appendChild(box);
}

function displayHistory() {
    const historyDiv = document.getElementById('history');
    const historyBtn = document.getElementById('history-btn');
    if (!historyDiv || !historyBtn) {
        return;
    }

    const history = getHistory().filter(
        (item) => item && isSafeHttpUrl(item.short_url) && typeof item.long_url === 'string'
    );

    historyDiv.replaceChildren();

    if (history.length === 0) {
        historyBtn.disabled = true;
        historyBtn.textContent = 'Recent links';
        const empty = document.createElement('p');
        empty.className = 'text-center text-muted small my-3';
        empty.textContent = 'No recent links yet.';
        historyDiv.appendChild(empty);
        return;
    }

    historyBtn.disabled = false;
    historyBtn.textContent = `Recent links (${history.length})`;

    const list = document.createElement('ul');
    list.className = 'list-group list-group-flush history-list';

    history.forEach((item) => {
        const shortCode = item.short_code || item.short_url.split('/').pop();

        const li = document.createElement('li');
        li.className = 'list-group-item d-flex justify-content-between align-items-center gap-2';

        const urlContainer = document.createElement('div');
        urlContainer.className = 'long-url-container';

        const link = document.createElement('a');
        link.href = item.short_url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.title = item.long_url;
        link.textContent = item.long_url;
        urlContainer.appendChild(link);

        const actions = document.createElement('div');
        actions.className = 'text-nowrap d-flex gap-1';

        const statsLink = document.createElement('a');
        statsLink.href = '/stats/' + encodeURIComponent(shortCode);
        statsLink.className = 'btn btn-soft btn-sm';
        statsLink.textContent = 'Stats';

        const copyBtn = document.createElement('button');
        copyBtn.type = 'button';
        copyBtn.className = 'btn btn-soft btn-sm';
        copyBtn.textContent = 'Copy';
        copyBtn.addEventListener('click', () => copyToClipboard(item.short_url, copyBtn));

        actions.appendChild(statsLink);
        actions.appendChild(copyBtn);

        li.appendChild(urlContainer);
        li.appendChild(actions);
        list.appendChild(li);
    });

    const footer = document.createElement('div');
    footer.className = 'text-end px-3 py-2 border-top';
    const clearBtn = document.createElement('button');
    clearBtn.type = 'button';
    clearBtn.className = 'app-footer-link text-danger';
    clearBtn.textContent = 'Clear history';
    clearBtn.addEventListener('click', clearHistory);
    footer.appendChild(clearBtn);

    historyDiv.appendChild(list);
    historyDiv.appendChild(footer);
}

function formatIsoTimestamp(isoString) {
    if (!isoString) {
        return 'Not yet updated';
    }
    const dt = new Date(isoString);
    return Number.isNaN(dt.getTime()) ? isoString : dt.toLocaleString();
}

function makeBadge(text, className) {
    const span = document.createElement('span');
    span.className = 'badge ' + className;
    span.textContent = text;
    return span;
}

async function loadProtectionLists() {
    const body = document.getElementById('lists-modal-body');
    if (!body) {
        return;
    }

    body.replaceChildren();
    const loading = document.createElement('p');
    loading.className = 'text-muted text-center my-3';
    loading.textContent = 'Loading protection status...';
    body.appendChild(loading);

    try {
        const resp = await fetch('/api/lists');
        if (!resp.ok) {
            throw new Error(`HTTP ${resp.status}`);
        }
        const data = await resp.json();
        body.replaceChildren();

        // Summary header
        const summary = document.createElement('div');
        summary.className = 'd-flex flex-wrap gap-2 align-items-center mb-3';
        summary.appendChild(
            data.enabled
                ? makeBadge('Protection: ON', 'text-bg-success')
                : makeBadge('Protection: OFF', 'text-bg-secondary')
        );
        summary.appendChild(makeBadge(`Mode: ${data.mode}`, 'bg-body-secondary text-body border'));
        if (data.auto_update) {
            summary.appendChild(makeBadge(`Auto-update: every ${data.refresh_hours}h`, 'bg-body-secondary text-body border'));
        } else {
            summary.appendChild(makeBadge('Auto-update: manual', 'bg-body-secondary text-body border'));
        }
        body.appendChild(summary);

        const lists = Array.isArray(data.lists) ? data.lists : [];
        if (lists.length === 0) {
            const empty = document.createElement('p');
            empty.className = 'text-muted small mb-0';
            empty.textContent = 'No external lists configured (built-in heuristics and sensitive TLD rules remain active).';
            body.appendChild(empty);
            return;
        }

        const tableWrap = document.createElement('div');
        tableWrap.className = 'table-responsive';

        const table = document.createElement('table');
        table.className = 'table table-sm align-middle mb-0';

        const thead = document.createElement('thead');
        const headRow = document.createElement('tr');
        ['List', 'Type', 'Domains', 'Last updated', 'Status'].forEach((label) => {
            const th = document.createElement('th');
            th.scope = 'col';
            th.className = 'small text-muted fw-semibold';
            th.textContent = label;
            headRow.appendChild(th);
        });
        thead.appendChild(headRow);
        table.appendChild(thead);

        const tbody = document.createElement('tbody');
        const categoryBadges = {
            sensitive: ['Sensitive', 'text-bg-warning'],
            block: ['Block', 'text-bg-danger'],
            allow: ['Allow', 'text-bg-info'],
        };
        const statusBadges = {
            ok: ['Active', 'text-bg-success'],
            fallback: ['Fallback', 'text-bg-warning'],
            pending: ['Pending', 'text-bg-secondary'],
            error: ['Error', 'text-bg-danger'],
        };

        lists.forEach((item) => {
            const tr = document.createElement('tr');

            const tdName = document.createElement('td');
            tdName.className = 'fw-medium small';
            tdName.textContent = item.name;
            tr.appendChild(tdName);

            const tdCat = document.createElement('td');
            const [catLabel, catCls] = categoryBadges[item.category] || [item.category, 'text-bg-secondary'];
            tdCat.appendChild(makeBadge(catLabel, catCls));
            tr.appendChild(tdCat);

            const tdCount = document.createElement('td');
            tdCount.className = 'small text-nowrap tabular-nums';
            tdCount.textContent = Number(item.domain_count || 0).toLocaleString();
            tr.appendChild(tdCount);

            const tdDate = document.createElement('td');
            tdDate.className = 'small text-muted text-nowrap tabular-nums';
            tdDate.textContent = formatIsoTimestamp(item.last_updated);
            tr.appendChild(tdDate);

            const tdStatus = document.createElement('td');
            const [stLabel, stCls] = statusBadges[item.status] || [item.status, 'text-bg-secondary'];
            tdStatus.appendChild(makeBadge(stLabel, stCls));
            tr.appendChild(tdStatus);

            tbody.appendChild(tr);
        });

        table.appendChild(tbody);
        tableWrap.appendChild(table);
        body.appendChild(tableWrap);
    } catch {
        body.replaceChildren();
        const err = document.createElement('div');
        err.className = 'result-box result-box-error small';
        err.textContent = 'Could not load protection list status.';
        body.appendChild(err);
    }
}

document.addEventListener('DOMContentLoaded', () => {
    displayHistory();

    const listsModal = document.getElementById('lists-modal');
    if (listsModal) {
        listsModal.addEventListener('show.bs.modal', loadProtectionLists);
    }

    const form = document.getElementById('shorten-form');
    if (!form) {
        return;
    }

    form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const longUrl = document.getElementById('long_url').value.trim();
        const duration = document.getElementById('duration').value;
        const usesLimit = document.getElementById('uses_limit').value;
        const longUrlOption = document.getElementById('long_url_option').checked;
        const resultDiv = document.getElementById('result');
        const submitButton = form.querySelector('button[type="submit"]');

        if (!longUrl) {
            renderError(resultDiv, 'Please enter a URL to shorten.');
            return;
        }

        submitButton.disabled = true;
        submitButton.replaceChildren();
        const spinner = document.createElement('span');
        spinner.className = 'spinner-border spinner-border-sm me-2';
        spinner.setAttribute('role', 'status');
        spinner.setAttribute('aria-hidden', 'true');
        submitButton.appendChild(spinner);
        submitButton.appendChild(document.createTextNode('Shortening...'));

        try {
            const response = await fetch('/api/urls', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    long_url: longUrl,
                    duration: duration,
                    uses_limit: usesLimit ? parseInt(usesLimit, 10) : null,
                    long_url_option: longUrlOption,
                }),
            });

            const contentType = response.headers.get('content-type') || '';
            const data = contentType.includes('application/json') ? await response.json() : {};

            if (response.ok) {
                const shortCode = data.short_code || data.short_url.split('/').pop();
                renderSuccess(resultDiv, data.short_url, shortCode, Boolean(data.warning_page));
                saveUrlToHistory(data.long_url || longUrl, data.short_url, shortCode);
                displayHistory();
            } else {
                renderError(resultDiv, data.error || `Request failed (${response.status}).`);
            }
        } catch {
            renderError(resultDiv, 'Network error. Please check your connection and try again.');
        } finally {
            submitButton.disabled = false;
            submitButton.textContent = 'Shorten URL';
        }
    });
});
