'use strict';

window.addEventListener('load', () => {
    const root = document.getElementById('swagger-ui');
    if (root && typeof window.SwaggerUIBundle === 'function') {
        window.SwaggerUIBundle({
            url: root.dataset.specUrl,
            dom_id: '#swagger-ui',
        });
    }
});
