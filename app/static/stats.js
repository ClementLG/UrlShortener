'use strict';

document.addEventListener('DOMContentLoaded', () => {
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
        copyBtn.addEventListener('click', async () => {
            const originalText = copyBtn.textContent;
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
                copyBtn.textContent = 'Copied!';
                copyBtn.classList.add('btn-success');
                copyBtn.classList.remove('btn-soft');
            } catch {
                copyBtn.textContent = 'Failed';
            }
            setTimeout(() => {
                copyBtn.textContent = originalText;
                copyBtn.classList.remove('btn-success');
                copyBtn.classList.add('btn-soft');
            }, 1500);
        });
    }
});
