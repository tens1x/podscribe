"""Single-consumer SQLite queue. Long-running recognition never blocks Telegram polling."""
import json
import logging
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

import requests

from podscribe.ai_postprocess import edit_section, EDIT_ERRORS
from podscribe.podcast_downloader import extract_audio_url
from podscribe.reading import sections
from podscribe.transcriber import submit_transcription, resume_transcription, TaskFailed


class Library:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS books(
                    id TEXT PRIMARY KEY, status TEXT NOT NULL, title TEXT NOT NULL,
                    book TEXT NOT NULL, updated REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS received(id INTEGER PRIMARY KEY, ts REAL);
            """)

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def recover(self):
        with self.db() as db:
            db.execute("UPDATE books SET status='queued' WHERE status='working'")
            db.execute("DELETE FROM received WHERE ts < ?", (time.time()-7*86400,))

    def enqueue(self, url, update_id, retry=False):
        eid = url.rsplit('/', 1)[-1]
        now = time.time()
        with self.db() as db:
            if not db.execute("INSERT OR IGNORE INTO received VALUES (?,?)", (update_id, now)).rowcount:
                return 'duplicate'
            row = db.execute("SELECT status FROM books WHERE id=?", (eid,)).fetchone()
            if not row:
                db.execute("INSERT INTO books VALUES (?,?,?,?,?)",
                           (eid, 'queued', '', json.dumps({'url': url, 'edits': []}), now))
                return 'new'
            if row[0] == 'failed' and retry:
                db.execute("UPDATE books SET status='queued',updated=? WHERE id=?", (now, eid))
                return 'new'
            return row[0]

    def claim(self):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id,book FROM books WHERE status='queued' ORDER BY updated LIMIT 1").fetchone()
            if row:
                db.execute("UPDATE books SET status='working' WHERE id=?", (row[0],))
                return row[0], json.loads(row[1])

    def save(self, eid, book, status='working'):
        with self.db() as db:
            db.execute("UPDATE books SET status=?,title=?,book=?,updated=? WHERE id=?",
                       (status, book.get('title', ''), json.dumps(book, ensure_ascii=False), time.time(), eid))

    def get(self, eid):
        with self.db() as db:
            row = db.execute("SELECT status,book FROM books WHERE id=?", (eid,)).fetchone()
            return (row[0], json.loads(row[1])) if row else (None, None)

    def recent(self):
        with self.db() as db:
            return db.execute("SELECT id,status,title FROM books ORDER BY updated DESC LIMIT 8").fetchall()


def prepare(lib, eid, book, polish):
    book.pop('error', None)
    if 'raw' not in book:
        if not book.get('task'):
            if book.get('submitting'):
                raise RuntimeError('uncertain submission')
            audio, book['title'] = extract_audio_url(book['url'])
            book['submitting'] = True
            lib.save(eid, book)
            book['task'] = submit_transcription(audio, diarize=not book.get('no_speakers'))
            book.pop('submitting')
            lib.save(eid, book)
        book['raw'] = resume_transcription(book['task'])
        lib.save(eid, book)
    groups = list(sections(book['raw']))
    if not groups:
        raise ValueError('empty recording')
    if polish:
        for group in groups[len(book['edits']):]:
            try:
                edit = edit_section([t['text'] for t in group])
            except EDIT_ERRORS:
                edit = None
            book['edits'].append(edit)
            lib.save(eid, book)
    lib.save(eid, book, 'ready')


def failure(book, exc):
    if isinstance(exc, TaskFailed):
        book.pop('task', None)
        book['no_speakers'] = True
        return '识别任务失败。重试会关闭说话人区分，重新提交并可能计费。'
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        code = exc.response.status_code
        if code in (401, 403) and book.get('title'):
            return '请求未获授权，请检查百炼北京地域密钥、模型权限或识别结果时效。'
        if code == 429:
            return '请求过于频繁，请稍后重试。'
    if book.get('submitting'):
        return '未取得识别任务号。请先在百炼确认任务，重试可能重复计费。'
    if book.get('task'):
        return '暂时无法完成。重试将复用已保存的任务号或原稿。'
    return '无法读取这期节目，请检查链接是否公开、是否需要登录。'


def consume(lib, bot, polish, stop, wake):
    while not stop.is_set():
        item = lib.claim()
        if not item:
            wake.wait(2)
            wake.clear()
            continue
        eid, book = item
        try:
            prepare(lib, eid, book, polish)
        except Exception as exc:
            logging.warning('Processing stopped (%s)', type(exc).__name__)
            book['error'] = failure(book, exc)
            # A new ASR submission is only possible on an explicit retry by the owner.
            book.pop('submitting', None)
            lib.save(eid, book, 'failed')
        try:
            bot.present(eid, book)
        except Exception as exc:
            logging.warning('Delivery unavailable (%s). Use /recent to retrieve.', type(exc).__name__)
            try:
                bot.say('文件未能送达，已保留进度。发送 /recent 查看。')
            except Exception:
                logging.warning('Notification unavailable')
