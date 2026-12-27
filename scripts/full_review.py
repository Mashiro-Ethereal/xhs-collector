"""Codex 全文研判。准备本地原始材料，校验双线判断和逐条来源，分版本提交。"""
import argparse
import fcntl
import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path

import fetch
import search
import search_db as store
from detail_media import ensure_media

SCHEMA = Path(__file__).with_suffix('.sql')
IDENTITY = '公司 部门 团队 人才计划 岗位 研究方向'.split()
FIELDS = IDENTITY + ('工作地点 招聘性质 候选人背景 投递渠道 投递时间 简历筛选 面试流程 面试风格 '
                     '面试结果 团队业务 基模核心程度 研究自由度 算力资源 论文发表 工作强度 导师风格 '
                     '实习要求 实习体验 转正机会 HC 转正要求 薪资待遇 其他').split()
VOICES = '作者自述 招聘者自述 转述 读者评论 作者推测 读者推测 研判推断'.split()


def initialize():
    with store.connect(search.ADMIN) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='review_versions'").fetchone():
            return
        db.executescript(SCHEMA.read_text(encoding='utf-8'))
        if db.execute('PRAGMA foreign_key_check').fetchone() or db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('数据库完整性检查失败')


def select_notes(db, batch=None, number=None, pending=False):
    sql = ('SELECT * FROM review_queue s WHERE 1' if pending
           else 'SELECT * FROM review_status s WHERE 1')
    args = []
    if batch:
        if not db.execute('SELECT 1 FROM search_batches WHERE batch=?', (batch,)).fetchone():
            raise ValueError('未找到批次')
        sql += ' AND EXISTS(SELECT 1 FROM batch_notes b WHERE b.batch=? AND b.id=s.id)'
        args.append(batch)
    if number is not None:
        sql += ' AND n=?'
        args.append(number)
    sql += " ORDER BY CASE state WHEN '待更新' THEN 0 WHEN '待研判' THEN 1 ELSE 2 END,n"
    if pending:
        sql += ' LIMIT 1'
    rows = db.execute(sql,args).fetchall()
    if number is not None and not rows:
        raise ValueError('指定笔记没有已采集详情，或不在所选批次')
    return rows


def status(batch=None):
    with store.connect(search.ADMIN, readonly=True) as db:
        rows = select_notes(db,batch)
        counts = Counter(r['state'] for r in rows)
        print(f'有详情 {len(rows)} 篇。' + '，'.join(f'{s} {n} 篇' for s,n in counts.items()))
        pending = [str(r['n']) for r in rows if r['state'] in ('待研判','待更新','采集异常')]
        if pending:
            print('待处理编号（最多列出 30 篇）', ' '.join(pending[:30]))


