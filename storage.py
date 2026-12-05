"""SQLite persistence. One bot process per database."""
import sqlite3
import json
from dataclasses import asdict
from engine import Settings, effective

class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS boards(
          guild INTEGER, name TEXT, config TEXT, PRIMARY KEY(guild,name));
        CREATE TABLE IF NOT EXISTS sources(
          guild INTEGER, board TEXT, channel INTEGER, PRIMARY KEY(guild,board,channel));
        CREATE TABLE IF NOT EXISTS overrides(
          guild INTEGER, board TEXT, channel INTEGER, patch TEXT,
          PRIMARY KEY(guild,board,channel));
        CREATE TABLE IF NOT EXISTS entries(
          guild INTEGER, board TEXT, source INTEGER, message INTEGER, author INTEGER,
          destination INTEGER, post INTEGER, score INTEGER DEFAULT 0,
          locked INTEGER DEFAULT 0, frozen INTEGER DEFAULT 0,
          PRIMARY KEY(guild,board,message));
        """)
    def execute(self, sql, args=()):
        with self.db:
            return self.db.execute(sql, args)
    def rows(self, sql, args=()):
        return self.db.execute(sql,args).fetchall()
    def get(self, guild, name, channel=None):
        rows = self.rows("SELECT config FROM boards WHERE guild=? AND name=?", (guild,name))
        if not rows:
            raise ValueError("Unknown board.")
        base = Settings(**json.loads(rows[0]["config"]))
        overrides = self.rows("SELECT patch FROM overrides WHERE guild=? AND board=? AND channel=?",
                              (guild,name,channel))
        return effective(base, [json.loads(row["patch"]) for row in overrides])
    def save(self,guild,name,config):
        self.execute("INSERT OR REPLACE INTO boards VALUES(?,?,?)",
                     (guild,name,json.dumps(asdict(config))))
    def entries(self,guild,message):
        return self.rows("SELECT * FROM entries WHERE guild=? AND (message=? OR post=?)",
                         (guild,message,message))
    def entry(self,guild,board,message):
        rows=self.rows("SELECT * FROM entries WHERE guild=? AND board=? AND message=?",
                       (guild,board,message))
        return rows[0] if rows else None
    def allowed(self,guild,board,channel):
        return bool(self.rows("SELECT 1 FROM sources WHERE guild=? AND board=? AND channel=?",
                              (guild,board,channel)))
