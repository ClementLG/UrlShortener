'use strict';

(() => {
    const STORAGE_KEY = 'theme_preference';
    const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)');

    function getStoredTheme() {
        try {
            const saved = localStorage.getItem(STORAGE_KEY);
            return saved === 'light' || saved === 'dark' ? saved : null;
        } catch {
            return null;
        }
    }

    function resolveTheme() {
        return getStoredTheme() || (mediaQuery.matches ? 'dark' : 'light');
    }

    function applyTheme(theme) {
        document.documentElement.setAttribute('data-bs-theme', theme);
        const metaTheme = document.querySelector('meta[name="theme-color"]');
        if (metaTheme) {
            metaTheme.setAttribute('content', theme === 'dark' ? '#0b1120' : '#f8fafc');
        }
        const btn = document.getElementById('theme-toggle');
        if (btn) {
            const isDark = theme === 'dark';
            const isFr = (document.documentElement.getAttribute('lang') || 'en').toLowerCase() === 'fr';
            const label = isFr
                ? (isDark ? 'Passer en mode clair' : 'Passer en mode sombre')
                : (isDark ? 'Switch to light mode' : 'Switch to dark mode');
            btn.setAttribute('aria-pressed', String(isDark));
            btn.setAttribute('aria-label', label);
            btn.setAttribute('title', label);
        }
    }

    // Apply immediately before first paint to prevent FOUC
    applyTheme(resolveTheme());

    document.addEventListener('DOMContentLoaded', () => {
        applyTheme(resolveTheme());

        const btn = document.getElementById('theme-toggle');
        if (btn) {
            btn.addEventListener('click', () => {
                const current = document.documentElement.getAttribute('data-bs-theme') || 'light';
                const next = current === 'dark' ? 'light' : 'dark';
                try {
                    localStorage.setItem(STORAGE_KEY, next);
                } catch {
                    // Ignore storage errors
                }
                applyTheme(next);
            });
        }

        const onSystemChange = (event) => {
            if (!getStoredTheme()) {
                applyTheme(event.matches ? 'dark' : 'light');
            }
        };
        if (typeof mediaQuery.addEventListener === 'function') {
            mediaQuery.addEventListener('change', onSystemChange);
        }
    });
})();
