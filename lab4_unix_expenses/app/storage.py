import json
import os
import sqlite3
import time
from contextlib import contextmanager


@contextmanager
def database():
    connection = sqlite3.connect(os.getenv('EXPENSES_DB', 'expenses.sqlite3'), timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize():
    with database() as connection:
        connection.execute('PRAGMA journal_mode=WAL')
        connection.execute('''
            CREATE TABLE IF NOT EXISTS jobs (
                batch_id TEXT NOT NULL,
                job_index INTEGER NOT NULL,
                name TEXT NOT NULL,
                csv_text TEXT,
                created_at REAL NOT NULL,
                finished_at REAL,
                result TEXT,
                PRIMARY KEY (batch_id, job_index)
            )
        ''')


def create_batch(batch_id, files):
    created_at = time.time()
    with database() as connection:
        connection.executemany('''
            INSERT INTO jobs (batch_id, job_index, name, csv_text, created_at)
            VALUES (?, ?, ?, ?, ?)
        ''', [(batch_id, index, file.name, file.csv_text, created_at)
              for index, file in enumerate(files)])


def pending_input(batch_id, index):
    with database() as connection:
        row = connection.execute('''
            SELECT csv_text FROM jobs
            WHERE batch_id=? AND job_index=? AND finished_at IS NULL
        ''', (batch_id, index)).fetchone()
    return row['csv_text'] if row else None


def finish_job(batch_id, index, result):
    with database() as connection:
        connection.execute('''
            UPDATE jobs SET result=?, finished_at=?, csv_text=NULL
            WHERE batch_id=? AND job_index=? AND finished_at IS NULL
        ''', (json.dumps(result, ensure_ascii=False), time.time(), batch_id, index))


def batch_status(batch_id):
    with database() as connection:
        return connection.execute('''
            SELECT job_index, name, created_at, finished_at, result
            FROM jobs WHERE batch_id=? ORDER BY job_index
        ''', (batch_id,)).fetchall()
