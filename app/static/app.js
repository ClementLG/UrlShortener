'use strict';

const HISTORY_KEY = 'url_history';
const MAX_HISTORY = 10;

const I18N = {
    en: {
        errorPrefix: 'Error: ',
        enterUrl: 'Please enter a URL to shorten.',
        invalidServerUrl: 'Received an invalid short URL from the server.',
        readyLabel: 'Your short link is ready',
        previewNote: 'Note: visitors will see a destination preview page before being redirected.',
        burnNote: 'Burn after reading: this link will self-destruct after 1 visit.',
        protectedNote: 'Password protected: visitors must enter the password to unlock.',
        copy: 'Copy',
        copied: 'Copied!',
        share: 'Share',
        failed: 'Failed',
        stats: 'Stats',
        qr: 'QR',
        revoke: 'Delete',
        revoked: 'Link revoked and deleted.',
        revokeFailed: 'Could not revoke this link.',
        deleteTokenLabel: 'Revocation token (shown once)',
        pasted: 'Pasted!',
        recentLinks: 'Recent links',
        noRecent: 'No recent links yet.',
        clearHistory: 'Clear history',
        shortening: 'Shortening...',
        shortenBtn: 'Shorten URL',
        networkError: 'Network error. Please check your connection and try again.',
        requestFailed: 'Request failed',
        loadingLists: 'Loading protection status...',
        listsError: 'Could not load protection list status.',
        protOn: 'Protection: ON',
        protOff: 'Protection: OFF',
        mode: 'Mode',
        autoUpdateEvery: 'Auto-update: every',
        autoUpdateManual: 'Auto-update: manual',
        noLists: 'No external lists configured (built-in heuristics and sensitive TLD rules remain active).',
        colList: 'List',
        colType: 'Type',
        colDomains: 'Entries',
        colUpdated: 'Last updated',
        colStatus: 'Status',
        notUpdated: 'Not yet updated',
        catSensitive: 'Sensitive',
        catBlock: 'Block',
        catAllow: 'Allow',
        catBannedWords: 'Banned words',
        stOk: 'Active',
        stFallback: 'Fallback',
        stPending: 'Pending',
        stError: 'Error',
    },
    fr: {
        errorPrefix: 'Erreur : ',
        enterUrl: 'Veuillez saisir une URL à raccourcir.',
        invalidServerUrl: 'URL raccourcie invalide reçue du serveur.',
        readyLabel: 'Votre lien court est prêt',
        previewNote: 'Note : les visiteurs verront une page d\u2019aperçu avant la redirection.',
        burnNote: 'Usage unique : ce lien s\u2019auto-détruira après 1 visite.',
        protectedNote: 'Protégé par mot de passe : les visiteurs devront saisir le mot de passe.',
        copy: 'Copier',
        copied: 'Copié !',
        share: 'Partager',
        failed: 'Échec',
        stats: 'Stats',
        qr: 'QR',
        revoke: 'Supprimer',
        revoked: 'Lien révoqué et supprimé.',
        revokeFailed: 'Impossible de supprimer ce lien.',
        deleteTokenLabel: 'Jeton de révocation (affiché une seule fois)',
        pasted: 'Collé !',
        recentLinks: 'Liens récents',
        noRecent: 'Aucun lien récent pour le moment.',
        clearHistory: 'Effacer l\u2019historique',
        shortening: 'Raccourcissement...',
        shortenBtn: 'Raccourcir',
        networkError: 'Erreur réseau. Vérifiez votre connexion et réessayez.',
        requestFailed: 'Échec de la requête',
        loadingLists: 'Chargement du statut de protection...',
        listsError: 'Impossible de charger le statut des listes.',
        protOn: 'Protection : ACTIVE',
        protOff: 'Protection : INACTIVE',
        mode: 'Mode',
        autoUpdateEvery: 'MAJ auto : toutes les',
        autoUpdateManual: 'MAJ auto : manuelle',
        noLists: 'Aucune liste externe configurée (les heuristiques intégrées et suffixes sensibles restent actifs).',
        colList: 'Liste',
        colType: 'Type',
        colDomains: 'Entrées',
        colUpdated: 'Dernière MAJ',
        colStatus: 'Statut',
        notUpdated: 'Pas encore mise à jour',
        catSensitive: 'Sensible',
        catBlock: 'Blocage',
        catAllow: 'Autorisé',
        catBannedWords: 'Mots bannis',
        stOk: 'Active',
        stFallback: 'Repli',
        stPending: 'En attente',
        stError: 'Erreur',
    },
};

