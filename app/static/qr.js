'use strict';

(() => {
    const QR_I18N = {
        en: {
            tooLong: 'This URL is too long to encode into a scannable QR code.',
            unavailable: 'QR code generator is unavailable.',
        },
        fr: {
            tooLong: 'Cette URL est trop longue pour être encodée en QR code lisible.',
            unavailable: 'Le générateur de QR code est indisponible.',
        },
    };

    function getLang() {
        const l = (document.documentElement.getAttribute('lang') || 'en').toLowerCase();
        return l === 'fr' ? 'fr' : 'en';
    }

    let currentSvgText = '';
    let currentFileBase = 'qrcode';

    function buildQrSvg(url) {
        if (typeof window.qrcode !== 'function') {
            throw new Error('unavailable');
        }
        // qrcode(0, 'M') auto-selects the smallest version that fits the payload
        const qr = window.qrcode(0, 'M');
        qr.addData(url);
        qr.make();
        return qr.createSvgTag({ cellSize: 6, margin: 4, scalable: true });
    }

    function openQrModal(url, codeLabel) {
        const modalEl = document.getElementById('qr-modal');
        const container = document.getElementById('qr-svg-container');
        const urlDisplay = document.getElementById('qr-url-text');
        const btnSvg = document.getElementById('qr-download-svg');
        const btnPng = document.getElementById('qr-download-png');
        if (!modalEl || !container) {
            return;
        }

        const texts = QR_I18N[getLang()];
        container.replaceChildren();
        currentSvgText = '';
        currentFileBase = 'qr-' + String(codeLabel || 'link').replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 32);

        if (urlDisplay) {
            urlDisplay.textContent = url;
        }

        try {
            const svgText = buildQrSvg(url);
            const parser = new DOMParser();
            const doc = parser.parseFromString(svgText, 'image/svg+xml');
            const svgEl = doc.documentElement;
            if (!svgEl || svgEl.tagName.toLowerCase() !== 'svg') {
                throw new Error('invalid_svg');
            }
            svgEl.setAttribute('class', 'qr-svg');
            svgEl.setAttribute('role', 'img');
            svgEl.setAttribute('aria-label', 'QR Code');
            container.appendChild(document.importNode(svgEl, true));
            currentSvgText = new XMLSerializer().serializeToString(svgEl);
            if (btnSvg) btnSvg.disabled = false;
            if (btnPng) btnPng.disabled = false;
        } catch (err) {
            const msg = document.createElement('p');
            msg.className = 'text-muted small mb-0 p-3';
            msg.textContent = err && err.message === 'unavailable' ? texts.unavailable : texts.tooLong;
            container.appendChild(msg);
            if (btnSvg) btnSvg.disabled = true;
            if (btnPng) btnPng.disabled = true;
        }

        if (window.bootstrap && window.bootstrap.Modal) {
            window.bootstrap.Modal.getOrCreateInstance(modalEl).show();
        }
    }

    function triggerDownload(blob, filename) {
        const blobUrl = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = blobUrl;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
    }

    document.addEventListener('DOMContentLoaded', () => {
        const btnSvg = document.getElementById('qr-download-svg');
        const btnPng = document.getElementById('qr-download-png');

        if (btnSvg) {
            btnSvg.addEventListener('click', () => {
                if (!currentSvgText) return;
                const blob = new Blob([currentSvgText], { type: 'image/svg+xml;charset=utf-8' });
                triggerDownload(blob, `${currentFileBase}.svg`);
            });
        }

        if (btnPng) {
            btnPng.addEventListener('click', () => {
                if (!currentSvgText) return;
                const size = 512;
                // Firefox/Safari require explicit width & height attributes on an SVG drawn to <canvas>
                const parser = new DOMParser();
                const doc = parser.parseFromString(currentSvgText, 'image/svg+xml');
                const svgEl = doc.documentElement;
                if (!svgEl || svgEl.tagName.toLowerCase() !== 'svg') return;
                svgEl.setAttribute('width', String(size));
                svgEl.setAttribute('height', String(size));
                const sizedSvg = new XMLSerializer().serializeToString(svgEl);

                const svgBlob = new Blob([sizedSvg], { type: 'image/svg+xml;charset=utf-8' });
                const svgUrl = URL.createObjectURL(svgBlob);
                const img = new Image();
                img.onload = () => {
                    const canvas = document.createElement('canvas');
                    canvas.width = size;
                    canvas.height = size;
                    const ctx = canvas.getContext('2d');
                    if (ctx) {
                        ctx.fillStyle = '#ffffff';
                        ctx.fillRect(0, 0, size, size);
                        ctx.drawImage(img, 0, 0, size, size);
                        canvas.toBlob((pngBlob) => {
                            if (pngBlob) {
                                triggerDownload(pngBlob, `${currentFileBase}.png`);
                            }
                        }, 'image/png');
                    }
                    URL.revokeObjectURL(svgUrl);
                };
                img.onerror = () => URL.revokeObjectURL(svgUrl);
                img.src = svgUrl;
            });
        }
    });

    window.openQrModal = openQrModal;
})();
