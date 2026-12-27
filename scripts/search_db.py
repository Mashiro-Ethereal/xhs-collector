"""采集索引中的搜索、初筛与采集状态。搜索按词提交，批次完成后统一分配笔记编号。"""
import sqlite3
from contextlib import contextmanager
from urllib.parse import urlsplit

DB = '采集索引.sqlite'

SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY,n INTEGER,title TEXT,url TEXT,action TEXT,why TEXT,
    category TEXT,role TEXT,kind TEXT,rounds TEXT,source TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS stable_note_number ON notes(n);
CREATE TABLE IF NOT EXISTS capture(id TEXT PRIMARY KEY,captured TEXT,images INTEGER,top_level INTEGER,
    replies INTEGER,display_total TEXT,remaining INTEGER);
CREATE TABLE search_batches(
    batch TEXT PRIMARY KEY, topic TEXT NOT NULL, created TEXT, term_limit INTEGER,
    publication INTEGER UNIQUE, total_notes INTEGER, prompt TEXT, screened TEXT, legacy INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX unfinished_topic ON search_batches(topic) WHERE publication IS NULL;
CREATE TABLE collection_settings(
    section TEXT, owner TEXT, name TEXT, pos INTEGER, value TEXT,
    PRIMARY KEY(section,owner,name,pos));
CREATE TABLE batch_inputs(
    batch TEXT REFERENCES search_batches, section TEXT, name TEXT, pos INTEGER, value TEXT,
    PRIMARY KEY(batch,section,name,pos));
CREATE TABLE search_terms(
    batch TEXT REFERENCES search_batches, pos INTEGER, query TEXT NOT NULL, source TEXT, filters TEXT,
    started TEXT, finished TEXT, hit_count INTEGER, error TEXT, PRIMARY KEY(batch,pos));
CREATE TABLE search_errors(
    batch TEXT, pos INTEGER, started TEXT, failed TEXT, error TEXT NOT NULL,
    FOREIGN KEY(batch,pos) REFERENCES search_terms(batch,pos));
CREATE TABLE search_hits(
    batch TEXT, pos INTEGER, ordinal INTEGER, id TEXT NOT NULL, rank INTEGER NOT NULL, title TEXT NOT NULL,
    url TEXT NOT NULL, author TEXT, author_url TEXT, author_key TEXT, likes TEXT, published_at TEXT,
    PRIMARY KEY(batch,pos,ordinal), FOREIGN KEY(batch,pos) REFERENCES search_terms(batch,pos));
CREATE INDEX hit_history ON search_hits(id,batch);
CREATE INDEX hit_author ON search_hits(author_key);
CREATE TABLE batch_notes(
    batch TEXT REFERENCES search_batches, id TEXT REFERENCES notes, is_new INTEGER NOT NULL,
    decision TEXT, reason TEXT, PRIMARY KEY(batch,id));
CREATE INDEX note_batches ON batch_notes(id,batch);
CREATE TABLE capture_media(
    id TEXT REFERENCES notes, pos INTEGER, kind TEXT NOT NULL, bytes INTEGER NOT NULL,
    PRIMARY KEY(id,pos));
CREATE TABLE fetch_log(
    seq INTEGER PRIMARY KEY, batch TEXT REFERENCES search_batches, id TEXT NOT NULL REFERENCES notes,
    at TEXT NOT NULL, operation TEXT NOT NULL, status TEXT NOT NULL, archived INTEGER, visible INTEGER,
    added INTEGER, issue TEXT);
CREATE INDEX fetch_history ON fetch_log(id,seq);
CREATE VIEW fetch_queue AS
    SELECT m.batch,n.n,n.id,n.title,n.url,m.decision,c.id IS NOT NULL AS reuse
    FROM batch_notes m JOIN search_batches b USING(batch) JOIN notes n USING(id)
    LEFT JOIN capture c USING(id)
    WHERE b.legacy=0 AND b.screened IS NOT NULL AND m.decision IN ('优先采集','普通采集','复用详情');
CREATE VIEW collection_status AS
    SELECT n.n,n.id,n.title,c.captured,c.images,c.top_level,c.replies,
        coalesce(f.status, CASE WHEN c.id IS NOT NULL THEN '已有详情'
            WHEN EXISTS(SELECT 1 FROM batch_notes m WHERE m.id=n.id AND m.decision IN ('优先采集','普通采集'))
            THEN '待采集' ELSE '仅标题' END) AS status, f.issue,f.at
    FROM notes n LEFT JOIN capture c USING(id)
    LEFT JOIN fetch_log f ON f.seq=(SELECT max(seq) FROM fetch_log WHERE id=n.id);
"""


@contextmanager
def connect(admin, readonly=False):
    if not (admin / DB).is_file():
        raise ValueError('请先执行 python3 scripts/search.py init')
    uri = (admin / DB).resolve().as_uri() + ('?mode=ro' if readonly else '?mode=rw')
    db = sqlite3.connect(uri, uri=True, timeout=10)
    try:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        with db:
            yield db
    finally:
        db.close()


def author_key(hit):
    path = urlsplit(hit.get('author_url') or '').path.rstrip('/')
    return path if '/user/profile/' in path else None


def configure(db, section, owner, fields):
    db.execute('DELETE FROM collection_settings WHERE section=? AND owner=?', (section,owner))
    put_inputs(db, section, owner, fields, 'collection_settings')


def settings(db, section, owner=''):
    return unpack(db.execute("""SELECT name,pos,value FROM collection_settings
        WHERE section=? AND owner=? ORDER BY rowid""", (section, owner)))


def put_inputs(db, batch, section, fields, table='batch_inputs'):
    for name, value in fields.items():
        if value == []:
            db.execute(f'INSERT INTO {table} VALUES(?,?,?,?,?)', (batch, section, name, -1, None))
            continue
        values = enumerate(value, 1) if isinstance(value, list) else [(0, value)]
        db.executemany(f'INSERT INTO {table} VALUES(?,?,?,?,?)',
                       [(batch, section, name, pos, text) for pos, text in values])


def inputs(db, batch, section):
    return unpack(db.execute("""SELECT name,pos,value FROM batch_inputs
        WHERE batch=? AND section=? ORDER BY rowid""", (batch, section)))


def unpack(rows):
    result = {}
    for name, pos, text in rows:
        if pos == -1:
            result[name] = []
        elif pos:
            result.setdefault(name, []).append(text)
        else:
            result[name] = text
    return result


def create_batch(db, name, plan):
    db.execute('INSERT INTO search_batches(batch,topic,created,term_limit) VALUES(?,?,?,?)',
               (name, plan['config']['主题'], plan['created'], plan['limit']))
    put_inputs(db, name, '搜索配置', plan['config'])
    db.executemany("INSERT INTO search_terms(batch,pos,query,filters) VALUES(?,?,?,?)",
                   [(name, i, q, plan['config'].get('排序', '综合')) for i, q in enumerate(plan['queries'], 1)])


def insert_hits(db, batch, pos, hits):
    db.executemany('INSERT INTO search_hits VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                   [(batch, pos, j, uid, h['rank'], h['title'], h['url'], h.get('author'),
                     h.get('author_url'), author_key(h), h.get('likes'), h.get('published_at'))
                    for j, (uid, h) in enumerate(hits, 1)])


def get_batch(db, name):
    batch = db.execute('SELECT * FROM search_batches WHERE batch=? AND legacy=0', (name,)).fetchone()
    if batch is None:
        raise ValueError('未找到该通用搜索批次')
    return batch


def verify(db, name):
    terms = db.execute('''SELECT t.pos,t.query,t.hit_count,count(h.id) AS actual
        FROM search_terms t LEFT JOIN search_hits h USING(batch,pos)
        WHERE t.batch=? GROUP BY t.pos ORDER BY t.pos''', (name,)).fetchall()
    if not terms:
        raise ValueError('批次没有搜索词')
    for i, term in enumerate(terms, 1):
        if term['pos'] != i or term['hit_count'] is None:
            raise ValueError(f'缺少第 {i} 组搜索结果，请续搜')
        if term['actual'] != term['hit_count']:
            raise ValueError(f'第 {i} 组命中数与记录不一致')
    return terms


def publish(db, name):
    db.execute('BEGIN IMMEDIATE')
    batch = get_batch(db, name)
    terms = verify(db, name)
    if batch['publication'] is None:
        last, count = db.execute('SELECT coalesce(max(n),0),count(*) FROM notes').fetchone()
        if last != count:
            raise ValueError('原有笔记编号不连续，请核对')
        for uid, title, url in db.execute('''SELECT id,title,url FROM search_hits
                WHERE batch=? ORDER BY pos,ordinal''', (name,)):
            cur = db.execute("""INSERT INTO notes(id,n,title,url,source)
                VALUES(?,?,?,?,'搜索') ON CONFLICT(id) DO NOTHING""", (uid, last+1, title, url))
            if cur.rowcount:
                last += 1
            else:
                db.execute('UPDATE notes SET url=? WHERE id=?', (url, uid))
        db.execute('''INSERT INTO batch_notes(batch,id,is_new)
            SELECT DISTINCT h.batch,h.id,n.n>? FROM search_hits h JOIN notes n USING(id)
            WHERE h.batch=?''', (count, name))
        db.execute('''UPDATE search_batches SET total_notes=?,
            publication=(SELECT coalesce(max(publication),0)+1 FROM search_batches) WHERE batch=?''',
                   (last, name))
    return terms


def history(db, batch, uid):
    return [dict(h) for h in db.execute('''SELECT h.title,h.url,h.author,h.author_url,h.likes,h.published_at,
        t.query,t.filters,h.rank,t.source AS file,h.batch,h.pos FROM search_hits h
        JOIN search_terms t USING(batch,pos) JOIN search_batches b USING(batch)
        WHERE h.id=? AND b.publication <= (SELECT publication FROM search_batches WHERE batch=?)
        ORDER BY b.publication,h.pos,h.ordinal''', (uid, batch))]


def save_media(db, uid, records):
    db.execute('DELETE FROM capture_media WHERE id=?', (uid,))
    db.executemany('INSERT INTO capture_media VALUES(?,?,?,?)',
                   [(uid, pos, kind, size) for pos, kind, size in records])


def log_result(db, batch, uid, at, operation, result):
    db.execute('INSERT INTO fetch_log(batch,id,at,operation,status,archived,visible,added,issue) VALUES(?,?,?,?,?,?,?,?,?)',
               (batch, uid, at, operation, result['状态'], result.get('归档评论'), result.get('页面可见'),
                result.get('本次新增评论'), '，'.join(result['问题'])))
