"""按公司、团队和主题增量汇总求职情报。输入、版本与证据均保存在本地 SQLite。"""
import argparse
import json
import re
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

import search
import search_db as store

SECTIONS = {
    '团队与岗位': '公司 部门 团队 岗位 研究方向 团队业务 基模核心程度',
    '人才计划': '人才计划',
    '投递策略': '工作地点 招聘性质 投递渠道 投递时间 简历筛选 实习要求',
    '候选人背景': '候选人背景',
    '面试流程': '面试流程 面试风格 面试结果',
    '研究与资源': '研究自由度 算力资源 论文发表',
    '实习体验': '工作强度 导师风格 实习体验',
    '转正与名额': '转正机会 HC 转正要求',
    '薪资待遇': '薪资待遇',
    '其他': '其他',
}
TOPIC = {key: topic for topic, fields in SECTIONS.items() for key in fields.split()}
KINDS = ('资料结论', '说法分歧', '待核实', '匹配分析', '不采用')
COLUMNS = 'id,episode,company,team,topic,field,content,voice,evidence,published,context,issue'


def initialize():
    with store.connect(search.ADMIN) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='intel_tasks'").fetchone():
            return
        db.execute('SELECT * FROM review_current_items LIMIT 0')
        db.executescript(Path(__file__).with_suffix('.sql').read_text(encoding='utf-8'))
        sync(db)
        if db.execute('PRAGMA foreign_key_check').fetchone() or db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('数据库校验未通过')


def named(value):
    value = (value or '').strip()
    if re.search('未明|未确认|未披露|未分组|未知|不详|不确定|待核|其他团队|联合|未提供|未说明|待定|未指定|尚未确认|待确认|未透露|未详', value):
        return ''
    if value.casefold() in ('无', '匿名', '其他', '不清楚', '暂无信息', 'unknown', '暂无', '不明') or re.search(r'[/、，,；;｜|]', value):
        return ''
    return value


def targets(db):
    return {(r[0],r[1]) for r in db.execute("""SELECT owner,value FROM collection_settings
        WHERE section='公司' AND name='目标团队' AND pos>0""")}


def identity(items, configured):
    direct = {r['field']: named(r['content']) for r in items
              if r['voice'] not in ('研判推断','读者推测','作者推测')}
    company = direct.get('公司','')
    team, dept = direct.get('团队',''), direct.get('部门','')
    if (company,dept) in configured and (company,team) not in configured:
        return company,dept
    return company,team or dept


def review_facts(db, row, configured):
    if row['intelligence'] != 1:
        return
    uid = row['id']
    date = db.execute("""SELECT published_at FROM search_hits JOIN search_batches USING(batch)
        WHERE id=? AND publication IS NOT NULL AND published_at<>'' ORDER BY publication,pos,ordinal LIMIT 1""",
        (uid,)).fetchone()
    by_episode = defaultdict(list)
    refs = defaultdict(list)
    for item, source in db.execute('SELECT item,source FROM review_evidence WHERE version=? ORDER BY rowid',
                                   (row['version'],)):
        refs[item].append(source)
    for r in db.execute("""SELECT * FROM review_current_items WHERE version=? AND field<>'面试题'
                           ORDER BY episode,item""", (row['version'],)):
        by_episode[r['episode']].append(r)
    for episode, items in by_episode.items():
        company, team = identity(items, configured)
        # 不使用检索公司推断归属。实体信息随每条事实传递，以便区分岗位和招聘性质。
        context = '；'.join(f"{x['field']}={x['content']}（{x['voice']}，{'、'.join(refs[x['item']])}）"
                           for x in items if x['field'] in ('公司','部门','团队','岗位','人才计划','招聘性质'))
        has_detail = any(x['field'] not in ('公司','团队','部门') for x in items)
        for x in items:
            if x['field'] in ('公司','团队','部门') and has_detail:
                continue
            yield (uid, episode, company, team, TOPIC[x['field']], x['field'], x['content'],
                   x['voice'], '、'.join(refs[x['item']]), date[0] if date else '',
                   context, row['issue'] or ''), x['item']