function t(key) {
    const lang = (document.documentElement.getAttribute('lang') || 'en').toLowerCase() === 'fr' ? 'fr' : 'en';
    return (I18N[lang] && I18N[lang][key]) || I18N.en[key] || key;
}

function canNativeShare() {
    return typeof navigator.share === 'function';
}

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

function setHistory(items) {
    try {
        localStorage.setItem(HISTORY_KEY, JSON.stringify(items));
    } catch {
        // Ignore storage quota errors
    }
}

function saveUrlToHistory(longUrl, shortUrl, shortCode, deleteToken) {
    if (!isSafeHttpUrl(shortUrl)) {
        return;
    }
    const history = getHistory().filter((item) => item && item.short_url !== shortUrl);
    history.unshift({
        long_url: longUrl,
        short_url: shortUrl,
        short_code: shortCode,
        delete_token: deleteToken || null,
    });
    if (history.length > MAX_HISTORY) {
        history.length = MAX_HISTORY;
    }
    setHistory(history);
}

function removeUrlFromHistory(shortCode) {
    const remaining = getHistory().filter((item) => item && item.short_code !== shortCode);
    setHistory(remaining);
    displayHistory();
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
    if (!button.dataset.origText) {
        button.dataset.origText = button.textContent;
    }
    const originalText = button.dataset.origText;
    clearTimeout(button._resetTimer);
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
        button.textContent = t('copied');
        button.classList.add('btn-success');
        button.classList.remove('btn-soft');
    } catch {
        button.textContent = t('failed');
    }
    button._resetTimer = setTimeout(() => {
        button.textContent = originalText;
        button.classList.remove('btn-success');
        button.classList.add('btn-soft');
    }, 1500);
}

async function shareUrl(url) {
    if (!canNativeShare()) {
        return;
    }
    try {
        await navigator.share({ title: document.title, url });
    } catch {
        // Ignore user cancel (AbortError)
    }
}

async function revokeShortUrl(shortCode, deleteToken, button, resultDiv) {
    if (!deleteToken) {
        return;
    }
    button.disabled = true;
    try {
        const resp = await fetch('/api/urls/' + encodeURIComponent(shortCode), {
            method: 'DELETE',
            headers: { 'X-Delete-Token': deleteToken },
        });
        if (resp.ok || resp.status === 404) {
            removeUrlFromHistory(shortCode);
            if (resultDiv && resultDiv.dataset.shortCode === shortCode) {
                delete resultDiv.dataset.shortCode;
                resultDiv.replaceChildren();
                const box = document.createElement('div');
                box.className = 'result-box small text-muted';
                box.textContent = t('revoked');
                resultDiv.appendChild(box);
            }
        } else {
            button.disabled = false;
            if (resultDiv) {
                renderError(resultDiv, t('revokeFailed'));
            }
        }
    } catch {
        button.disabled = false;
        if (resultDiv) {
            renderError(resultDiv, t('networkError'));
        }
    }
}

function renderError(container, message) {
    delete container.dataset.shortCode;
    container.replaceChildren();
    const box = document.createElement('div');
    box.className = 'result-box result-box-error small';
    box.setAttribute('role', 'alert');

    const strong = document.createElement('strong');
    strong.textContent = t('errorPrefix');
    box.appendChild(strong);
    box.appendChild(document.createTextNode(message));
    container.appendChild(box);
}

