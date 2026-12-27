"""按通用初筛队列采集小红书详情，或离线核对、补采评论。"""
import argparse
import fcntl
import json
import os
import re
import subprocess
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import pacing
import search_db as store
import sqlite3
import search
from detail_media import ensure_media, media_plan
from search import now, read, write


def same_note(url, uid):
    u = urlsplit(url)
    return (u.scheme == 'https' and u.hostname in ('www.xiaohongshu.com', 'xiaohongshu.com')
            and u.path.rstrip('/').split('/')[-1] == uid)


def queue(folder, numbers):
    name = folder.name
    selected = set(numbers)
    with store.connect(search.ADMIN, readonly=True) as db:
        if not store.get_batch(db, name)['screened']:
            raise ValueError('初筛尚未完成')
        mode = store.inputs(db, name, '搜索配置').get('评论模式', 'sample')
        rows = []
        for item in db.execute("""SELECT n,id,title,url FROM fetch_queue WHERE batch=?
                ORDER BY reuse,CASE decision WHEN '优先采集' THEN 0 ELSE 1 END,n""", (name,)):
            if selected and item['n'] not in selected:
                continue
            uid = item['id']
            if not re.fullmatch('[a-f0-9]{24}', uid) or not same_note(item['url'], uid):
                raise ValueError('笔记 ID 与链接不一致')
            rows.append(dict(item, full_comments=mode == 'full', interview=mode == 'interview', hits=store.history(db, name, uid)))
    if selected.difference(row['n'] for row in rows):
        raise ValueError('指定编号不在本批采集或复用范围内')
    return rows


def call(*args):
    if args[0] == 'browser':
        return command(*args)
    kind = {'comments':'零评论核对', 'download':'媒体补取'}[args[1]]
    with pacing.access(search.ADMIN, kind, urlsplit(args[2]).path.split('/')[-1]):
        return command(*args)


def command(*args):
    p = subprocess.run([search.TOOLS / 'node_modules/.bin/opencli', *args],
                       env={**os.environ, 'OPENCLI_CONFIG_DIR': str(search.ADMIN / 'opencli')},
                       capture_output=True, timeout=180)
    try:
        response = json.loads(p.stdout)
    except ValueError:
        response = {}
    if p.returncode or not isinstance(response, dict) or not response.get('ok'):
        error = response.get('error') if isinstance(response,dict) else None
        raise pacing.cli_error(error or (p.stdout+p.stderr).decode(errors='replace'))
    return response


@lru_cache(maxsize=1)
def script():
    module = search.TOOLS / 'node_modules/@jackwener/opencli/clis/xiaohongshu/download.js'
    source = f"import {{buildDownloadExtractJs as extract}} from {json.dumps(module.as_uri())};console.log(extract('NOTEID'))"
    js = subprocess.run(['node', '--input-type=module', '-e', source], capture_output=True,
                        text=True, check=True, timeout=20).stdout.strip().rstrip(';')
    reader = Path(__file__).with_name('read.js').read_text().strip()
    return f"""(async()=>{{
        const blocked = () => {{
            const t=document.body?.innerText || '';
            if(/请完成验证|滑块验证|安全验证|security verification|captcha/i.test(t))return '需要验证';
            if(/登录后查看|请登录/.test(t))return '需要登录';
            if(/300013/.test(t)||location.search.includes('error_code=300013'))return '限流 300013';
            if(/请求过多|访问频繁|too many requests/i.test(t))return '限流';
            if(/安全限制|访问链接异常/.test(t))return '页面受限';
            return '';
        }};
        if(blocked()) return {{error:blocked()}};
        if(!document.querySelector('#noteContainer')) {{
            const text=document.body?.innerText?.trim();
            return {{error:!text?'页面空白':/页面不见了|笔记不存在|无法浏览/.test(text)?'原帖不可访问':'非笔记页面'}};
        }}
        const note = await {reader};
        if(blocked()||note.error)return {{error:blocked()||note.error}};
        const source = {js};
        if(source.securityBlock) return {{error:'页面受限'}};
        if(source.noteId !== 'NOTEID') return {{error:'非笔记页面'}};
        return {{...note, media:source.media}};
    }})()"""