def sync(db):
    """仅检查新完成和已重审的笔记。相同事实即使换了研判条目号也不重做汇总。"""
    changed = set()
    configured = targets(db)
    previous = {tuple(r) for r in db.execute('SELECT company,team FROM intel_targets')}
    if configured != previous:
        # 仅重新检查目标组名变动公司的新版资料；实际归属不变时不产生任务。
        for company in {c for c,_ in configured ^ previous}:
            db.execute('''DELETE FROM intel_seen WHERE id IN (SELECT id FROM intel_facts
                WHERE active AND company=? AND episode>0) AND id IN
                (SELECT id FROM review_status WHERE state='已研判')''',(company,))
        db.execute('DELETE FROM intel_targets')
        db.executemany('INSERT INTO intel_targets VALUES(?,?)',sorted(configured))
    rows = db.execute("""SELECT s.* FROM review_status s LEFT JOIN intel_seen p USING(id)
        WHERE s.state IN ('沿用历史','已研判') AND s.version IS NOT p.version ORDER BY n""").fetchall()
    for row in rows:
        uid = row['id']
        before = {tuple(r)[1:]: r['fact'] for r in db.execute(
            f'SELECT fact,{COLUMNS} FROM intel_facts WHERE id=? AND active=1', (uid,))}
        facts = review_facts(db,row,configured)
        after = dict(facts)
        for key in before.keys() ^ after.keys():
            _, _, company, team, topic, *_ = key
            if company:
                changed.add((company,'',topic))
                if team:
                    changed.add((company,team,topic))
        for key, fact in before.items():
            if key not in after:
                db.execute('UPDATE intel_facts SET active=0 WHERE fact=?', (fact,))
        for key, item in after.items():
            if key in before:
                db.execute('UPDATE intel_facts SET item=? WHERE fact=?', (item,before[key]))
            else:
                db.execute(f"INSERT INTO intel_facts({COLUMNS},item) VALUES({','.join('?' for _ in key)},?)",
                           (*key,item))
        db.execute('INSERT INTO intel_seen VALUES(?,?) ON CONFLICT(id) DO UPDATE SET version=excluded.version',
                   (uid,row['version']))
    for company, team, topic in sorted(changed):
        task = db.execute('INSERT INTO intel_tasks(company,team,topic,created) VALUES(?,?,?,?)',
                          (company,team,topic,search.now())).lastrowid
        db.execute("""INSERT INTO intel_inputs SELECT ?,fact FROM intel_facts
            WHERE active=1 AND company=? AND topic=? AND (?='' OR team=?)""", (task,company,topic,team,team))
    return len(changed)


def sources(db, task):
    rows = db.execute("""SELECT f.*,n.n FROM intel_inputs i JOIN intel_facts f USING(fact)
        JOIN notes n USING(id) WHERE i.task=? ORDER BY f.published DESC,n.n,f.episode,f.fact""", (task,))
    return {r['fact']:dict(证据=r['fact'], 笔记=r['n'], 经历=r['episode'] or '历史',
             日期=r['published'], 团队=r['team'] or '未细分', 背景=r['context'], 字段=r['field'],
             内容=r['content'], 口径=r['voice'], 出处=r['evidence'], 评论缺口=r['issue']) for r in rows}


def prepare(db, company=None, team=None, topic=None):
    sql, args = 'SELECT * FROM intel_queue WHERE 1', []
    for k,v in [('company',company), ('team',team), ('topic',topic)]:
        if v is not None:
            sql += f' AND {k}=?'
            args.append(v)
    row = db.execute(sql+' ORDER BY task LIMIT 1',args).fetchone()
    if not row:
        print('该范围没有待汇总材料。')
        return
    print((search.ROOT/'prompts'/'AI情报汇总提示词.md').read_text(encoding='utf-8'))
    print(json.dumps(dict(任务=row['task'], 公司=row['company'], 团队=row['team'], 主题=row['topic'],
        求职偏好=store.settings(db,'初筛偏好'), 资料=list(sources(db,row['task']).values())),ensure_ascii=False))


