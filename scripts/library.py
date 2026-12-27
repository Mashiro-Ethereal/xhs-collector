"""把已发布的 SQLite 数据导出为离线网页，不改库、不联网。"""
import json
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import search
import search_db as store
import study
import knowledge
import intel_summary

here = Path(__file__).resolve().parent
root = search.ADMIN
PAGES = dict(home='求职知识库', notes='全部笔记', bank='统一题库', learn='知识目录', intel='公司情报', jobs='招聘机会')


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')


def unique(values):
    return list(dict.fromkeys(x for x in values if x))


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def optional(db, table, sql):
    # 早期批次的迁移表并非新公司接入的前提。
    if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
        return db.execute(sql)
    return ()


def scans(db):
    batches, hits, membership = [], defaultdict(list), defaultdict(list)
    # 编号沿用发布次序，未发布的搜索结果不混入已收录笔记。
    old = dict(optional(db, 'library_batches', 'SELECT batch,title FROM library_batches'))
    for batch, company, created, legacy in db.execute("""SELECT batch,topic,created,legacy FROM search_batches
            WHERE publication IS NOT NULL ORDER BY publication"""):
        index = len(batches)
        terms = list(db.execute('SELECT query,hit_count FROM search_terms WHERE batch=? ORDER BY pos', (batch,)))
        notes = list(db.execute('SELECT id,is_new,decision,reason FROM batch_notes WHERE batch=?', (batch,)))
        for uid, new, decision, reason in notes:
            membership[uid].append((index, decision, reason))
        batches.append(dict(title=old.get(batch, batch), company=company, legacy=legacy, date=(created or batch)[:10],
                            terms=[list(t) for t in terms], hits=sum(t[1] or 0 for t in terms),
                            distinct=len(notes), new=sum(x[1] for x in notes)))
        for h in db.execute("""SELECT id,query,rank,filters,author,published_at,author_key FROM search_hits
                JOIN search_terms USING(batch,pos) WHERE batch=? ORDER BY pos,ordinal""", (batch,)):
            hits[h['id']].append((index, *h[1:]))
    return batches, hits, membership


def questions(db):
    # 使用已发布版本的经历，不能用整篇帖子涉及的第一家公司给题目归属。
    configured = intel_summary.targets(db)
    owners = defaultdict(list)
    for i in db.execute("SELECT * FROM review_items WHERE field IN ('公司','团队','部门')"):
        owners[i['experience']].append(i)
    bank, by_note = {}, defaultdict(list)
    legacy = {(uid, seq): origin for uid, seq, origin in optional(
        db, 'question_origin', 'SELECT id,seq,origin FROM question_origin')}
    for s in db.execute("""SELECT b.*,s.section,s.topic,s.question,i.experience,i.question_type,i.context,
            i.voice,i.wording FROM bank_sources b JOIN standard_questions s USING(code)
            LEFT JOIN review_items i ON i.item=b.item
            ORDER BY b.n,b.episode,b.item,b.legacy_seq"""):
        company, team = intel_summary.identity(owners[s['experience']], configured)
        if s['legacy_seq'] is not None:
            company = intel_summary.named(legacy.get((s['id'],s['legacy_seq'])))
        ref = s['question_type'] == '参考题单' or company == '参考题单'
        origin = '参考题单' if ref else company or '未明确'
        q = bank.setdefault(s['code'], dict(code=s['code'], section=s['section'], topic=s['topic'],
                                            title=s['question'], sources=[]))
        src = dict(n=s['n'], origin=origin, team='' if ref else team, text=s['text'], source=s['source'],
                   round=s['round'], tag=s['question_type'] or s['topic'], context=s['context'],
                   voice=s['voice'], wording=s['wording'], version=s['version'])
        q['sources'].append(src)
        by_note[s['n']].append(dict(src, code=q['code'], standard=q['title'], section=q['section']))
    return list(bank.values()), by_note


def intelligence(db):
    citations = defaultdict(list)
    for r in db.execute("""SELECT c.task,c.pos,n.n,f.evidence,f.published,f.voice FROM intel_citations c
            JOIN intel_facts f USING(fact) JOIN notes n USING(id) JOIN intel_current t USING(task,pos)
            ORDER BY f.published DESC,n.n"""):
        ref = list(r[2:])
        if ref not in citations[r[0], r[1]]:
            citations[r[0], r[1]].append(ref)
    return [dict(r, refs=citations[r['task'], r['pos']]) for r in db.execute(
        'SELECT * FROM intel_current ORDER BY company,team,topic,pos')]


def opportunities(db):
    sources = defaultdict(list)
    for job, n, proof in db.execute('SELECT job,n,proof FROM job_sources ORDER BY published DESC'):
        sources[job].append([n, proof])
    return [dict(r, refs=sources[r['job']]) for r in db.execute('SELECT * FROM job_current ORDER BY signal_date DESC,job')]