def page(row, recheck):
    options = dict(recheck=recheck, interview=bool(row.get('interview')), searchTitle=row.get('title') or '', previousLimit=row.get('commentLimit') or 0,
                   forceFull=bool(row.get('full_comments') or (recheck and not row.get('commentLimit'))))
    code = script().replace('NOTEID', row['id']).replace(
        '/*DETAIL_OPTIONS*/', '{blocked,...' + json.dumps(options) + '}')
    session = ('browser', '--session', 'xhs-detail')
    with pacing.access(search.ADMIN, '评论复查' if recheck else '详情', row['id']) as metrics:
        start = time.monotonic()
        call(*session, 'open', row['url'], '--window', 'background')
        metrics['openMs'] = round(1000*(time.monotonic()-start))
        time.sleep(1.3)
        response = call(*session, 'eval', code, '--window', 'background')
        v = validate(response, row)
        metrics.update(v.get('readStats', {}), visible=len(v['items']), limit=v.get('commentLimit',0))
        return response


def validate_comments(items, author, legacy=False):
    if not isinstance(items, list):
        raise ValueError('缺少评论列表')
    seen, tops = set(), set()
    for i, x in enumerate(items, 1):
        uid = x['id']
        if (not uid or uid in seen or (not legacy and x['rank'] != i) or not x['userId']
                or x['is_author'] is not (x['userId'] == author)
                or not isinstance(x['images'], list) or not isinstance(x['text'], str)
                or not isinstance(x['is_reply'], bool)
                or (x['parent'] not in tops if x['is_reply'] else x['parent'] != uid)):
            raise ValueError(f'评论 {i} 的编号、归属、内容或回复关系异常')
        seen.add(uid)
        if not x['is_reply']:
            tops.add(uid)


def validate(response, row, legacy=False):
    v = response.get('data')
    if isinstance(v,dict) and v.get('error'):
        error = v['error']
        reason = pacing.restriction(error)
        if reason:
            raise pacing.Pause(reason)
        if error in ('页面空白','非笔记页面','原帖不可访问'):
            raise ValueError(error)
    if not response.get('ok') or not isinstance(v, dict) or v.get('error') or not v.get('authorID'):
        raise ValueError('页面无法读取')
    authors = {key.split('/')[-1] for hit in row['hits'] if (key := store.author_key(hit))}
    if not same_note(v['url'], row['id']) or (authors and v['authorID'] not in authors):
        raise ValueError('页面笔记 ID 或作者与搜索记录不一致')
    if (not isinstance(v['title'], str) or not isinstance(v['content'], str)
            or not (v['title'].strip() or v['content'].strip()) or not isinstance(v['remaining'], list)
            or not isinstance(v['end'], bool) or not isinstance(v['interactCount'], str)
            or not isinstance(v['comments'], str) or not isinstance(v['slides'], list)):
        raise ValueError('页面正文或评论状态缺失')
    validate_comments(v['items'], v['authorID'], legacy)
    limit = v.get('commentLimit', 0)
    if type(limit) is not int or limit not in (0, 5, 20) or (limit and len(v['items']) > limit):
        raise ValueError('评论采样范围与实际条数不符')
    return v


def merge(old, new):
    by_id = {x['id']: x for x in old}
    result = old.copy()
    for x in new:
        prev = by_id.get(x['id'])
        if prev is None:
            result.append(dict(x, rank=len(result)+1))
        elif prev['userId'] != x['userId'] or prev['parent'] != x['parent']:
            raise ValueError('同一评论的作者或父评论发生变化')
    return result


