"""小红书通用搜索。按词保存进度，按笔记 ID 统一入库。"""
import argparse
import fcntl
import json
import os
import re
import sqlite3
import subprocess
import time
from datetime import datetime
from pathlib import Path

import pacing
import search_db as store

ROOT = Path(__file__).resolve().parents[1]
ADMIN = ROOT / 'data'
BATCHES = ADMIN / '采集批次'
TOOLS = ROOT
REPORT = '搜索统计.md'


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path, data):
    if not isinstance(data, bytes):
        data = (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode()
    tmp = path.with_name('.' + path.name + '.tmp')
    tmp.write_bytes(data)
    tmp.replace(path)


def clean(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('主题和搜索词须为非空文本')
    return ' '.join(value.split())


def make_plan(config, templates):
    company = clean(config['公司'])
    if set(config) - {'公司', '目标团队', '人才计划'}:
        raise ValueError('配置只接受 公司、目标团队、人才计划 三个字段')
    queries = []
    for group, field in [('公司', '公司'), ('目标团队', '组名'), ('人才计划', '计划名')]:
        names = [company] if group == '公司' else config.get(group, [])
        patterns = templates[group]
        if not isinstance(names, list) or not isinstance(patterns, list):
            raise ValueError(f'{group} 的名称和模板须使用数组')
        for name in names:
            values = {'公司': company, field: clean(name)}
            for pattern in patterns:
                if any('{' + key + '}' not in pattern for key in values):
                    raise ValueError(f'{group} 模板缺少必要字段：{pattern}')
                queries.append(clean(pattern.format(**values)))
    if not queries:
        raise ValueError('没有可用搜索词')
    return dict(config=config, queries=list(dict.fromkeys(queries)), limit=20,
                sort='comprehensive', publish_time='anytime', note_type='all')


def initialize():
    ADMIN.mkdir(exist_ok=True)
    (ADMIN / 'opencli').mkdir(exist_ok=True)
    (ADMIN / 'notes').mkdir(exist_ok=True)
    preferences = ADMIN / 'preferences.json'
    if not preferences.exists():
        write(preferences, read(ROOT / 'examples/preferences.json'))
    prefs = read(preferences)
    if not isinstance(prefs, dict) or not all(isinstance(v, str) or
            (isinstance(v, list) and all(isinstance(x, str) for x in v)) for v in prefs.values()):
        raise ValueError('求职偏好应为 JSON 对象，各项填写文本或文本列表')
    with sqlite3.connect(ADMIN / store.DB) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='search_batches'").fetchone():
            db.executescript(store.SCHEMA)
        store.configure(db, '初筛偏好', '', prefs)
        db.execute('CREATE TABLE IF NOT EXISTS standard_questions(code TEXT PRIMARY KEY,section TEXT,topic TEXT,question TEXT,focus TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS questions(id TEXT,seq INTEGER,round TEXT,source TEXT,tag TEXT,text TEXT,PRIMARY KEY(id,seq))')
        db.execute('CREATE TABLE IF NOT EXISTS question_map(id TEXT,seq INTEGER,code TEXT,PRIMARY KEY(id,seq))')
    db.close()
    import full_review, dedup, intel_summary, jobs
    for part in (full_review, dedup, intel_summary, jobs):
        part.initialize()
    print('已就绪', ADMIN)


def configure(args):
    topic = clean(args.name)
    if Path(topic).name != topic or topic in ('.', '..'):
        raise ValueError('主题名不应包含路径')
    if args.interview:
        if args.query:
            raise ValueError('面经模板与自定义搜索词请分开配置')
        fields = {'公司': topic, '目标团队': args.team or [], '人才计划': args.plan or []}
        queries = make_plan(fields, read(ROOT / 'examples/interview.json'))['queries']
    else:
        if args.team or args.plan:
            raise ValueError('--team 和 --plan 仅用于 --interview')
        queries = list(dict.fromkeys(clean(q) for q in args.query or [topic]))
    if any(q.startswith('-') for q in queries):
        raise ValueError('搜索词不能以 - 开头')
    if not 1 <= args.limit <= 20:
        raise ValueError('每词条数范围为 1 到 20')
    config = {'主题': topic, '搜索词': queries, '排序': '最新' if args.latest else '综合',
              '每词条数': str(args.limit), '目标': clean(args.goal or (topic + ' 面经与求职情报' if args.interview else topic)),
              '类型': '面经' if args.interview else '通用',
              '评论模式': args.comments or ('interview' if args.interview else 'sample')}
    with store.connect(ADMIN) as db:
        store.configure(db, '主题', topic, config)
        if args.interview:
            store.configure(db, '公司', topic, fields)
        else:
            db.execute("DELETE FROM collection_settings WHERE section='公司' AND owner=?", (topic,))
    run('preview', topic)


def load_plan(topic, jobs=False):
    with store.connect(ADMIN, readonly=True) as db:
        config = store.settings(db, '主题', topic)
        if jobs:
            fields = store.settings(db, '公司', topic)
            if not fields or not config:
                raise ValueError('招聘专搜请先用 configure 主题 --interview 配置公司')
            queries = make_plan(fields, store.settings(db, '招聘搜索词'))['queries']
            config.update(搜索词=queries, 排序='招聘·最新', 评论模式='full', 目标='提取明确在招的相关岗位和申请条件')
    if not config:
        raise ValueError('请先用 configure 设置主题和搜索词')
    return dict(config=config, queries=config['搜索词'], limit=int(config['每词条数']))


def parse_hits(payload):
    if not isinstance(payload, dict):
        raise ValueError('搜索响应不是 JSON 对象')
    if not payload.get('ok'):
        error = payload.get('error')
        if isinstance(error, dict) and error.get('code') == 'EMPTY_RESULT':
            return []
        raise pacing.cli_error(error)
    hits = payload.get('data')
    if not isinstance(hits, list):
        raise ValueError('缺少搜索结果列表')
    result = []
    for hit in hits:
        if not isinstance(hit, dict) or not {'url', 'title', 'rank'} <= hit.keys():
            raise ValueError('搜索结果缺少网址、标题或排名')
        match = re.search(r'/([0-9a-f]{24})(?:[/?]|$)', str(hit['url']))
        if not match:
            raise ValueError('无法从搜索结果提取笔记 ID')
        result.append((match[1], hit))
    return result


def request(query, limit, *, latest=False):
    cmd = [TOOLS / 'node_modules/.bin/opencli', 'xiaohongshu', 'search', query,
           '--limit', str(limit), '--window', 'background', '-f', 'json']
    if latest:
        cmd.extend(['--sort', 'latest'])
    proc = subprocess.run(cmd, env={**os.environ, 'OPENCLI_CONFIG_DIR': str(ADMIN / 'opencli')},
                          capture_output=True, timeout=150)
    # OpenCLI 用 66 表示无数据。仅 EMPTY_RESULT 可作为零条记录，其余失败停在当前词。
    if proc.returncode and proc.returncode != 66:
        try:
            failure = json.loads(proc.stdout).get('error')
        except (ValueError, AttributeError):
            failure = None
        raise pacing.cli_error(failure or (proc.stdout + proc.stderr).decode(errors='replace'))
    return proc.stdout


def collect(db, batch):
    name = batch['batch']
    terms = db.execute("""SELECT pos,query,filters FROM search_terms WHERE batch=?
                       AND hit_count IS NULL ORDER BY pos""", (name,)).fetchall()
    for pos, query, mode in terms:
        started = None
        try:
            options = {'latest': True} if mode in ('最新','招聘·最新') else {}
            with pacing.access(ADMIN, '搜索', f'{name}/{pos}') as metrics:
                started = now()
                hits = parse_hits(json.loads(request(query, batch['term_limit'], **options)))
                metrics['hits'] = len(hits)
            with db:
                store.insert_hits(db, name, pos, hits)
                db.execute("""UPDATE search_terms SET started=?,finished=?,hit_count=?,error=NULL
                           WHERE batch=? AND pos=?""", (started, now(), len(hits), name, pos))
        except (OSError, ValueError, subprocess.TimeoutExpired, sqlite3.Error) as exc:
            if started is None:
                raise
            if isinstance(exc,subprocess.TimeoutExpired):
                exc = ValueError('搜索超时')
            with db:
                db.execute('INSERT INTO search_errors VALUES(?,?,?,?,?)', (name, pos, started, now(), str(exc)))
                db.execute('UPDATE search_terms SET started=?,error=? WHERE batch=? AND pos=?',
                           (started, str(exc), name, pos))
            raise ValueError(f'已暂停于第 {pos} 组「{query}」 {exc}') from exc
        print(f"{pos}  {query}  {len(hits)} 条", flush=True)


def report(db, name, terms):
    batch = store.get_batch(db, name)
    seen, stats = set(), []
    old = {x[0] for x in db.execute('SELECT id FROM batch_notes WHERE batch=? AND is_new=0', (name,))}
    count = 0
    for pos, query, hits, _ in terms:
        ids = {r[0] for r in db.execute('SELECT id FROM search_hits WHERE batch=? AND pos=?', (name, pos))}
        stats.append(f'|{query}|{hits}|{len(ids)}|{len(ids & old)}|{len(ids - old - seen)}|')
        seen.update(ids)
        count += hits
    summary = (f'{len(terms)} 组词，{count} 次命中，去重 {len(seen)} 篇，'
               f"复用 {len(old)} 篇，新增 {len(seen - old)} 篇，累计 {batch['total_notes']} 篇。")
    lines = [f"# {batch['topic']} 搜索统计", '', summary, '',
             '新增按搜索词顺序只计首次出现。命中为 0 的词需单独核对。', '',
             '|搜索词|命中|去重|旧帖|首次新增|', '|---|---:|---:|---:|---:|', *stats]
    folder = BATCHES / name
    folder.mkdir(exist_ok=True, parents=True)
    write(folder / REPORT, ('\n'.join(lines) + '\n').encode())
    print(summary)


def run(action, name, jobs=False):
    if Path(name).name != name or name in ('', '.', '..'):
        raise ValueError('请提供主题名或批次名')
    if action == 'preview':
        plan = load_plan(name, jobs)
        print(f"{name} 共 {len(plan['queries'])} 组，每组最多 {plan['limit']} 条")
        print('排序', plan['config']['排序'], '评论模式', plan['config']['评论模式'], '目标', plan['config']['目标'])
        for i, query in enumerate(plan['queries'], 1):
            print(f'{i:02}  {query}')
        return
    with store.connect(ADMIN) as db:
        if action == 'run':
            pending = db.execute('SELECT batch FROM search_batches WHERE topic=? AND publication IS NULL',
                                 (name,)).fetchone()
            if pending:
                mode = db.execute('SELECT filters FROM search_terms WHERE batch=? AND pos=1',
                                  (pending['batch'],)).fetchone()[0]
                if (mode == '招聘·最新') != jobs:
                    raise ValueError(f"同主题还有未完成批次，请先 resume {pending['batch']}")
                name = pending['batch']
                print('继续未完成的同主题批次，沿用已保存的搜索词。')
            else:
                plan = load_plan(name, jobs)
                plan['created'] = now()
                name = f"{datetime.now():%Y-%m-%d_%H%M%S_%f}_{name}_搜索"
                if jobs:
                    name = name.removesuffix('_搜索') + '_招聘_搜索'
                with db:
                    store.create_batch(db, name, plan)
        batch = store.get_batch(db, name)
        print(name, flush=True)
        if batch['publication'] is None and action != 'merge':
            collect(db, batch)
        with db:
            terms = store.publish(db, name)
        report(db, name, terms)
    return name


def status():
    with store.connect(ADMIN, readonly=True) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='collection_events'").fetchone():
            last = db.execute('SELECT * FROM collection_events ORDER BY seq DESC LIMIT 1').fetchone()
            if reason := pacing.pause_reason(last, time.time()):
                print(reason)
        counts = dict(db.execute('SELECT status,count(*) FROM collection_status GROUP BY status'))
        captured = db.execute('SELECT count(*) FROM capture').fetchone()[0]
        print(f'全库 {sum(counts.values())} 篇，已有详情 {captured} 篇。')
        print('，'.join(f'{k} {v} 篇' for k,v in counts.items()))
        for row in db.execute("""SELECT batch,count(hit_count),count(*),publication,screened
                FROM search_batches JOIN search_terms USING(batch)
                WHERE legacy=0 GROUP BY batch ORDER BY created DESC"""):
            name, done, total, published, screened = row
            if not published:
                progress = f'搜索进度 {done}/{total} 组'
            elif not screened:
                pending = db.execute('SELECT count(*) FROM batch_notes WHERE batch=? AND decision IS NULL',
                                     (name,)).fetchone()[0]
                progress = f'待初筛 {pending} 篇'
            else:
                pending = db.execute('SELECT count(*) FROM fetch_queue WHERE batch=? AND reuse=0',
                                     (name,)).fetchone()[0]
                progress = f'仍需首次采集 {pending} 篇'
            print(name, progress)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    actions.add_parser('init', help='初始化本地目录和空库，可重复执行')
    actions.add_parser('status', help='查看批次进度')
    actions.add_parser('confirm', help='确认已手动处理登录或验证')
    for action, help_text in [('preview','预览搜索词'), ('run','开始或继续搜索'),
                              ('resume','按批次续搜'), ('merge','离线合并批次')]:
        sub = actions.add_parser(action, help=help_text)
        if action in ('preview','run'):
            sub.add_argument('--jobs', action='store_true', help='招聘专搜，按最新排序并采全量评论')
        sub.add_argument('name', help='主题名' if action in ('preview','run') else '批次名')
    config = actions.add_parser('configure', help='配置主题并预览')
    config.add_argument('name', help='主题名，面经模式下填写公司名')
    config.add_argument('-q','--query', action='append', help='自定义搜索词，可重复，默认使用主题名')
    config.add_argument('--limit', type=int, default=20, help='每词最多 1 到 20 条')
    config.add_argument('--latest', action='store_true', help='按最新排序')
    config.add_argument('--goal', help='初筛目标')
    config.add_argument('--comments', choices=['sample','full','interview'])
    config.add_argument('--interview', action='store_true', help='采用面经搜索模板')
    config.add_argument('--team', action='append', help='目标团队，可重复')
    config.add_argument('--plan', action='append', help='人才计划，可重复')
    args = parser.parse_args()
    try:
        if args.action == 'init':
            return initialize()
        if args.action == 'confirm':
            with pacing.access(ADMIN, '人工确认', ''):
                print('已记录人工处理完成，尚未启动采集')
            return
        if args.action == 'status':
            return status()
        if args.action == 'configure':
            return configure(args)
        if args.action == 'preview':
            return run(args.action, args.name, getattr(args, 'jobs', False))
        # 同一时间只允许一个搜索进程分配全局编号。
        BATCHES.mkdir(exist_ok=True)
        fd = os.open(BATCHES, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            run(args.action, args.name, getattr(args, 'jobs', False))
        finally:
            os.close(fd)
    except BlockingIOError:
        parser.error('已有采集任务正在运行')
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