def submit(db, data):
    if not isinstance(data,dict) or set(data)!={'任务','结论'} or type(data['任务']) is not int:
        raise ValueError('请提交任务编号和结论数组')
    task = data['任务']
    if not db.execute('SELECT 1 FROM intel_queue WHERE task=?',(task,)).fetchone():
        raise ValueError('任务已变更或已提交，请重新 prepare')
    available = sources(db,task)
    if not isinstance(data['结论'],list) or not data['结论']:
        raise ValueError('至少提交一条结论或说明为什么不采用')
    for pos, claim in enumerate(data['结论'],1):
        if not isinstance(claim,dict) or set(claim)!={'类型','内容','证据'}:
            raise ValueError('每条结论必须填写类型、内容和证据')
        kind, content, refs = claim['类型'],claim['内容'],claim['证据']
        if kind not in KINDS or not isinstance(content,str) or not content.strip():
            raise ValueError('类型或内容无效')
        if (not isinstance(refs,list) or not refs or any(type(i) is not int for i in refs)
                or len(set(refs))!=len(refs) or set(refs).difference(available)):
            raise ValueError('每条结论只能引用本任务提供的证据')
        if kind=='资料结论' and all(available[i]['口径'] in ('研判推断','读者推测','作者推测') for i in refs):
            raise ValueError('仅有推测时应标为待核实或匹配分析')
        if kind=='说法分歧' and len(refs)<2 and available[refs[0]]['经历']!='历史':
            raise ValueError('请引用分歧双方的依据')
        db.execute('INSERT INTO intel_claims VALUES(?,?,?,?)',(task,pos,kind,content.strip()))
        db.executemany('INSERT INTO intel_citations VALUES(?,?,?)',[(task,pos,i) for i in refs])
    db.execute('UPDATE intel_tasks SET finished=? WHERE task=?',(search.now(),task))
    print('已保存任务',task)


def status(db):
    for company, count in db.execute("""SELECT company,count(DISTINCT id) FROM intel_facts
            WHERE active AND company<>'' GROUP BY company ORDER BY company"""):
        teams = [f'{t} {c} 篇' for t,c in db.execute("""SELECT team,count(DISTINCT id) FROM intel_facts
            WHERE active AND company=? AND team<>'' GROUP BY team ORDER BY team""",(company,))]
        print(company, f'{count} 篇', *teams)
    print('汇总进度', dict(db.execute('SELECT state,count(*) FROM intel_status GROUP BY state')))
    for company,team,topics in db.execute("""SELECT company,team,group_concat(topic,'、') FROM intel_queue
                                          GROUP BY company,team ORDER BY company,team"""):
        print('待汇总',company,team or '公司层面',topics)
    unresolved = db.execute("""SELECT DISTINCT n,episode FROM intel_facts JOIN notes USING(id)
                               WHERE active AND company='' ORDER BY n,episode""")
    for n, episode in unresolved:
        print('公司待确认',f'#{n} 经历 {episode}')


def frequent(db, company, team):
    """按实际题源公司、已确认团队和不同笔记数统计，不把整篇多厂合集分给一个团队。"""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='bank_sources'").fetchone():
        return []
    groups = defaultdict(set)
    # 新题使用同一段经历的归属。纯技术面经也参与，不要求同时有求职情报。
    people = defaultdict(list)
    for r in db.execute("""SELECT i.experience,i.field,i.content,i.voice FROM bank_published p
                           JOIN review_experiences e USING(version) JOIN review_items i USING(experience)
                           WHERE i.field IN ('公司','团队','部门')"""):
        people[r['experience']].append(r)
    configured = targets(db)
    for code,n,experience in db.execute("""SELECT b.code,b.n,r.experience FROM bank_sources b
            JOIN review_items r ON b.item=r.item"""):
        subject, unit = identity(people[experience], configured)
        if subject==company and (not team or team==unit):
            groups[code].add(n)
    top = sorted(groups, key=lambda c:(-len(groups[c]),c))[:10]
    return [dict(题号=c, 标准题=db.execute('SELECT question FROM standard_questions WHERE code=?',
                 (c,)).fetchone()[0], 笔记=sorted(groups[c])) for c in top]