def publish(folder, body, items, online):
    # 先写页面快照，再从快照发布两个阅读文件。中断后可离线重放。
    for name, expected in [('评论.json', items), ('正文.json', body)]:
        path = folder / name
        if path.exists():
            saved = read(path)
            if saved == expected:
                continue
            if name == '评论.json':
                if saved != items[:len(saved)]:
                    raise ValueError('评论归档与页面快照冲突，保留原编号待核对')
            elif any(saved.get(k) != body[k] for k in ('authorID', 'title', 'content')):
                raise ValueError('正文与页面快照冲突，保留原文待核对')
        if not online:
            raise ValueError(name + ' 缺失或与快照不同')
        write(path, expected)


def reviewed(body, items, response, row):
    # 早期补采脚本曾把归档编号写回部分复核页，对这类快照仅在合并后核验编号。
    v = validate(response, row, legacy='rechecked' not in response)
    if body['authorID'] != v['authorID']:
        raise ValueError('复核页与原作者不符')
    # 多次补采时，保留各轮新增的评论，即使最新页面已不再展示。
    if '新增评论' in response:
        items = items + response['新增评论']
        validate_comments(items, body['authorID'])
        if merge(items, v['items']) != items:
            raise ValueError('复核记录缺少本次新增评论')
    else:
        items = merge(items, v['items'])
        validate_comments(items, body['authorID'])
    updated = body.copy()
    if 'commentLimit' in body:
        updated['commentLimit'] = v.get('commentLimit', 0)
    updated.update({k: v[k] for k in ('remaining', 'end', 'interactCount', 'comments')})
    if 'rechecked' in response:
        updated['rechecked'] = response['rechecked']
    return updated, items, v


def load(folder, row, online):
    first = folder / '页面.json'
    latest = folder / '页面复核.json'
    if online:
        folder.mkdir(parents=True, exist_ok=True)
    if first.exists():
        response = read(first)
        v = validate(response, row)
    elif online:
        if any((folder / f).exists() for f in ('正文.json', '评论.json', '页面复核.json')):
            raise ValueError('原始页面丢失，保留现有归档待核对')
        response = page(row, False)
        v = validate(response, row)
        media_plan(v)
        response['captured'] = now()
        write(first, response)
    else:
        raise ValueError('缺少页面快照')
    body = {k: value for k, value in v.items() if k != 'items'}
    items = v['items']
    prev = read(folder / '正文.json') if (folder / '正文.json').exists() else {}
    body['captured'] = response.get('captured') or prev.get('captured') or now()
    if latest.exists():
        if prev.get('rechecked'):
            body['rechecked'] = prev['rechecked']
        body, items, v = reviewed(body, items, read(latest), row)
    elif prev.get('rechecked'):
        raise ValueError('评论复核快照丢失，保留已有评论待核对')
    publish(folder, body, items, online)
    return body, items, v


def gaps(folder, row, v, archived, online, retry=False):
    count = v['interactCount'].strip()
    visible = len(v['items'])
    issues = []
    if archived > visible:
        issues.append(f'归档中有 {archived-visible} 条评论本次页面未显示')
    total = re.fullmatch(r'共\s*(\d+)\s*条评论', v['comments'].strip())
    counts = {int(t) for t in [count, total[1] if total else ''] if t.isdecimal()}
    limit = v.get('commentLimit')
    if limit:
        # 页面总数大于采样上限、尚未到底、仍有折叠回复均不代表漏采。
        if counts and {min(limit, n) for n in counts} != {visible}:
            issues.append(f'应采前 {min(limit, max(counts))} 条评论，本次读到 {visible} 条')
        elif not counts and visible < limit and not v['end'] and not (count == '评论' and not visible):
            issues.append('评论不足采样上限，无法确认页面总数')
        return issues
    if v['remaining']:
        issues.append(f"还有 {len(v['remaining'])} 处回复未展开")
    if count in ('评论', '0') and not visible and (not total or int(total[1]) == 0):
        path = folder / '评论复核.json'
        if online and (retry or not path.exists()):
            data = call('xiaohongshu', 'comments', row['url'], '--limit', '50',
                        '--with-replies', 'true', '--window', 'background', '-f', 'json')
            write(path, data)
        check = read(path) if path.exists() else {}
        if not check.get('ok') or check.get('data') != []:
            issues.append('零评论未通过独立复核')
        return issues
    if not counts:
        issues.append('无法确认评论总数')
    elif counts != {visible}:
        issues.append(f"页面标注 {'/'.join(map(str, sorted(counts)))} 条，本次读到 {visible} 条")
    if not v['end']:
        issues.append('未确认已翻到底')
    return issues


