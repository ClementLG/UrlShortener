import logging
import os
import sqlite3
import threading
from datetime import datetime, timezone

import click
from flask import current_app, g

from .utils import format_utc_db, utc_now

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def get_db_path(uri: str) -> str:
    """Extract filesystem path (or ':memory:') from a sqlite URI."""
    return uri.removeprefix('sqlite:///')


def _open_connection(db_path: str) -> sqlite3.Connection:
    """Open and configure a SQLite connection with WAL mode and busy timeout."""
    if db_path != ':memory:':
        parent_dir = os.path.dirname(os.path.abspath(db_path))
        os.makedirs(parent_dir, exist_ok=True)
        conn = sqlite3.connect(db_path, timeout=5.0)
    else:
        conn = sqlite3.connect(db_path, timeout=5.0, check_same_thread=False)

    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA busy_timeout = 5000')
    if db_path != ':memory:':
        conn.execute('PRAGMA journal_mode = WAL')
        conn.execute('PRAGMA synchronous = NORMAL')
        if os.name == 'posix':
            try:
                os.chmod(db_path, 0o600)
            except OSError:
                pass
    return conn


def get_db() -> sqlite3.Connection:
    """Return a per-request SQLite connection (or persistent per-app connection for ':memory:')."""
    db = getattr(g, '_database', None)
    if db is None:
        db_path = get_db_path(current_app.config['DATABASE_URI'])
        if db_path == ':memory:':
            db = current_app.extensions.get('_memory_db')
            if db is None:
                db = _open_connection(db_path)
                current_app.extensions['_memory_db'] = db
        else:
            db = _open_connection(db_path)
        g._database = db
    return db


def close_db(exception=None):
    """Close the database connection at the end of the request/context."""
    db = g.pop('_database', None)
    if db is not None and db is not current_app.extensions.get('_memory_db'):
        db.close()


def init_db(reset: bool = False):
    """Initialize database tables idempotently (or wipe and recreate if reset=True)."""
    db = get_db()
    if reset:
        db.execute('DROP TABLE IF EXISTS urls')
    with current_app.open_resource('schema.sql', mode='r') as f:
        db.executescript(f.read())

    # Non-destructive migrations for existing databases
    columns = {row['name'] for row in db.execute('PRAGMA table_info(urls)').fetchall()}
    migrations = (
        ('warn_redirect', 'ALTER TABLE urls ADD COLUMN warn_redirect INTEGER NOT NULL DEFAULT 0'),
        ('burn_after_read', 'ALTER TABLE urls ADD COLUMN burn_after_read INTEGER NOT NULL DEFAULT 0'),
        ('password_hash', 'ALTER TABLE urls ADD COLUMN password_hash TEXT DEFAULT NULL'),
        ('delete_token_hash', 'ALTER TABLE urls ADD COLUMN delete_token_hash TEXT DEFAULT NULL'),
    )
    for col_name, ddl in migrations:
        if col_name not in columns:
            db.execute(ddl)

    db.commit()


def _delete_expired_in_batches(
    conn: sqlite3.Connection,
    batch_size: int = 500,
    max_batches: int = 100,
) -> int:
    """Delete expired rows in bounded transactions using idx_urls_expiration_date."""
    now_str = format_utc_db(utc_now())
    total_deleted = 0
    for _ in range(max_batches):
        cur = conn.execute(
            'DELETE FROM urls WHERE id IN ('
            '  SELECT id FROM urls WHERE expiration_date <= ? LIMIT ?'
            ')',
            (now_str, batch_size),
        )
        conn.commit()
        deleted = cur.rowcount or 0
        total_deleted += deleted
        if deleted < batch_size:
            break
    return total_deleted


def cleanup_expired_urls(batch_size: int = 500) -> int:
    """Delete expired URLs in bounded batches using the current request DB connection."""
    db = get_db()
    deleted = _delete_expired_in_batches(db, batch_size=batch_size)
    if deleted:
        logger.info('Cleaned up %d expired URL(s)', deleted)
    return deleted


