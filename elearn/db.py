"""SQLite helpers: one connection per request, plus an init-db command."""
import sqlite3

from flask import current_app, g


def get_db():
    """Open (once per request) and return the database connection."""
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row            # rows behave like dictionaries
        g.db.execute("PRAGMA foreign_keys = ON")  # SQLite ignores foreign keys unless asked
    return g.db


def close_db(exception=None):
    """Close the connection when the request ends."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_app(app):
    app.teardown_appcontext(close_db)

    @app.cli.command("init-db")
    def init_db_command():
        """Create all tables (safe to run more than once)."""
        with app.open_resource("schema.sql") as f:
            get_db().executescript(f.read().decode("utf-8"))
        print("Database initialised.")
