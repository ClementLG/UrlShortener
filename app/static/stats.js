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
            try {
                await navigator.clipboard.writeText(shortLink.href);
                copyBtn.textContent = 'Copied!';
                setTimeout(() => {
                    copyBtn.textContent = 'Copy';
                }, 1500);
            } catch {
                copyBtn.textContent = 'Failed';
            }
        });
    }
});
