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
        button.classList.remove('btn-light');
    } catch {
        button.textContent = 'Failed';
    }
    setTimeout(() => {
        button.textContent = originalText;
        button.classList.remove('btn-success');
        button.classList.add('btn-light');
    }, 1500);
}

function renderError(container, message) {
    container.replaceChildren();
    const alert = document.createElement('div');
    alert.className = 'alert alert-danger';
    alert.setAttribute('role', 'alert');

    const strong = document.createElement('strong');
    strong.textContent = 'Error: ';
    alert.appendChild(strong);
    alert.appendChild(document.createTextNode(message));
    container.appendChild(alert);
}

function renderSuccess(container, shortUrl, shortCode) {
    container.replaceChildren();
    if (!isSafeHttpUrl(shortUrl)) {
        renderError(container, 'Received an invalid short URL from the server.');
        return;
    }

    const alert = document.createElement('div');
    alert.className = 'alert alert-success';
    alert.setAttribute('role', 'alert');

    const infoDiv = document.createElement('div');
    const strong = document.createElement('strong');
    strong.textContent = 'Success! ';
    infoDiv.appendChild(strong);
    infoDiv.appendChild(document.createTextNode('Your short URL is ready: '));

    const link = document.createElement('a');
    link.href = shortUrl;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.className = 'alert-link long-url';
    link.textContent = shortUrl;
    infoDiv.appendChild(link);

    const actionsDiv = document.createElement('div');
    actionsDiv.className = 'd-flex gap-2';

    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'btn btn-sm btn-light';
    copyBtn.textContent = 'Copy';
    copyBtn.addEventListener('click', () => copyToClipboard(shortUrl, copyBtn));

    const statsLink = document.createElement('a');
    statsLink.href = '/stats/' + encodeURIComponent(shortCode);
    statsLink.className = 'btn btn-sm btn-info';
    statsLink.textContent = 'Stats';

    actionsDiv.appendChild(copyBtn);
    actionsDiv.appendChild(statsLink);

    alert.appendChild(infoDiv);
    alert.appendChild(actionsDiv);
    container.appendChild(alert);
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
        const empty = document.createElement('p');
        empty.className = 'text-center text-muted my-3';
        empty.textContent = 'No history yet.';
        historyDiv.appendChild(empty);
        return;
    }

    historyBtn.disabled = false;
    const list = document.createElement('ul');
    list.className = 'list-group list-group-flush';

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
        actions.className = 'text-nowrap d-flex gap-2';

        const statsLink = document.createElement('a');
        statsLink.href = '/stats/' + encodeURIComponent(shortCode);
        statsLink.className = 'btn btn-sm btn-info';
        statsLink.textContent = 'Stats';

        const copyBtn = document.createElement('button');
        copyBtn.type = 'button';
        copyBtn.className = 'btn btn-sm btn-light';
        copyBtn.textContent = 'Copy';
        copyBtn.addEventListener('click', () => copyToClipboard(item.short_url, copyBtn));

        actions.appendChild(statsLink);
        actions.appendChild(copyBtn);

        li.appendChild(urlContainer);
        li.appendChild(actions);
        list.appendChild(li);
    });

    const footer = document.createElement('div');
    footer.className = 'text-end p-2 border-top';
    const clearBtn = document.createElement('button');
    clearBtn.type = 'button';
    clearBtn.className = 'btn btn-link btn-sm text-danger';
    clearBtn.textContent = 'Clear history';
    clearBtn.addEventListener('click', clearHistory);
    footer.appendChild(clearBtn);

    historyDiv.appendChild(list);
    historyDiv.appendChild(footer);
}

document.addEventListener('DOMContentLoaded', () => {
    displayHistory();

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
                renderSuccess(resultDiv, data.short_url, shortCode);
                saveUrlToHistory(data.long_url || longUrl, data.short_url, shortCode);
                displayHistory();
            } else {
                renderError(resultDiv, data.error || `Request failed (${response.status}).`);
            }
        } catch {
            renderError(resultDiv, 'Network error. Please check your connection and try again.');
        } finally {
            submitButton.disabled = false;
            submitButton.textContent = 'Shorten';
        }
    });
});
