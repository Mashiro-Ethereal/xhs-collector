"""独立的招聘机会库。除 fetch 和 refresh 外，所有命令仅访问本地。"""
import argparse
import json
import re
import sqlite3
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

import fetch
import full_review
import search
import search_db as store

TEMPLATES = {
    '公司': ['{公司} 基模 招实习生', '{公司} 后训练 实习 招聘', '{公司} 强化学习 实习 直招',
           '{公司} 大模型 算法 内推', '{公司} Agent 算法 实习 招人', '{公司} 大模型评测 招实习生'],
    '目标团队': ['{公司} {组名} 招实习生', '{公司} {组名} 直招', '{公司} {组名} 内推'],
    '人才计划': ['{公司} {计划名} 实习 招聘'],
}
FIELDS = '团队 岗位 性质 方向 城市 届别 时长 要求 转正 渠道 投递说明 匹配 建议 口径 状态 依据日期 截止日 状态依据'.split()
REQUIRED = '岗位 性质 匹配 建议 口径 状态'.split()
GUARDS = ('编号','上版','研判版本','采集序号','复核版本')


def initialize():
    with store.connect(search.ADMIN) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='job_reviews'").fetchone():
            return
        db.execute('SELECT * FROM review_current_items LIMIT 0')
        db.executescript(Path(__file__).with_suffix('.sql').read_text(encoding='utf8'))
        store.configure(db,'招聘搜索词','',TEMPLATES)
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='note_tags'").fetchone():
            db.execute("""INSERT OR IGNORE INTO job_legacy SELECT id FROM note_tags
                          WHERE facet='type' AND value='招聘信息'""")
        db.execute('SELECT count(*) FROM job_current')
        if db.execute('PRAGMA foreign_key_check').fetchone() or db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
            raise ValueError('初始化校验失败')


def lead(db,n):
    row = db.execute('SELECT * FROM job_inbox WHERE n=?',(n,)).fetchone()
    if not row:
        raise ValueError('未找到这条招聘线索')
    return row


def fetch_row(db,n):
    r = db.execute("""SELECT n.n,n.id,n.url,n.title,b.batch FROM notes n JOIN batch_notes m USING(id)
                      JOIN search_batches b USING(batch) WHERE n.n=? AND b.publication IS NOT NULL
                      ORDER BY b.publication DESC LIMIT 1""",(n,)).fetchone()
    if not r or not re.fullmatch('[0-9a-f]{24}',r['id']) or not fetch.same_note(r['url'],r['id']):
        raise ValueError('缺少可验证的原帖地址')
    return dict(r,hits=store.history(db,r['batch'],r['id']))


def fetch_one(n):
    with store.connect(search.ADMIN,True) as db:
        row = lead(db,n)
        if row['stage'] not in ('仅标题','待采集','采集异常'):
            raise ValueError('仅补抓缺失详情或恢复异常。已有详情请用 refresh')
        r = fetch_row(db,n)
        r['full_comments'] = True
    return fetch.run_rows(search.BATCHES/r['batch'],'run',[r])


def key(v):
    """忽略浏览量、相对时间及媒体 URL 签名的变化。"""
    return (v['title'],v['content'],v['end'],v['remaining'],v['interactCount'],v['comments'],
            [(m['type'],urlsplit(m['url']).path) for m in v.get('media',[])],
            [(x['id'],x['parent'],x['userId'],x['text'],[urlsplit(u).path for u in x['images']])
             for x in v['items']])


