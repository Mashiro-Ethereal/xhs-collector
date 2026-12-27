"""跨进程调度 OpenCLI 操作与单篇媒体下载。仅在线入口和人工确认会写入。"""
import fcntl
import json
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime

import search_db as store

SEARCH_INTERVAL = 10
DETAIL_INTERVAL = 60
LIMIT_PAUSE_SECONDS = 600
REST_EVERY = 20
REST_SECONDS = 300


class Pause(ValueError):
    pass


def restriction(message):
    text = str(message)
    if re.search(r'需要验证|请完成验证|验证码|滑块验证|安全验证|security verification|captcha|verification required', text, re.I):
        return '需要验证'
    if re.search(r'需要登录|登录后查看|请登录|登录失效|LOGIN_REQUIRED|AUTH_REQUIRED|login wall', text, re.I):
        return '需要登录'
    if '300013' in text:
        return '限流 300013'
    if 'HTTP 429' in text:
        return '限流 HTTP 429'
    if re.search(r'限流|请求过多|访问频繁|too many requests|rate_limit', text, re.I):
        return '限流'
    if re.search(r'页面受限|安全限制|访问链接异常|SECURITY_BLOCK|risk control', text, re.I):
        return '页面受限'
    return ''


def cli_error(message):
    blocked = restriction(message)
    if blocked:
        return Pause(blocked)
    code = message.get('code') if isinstance(message, dict) else None
    if re.fullmatch('[A-Z0-9_]{1,60}', str(code or '')):
        return ValueError(f'OpenCLI 请求失败 {code}')
    return ValueError('OpenCLI 请求失败')


def pause_reason(prev, now):
    if prev and prev['gate']:
        return prev['gate'] + '，人工处理后执行 python3 scripts/search.py confirm'
    if prev and prev['until_at'] > now:
        when = datetime.fromtimestamp(prev['until_at']).astimezone().isoformat(timespec='seconds')
        return '限流暂停至 ' + when + '，届时再评估'
    return ''


@contextmanager
def access(admin, kind, target):
    # 调度锁跨越整个浏览器操作，等待期间不占 SQLite 写锁。
    fd = os.open(admin, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with store.connect(admin) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS collection_events(
                seq INTEGER PRIMARY KEY, kind TEXT, target TEXT, started REAL, finished REAL,
                wait REAL, error TEXT, gate TEXT, until_at REAL, details INTEGER, metrics TEXT)""")
            prev = db.execute('SELECT * FROM collection_events ORDER BY seq DESC LIMIT 1').fetchone()
            direct = kind in ('原图直取','评论附图')
            now = time.time()
            due = now
            count = prev['details'] if prev else 0
            if kind == '人工确认':
                if not prev or not prev['gate']:
                    raise ValueError('没有等待人工确认的任务')
            elif reason := pause_reason(prev, now):
                raise Pause(reason)
            if prev and not direct and kind != '人工确认':
                last = db.execute("""SELECT * FROM collection_events
                                     WHERE kind NOT IN ('人工确认','原图直取','评论附图')
                                     ORDER BY seq DESC LIMIT 1""").fetchone()
                if last:
                    due = max(due, last['started'] + (SEARCH_INTERVAL if last['kind']=='搜索' else DETAIL_INTERVAL))
                detail = db.execute("""SELECT * FROM collection_events WHERE kind NOT IN ('搜索','人工确认','原图直取','评论附图')
                                       ORDER BY seq DESC LIMIT 1""").fetchone()
                if detail:
                    due = max(due, detail['started'] + DETAIL_INTERVAL)
                    if detail['details'] % REST_EVERY == 0:
                        due = max(due, (detail['finished'] or detail['started']) + REST_SECONDS)
                if due > now:
                    print(f'{kind} 等待 {due-now:.1f} 秒', flush=True)
                    time.sleep(due-now)
            started = time.time()
            if not direct and kind not in ('搜索','人工确认'):
                count += 1
            with db:
                seq = db.execute("""INSERT INTO collection_events(kind,target,started,wait,gate,until_at,details)
                                    VALUES(?,?,?,?,'',0,?)""", (kind,target,started,started-now,count)).lastrowid
            metrics = {}
            error = gate = ''
            until = 0
            try:
                yield metrics
            except Exception as exc:
                # TimeoutExpired 含完整命令及检测脚本，其中的风控关键词并非页面响应。
                block = restriction(exc) if isinstance(exc, ValueError) else ''
                error = block or (str(exc)[:120] if isinstance(exc,ValueError) else type(exc).__name__)
                if block.startswith('限流'):
                    until = time.time() + LIMIT_PAUSE_SECONDS
                    raise Pause(f'{block}，已停止，{LIMIT_PAUSE_SECONDS//60} 分钟后再评估') from exc
                if block:
                    gate = block
                    raise Pause(block + '，已停止，人工处理后执行 python3 scripts/search.py confirm') from exc
                raise
            finally:
                with db:
                    db.execute("""UPDATE collection_events SET finished=?,error=?,gate=?,until_at=?,metrics=?
                                  WHERE seq=?""",(time.time(),error,gate,until,json.dumps(metrics,ensure_ascii=False),seq))
    finally:
        os.close(fd)