def process(folder, row, action, entries, metrics=None):
    online = action != 'check'
    if metrics is None:
        metrics = {}
    if action in ('comments','zero') and not (folder / '页面.json').exists():
        raise ValueError('请先运行 run 采集详情')
    metrics['phase'] = '读取快照' if (folder / '页面.json').exists() else '读取详情'
    body, items, v = load(folder, row, online)
    metrics['snapshot'] = body['captured']
    metrics['phase'] = '评论核对'
    issues = gaps(folder, row, v, len(items), action == 'zero')
    latest = folder / '页面复核.json'
    added = 0
    zero = '零评论未通过独立复核' in issues and not (folder/'评论复核.json').exists()
    upgrade = row.get('full_comments') and v.get('commentLimit')
    if upgrade:
        issues.append('已有归档只含抽样评论，需全量复查')
    if issues and action == 'comments' and zero:
        issues = gaps(folder, row, v, len(items), True)
    elif issues and action == 'comments':
        response = page(dict(row, commentLimit=v.get('commentLimit')), True)
        response['rechecked'] = now()
        new_body, merged, v = reviewed(body, items, response, row)
        added = len(merged) - len(items)
        for name, obj in [('正文初次.json', body), ('评论初次.json', items)]:
            if not (folder / name).exists():
                write(folder / name, obj)
        original = read(folder / '页面.json')['data']['items']
        response['新增评论'] = merged[len(original):]
        write(latest, response)
        body, items = new_body, merged
        publish(folder, body, items, True)
        issues = gaps(folder, row, v, len(items), False)
    metrics['phase'] = '媒体'
    started = time.monotonic()
    try:
        files = ensure_media(folder, row, body, items, entries, call if online else None, v['items'])
    finally:
        metrics['mediaMs'] = round(1000*(time.monotonic()-started))
    metrics['phase'] = '归档'
    replies = sum(x['is_reply'] for x in items)
    capture = (row['id'], body['captured'], sum(kind == 'image' for _, kind, _ in files),
               len(items)-replies, replies, body['comments'], len(body['remaining']))
    status = '评论抽样' if v.get('commentLimit') else '完整'
    result = {'状态': '评论待核对' if issues else status, '归档评论': len(items),
              '本次新增评论': added, '页面可见': len(v['items']), '问题': issues}
    if action == 'run' and issues:
        if zero:
            result['复查'] = 'zero'
        elif upgrade or (not latest.exists() and '零评论未通过独立复核' not in issues
              and (v.get('commentLimit') or v['remaining'] or not v['end'])):
            # 已到底且只差页面显示数的全量帖，保留差额，按需手动核对。
            result['复查'] = 'comments'
    return result, capture, files


def record(db, batch, uid, action, result, capture, files, metrics=None):
    with db:
        if capture:
            db.execute("""INSERT INTO capture VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                captured=excluded.captured,images=excluded.images,top_level=excluded.top_level,
                replies=excluded.replies,display_total=excluded.display_total,remaining=excluded.remaining""",
                capture)
            store.save_media(db, uid, files)
        store.log_result(db, batch, uid, now(), action, result)
        if metrics is not None:
            db.execute("""CREATE TABLE IF NOT EXISTS fetch_steps(
                seq INTEGER PRIMARY KEY REFERENCES fetch_log, started REAL, finished REAL,
                phase TEXT, snapshot TEXT, media_ms INTEGER, pending TEXT)""")
            db.execute("""INSERT INTO fetch_steps VALUES(last_insert_rowid(),?,?,?,?,?,?)""",
                       (metrics['started'],time.time(),metrics['phase'],metrics.get('snapshot'),
                        metrics.get('mediaMs'),result.get('复查')))