def refresh(n):
    # 只复核招聘状态。原始面经的正文、评论编号与题源保持不变。
    with full_review.archive_lock() as root, store.connect(search.ADMIN) as db:
        r = lead(db,n)
        if r['state'] not in ('已研判','沿用历史'):
            raise ValueError('先完成采集与全文研判')
        note = fetch_row(db,n)
        fresh = fetch.page(note,True)
        v = fetch.validate(fresh,note)
        last = db.execute("SELECT snapshot FROM job_checks WHERE seq=?",(r['snapshot'],)).fetchone()
        folder = root/note['id']
        if last:
            old = search.read(folder/last[0]/'页面.json')['data']
        else:
            body,comments,_ = fetch.load(folder,note,False)
            old = dict(body,items=comments)
        if v['authorID']!=old['authorID']:
            raise ValueError('原帖作者不一致')
        changed = key(v)!=key(old)
        sub = f'招聘复核/{datetime.now():%Y%m%d-%H%M%S-%f}' if changed else (last[0] if last else '')
        if changed:
            out = folder/sub
            out.mkdir(parents=True)
            search.write(out/'页面.json',fresh)
            files = fetch.ensure_media(out,note,v,v['items'],{},fetch.call,v['items'])
        db.execute('BEGIN IMMEDIATE')
        if guard(lead(db,n))!=guard(r):
            raise ValueError('资料已变更，请重新复核')
        seq = db.execute('INSERT INTO job_checks(id,at,snapshot,changed) VALUES(?,?,?,?)',
                         (r['id'],search.now(),sub,int(changed))).lastrowid
        if changed:
            db.executemany('INSERT INTO job_media VALUES(?,?,?,?)',[(seq,*f) for f in files])
    print(f'#{n}', '内容有变，等待重新提取' if changed else '原帖内容无变化，不延长在招时限')


def guard(row):
    return dict(zip(GUARDS,(row['n'],row['rev'] or 0,row['version'],row['fetch_seq'],row['snapshot'] or 0)))


def materials(db,row,root):
    packet,refs = full_review.material(db,row,root)
    if row['snapshot']:
        snap = db.execute('SELECT * FROM job_checks WHERE seq=?',(row['snapshot'],)).fetchone()
        folder = root/row['id']/snap['snapshot']
        note = fetch_row(db,row['n'])
        v = fetch.validate(search.read(folder/'页面.json'),note)
        entries = {i:(k,b) for i,k,b in db.execute('SELECT pos,kind,bytes FROM job_media WHERE seq=?',(snap['seq'],))}
        files = fetch.ensure_media(folder,note,v,v['items'],entries)
        gaps = fetch.gaps(folder,note,v,len(v['items']),False)
        update,links = full_review.describe(row,folder,note['hits'],v,v['items'],files,gaps)
        packet['招聘复核'] = dict(update,时间=snap['at'])
        refs.update({'复核'+k:v for k,v in links.items()})
    return packet,refs


def prepare(db,root,n=None):
    row = lead(db,n) if n else db.execute("""SELECT * FROM job_inbox WHERE stage='待提取'
                 ORDER BY (rev IS NOT NULL) DESC,published DESC,n LIMIT 1""").fetchone()
    if not row:
        print('没有待提取的招聘机会')
        return
    if row['state'] not in ('已研判','沿用历史'):
        raise ValueError(f"请先处理 #{row['n']} {row['stage']}")
    packet,_ = materials(db,row,root)
    items = [dict(x) for x in db.execute("""SELECT episode,field,content,voice,item FROM review_current_items
              WHERE version=? AND field<>'面试题' ORDER BY episode,item""",(row['version'],))]
    if row['state']=='沿用历史' and db.execute("SELECT 1 FROM sqlite_master WHERE name='library_intel'").fetchone():
        items = [dict(x) for x in db.execute("SELECT * FROM library_intel WHERE id=?",(row['id'],))]
    old = [dict(r) for r in db.execute('SELECT * FROM job_entries WHERE rev=?',(row['rev'],))]
    candidates = [list(x) for x in db.execute("""SELECT job,company,team,role,category,city,n FROM job_current
                                                ORDER BY company,job""")]
    print((search.ROOT/'prompts'/'AI招聘机会提示词.md').read_text(encoding='utf8'))
    print(json.dumps(dict(**guard(row),偏好=store.settings(db,'初筛偏好'),历史或全文研判=items,
                        上版岗位=old,已有机会=candidates,资料=packet),ensure_ascii=False))


def checked_date(value):
    if not value:
        return None
    if date.fromisoformat(value).isoformat()!=value:
        raise ValueError('日期用 YYYY-MM-DD')
    return value