function renderSuccess(container, data) {
    container.replaceChildren();
    const shortUrl = data.short_url;
    const shortCode = data.short_code || shortUrl.split('/').pop();
    if (!isSafeHttpUrl(shortUrl)) {
        renderError(container, t('invalidServerUrl'));
        return;
    }
    container.dataset.shortCode = shortCode;

    const box = document.createElement('div');
    box.className = 'result-box result-box-success';
    box.setAttribute('role', 'status');

    const row = document.createElement('div');
    row.className = 'd-flex justify-content-between align-items-center flex-wrap gap-2';

    const infoDiv = document.createElement('div');
    infoDiv.className = 'min-w-0';

    const label = document.createElement('div');
    label.className = 'small text-muted mb-1';
    label.textContent = t('readyLabel');
    infoDiv.appendChild(label);

    const link = document.createElement('a');
    link.href = shortUrl;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.className = 'fw-semibold long-url text-decoration-none';
    link.textContent = shortUrl;
    infoDiv.appendChild(link);

    const actionsDiv = document.createElement('div');
    actionsDiv.className = 'd-flex flex-wrap gap-1';

    const copyBtn = document.createElement('button');
    copyBtn.type = 'button';
    copyBtn.className = 'btn btn-soft btn-sm';
    copyBtn.textContent = t('copy');
    copyBtn.addEventListener('click', () => copyToClipboard(shortUrl, copyBtn));
    actionsDiv.appendChild(copyBtn);

    if (canNativeShare()) {
        const shareBtn = document.createElement('button');
        shareBtn.type = 'button';
        shareBtn.className = 'btn btn-soft btn-sm';
        shareBtn.textContent = t('share');
        shareBtn.addEventListener('click', () => shareUrl(shortUrl));
        actionsDiv.appendChild(shareBtn);
    }

    const qrBtn = document.createElement('button');
    qrBtn.type = 'button';
    qrBtn.className = 'btn btn-soft btn-sm';
    qrBtn.textContent = t('qr');
    qrBtn.addEventListener('click', () => {
        if (typeof window.openQrModal === 'function') {
            window.openQrModal(shortUrl, shortCode);
        }
    });
    actionsDiv.appendChild(qrBtn);

    const statsLink = document.createElement('a');
    statsLink.href = '/stats/' + encodeURIComponent(shortCode);
    statsLink.className = 'btn btn-soft btn-sm';
    statsLink.textContent = t('stats');
    actionsDiv.appendChild(statsLink);

    if (data.delete_token) {
        const revokeBtn = document.createElement('button');
        revokeBtn.type = 'button';
        revokeBtn.className = 'btn btn-soft btn-sm text-danger';
        revokeBtn.textContent = t('revoke');
        revokeBtn.addEventListener('click', () => revokeShortUrl(shortCode, data.delete_token, revokeBtn, container));
        actionsDiv.appendChild(revokeBtn);
    }

    row.appendChild(infoDiv);
    row.appendChild(actionsDiv);
    box.appendChild(row);

    if (data.delete_token) {
        const tokenRow = document.createElement('div');
        tokenRow.className = 'token-row d-flex justify-content-between align-items-center flex-wrap gap-2 mt-2 pt-2 border-top';

        const tokenInfo = document.createElement('div');
        tokenInfo.className = 'min-w-0';

        const tokenLabel = document.createElement('div');
        tokenLabel.className = 'token-label text-muted';
        tokenLabel.textContent = t('deleteTokenLabel');
        tokenInfo.appendChild(tokenLabel);

        const tokenCode = document.createElement('code');
        tokenCode.className = 'token-value';
        tokenCode.textContent = data.delete_token;
        tokenInfo.appendChild(tokenCode);

        const copyTokenBtn = document.createElement('button');
        copyTokenBtn.type = 'button';
        copyTokenBtn.className = 'btn btn-soft btn-sm';
        copyTokenBtn.textContent = t('copy');
        copyTokenBtn.addEventListener('click', () => copyToClipboard(data.delete_token, copyTokenBtn));

        tokenRow.appendChild(tokenInfo);
        tokenRow.appendChild(copyTokenBtn);
        box.appendChild(tokenRow);
    }

    const notes = [];
    if (data.burn_after_read) notes.push(t('burnNote'));
    if (data.password_protected) notes.push(t('protectedNote'));
    if (data.warning_page) notes.push(t('previewNote'));

    if (notes.length > 0) {
        const noteWrap = document.createElement('div');
        noteWrap.className = 'small text-muted mt-2 pt-2 border-top d-flex flex-column gap-1';
        notes.forEach((msg) => {
            const line = document.createElement('div');
            line.textContent = msg;
            noteWrap.appendChild(line);
        });
        box.appendChild(noteWrap);
    }

    container.appendChild(box);
}

