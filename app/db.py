import logging
import os
import sqlite3
import click
from flask import current_app, g

from .utils import format_utc_db, utc_now

logger = logging.getLogger(__name__)


def get_db_path(uri: str) -> str:
    """Extract filesystem path (or ':memory:') from a sqlite URI."""
    return uri.removeprefix('sqlite:///')


def get_db() -> sqlite3.Connection:
    """Return a per-request SQLite connection, creating directories if needed."""
    db = getattr(g, '_database', None)
    if db is None:
        db_path = get_db_path(current_app.config['DATABASE_URI'])
        if db_path != ':memory:':
            parent_dir = os.path.dirname(os.path.abspath(db_path))
            os.makedirs(parent_dir, exist_ok=True)

        db = sqlite3.connect(db_path, timeout=5.0)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout = 5000')
        if db_path != ':memory:':
            db.execute('PRAGMA journal_mode = WAL')
            db.execute('PRAGMA synchronous = NORMAL')
            if os.name == 'posix':
                try:
                    os.chmod(db_path, 0o600)
                except OSError:
                    pass
        g._database = db
    return db


def close_db(exception=None):
    """Close the database connection at the end of the request/context."""
    db = g.pop('_database', None)
    if db is not None:
        db.close()


def init_db(reset: bool = False):
    """Initialize database tables idempotently (or wipe and recreate if reset=True)."""
    db = get_db()
    if reset:
        db.execute('DROP TABLE IF EXISTS urls')
    with current_app.open_resource('schema.sql', mode='r') as f:
        db.executescript(f.read())

    # Non-destructive migration for existing databases created before warn_redirect existed
    columns = {row['name'] for row in db.execute('PRAGMA table_info(urls)').fetchall()}
    if 'warn_redirect' not in columns:
        db.execute('ALTER TABLE urls ADD COLUMN warn_redirect INTEGER NOT NULL DEFAULT 0')

    db.commit()


def cleanup_expired_urls() -> int:
    """Delete expired URLs from the database and return the number of deleted rows."""
    db = get_db()
    cur = db.execute(
        'DELETE FROM urls WHERE expiration_date <= ?',
        (format_utc_db(utc_now()),),
    )
    db.commit()
    if cur.rowcount:
        logger.info('Cleaned up %d expired URL(s)', cur.rowcount)
    return cur.rowcount


@click.command('init-db')
@click.option('--reset', is_flag=True, help='Drop existing tables before recreating them.')
def init_db_command(reset):
    """Initialize the database schema."""
    init_db(reset=reset)
    click.echo('Reset and initialized the database.' if reset else 'Initialized the database.')


def init_app(app):
    """Register database teardown and CLI commands on the Flask app."""
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