def submit(db,root,data):
    full_review.fields(data,' '.join(GUARDS)+' 理由 岗位列表')
    if any(type(data[k])!=int for k in GUARDS):
        raise ValueError('编号和版本必须为整数')
    row = lead(db,data['编号'])
    if row['state'] not in ('已研判','沿用历史') or any(data[k]!=v for k,v in guard(row).items()):
        raise ValueError('资料或版本已变化，请重新 prepare')
    packet,refs = materials(db,row,root)
    reason = full_review.nonempty(data['理由'])
    offers = full_review.sequence(data['岗位列表'])
    rev = db.execute('INSERT INTO job_reviews(id,version,snapshot,reviewed,reason) VALUES(?,?,?,?,?)',
                     (row['id'],row['version'],row['snapshot'],search.now(),reason)).lastrowid
    seen = set()
    for x in offers:
        if not isinstance(x,dict) or set(x)-set(FIELDS+['机会','公司','来源']):
            raise ValueError('岗位字段不符')
        company = full_review.nonempty(x.get('公司'))
        job = x.get('机会')
        if type(job)!=int or job<0:
            raise ValueError('新机会填 0，合并时填已有机会编号')
        if not job and row['rev']:
            # 重读同一笔记时复用精确匹配的岗位。不同帖子是否为转发由研判确定。
            prior = db.execute('''SELECT job FROM job_entries JOIN job_ids USING(job)
                WHERE rev=? AND company=? AND team IS ? AND role=? AND category=? AND direction IS ?
                  AND city IS ? AND cohort IS ?''', (row['rev'],company,
                    *(x.get(k) for k in ('团队','岗位','性质','方向','城市','届别')))).fetchone()
            if prior:
                job = prior[0]
        if job:
            if not db.execute('SELECT 1 FROM job_ids WHERE job=? AND company=?',(job,company)).fetchone():
                raise ValueError('机会不存在或所属公司不一致')
        else:
            job = db.execute('INSERT INTO job_ids(company) VALUES(?)',(company,)).lastrowid
        values = {k:full_review.nonempty(x[k]) if k in x else None for k in FIELDS}
        if not all(values[k] for k in REQUIRED):
            raise ValueError('缺少字段 '+' '.join(k for k in REQUIRED if not values[k]))
        sig = tuple(values[k] for k in ['团队','岗位','性质','方向','城市','届别'])
        if (company,sig) in seen:
            raise ValueError('本次岗位重复，明确岗位区别后再提交')
        seen.add((company,sig))
        if values['口径'] not in ('直招','招聘发布','内推','转发') or values['匹配'] not in ('优先','备选','不匹配','待确认'):
            raise ValueError('口径或匹配无效')
        labels = full_review.sequence(x.get('来源'))
        if not labels or any(not isinstance(k,str) or k not in refs for k in labels) or len(labels)!=len(set(labels)):
            raise ValueError('来源缺失、重复或不属于该笔记')
        if not any(refs[label][2] for label in labels):
            raise ValueError('请提供发帖方发布招聘的证据')
        status = values['状态']
        if status not in ('待核实','在招','已截止','已招满'):
            raise ValueError('状态无效')
        proof = values['状态依据']
        stamp = checked_date(values['依据日期'])
        deadline = checked_date(values['截止日'])
        if stamp and not proof:
            raise ValueError('提供依据日期时需注明状态依据')
        if stamp and stamp>date.today().isoformat():
            raise ValueError('招聘声明日期不能在未来')
        if status!='待核实':
            if proof not in labels or not refs[proof][2]:
                raise ValueError('招聘状态必须有发帖方来源')
            if status=='在招' and (not stamp or values['口径']=='转发' or
                                 (deadline and deadline<stamp)):
                raise ValueError('在招需有日期明确的直接招聘依据')
        if proof and proof not in labels:
            raise ValueError('状态依据必须列在来源中')
        if row['snapshot'] and status=='在招' and not proof.startswith('复核'):
            raise ValueError('有更新快照时，须引用最新快照中的在招依据')
        if stamp:
            captured = (packet['招聘复核']['时间'] if (proof or '').startswith('复核') else row['captured'])
            if stamp>captured[:10]:
                raise ValueError('声明日期晚于对应采集快照')
        db.execute('INSERT INTO job_entries VALUES('+','.join('?' for _ in range(len(FIELDS)+2))+')',
                   (rev,job,*values.values()))
        db.executemany('INSERT INTO job_refs VALUES(?,?,?)',[(rev,job,k) for k in labels])
    print(f"#{row['n']} 保存 {len(offers)} 个岗位，版本 {rev}")