def materials(base, uid, info):
    folder = base / 'notes' / uid
    body = read(folder / '正文.json')
    pics = sorted((folder / '图片').glob('图*.*'), key=lambda f: int(f.stem[1:]))
    def path(p):
        return p.relative_to(base).as_posix()
    info.update(photos=[path(p) for p in pics if p.suffix != '.mp4'],
                videos=[path(p) for p in pics if p.suffix == '.mp4'],
                raw=path(folder), display=body.get('date',''), shown=body['comments'])
    for x in read(folder / '评论.json'):
        images = sorted(path(f) for f in (folder / '评论附图').glob(str(x['rank']) + '-*'))
        info['comments'].append([x['rank'], x.get('author',''), x['text'], x['is_author'], x['is_reply'],
                                 x.get('time',''), images, x.get('reply_to','')])
    return body


def notes(db, base, batches, hits, membership, by_note, jobs):
    rows, parts = [], {}
    authors, facts, evidence, scopes = (defaultdict(list) for _ in range(4))
    configured = intel_summary.targets(db)
    for item, label in db.execute('SELECT item,source FROM review_evidence WHERE item IS NOT NULL'):
        evidence[item].append(label)
    episodes = defaultdict(list)
    for i in db.execute("SELECT * FROM review_current_items WHERE field<>'面试题' ORDER BY n,episode,item"):
        episodes[i['experience']].append(i)
        facts[i['n']].append([i['episode'], i['field'], i['content'], i['voice'], '、'.join(evidence[i['item']])])
    for items in episodes.values():
        scopes[items[0]['n']].append(intel_summary.identity(items, configured))
    screens = {uid: (decision, reason) for uid, decision, reason in optional(
        db, 'historical_title_screen', 'SELECT id,decision,reason FROM historical_title_screen')}
    tags = defaultdict(lambda: defaultdict(list))
    for uid, field, value in optional(db, 'note_tags', "SELECT id,facet,value FROM note_tags WHERE facet IN ('grade','topic')"):
        tags[uid][field].append(value)
    offers = defaultdict(list)
    for j in jobs:
        for n, proof in j['refs']:
            offers[n].append(j['job'])
    for r in db.execute("""SELECT n.id,n.n,n.title,n.url,c.status,c.issue,c.captured,c.replies,
            s.state,s.technical,s.intelligence,s.version,v.reason AS conclusion
            FROM notes n JOIN collection_status c USING(id) LEFT JOIN review_status s USING(id)
            LEFT JOIN review_versions v ON v.version=s.version ORDER BY n.n"""):
        uid, n = r['id'], r['n']
        found, history = hits[uid], membership[uid]
        first = history[0][0] if history else None
        decision, reason = screens.get(uid, ('待初筛', ''))
        for index, choice, why in history:
            if choice and (uid not in screens or not batches[index]['legacy']):
                decision, reason = choice, why
        detail = dict(hits=[list(h[:4]) for h in found], original=decision, why=reason, comments=[],
                      facts=facts[n], jobs=offers[n], photos=[], url=(r['url'] if (r['url'] or '').startswith('https://www.xiaohongshu.com/')
                           else 'https://www.xiaohongshu.com/explore/'+uid))
        parts[n] = detail
        body = materials(base, uid, detail) if r['captured'] else {}
        author_id = body.get('authorID') or ((found[0][6] or '').split('/')[-1] if found else '')
        if author_id:
            authors[author_id].append(n)
        def values(*fields):
            return unique(x[2] for x in facts[n] if x[1] in fields)
        qs = by_note[n]
        company = unique(c for c, t in scopes[n])
        team = unique(t for c, t in scopes[n])
        stage = '仅标题' if not body else '技术精读' if r['technical'] else '已取详情'
        status = r['state'] or decision
        flags = []
        if qs:
            flags.append('已归题')
        if not body and r['status'] == '原帖当前不可访问':
            status = r['status']
            reason = r['issue']
            flags.append(status)
        elif not body and decision in ('优先采集', '普通采集'):
            flags.append('待补采')
        if r['status'] == '评论待核对':
            flags.append('评论缺口')
        if body.get('commentLimit'):
            flags.append('评论抽样')
        if r['status'] == '异常' or status in ('待研判', '待更新', '采集异常'):
            flags.append('优先核对')
        if r['intelligence']:
            flags.append('求职情报')
        if offers[n]:
            flags.append('招聘机会')
        if len(company)>1:
            flags.append('跨公司')
        if any(q['version'] != r['version'] for q in qs) or (qs and status != '已研判'):
            flags.append('沿用已发布题源')
        kinds = [k for k in ('求职情报','招聘机会') if k in flags]
        if qs:
            kinds.insert(0, '参考题单' if all(q['origin']=='参考题单' for q in qs) else '面经')
        rows.append(dict(n=n, id=uid, title=body.get('title') or r['title'] or '无标题',
            author=body.get('author') or (found[0][4] if found else ''),
            date=next((h[5] for h in found if h[5]), ''), stage=stage, status=status,
            summary=(r['conclusion'] if status=='已研判' else reason) or status, lead='', where=r['issue'] or '',
            role='、'.join(values('岗位')), rounds='、'.join(unique(q['round'] for q in qs)),
            body=body.get('content',''), qs=qs, total=len(detail['comments']), replies=r['replies'] or 0,
            photos=len(detail['photos']), commentLimit=body.get('commentLimit',0), first=first, hits=len(found), company=company or ['未明确'],
            team=team, scopes=scopes[n], plan=values('人才计划'), hiring=values('招聘性质'),
            topic=unique(values('研究方向')+[q['section'] for q in qs]+tags[uid]['topic']),
            type=kinds or [status], edu=values('候选人背景'), result=values('面试结果'),
            origin=unique(q['origin'] for q in qs), grade=tags[uid]['grade'] or ['待定'], flags=flags,
            batch=unique(batches[i]['title'] for i, *_ in history), words=unique(h[1] for h in found),
            target=unique(batches[i]['company'] for i, *_ in history)))
    for group in authors.values():
        for n in group:
            parts[n]['same'] = [other for other in group if other != n]
    return rows, parts