function displayHistory() {
    const historyDiv = document.getElementById('history');
    const historyBtn = document.getElementById('history-btn');
    const resultDiv = document.getElementById('result');
    if (!historyDiv || !historyBtn) {
        return;
    }

    const history = getHistory().filter(
        (item) => item && isSafeHttpUrl(item.short_url) && typeof item.long_url === 'string'
    );

    historyDiv.replaceChildren();

    if (history.length === 0) {
        historyBtn.disabled = true;
        historyBtn.textContent = t('recentLinks');
        const empty = document.createElement('p');
        empty.className = 'text-center text-muted small my-3';
        empty.textContent = t('noRecent');
        historyDiv.appendChild(empty);
        return;
    }

    historyBtn.disabled = false;
    historyBtn.textContent = `${t('recentLinks')} (${history.length})`;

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

        const qrBtn = document.createElement('button');
        qrBtn.type = 'button';
        qrBtn.className = 'btn btn-soft btn-sm';
        qrBtn.textContent = t('qr');
        qrBtn.addEventListener('click', () => {
            if (typeof window.openQrModal === 'function') {
                window.openQrModal(item.short_url, shortCode);
            }
        });
        actions.appendChild(qrBtn);

        const statsLink = document.createElement('a');
        statsLink.href = '/stats/' + encodeURIComponent(shortCode);
        statsLink.className = 'btn btn-soft btn-sm';
        statsLink.textContent = t('stats');
        actions.appendChild(statsLink);

        const copyBtn = document.createElement('button');
        copyBtn.type = 'button';
        copyBtn.className = 'btn btn-soft btn-sm';
        copyBtn.textContent = t('copy');
        copyBtn.addEventListener('click', () => copyToClipboard(item.short_url, copyBtn));
        actions.appendChild(copyBtn);

        if (item.delete_token) {
            const delBtn = document.createElement('button');
            delBtn.type = 'button';
            delBtn.className = 'btn btn-soft btn-sm text-danger';
            delBtn.title = t('revoke');
            delBtn.setAttribute('aria-label', t('revoke'));
            delBtn.textContent = '×';
            delBtn.addEventListener('click', () => revokeShortUrl(shortCode, item.delete_token, delBtn, resultDiv));
            actions.appendChild(delBtn);
        }

        li.appendChild(urlContainer);
        li.appendChild(actions);
        list.appendChild(li);
    });

    const footer = document.createElement('div');
    footer.className = 'text-end px-3 py-2 border-top';
    const clearBtn = document.createElement('button');
    clearBtn.type = 'button';
    clearBtn.className = 'app-footer-link text-danger';
    clearBtn.textContent = t('clearHistory');
    clearBtn.addEventListener('click', clearHistory);
    footer.appendChild(clearBtn);

    historyDiv.appendChild(list);
    historyDiv.appendChild(footer);
}