def show(db,job,history=False):
    current = db.execute('SELECT * FROM job_current WHERE job=?',(job,)).fetchone()
    if not db.execute('SELECT 1 FROM job_ids WHERE job=?',(job,)).fetchone():
        raise ValueError('未找到该机会')
    print('机会',job,current['status'] if current else '已撤回')
    if current and current['status'] in ('在招','待复核'):
        print('建议复核日期',current['recheck'])
    if not history and (not current or current['blocked']):
        print('没有可用的当前版本，使用 history 回查')
        return
    if history:
        sql = """SELECT e.*,i.company,n.n,r.reviewed,r.version,r.snapshot,r.reason FROM job_entries e
                 JOIN job_reviews r USING(rev) JOIN notes n USING(id) JOIN job_ids i USING(job)
                 WHERE job=? ORDER BY rev DESC"""
    else:
        sql = """SELECT s.*,r.version,r.reason FROM job_sources s JOIN job_reviews r USING(rev)
                 WHERE job=? ORDER BY s.rev=? DESC,s.rev DESC"""
    root = search.ADMIN/'notes'
    for s in db.execute(sql,(job,) if history else (job,current['rev'])):
        uid = db.execute('SELECT id FROM notes WHERE n=?',(s['n'],)).fetchone()[0]
        print(f"#{s['n']} {s['company']} · 研判 {s['version']} · 提取 {s['rev']} {s['reviewed']}",s['reason'])
        if not history:
            print('发布',s['published'] or '未知','在线复核',s['checked'] or '尚未复核',s['issue'] or '')
        for k,v in zip(FIELDS,list(s)[s.keys().index('team'):]):
            print('  '+('原帖状态' if k=='状态' else k),v or '未说明')
        print('  证据',*[r[0] for r in db.execute("SELECT source FROM job_refs WHERE job=? AND rev=?",(job,s['rev']))])
        print('  原帖 https://www.xiaohongshu.com/explore/'+uid)
        print('  归档',root/uid)
        if s['snapshot']:
            sub = db.execute("SELECT snapshot FROM job_checks WHERE seq=?",(s['snapshot'],)).fetchone()[0]
            print('  复核',root/uid/sub)


def selection(db,args):
    sql = 'SELECT * FROM job_current WHERE 1'
    params = []
    for k in ('company','status','fit'):
        if getattr(args,k,None):
            sql += f' AND {k}=?'
            params.append(getattr(args,k))
    # 子团队与城市也可能只在同一机会的另一篇原帖中披露。
    for k in ('team','city'):
        if getattr(args,k,None):
            sql += f' AND EXISTS(SELECT 1 FROM job_sources src WHERE src.job=job_current.job AND instr(src.{k},?))'
            params.append(getattr(args,k))
    if args.action=='due':
        sql += """ AND (status IN ('待复核','待核实')
                  OR (status='在招' AND deadline<=date('now','localtime','+3 days')))"""
    sql += """ ORDER BY CASE status WHEN '在招' THEN 0 WHEN '待复核' THEN 1 WHEN '待核实' THEN 2 ELSE 3 END,
               CASE fit WHEN '优先' THEN 0 WHEN '备选' THEN 1 WHEN '待确认' THEN 2 ELSE 3 END,
               coalesce(signal_date,published) DESC,job"""
    return list(db.execute(sql,params))


def listing(db,args):
    rows = selection(db,args)
    for r in rows:
        due = ('截止 '+r['deadline']) if r['deadline'] else ''
        print(r['job'],r['status'],r['fit'],r['company'],r['team'] or '',r['role'],r['city'] or '本帖地点未明',
              f"#{r['n']}",'发布',r['published'] or '未知',due,
              '复核日 '+r['recheck'] if r['recheck'] and r['status'] in ('在招','待复核') else '')
    print(f'共 {len(rows)} 个机会')