def run(folder, action, numbers):
    return run_rows(folder, action, queue(folder, numbers))


def run_rows(folder, action, rows):
    root = search.ADMIN / 'notes'
    results = {}
    online = action != 'check'
    if online:
        root.mkdir(parents=True, exist_ok=True)
    fd = os.open(root, os.O_RDONLY) if online else None
    paused = False
    try:
        if online:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with store.connect(search.ADMIN, readonly=not online) as db:
            # 首轮只读一次详情，按篇提交。中断后通过快照和缺口重建剩余任务。
            tasks = [(row, action) for row in rows]
            for row, step in tasks:
                uid, n = row['id'], row['n']
                entries = {i:(kind,size) for i,kind,size in db.execute(
                    'SELECT pos,kind,bytes FROM capture_media WHERE id=?', (uid,))}
                capture = files = None
                metrics = dict(started=time.time(),phase='检查')
                try:
                    result, capture, files = process(root / uid, row, step, entries, metrics)
                except (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
                    error = str(exc) if isinstance(exc, (ValueError, OSError, KeyError)) else type(exc).__name__
                    result = {'状态': '异常', '问题': [error]}
                    # 明确限制、登录、验证或系统级故障停止整批。单篇资料异常保留断点。
                    paused = online and (isinstance(exc, (pacing.Pause, OSError, subprocess.SubprocessError))
                                         or bool(pacing.restriction(error))
                                         or (metrics['phase'] != '媒体' and error.startswith('OpenCLI')))
                results[uid] = result['状态']
                if online:
                    record(db, folder.name, uid, step, result, capture, files, metrics)
                    if result['状态'] == '异常' and step in ('comments','zero'):
                        # 失败历史和退出码仍保留。只有旧快照与媒体均通过离线检查，才恢复可研判状态。
                        try:
                            saved, old_capture, old_files = process(root / uid, row, 'check', entries)
                        except (ValueError, OSError, KeyError, TypeError, AttributeError):
                            pass
                        else:
                            record(db, folder.name, uid, '离线核对', saved, old_capture, old_files)
                if result.get('复查'):
                    tasks.append((row, result['复查']))
                if result['问题'] or result.get('本次新增评论'):
                    print(f"#{n} {step} {result['状态']}", *result['问题'], f"新增评论 {result.get('本次新增评论', 0)}", flush=True)
                if paused:
                    print('本批已暂停，处理后重新执行原命令。')
                    break
    finally:
        if fd is not None:
            os.close(fd)
    totals = Counter(results.values())
    print(f'共 {len(rows)} 篇，已检查 {len(results)} 篇，{dict(totals)}')
    return 1 if totals['异常'] else 2 if totals['评论待核对'] else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check', 'run', 'comments'])
    parser.add_argument('batch', help='采集批次下以 _搜索 结尾的目录名')
    parser.add_argument('numbers', nargs='*', type=int, help='可选，只处理指定全局编号')
    parser.add_argument('--finish',action='store_true',help='采集后进入面经整理，打印下一步待办')
    args = parser.parse_args()
    if args.finish and args.action == 'check':
        parser.error('check 只做离线核对')
    if Path(args.batch).name != args.batch:
        parser.error('只填写批次目录名')
    try:
        result = run(search.BATCHES / args.batch, args.action, args.numbers)
        if args.finish and result in (0, 2):
            import finish
            return finish.run(args.batch, args.numbers) or result
        return result
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        parser.exit(1,f'流程中止，{exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