function formatIsoTimestamp(isoString) {
    if (!isoString) {
        return t('notUpdated');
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
    loading.textContent = t('loadingLists');
    body.appendChild(loading);

    try {
        const resp = await fetch('/api/lists');
        if (!resp.ok) {
            throw new Error(`HTTP ${resp.status}`);
        }
        const data = await resp.json();
        body.replaceChildren();

        const summary = document.createElement('div');
        summary.className = 'd-flex flex-wrap gap-2 align-items-center mb-3';
        summary.appendChild(
            data.enabled
                ? makeBadge(t('protOn'), 'text-bg-success')
                : makeBadge(t('protOff'), 'text-bg-secondary')
        );
        summary.appendChild(makeBadge(`${t('mode')}: ${data.mode}`, 'bg-body-secondary text-body border'));
        if (data.auto_update) {
            summary.appendChild(makeBadge(`${t('autoUpdateEvery')} ${data.refresh_hours}h`, 'bg-body-secondary text-body border'));
        } else {
            summary.appendChild(makeBadge(t('autoUpdateManual'), 'bg-body-secondary text-body border'));
        }
        body.appendChild(summary);

        const lists = Array.isArray(data.lists) ? data.lists : [];
        if (lists.length === 0) {
            const empty = document.createElement('p');
            empty.className = 'text-muted small mb-0';
            empty.textContent = t('noLists');
            body.appendChild(empty);
            return;
        }

        const tableWrap = document.createElement('div');
        tableWrap.className = 'table-responsive';

        const table = document.createElement('table');
        table.className = 'table table-sm align-middle mb-0';

        const thead = document.createElement('thead');
        const headRow = document.createElement('tr');
        [t('colList'), t('colType'), t('colDomains'), t('colUpdated'), t('colStatus')].forEach((label) => {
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
            sensitive: [t('catSensitive'), 'text-bg-warning'],
            block: [t('catBlock'), 'text-bg-danger'],
            allow: [t('catAllow'), 'text-bg-info'],
            banned_words: [t('catBannedWords'), 'text-bg-secondary'],
        };
        const statusBadges = {
            ok: [t('stOk'), 'text-bg-success'],
            fallback: [t('stFallback'), 'text-bg-warning'],
            pending: [t('stPending'), 'text-bg-secondary'],
            error: [t('stError'), 'text-bg-danger'],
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
        err.textContent = t('listsError');
        body.appendChild(err);
    }
}

document.addEventListener('DOMContentLoaded', () => {
    displayHistory();

    const kbdPasteMod = document.getElementById('kbd-paste-mod');
    if (kbdPasteMod && /Mac|iPhone|iPad|iPod/i.test(navigator.userAgent || '')) {
        kbdPasteMod.textContent = '⌘';
    }

    const listsModal = document.getElementById('lists-modal');
    if (listsModal) {
        listsModal.addEventListener('show.bs.modal', loadProtectionLists);
    }

    const urlInput = document.getElementById('long_url');
    const pasteBtn = document.getElementById('paste-url-btn');
    if (pasteBtn && urlInput) {
        if (!navigator.clipboard || typeof navigator.clipboard.readText !== 'function') {
            pasteBtn.classList.add('d-none');
            urlInput.classList.remove('url-input-with-btn');
        } else {
            pasteBtn.dataset.origText = pasteBtn.textContent;
            pasteBtn.addEventListener('click', async () => {
                const orig = pasteBtn.dataset.origText;
                clearTimeout(pasteBtn._resetTimer);
                try {
                    const clip = (await navigator.clipboard.readText()).trim();
                    if (clip) {
                        urlInput.value = clip;
                        urlInput.focus();
                        pasteBtn.textContent = t('pasted');
                        pasteBtn._resetTimer = setTimeout(() => { pasteBtn.textContent = orig; }, 1200);
                    }
                } catch {
                    urlInput.focus();
                }
            });
        }
    }

    // Global paste shortcut: pasting anywhere outside an input or open modal fills the URL field
    document.addEventListener('paste', (e) => {
        if (!urlInput || document.querySelector('.modal.show')) return;
        const active = document.activeElement;
        if (active && (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA' || active.isContentEditable)) {
            return;
        }
        const text = (e.clipboardData && e.clipboardData.getData('text')) || '';
        if (text.trim()) {
            e.preventDefault();
            urlInput.value = text.trim();
            urlInput.focus();
        }
    });

    const customSlugInput = document.getElementById('custom_slug');
    const longUrlToggle = document.getElementById('long_url_option');
    if (customSlugInput && longUrlToggle) {
        longUrlToggle.addEventListener('change', () => {
            customSlugInput.disabled = longUrlToggle.checked;
            if (longUrlToggle.checked) {
                customSlugInput.value = '';
            }
        });
    }

    const burnToggle = document.getElementById('burn_after_read');
    const usesLimitInput = document.getElementById('uses_limit');
    if (burnToggle && usesLimitInput) {
        burnToggle.addEventListener('change', () => {
            if (burnToggle.checked) {
                usesLimitInput.value = '1';
                usesLimitInput.disabled = true;
            } else {
                usesLimitInput.disabled = false;
                if (usesLimitInput.value === '1') {
                    usesLimitInput.value = '';
                }
            }
        });
    }

    const form = document.getElementById('shorten-form');
    if (!form) {
        return;
    }

    // Enter shortcut: submit from any form control (including select/switches) or page body when a URL is present
    document.addEventListener('keydown', (e) => {
        if (e.key !== 'Enter' || e.isComposing || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) {
            return;
        }
        if (document.querySelector('.modal.show')) {
            return;
        }
        const active = document.activeElement;
        if (active && (active.tagName === 'BUTTON' || active.tagName === 'A' || active.tagName === 'TEXTAREA')) {
            return;
        }
        const insideForm = active && form.contains(active);
        const hasUrl = Boolean(urlInput && urlInput.value.trim());
        if (!insideForm && !hasUrl) {
            return;
        }
        const submitBtn = form.querySelector('button[type="submit"]');
        if (submitBtn && submitBtn.disabled) {
            return;
        }
        e.preventDefault();
        if (typeof form.requestSubmit === 'function') {
            form.requestSubmit();
        } else {
            form.dispatchEvent(new Event('submit', { cancelable: true }));
        }
    });

    form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const longUrl = urlInput ? urlInput.value.trim() : '';
        const duration = document.getElementById('duration').value;
        const usesLimit = usesLimitInput && !usesLimitInput.disabled ? usesLimitInput.value : '';
        const longUrlOption = longUrlToggle ? longUrlToggle.checked : false;
        const customSlug = customSlugInput ? customSlugInput.value.trim() : '';
        const passwordInput = document.getElementById('password');
        const password = passwordInput ? passwordInput.value : '';
        const burnAfterRead = burnToggle ? burnToggle.checked : false;
        const stripTrackingEl = document.getElementById('strip_tracking');
        const stripTracking = stripTrackingEl ? stripTrackingEl.checked : false;
        const resultDiv = document.getElementById('result');
        const submitButton = form.querySelector('button[type="submit"]');

        if (!longUrl) {
            renderError(resultDiv, t('enterUrl'));
            return;
        }

        submitButton.disabled = true;
        submitButton.replaceChildren();
        const spinner = document.createElement('span');
        spinner.className = 'spinner-border spinner-border-sm me-2';
        spinner.setAttribute('role', 'status');
        spinner.setAttribute('aria-hidden', 'true');
        submitButton.appendChild(spinner);
        submitButton.appendChild(document.createTextNode(t('shortening')));

        const bodyPayload = {
            long_url: longUrl,
            duration: duration,
            uses_limit: usesLimit ? parseInt(usesLimit, 10) : null,
            long_url_option: longUrlOption,
            burn_after_read: burnAfterRead,
            strip_tracking: stripTracking,
        };
        if (customSlug) {
            bodyPayload.custom_slug = customSlug;
        }
        if (password) {
            bodyPayload.password = password;
        }

        try {
            const response = await fetch('/api/urls', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(bodyPayload),
            });

            const contentType = response.headers.get('content-type') || '';
            const data = contentType.includes('application/json') ? await response.json() : {};

            if (response.ok) {
                const shortCode = data.short_code || data.short_url.split('/').pop();
                renderSuccess(resultDiv, data);
                saveUrlToHistory(data.long_url || longUrl, data.short_url, shortCode, data.delete_token);
                displayHistory();
                if (passwordInput) {
                    passwordInput.value = '';
                }
                if (customSlugInput) {
                    customSlugInput.value = '';
                }
            } else {
                renderError(resultDiv, data.error || `${t('requestFailed')} (${response.status}).`);
            }
        } catch {
            renderError(resultDiv, t('networkError'));
        } finally {
            submitButton.disabled = false;
            submitButton.textContent = t('shortenBtn');
        }
    });
});
