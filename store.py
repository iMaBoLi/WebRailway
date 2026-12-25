"""Key/value store: PostgreSQL when DATABASE_URL is set, otherwise a SQLite file."""
import json
import os
import sqlite3


class Store:
    def __init__(self):
        self.url = os.getenv("DATABASE_URL")
        self.path = os.getenv("DB_PATH", "railway-web.db")
        self._run("CREATE TABLE IF NOT EXISTS railway_web (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        self.cache = dict(self._run("SELECT key, value FROM railway_web", fetch=True))

    def _run(self, query, args=(), fetch=False):
        if self.url:
            import psycopg2
            connection = psycopg2.connect(self.url)
            query = query.replace("?", "%s")
        else:
            connection = sqlite3.connect(self.path)
        try:
            cursor = connection.cursor()
            cursor.execute(query, args)
            rows = cursor.fetchall() if fetch else None
            connection.commit()
            return rows
        finally:
            connection.close()

    def get(self, key, default=None):
        value = self.cache.get(key)
        return default if value is None else json.loads(value)

    def keys(self):
        return list(self.cache)

    def delete(self, key):
        self._run("DELETE FROM railway_web WHERE key = ?", (key,))
        self.cache.pop(key, None)

    def set(self, key, value):
        text = json.dumps(value)
        self._run("INSERT INTO railway_web (key, value) VALUES (?, ?) "
                  "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, text))
        self.cache[key] = text