class DatabaseMaintenanceManager:
    """Deterministic, low-contention background SQLite purge & optimization scheduler."""

    def __init__(
        self,
        db_uri: str,
        enabled: bool = True,
        interval_minutes: float = 30.0,
        batch_size: int = 500,
        optimize_threshold: int = 100,
        optimize_every_cycles: int = 6,
    ):
        self.db_path = get_db_path(db_uri)
        self.enabled = bool(enabled) and self.db_path != ':memory:'
        self.interval_minutes = float(interval_minutes)
        self.interval_seconds = max(self.interval_minutes * 60.0, 60.0)
        self.batch_size = max(int(batch_size), 1)
        self.optimize_threshold = max(int(optimize_threshold), 1)
        self.optimize_every_cycles = max(int(optimize_every_cycles), 1)

        self._lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._cycles_since_optimize = 0
        self._deleted_since_optimize = 0
        self._total_deleted = 0
        self._last_deleted = 0
        self._last_run: str | None = None
        self._last_optimized: str | None = None

    def get_status(self) -> dict:
        with self._lock:
            return {
                'enabled': self.enabled,
                'interval_minutes': self.interval_minutes,
                'last_run': self._last_run,
                'last_deleted': self._last_deleted,
                'total_deleted': self._total_deleted,
                'last_optimized': self._last_optimized,
            }

    def run_once(self, force_optimize: bool = False) -> dict:
        """Execute one batched purge cycle and conditionally run WAL checkpoint + PRAGMA optimize."""
        if self.db_path == ':memory:':
            return {'deleted': 0, 'optimized': False}

        with self._run_lock:
            conn = _open_connection(self.db_path)
            optimized = False
            try:
                deleted = _delete_expired_in_batches(conn, batch_size=self.batch_size)
                now_iso = _utc_now_iso()

                with self._lock:
                    self._last_run = now_iso
                    self._last_deleted = deleted
                    self._total_deleted += deleted
                    self._deleted_since_optimize += deleted
                    self._cycles_since_optimize += 1
                    should_optimize = (
                        force_optimize
                        or self._deleted_since_optimize >= self.optimize_threshold
                        or self._cycles_since_optimize >= self.optimize_every_cycles
                    )

                if deleted > 0 and not should_optimize:
                    # Lightweight non-blocking WAL checkpoint when rows were purged
                    conn.execute('PRAGMA wal_checkpoint(PASSIVE)')
                elif should_optimize:
                    conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                    conn.execute('PRAGMA optimize')
                    optimized = True
                    with self._lock:
                        self._deleted_since_optimize = 0
                        self._cycles_since_optimize = 0
                        self._last_optimized = now_iso

                if deleted > 0 or optimized:
                    logger.info(
                        'DB maintenance completed - purged=%d, optimized=%s',
                        deleted,
                        optimized,
                    )
                return {'deleted': deleted, 'optimized': optimized}
            finally:
                conn.close()

    def start(self) -> None:
        """Start the periodic maintenance daemon thread."""
        if not self.enabled:
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name='db-maintenance',
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        """Stop the periodic maintenance daemon thread cleanly."""
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def _loop(self) -> None:
        # Initial purge shortly after startup without blocking app boot
        if not self._stop_event.wait(timeout=5.0):
            try:
                self.run_once(force_optimize=False)
            except sqlite3.Error:
                logger.exception('Initial DB maintenance cycle failed')

        while not self._stop_event.wait(timeout=self.interval_seconds):
            try:
                self.run_once(force_optimize=False)
            except sqlite3.Error:
                logger.exception('Scheduled DB maintenance cycle failed')


@click.command('init-db')
@click.option('--reset', is_flag=True, help='Drop existing tables before recreating them.')
def init_db_command(reset):
    """Initialize the database schema."""
    init_db(reset=reset)
    click.echo('Reset and initialized the database.' if reset else 'Initialized the database.')


@click.command('cleanup-db')
@click.option('--optimize', is_flag=True, help='Force WAL truncate checkpoint and PRAGMA optimize.')
def cleanup_db_command(optimize):
    """Purge expired URLs and optionally optimize SQLite storage."""
    manager: DatabaseMaintenanceManager | None = current_app.extensions.get('db_maintenance')
    if manager is not None and manager.db_path != ':memory:':
        res = manager.run_once(force_optimize=optimize)
        click.echo(f"Purged {res['deleted']} expired URL(s) (optimized={res['optimized']}).")
    else:
        deleted = cleanup_expired_urls()
        click.echo(f'Purged {deleted} expired URL(s).')


def init_app(app):
    """Register database teardown and CLI commands on the Flask app."""
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
    app.cli.add_command(cleanup_db_command)
