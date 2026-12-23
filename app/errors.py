import logging
from flask import Blueprint, Response, jsonify, render_template, request
from werkzeug.exceptions import SecurityError

from .utils import sanitize_for_log

errors_bp = Blueprint('errors', __name__)
logger = logging.getLogger(__name__)


def _wants_json() -> bool:
    """Return True if the request targets the JSON API or prefers a JSON response."""
    if request.path.startswith('/api/'):
        return True
    if request.is_json:
        return True
    best = request.accept_mimetypes.best_match(['application/json', 'text/html'])
    return (
        best == 'application/json'
        and request.accept_mimetypes[best] > request.accept_mimetypes['text/html']
    )


@errors_bp.app_errorhandler(400)
def bad_request(e):
    """Handle 400 Bad Request errors."""
    description = e.description or 'The request could not be understood by the server.'
    logger.warning(
        'Bad Request (400) - IP: %s - Path: %s - %s',
        request.remote_addr,
        sanitize_for_log(request.path),
        sanitize_for_log(description),
    )
    if _wants_json():
        return jsonify(error=description), 400
    if isinstance(e, SecurityError):
        return Response(description, status=400, mimetype='text/plain')
    return render_template('400.html', error_message=description), 400


@errors_bp.app_errorhandler(404)
def page_not_found(e):
    """Handle 404 Not Found errors."""
    description = e.description or 'Page not found.'
    logger.warning(
        'Not Found (404) - IP: %s - Path: %s - %s',
        request.remote_addr,
        sanitize_for_log(request.path),
        sanitize_for_log(description),
    )
    if _wants_json():
        return jsonify(error=description), 404
    return render_template('404.html', error_message=description), 404


@errors_bp.app_errorhandler(405)
def method_not_allowed(e):
    """Handle 405 Method Not Allowed errors."""
    description = e.description or 'Method not allowed.'
    if _wants_json():
        return jsonify(error=description), 405
    return render_template('400.html', status_code=405, error_title='Method Not Allowed', error_message=description), 405


@errors_bp.app_errorhandler(413)
def payload_too_large(e):
    """Handle 413 Request Entity Too Large errors."""
    description = 'Request payload is too large.'
    logger.warning('Payload Too Large (413) - IP: %s - Path: %s', request.remote_addr, sanitize_for_log(request.path))
    if _wants_json():
        return jsonify(error=description), 413
    return render_template('400.html', status_code=413, error_title='Payload Too Large', error_message=description), 413


@errors_bp.app_errorhandler(429)
def ratelimit_handler(e):
    """Handle 429 Too Many Requests errors."""
    limit = e.description or 'rate limit exceeded'
    logger.warning('Rate limit exceeded (429) - IP: %s - Limit: %s', request.remote_addr, sanitize_for_log(limit))
    if _wants_json():
        return jsonify(error=f'Rate limit exceeded: {limit}'), 429
    return render_template('429.html', limit=limit), 429


@errors_bp.app_errorhandler(500)
def internal_server_error(e):
    """Handle 500 Internal Server Error."""
    logger.error('Internal Server Error (500) - IP: %s - Path: %s', request.remote_addr, sanitize_for_log(request.path), exc_info=True)
    if _wants_json():
        return jsonify(error='Internal server error'), 500
    return render_template('500.html'), 500


@errors_bp.app_errorhandler(503)
def service_unavailable(e):
    """Handle 503 Service Unavailable errors."""
    description = e.description or 'Service temporarily unavailable.'
    logger.warning('Service Unavailable (503) - IP: %s - %s', request.remote_addr, sanitize_for_log(description))
    if _wants_json():
        return jsonify(error=description), 503
    return render_template('500.html', status_code=503, error_title='Service Unavailable', error_message=description), 503