def report(db,args):
    from html import escape
    rows = selection(db,args)
    lines = ['# 招聘机会库', '', f"本地快照 · {date.today()} · {len(rows)} 个机会", '',
             '在招表示近 7 天有发布方明确的招募依据。到期未见新声明则转为待复核。匹配度依据本地求职偏好判断。点笔记号查看本地原始归档。', '',
             '在项目根目录目录执行 `python3 scripts/jobs.py show 机会号` 查看具体投递说明、证据和历史来源。', '']
    def clean(value):
        return escape(' '.join((value or '未说明').split())).replace('|','／').replace('[','［').replace(']','］')
    sources = {}
    for s in db.execute('SELECT * FROM job_sources ORDER BY rev DESC'):
        sources.setdefault(s['job'],[]).append(s)
    heading = None
    for r in rows:
        if r['status']!=heading:
            heading = r['status']
            lines.extend(['','## '+heading,'','| 机会号 | 公司和岗位 | 地点与时长 | 匹配及建议 | 招募依据日 | 投递渠道与归档 |',
                          '|---|---|---|---|---|---|'])
        if r['blocked']:
            lines.append(f"| {r['job']} | 资料待重审 | — | — | — | — |")
            continue
        items = sources[r['job']]
        links = ' '.join(f"[#{x['n']}](notes/{x['id']}/) [原帖](https://www.xiaohongshu.com/explore/{x['id']})" for x in items)
        name = ' · '.join(clean(r[k]) for k in ('company','team','role') if r[k])
        city = ' / '.join(dict.fromkeys(clean(x['city']) for x in items if x['city'])) or '地点未明'
        term = ' · '+clean(r['duration']) if r['duration'] else ''
        dates = r['signal_date'] or '待核实'
        if r['deadline']:
            dates += '，截止 '+r['deadline']
        lines.append(f"| {r['job']} | {name} | {city}{term} | {r['fit']} · {clean(r['advice'])} | {dates} | {clean(r['channel'])} {links} |")
    lines.extend(['','## 尚未确认的线索','','以下笔记还需完成采集或研判，未计入可用岗位。',''])
    for r in db.execute("""SELECT * FROM job_inbox WHERE stage NOT IN ('已收录','不收录')
                           ORDER BY published DESC,n"""):
        lines.append(f"- #{r['n']}　{r['stage']}　{r['published'] or ''}　{clean(r['title'])}")
    dest=search.ADMIN/'招聘机会库.md'
    search.write(dest, ('\n'.join(lines)+'\n').encode('utf8'))
    print(dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action',required=True)
    for k in ('init','status','inbox','fetch','refresh','prepare','submit','list','due','report','show','history'):
        p = actions.add_parser(k)
        if k in ('fetch','refresh','prepare','show','history'):
            p.add_argument('n',type=int,nargs='?' if k=='prepare' else None,
                           help='show 和 history 填机会号，其余填笔记号')
        if k in ('fetch','refresh'):
            p.add_argument('--collect-only',action='store_true',help='暂不整理和发布')
        if k in ('list','due'):
            for name in ('company','team','city','status','fit'):
                p.add_argument('--'+name)
        if k=='inbox':
            p.add_argument('--stage')
    a = parser.parse_args()
    try:
        if a.action=='init':
            return initialize()
        if a.action in ('fetch','refresh'):
            result = (fetch_one(a.n) if a.action=='fetch' else refresh(a.n)) or 0
            if not a.collect_only and result in (0,2):
                import finish
                return finish.run(None,[a.n]) or result
            return result
        data = json.load(sys.stdin) if a.action=='submit' else None
        with store.connect(search.ADMIN,readonly=data is None) as db:
            db.execute('BEGIN IMMEDIATE' if data is not None else 'BEGIN')
            if a.action=='status':
                print('笔记',dict(db.execute('SELECT stage,count(*) FROM job_inbox GROUP BY stage')))
                print('机会',dict(db.execute('SELECT status,count(*) FROM job_current GROUP BY status')))
            elif a.action=='inbox':
                for r in db.execute("""SELECT * FROM job_inbox WHERE CASE WHEN ? IS NULL THEN
                     stage NOT IN ('已收录','不收录') ELSE stage=? END ORDER BY published DESC,n""",(a.stage,a.stage)):
                    print(f"#{r['n']}",r['stage'],r['published'] or '',r['title'])
            elif a.action=='report':
                report(db,a)
            elif a.action in ('list','due'):
                listing(db,a)
            elif a.action in ('show','history'):
                show(db,a.n,a.action=='history')
            else:
                with full_review.archive_lock() as root:
                    if a.action=='prepare':
                        prepare(db,root,a.n)
                    else:
                        submit(db,root,data)
    except (ValueError,KeyError,TypeError,sqlite3.Error,OSError,subprocess.SubprocessError) as exc:
        if a.action in ('fetch','refresh'):
            parser.exit(1,f'流程中止，{exc}\n')
        parser.error(str(exc))


if __name__=='__main__':
    raise SystemExit(main())