@contextmanager
def archive_lock():
    # 与 fetch 的独占锁配合，读取或提交期间不切换评论快照。
    root = search.ADMIN / 'notes'
    fd = os.open(root, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        yield root
    finally:
        os.close(fd)


def material(db, row, root):
    if row['state'] == '采集异常':
        raise ValueError('最近一次采集异常，请先恢复采集')
    uid = row['id']
    folder = root / uid
    hits = [dict(h) for h in db.execute("""SELECT author_url,published_at FROM search_hits
        JOIN search_batches USING(batch) WHERE id=? AND publication IS NOT NULL
        ORDER BY publication DESC,pos DESC,ordinal DESC""", (uid,))]
    note = dict(id=uid,hits=hits)
    body, comments, visible = fetch.load(folder,note,False)
    entries = {i:(kind,size) for i,kind,size in db.execute(
        'SELECT pos,kind,bytes FROM capture_media WHERE id=?', (uid,))}
    files = ensure_media(folder,note,body,comments,entries)
    gaps = fetch.gaps(folder,note,visible,len(comments),False)
    if (len(comments) != row['comments'] or body['captured'] != row['captured']
            or '，'.join(gaps) != row['issue']):
        raise ValueError('本地资料与采集记录不一致，请先完成详情采集')
    return describe(row, folder, hits, body, comments, files, gaps)


def describe(row, folder, hits, body, comments, files, gaps):
    sources = {}
    media = {}

    def add_source(label, comment=None, path=None):
        relative = None
        if path:
            relative = str(path.relative_to(folder))
            media[label] = str(path)
        sources[label] = (comment['id'] if comment else None, relative,
                          comment['is_author'] if comment else True)

    if body['title'].strip():
        add_source('标题')
    if body['content'].strip():
        add_source('正文')
    for pos, kind, _ in files:
        video = kind == 'video'
        path, = [p for p in (folder / '图片').glob(f'图{pos}.*') if (p.suffix=='.mp4') == video]
        add_source(('视频' if video else '图') + str(pos), path=path)
    ranks = {x['id']:x['rank'] for x in comments}
    discussion = []
    readers = {}
    names = defaultdict(set)
    for x in comments:
        label = '作者' if x['is_author'] else readers.setdefault(x['userId'], f'读者{len(readers)+1}')
        if x.get('author'):
            names[x['author']].add(label)
    for x in comments:
        label = f"评论#{x['rank']}"
        add_source(label,x)
        for i in range(1,len(x['images'])+1):
            path, = (folder / '评论附图').glob(f"{x['rank']}-{i}.*")
            add_source(f'{label}-图{i}',x,path)
        target = names.get(x.get('reply_to',''),set())
        discussion.append(dict(来源=label,身份='作者' if x['is_author'] else readers[x['userId']],
                               主楼=ranks[x['parent']],回复对象=next(iter(target)) if len(target)==1 else '',
                               时间=x.get('time',''),内容=x['text'],
                               表情=[e for e in x.get('emoji',[]) if not e.startswith(('http:', 'https:'))]))
    packet = dict(编号=row['n'],采集序号=row['fetch_seq'],上版=row['version'] or 0,
                  标题=body['title'],正文=body['content'],页面日期=body.get('date',''),
                  发布时间=next((h['published_at'] for h in hits if h['published_at']), ''),
                  评论数=len(comments),采集缺口=gaps,媒体=media,评论=discussion,
                  评论范围=f"按页面顺序取前 {body['commentLimit']} 条，含回复" if body.get('commentLimit') else '全量采集，缺口见采集缺口')
    return packet,sources


def prepare(number=None,batch=None):
    with store.connect(search.ADMIN,readonly=True) as db:
        db.execute('BEGIN')
        rows = select_notes(db, batch, number, pending=number is None)
        if not rows:
            print('当前没有待研判或待更新的笔记。')
            return
        row = rows[0]
        with archive_lock() as root:
            packet,_ = material(db,row,root)
        if row['version']:
            old = db.execute("""SELECT archived FROM review_versions JOIN fetch_log ON fetch_seq=seq
                                WHERE version=?""",(row['version'],)).fetchone()
            packet['上版评论数'] = old[0]
        print((search.ROOT/'prompts'/'AI全文研判提示词.md').read_text(encoding='utf-8'))
        print(json.dumps(dict(求职偏好=store.settings(db,'初筛偏好'),可用字段=FIELDS,可用口径=VOICES),
                         ensure_ascii=False))
        print(json.dumps(packet,ensure_ascii=False))


def fields(obj, names):
    if not isinstance(obj,dict) or set(obj) != set(names.split()):
        raise ValueError('请按模板填写字段 ' + names)


def nonempty(value):
    if not isinstance(value,str) or not value.strip():
        raise ValueError('文本字段不得为空，未提供的题目背景请填「未披露」')
    return value.strip()


def sequence(value):
    if not isinstance(value,list):
        raise ValueError('经历、信息、问题和来源均须为数组')
    return value


def evidence(db,version,item,labels,sources,voice=None):
    refs = sequence(labels)
    if any(nonempty(label) != label for label in refs):
        raise ValueError('来源标签不能含首尾空格')
    if not refs or len(set(refs)) != len(refs) or set(refs).difference(sources):
        raise ValueError('来源缺失、重复或超出当前笔记范围')
    authors = {sources[label][2] for label in refs}
    if voice in ('作者自述','作者推测','招聘者自述') and True not in authors:
        raise ValueError('不能只引用读者评论作为作者或招聘者的说法')
    if voice in ('读者评论','读者推测') and False not in authors:
        raise ValueError('读者说法需要引用读者评论或其附图')
    db.executemany('INSERT INTO review_evidence VALUES(?,?,?,?,?)',
                   [(version,item,label,*sources[label][:2]) for label in refs])


def save_item(db,version,episode,x,sources,texts,question):
    if question:
        fields(x,'轮次 原始问法 表述 类型 知识方向 上下文 口径 来源')
        field = '面试题'
        content = nonempty(x['原始问法'])
        details = [nonempty(x[key]) for key in ('轮次','类型','知识方向','上下文','表述')]
        if x['表述'] not in ('原文','据原帖整理') or x['口径'] in ('作者推测','读者推测','研判推断'):
            raise ValueError('仅提取原帖明确提及的问题，标明原文或据原帖整理')
    else:
        fields(x,'字段 内容 口径 来源')
        field,content = nonempty(x['字段']),nonempty(x['内容'])
        if field not in FIELDS:
            raise ValueError('未知情报字段 ' + field)
        details = [None]*5
    if x['口径'] not in VOICES:
        raise ValueError('口径不在允许的范围内')
    item = db.execute("""INSERT INTO review_items(experience,field,content,voice,round,question_type,
        topic,context,wording) VALUES(?,?,?,?,?,?,?,?,?)""",
        (episode,field,content,x['口径'],*details)).lastrowid
    evidence(db,version,item,x['来源'],sources,x['口径'])
    if question and x['表述']=='原文' and all(label in texts for label in x['来源']):
        if not any(content in texts[label] for label in x['来源']):
            raise ValueError('原始问法未出现在引用文字里，转述请标为据原帖整理')
    return field


def submit(data):
    fields(data,'编号 采集序号 上版 评论数 已读媒体 技术面经 求职情报 理由 来源 经历')
    if any(type(data[k]) is not int for k in ('编号','采集序号','上版','评论数')):
        raise ValueError('编号、采集序号、上版和评论数须为整数')
    tech,intel = data['技术面经'],data['求职情报']
    if type(tech) is not bool or type(intel) is not bool:
        raise ValueError('两个价值判断均须为布尔值')
    with archive_lock() as root, store.connect(search.ADMIN) as db:
        db.execute('BEGIN IMMEDIATE')
        row = select_notes(db,number=data['编号'])[0]
        if (data['采集序号'],data['上版']) != (row['fetch_seq'],row['version'] or 0):
            raise ValueError('采集或研判版本已改变，请重新 prepare')
        packet,sources = material(db,row,root)
        if (data['评论数'] != packet['评论数'] or
                sorted(map(nonempty,sequence(data['已读媒体']))) != sorted(packet['媒体'])):
            raise ValueError('评论数或已读媒体与笔记不符')
        version = db.execute("""INSERT INTO review_versions(id,fetch_seq,captured,reviewed_at,
            technical,intelligence,reason) VALUES(?,?,?,?,?,?,?)""",
            (row['id'],row['fetch_seq'],row['captured'],search.now(),int(tech),int(intel),
             nonempty(data['理由']))).lastrowid
        evidence(db,version,None,data['来源'],sources)
        texts = {key:packet[key] for key in ('标题','正文')}
        texts.update({x['来源']:x['内容'] for x in packet['评论']})
        n_questions = n_info = 0
        for pos,episode in enumerate(sequence(data['经历']),1):
            fields(episode,'信息 问题')
            key = db.execute('INSERT INTO review_experiences(version,position) VALUES(?,?)',
                             (version,pos)).lastrowid
            info = Counter(save_item(db,version,key,x,sources,texts,False) for x in sequence(episode['信息']))
            if info['公司']>1 or info['团队']>1:
                raise ValueError('不同公司或团队请拆为独立经历')
            questions = sequence(episode['问题'])
            for q in questions:
                save_item(db,version,key,q,sources,texts,True)
            if not questions and (not info or not intel):
                raise ValueError('每段经历至少要有一条有效情报或题目')
            if not intel and set(info).difference(IDENTITY):
                raise ValueError('仅技术面经只保存归属信息和问题')
            n_questions += len(questions)
            n_info += sum(info.values())
        if tech != bool(n_questions) or (intel and not n_info):
            raise ValueError('双线判断与实际提取的情报、问题不一致')
    print(f"#{data['编号']} 已保存版本 {version}，信息 {n_info} 条，问题 {n_questions} 道。")


def show(number,version=None):
    with store.connect(search.ADMIN,readonly=True) as db:
        row = select_notes(db,number=number)[0]
        v = db.execute('SELECT * FROM review_versions WHERE id=? AND version=?',
                       (row['id'],version if version is not None else row['version'])).fetchone()
        if not v:
            raise ValueError('该笔记没有指定研判版本')
        print(f"#{number} {row['title']}，当前状态 {row['state']}，所选版本 {v['version']}")
        versions = db.execute('SELECT version FROM review_versions WHERE id=? ORDER BY version', (row['id'],))
        print('可查版本', *(r[0] for r in versions))
        if not v['reviewed_at']:
            old = db.execute('SELECT summary,evidence FROM library_notes WHERE id=?',(row['id'],)).fetchone()
            print('历史研判',*old)
            return
        refs = defaultdict(list)
        for item,label in db.execute('SELECT item,source FROM review_evidence WHERE version=? ORDER BY rowid',
                                     (v['version'],)):
            refs[item].append(label)
        print('技术面经', '是' if v['technical'] else '否', '求职情报', '是' if v['intelligence'] else '否',
              v['reason'], *refs[None])
        for episode,pos in db.execute('SELECT experience,position FROM review_experiences WHERE version=? ORDER BY position',
                                      (v['version'],)):
            print('经历',pos)
            for item in db.execute('SELECT * FROM review_items WHERE experience=? ORDER BY item',(episode,)):
                extra = [item[k] for k in ('round','question_type','topic','context','wording')] if item['field']=='面试题' else []
                print(item['field'],item['content'],*extra,item['voice'],*refs[item['item']])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action',required=True)
    actions.add_parser('init')
    for action in ('status','prepare','show','submit'):
        p = actions.add_parser(action)
        if action in ('prepare','show'):
            p.add_argument('number',type=int,nargs='?' if action=='prepare' else None)
        if action in ('prepare','status'):
            p.add_argument('--batch')
        if action=='show':
            p.add_argument('--version',type=int)
    args = parser.parse_args()
    try:
        if args.action=='init':
            initialize()
        elif args.action=='status':
            status(args.batch)
        elif args.action=='prepare':
            prepare(args.number,args.batch)
        elif args.action=='show':
            show(args.number,args.version)
        else:
            submit(json.load(sys.stdin))
    except (ValueError,KeyError,TypeError,OSError,sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    main()