def directory(db, rows, bank, intel, jobs, batches):
    firms = {}
    def firm(name):
        return firms.setdefault(name, dict(name=name, target=False, teams=[], plans=[], notes=0,
                                           hits=0, questions=0, claims=0, jobs=0))
    for owner, field, value in db.execute("""SELECT owner,name,value FROM collection_settings
            WHERE section='公司' ORDER BY owner,pos"""):
        f = firm(owner)
        f['target'] = True
        if value and field in ('目标团队','人才计划'):
            f['teams' if field=='目标团队' else 'plans'].append(value)
    for batch in batches:
        if batch['company'] in firms:
            firms[batch['company']]['target'] = True
    for row in rows:
        for name in row['target']:
            if name in firms:
                firms[name]['hits'] += 1
        for name in row['company']:
            if name != '未明确':
                firm(name)['notes'] += 1
    for q in bank:
        for name in {s['origin'] for s in q['sources']} - {'未明确', '参考题单'}:
            firm(name)['questions'] += 1
    for a in intel:
        if not a['team']:
            firm(a['company'])['claims'] += 1
    for j in jobs:
        firm(j['company'])['jobs'] += 1
    return sorted(firms.values(), key=lambda f:(not f['target'], -f['notes'], f['name']))


def build(db, base=root):
    db.row_factory = sqlite3.Row
    batches, hits, membership = scans(db)
    bank, by_note = questions(db)
    intel, jobs = intelligence(db), opportunities(db)
    rows, details = notes(db, base, batches, hits, membership, by_note, jobs)
    firms = directory(db, rows, bank, intel, jobs, batches)
    shared = dict(updated=datetime.now().strftime('%Y-%m-%d %H:%M'), firms=firms)
    revision = study.prepare(base, bank)
    lessons = knowledge.prepare(base, bank)
    first = {r['n']:r['first'] for r in rows}
    for q in bank:
        for s in q['sources']:
            s['first'] = first[s['n']]
    totals = dict(standards=len(bank), questions=sum(len(q['sources']) for q in bank), jobs=len(jobs))
    data = {
        'home': dict(batches=batches, rows=[{k:r[k] for k in ('n','stage','flags')} for r in rows], **totals),
        'notes': dict(rows=rows, batches=batches),
        'bank': dict(bank=bank, study=revision, knowledge=lessons, batches=[b['title'] for b in batches], **totals),
        'intel': dict(intel=intel, topics=list(intel_summary.SECTIONS)),
        'jobs': dict(jobs=jobs),
    }
    data['learn'] = data['bank']
    template = (here/'library.html').read_text().replace('/*VIEWS*/', (here/'library_views.js').read_text())
    template = template.replace('/*KNOWLEDGE*/',(here/'knowledge.js').read_text())
    template = template.replace('/*LESSONSTYLES*/',(here/'knowledge.css').read_text())
    chunks = defaultdict(dict)
    for n, info in details.items():
        chunks[(n-1)//50][n] = info
    # 先完整生成，再替换可重建的静态文件。
    with TemporaryDirectory(dir=base) as tmp:
        dest = Path(tmp)
        study.digest(dest, bank)
        parts = dest/'阅读数据'
        parts.mkdir(parents=True)
        for key, group in chunks.items():
            (parts/f'{key}.js').write_text('Object.assign(window.archiveParts,'+dump(group)+');\n')
        for mode, title in PAGES.items():
            html = template.replace('@@NAME@@', title).replace('@@MODE@@', mode)
            (dest/(title+'.html')).write_text(html.replace('/*DATA*/', dump(dict(shared, **data[mode]))))
        for path in dest.rglob('*'):
            if path.is_file():
                target = base/path.relative_to(dest)
                target.parent.mkdir(parents=True, exist_ok=True)
                path.replace(target)
    print(len(firms), '家公司名称，',len(rows),'篇笔记，',len(bank),'道标准题，',len(intel),'条情报，',len(jobs),'个机会')


def main():
    with store.connect(search.ADMIN, readonly=True) as db:
        db.execute('BEGIN')
        build(db, search.ADMIN)


if __name__ == '__main__':
    main()
