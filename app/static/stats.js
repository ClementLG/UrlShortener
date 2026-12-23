'use strict';

document.addEventListener('DOMContentLoaded', () => {
    const isFr = (document.documentElement.getAttribute('lang') || 'en').toLowerCase() === 'fr';
    const copiedLabel = isFr ? 'Copié !' : 'Copied!';
    const failedLabel = isFr ? 'Échec' : 'Failed';

    const timeEl = document.getElementById('expiration-time');
    if (timeEl) {
        const dt = new Date(timeEl.getAttribute('datetime'));
        if (!Number.isNaN(dt.getTime())) {
            timeEl.textContent = dt.toLocaleString();
        }
    }

    const copyBtn = document.getElementById('copy-short-url');
    const shortLink = document.getElementById('short-url-link');
    if (copyBtn && shortLink) {
        copyBtn.dataset.origText = copyBtn.textContent;
        copyBtn.addEventListener('click', async () => {
            const originalText = copyBtn.dataset.origText;
            clearTimeout(copyBtn._resetTimer);
            try {
                if (navigator.clipboard && window.isSecureContext) {
                    await navigator.clipboard.writeText(shortLink.href);
                } else {
                    const ta = document.createElement('textarea');
                    ta.value = shortLink.href;
                    ta.className = 'visually-hidden';
                    document.body.appendChild(ta);
                    ta.select();
                    document.execCommand('copy');
                    ta.remove();
                }
                copyBtn.textContent = copiedLabel;
                copyBtn.classList.add('btn-success');
                copyBtn.classList.remove('btn-soft');
            } catch {
                copyBtn.textContent = failedLabel;
            }
            copyBtn._resetTimer = setTimeout(() => {
                copyBtn.textContent = originalText;
                copyBtn.classList.remove('btn-success');
                copyBtn.classList.add('btn-soft');
            }, 1500);
        });
    }

    const shareBtn = document.getElementById('share-short-url');
    if (shareBtn && shortLink && typeof navigator.share === 'function') {
        shareBtn.classList.remove('d-none');
        shareBtn.addEventListener('click', async () => {
            try {
                await navigator.share({ title: document.title, url: shortLink.href });
            } catch {
                // Ignore user cancel
            }
        });
    }

    const qrBtn = document.getElementById('qr-short-url');
    if (qrBtn && shortLink) {
        qrBtn.addEventListener('click', () => {
            if (typeof window.openQrModal === 'function') {
                window.openQrModal(shortLink.href, qrBtn.dataset.shortCode || 'link');
            }
        });
    }
});
