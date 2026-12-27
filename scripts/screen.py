"""列出候选、按编号选帖，或分批提交逐篇初筛结果。"""
import argparse
import json
import sys
import sqlite3
from pathlib import Path
import search_db as store

import search

CHOICES = ('优先采集', '普通采集', '排除')
REUSE = '复用详情'
PAGE = 25


def candidate(db, batch, note):
    hits = store.history(db, batch, note['id'])
    current = [h for h in hits if h['batch'] == batch]
    if not current:
        raise ValueError('当前候选与命中记录不一致')
    latest = current[-1]
    related = db.execute("""SELECT n.n,h.title FROM search_hits h JOIN notes n USING(id)
        JOIN search_batches b USING(batch) WHERE author_key=? AND h.id<>?
        AND b.publication <= (SELECT publication FROM search_batches WHERE batch=?)
        ORDER BY b.publication DESC,h.pos DESC,h.ordinal DESC""",
        (store.author_key(latest), note['id'], batch))
    others = {}
    for n, title in related:
        others.setdefault(n, title)
        if len(others) == 3:
            break
    return {
        '编号': note['n'], '标题': latest['title'], '发布时间': latest['published_at'] or '',
        '本批命中次数': len(current),
        '本批命中': [[h['query'], h['rank']] for h in current],
        '历史命中': [[h['query'], h['rank']] for h in hits if h['batch'] != batch],
        '同作者其他笔记': [list(pair) for pair in others.items()],
    }


def validate(entries, allowed):
    if not isinstance(entries, list):
        raise ValueError('请提交 JSON 数组')
    checked = {}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {'编号', '决策', '理由'}:
            raise ValueError('每篇只填写编号、决策、理由')
        n, choice, why = entry['编号'], entry['决策'], entry['理由']
        if type(n) is not int or n not in allowed or n in checked:
            raise ValueError(f'编号 {n} 重复或不在当前待筛范围内')
        if choice not in CHOICES or not isinstance(why, str) or not why.strip():
            raise ValueError(f'#{n} 需要有效决策和具体理由')
        checked[n] = entry
    return checked


def run(folder, entries=None, *, selected=None):
    name = folder.name
    with store.connect(search.ADMIN) as db:
        db.execute('BEGIN IMMEDIATE')
        batch = store.get_batch(db, name)
        if not batch['publication']:
            raise ValueError('搜索尚未完成')
        store.verify(db, name)
        prompt = batch['prompt']
        if prompt is None:
            if entries is not None:
                raise ValueError('请先运行 prepare')
            prompt = Path(__file__).with_name('screen.md').read_text(encoding='utf-8')
            db.execute('UPDATE search_batches SET prompt=? WHERE batch=?', (prompt, name))
            if store.inputs(db, name, '搜索配置').get('类型') == '面经' or name.endswith('_招聘_搜索'):
                store.put_inputs(db, name, '求职偏好', store.settings(db, '初筛偏好'))

        # 其他批次完成详情采集后，复用现有归档。已经做出的初筛判断仍保留。
        db.execute("""UPDATE batch_notes SET decision=?,reason='已有本地详情'
            WHERE batch=? AND decision IS NULL AND id IN (SELECT id FROM capture)""", (REUSE, name))
        notes = {r['n']: r for r in db.execute("""SELECT n.n,n.id,m.decision FROM batch_notes m
            JOIN notes n USING(id) WHERE batch=? ORDER BY n.n""", (name,))}
        pending = [n for n, r in notes.items() if r['decision'] is None]
        if selected is not None:
            if batch['screened']:
                raise ValueError('本批已完成筛选')
            if set(selected) - set(pending):
                raise ValueError('请只选择当前待筛选的编号')
            keep = set(selected)
            for n in pending:
                choice = '普通采集' if n in keep else '排除'
                db.execute('UPDATE batch_notes SET decision=?,reason=? WHERE batch=? AND id=?',
                           (choice, '手动选择' if n in keep else '未选中', name, notes[n]['id']))
            pending = []
        if entries is not None:
            if not entries:
                raise ValueError('提交内容为空')
            decisions = validate(entries, pending[:PAGE])
            for n, item in decisions.items():
                db.execute('UPDATE batch_notes SET decision=?,reason=? WHERE batch=? AND id=?',
                           (item['决策'], item['理由'], name, notes[n]['id']))
            pending = [n for n in pending if n not in decisions]
        if not pending:
            db.execute('UPDATE search_batches SET screened=coalesce(screened,?) WHERE batch=?',
                       (search.now(), name))
            stats = dict(db.execute('SELECT decision,count(*) FROM batch_notes WHERE batch=? GROUP BY decision',
                                    (name,)))
            size = db.execute('SELECT count(*) FROM fetch_queue WHERE batch=? AND reuse=0', (name,)).fetchone()[0]
            print(f'初筛完成，共 {len(notes)} 篇，{stats}，采集队列 {size} 篇。')
            return
        config = store.inputs(db, name, '搜索配置')
        if prefs := store.inputs(db, name, '求职偏好'):
            config['求职偏好'] = prefs
        page = [candidate(db, name, notes[n]) for n in pending[:PAGE]]
    print(prompt)
    print('批次', name, '剩余', len(pending), '篇。本批命中和历史命中按 [搜索词, 排名] 列出。')
    print(json.dumps(config, ensure_ascii=False))
    for note in page:
        print(json.dumps(note, ensure_ascii=False))


def list_notes(name):
    with store.connect(search.ADMIN, readonly=True) as db:
        if not store.get_batch(db, name)['publication']:
            raise ValueError('搜索尚未完成')
        for n, title, state in db.execute("""SELECT n.n,n.title,
                coalesce(m.decision,CASE WHEN c.id IS NULL THEN '待筛选' ELSE '复用详情' END)
                FROM batch_notes m JOIN notes n USING(id) LEFT JOIN capture c USING(id)
                WHERE m.batch=? ORDER BY n.n""", (name,)):
            print(n, state, ' '.join(title.split()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['list', 'select', 'prepare', 'submit'], help='准备或继续初筛，提交当前页判断')
    parser.add_argument('batch', help='采集批次下以 _搜索 结尾的目录名')
    parser.add_argument('numbers', nargs='*', type=int, help='select 保留这些编号，排除其余待筛选项')
    args = parser.parse_args()
    if args.numbers and args.action != 'select':
        parser.error('只有 select 接受编号')
    if Path(args.batch).name != args.batch:
        parser.error('只填写批次目录名')
    try:
        if args.action == 'list':
            return list_notes(args.batch)
        if args.action == 'select':
            if not args.numbers:
                parser.error('请提供要保留的编号')
            return run(search.BATCHES / args.batch, selected=args.numbers)
        entries = json.load(sys.stdin) if args.action == 'submit' else None
        if args.action == 'submit' and not isinstance(entries, list):
            raise ValueError('请提交 JSON 数组')
        run(search.BATCHES / args.batch, entries)
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