def print_sources(refs):
    for r in refs.values():
        print(f"  [{r['证据']}] #{r['笔记']} {r['日期']} {r['团队']} · {r['口径']} · {r['字段']}")
        print('   ',r['内容'])
        print('    背景',r['背景'])
        print('    出处',r['出处'],r['评论缺口'])


def show(db, company, team='', topic=None, details=False):
    rows = {r['topic']:r for r in db.execute("""SELECT * FROM intel_status
            WHERE company=? AND team=? AND state<>'已撤回'""",(company,team))}
    print(company,team or '公司层面')
    if not team:
        units = [r[0] for r in db.execute("""SELECT DISTINCT team FROM intel_status
            WHERE company=? AND team<>'' AND state<>'已撤回' ORDER BY team""",(company,))]
        print('已识别团队', '、'.join(units) or '暂无信息')
    for section in ([topic] if topic else SECTIONS):
        task = rows.get(section)
        if not task:
            print(section,'暂无信息')
            continue
        key = task['task']
        refs = sources(db,key)
        print(f"{section} · {task['state']} · 线索 {len({v['笔记'] for v in refs.values()})} 篇 · 任务 {key}")
        if task['state']=='等待研判':
            continue
        if task['state']=='已汇总':
            claims = db.execute("SELECT pos,kind,content FROM intel_claims WHERE task=? AND kind<>'不采用' ORDER BY pos",
                                (key,)).fetchall()
            if not claims:
                print('暂无可采信信息')
            for pos,kind,content in claims:
                ids = db.execute('SELECT fact FROM intel_citations WHERE task=? AND pos=? ORDER BY fact',(key,pos))
                citations = [f"#{refs[i]['笔记']}[{i}]" for i, in ids]
                print(f'  {kind}　{content}',*citations)
        if details:
            print_sources(refs)
    if not topic:
        questions = frequent(db,company,team)
        if questions and len(questions[0]['笔记']) == 1:
            print('面试题示例（每题仅见于一篇笔记，最多十道）')
        else:
            print('常见面试题（按不同来源笔记数，最多十道）')
        if not questions:
            print('暂无信息')
        for q in questions:
            print(q['题号'],q['标准题'],f"{len(q['笔记'])} 篇", *[f'#{n}' for n in q['笔记']])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action',required=True)
    for name in ('init','sync','status','submit','show','prepare','trace'):
        p = actions.add_parser(name)
        if name in ('show','prepare'):
            p.add_argument('company',nargs='?' if name=='prepare' else None)
            p.add_argument('--team',default='' if name=='show' else None)
            p.add_argument('--topic',choices=SECTIONS)
        if name=='show':
            p.add_argument('--sources',action='store_true')
        if name=='trace':
            p.add_argument('task',type=int)
    args = parser.parse_args()
    try:
        if args.action=='init':
            return initialize()
        data = json.load(sys.stdin) if args.action=='submit' else None
        with store.connect(search.ADMIN) as db:
            db.execute('BEGIN IMMEDIATE')
            updated = sync(db)
            if args.action=='sync':
                print(f'更新 {updated} 个公司或团队主题')
            elif args.action=='status':
                status(db)
            elif args.action=='prepare':
                prepare(db, args.company, args.team, args.topic)
            elif args.action=='submit':
                submit(db,data)
            elif args.action=='show':
                show(db,args.company,args.team,args.topic,args.sources)
            elif args.action=='trace':
                row = db.execute('SELECT * FROM intel_tasks WHERE task=?',(args.task,)).fetchone()
                if not row:
                    raise ValueError('任务不存在')
                print(dict(row))
                print_sources(sources(db,args.task))
                for c in db.execute("""SELECT kind,content,group_concat(fact) FROM intel_claims
                    JOIN intel_citations USING(task,pos) WHERE task=? GROUP BY pos ORDER BY pos""",(args.task,)):
                    print(*c)
    except (OSError,ValueError,KeyError,sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__=='__main__':
    main()
