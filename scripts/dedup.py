"""题库语义去重。由 Codex 提取关键词、判断同题，SQLite 匹配候选并保存决定。"""
import argparse
import json
import re
import sqlite3
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

import search
import search_db as store


# 只归一同义写法。相关但考法不同的概念保持独立。
ALIASES = {
    'RL': ['强化学习', 'Reinforcement Learning'],
    'MoE': ['混合专家', '混合专家模型', 'Mixture of Experts'],
    'PPO': ['近端策略优化', 'Proximal Policy Optimization'],
    'GRPO': ['组相对策略优化', 'Group Relative Policy Optimization'],
    'RLHF': ['人类反馈强化学习', '基于人类反馈的强化学习'],
    'DPO': ['直接偏好优化', 'Direct Preference Optimization'],
    'SFT': ['监督微调', '有监督微调', 'Supervised Fine Tuning'],
    'RAG': ['检索增强生成', 'Retrieval Augmented Generation'],
    'KL': ['KL散度', 'Kullback Leibler Divergence'],
    'Agent': ['智能体', 'Agents'], 'LLM': ['大语言模型', 'Large Language Model'],
    'LoRA': ['低秩适配'], 'CoT': ['思维链', 'Chain of Thought'],
    'Attention': ['注意力机制', '注意力'], 'MHA': ['多头注意力'],
    'RoPE': ['旋转位置编码'], 'KV Cache': ['KV缓存'],
    '熵坍缩': ['熵塌缩', '熵崩溃', 'Entropy Collapse'],
    '二分查找': ['二分搜索', 'Binary Search'], '平方根': ['开平方', 'SQRT'],
    '奖励模型': ['Reward Model'], '奖励黑客': ['奖励作弊', 'Reward Hacking'],
}
TOKEN = re.compile(r'[A-Za-z][A-Za-z0-9]*')


def norm(value):
    return re.sub(r'[\s_-]+', '', unicodedata.normalize('NFKC', value)).upper()


def wording(value):
    # 只忽略空白和句末标点，保留正负号、比较运算和小数点等题目条件。
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', value)).upper().rstrip('。.!?！？，,')


def text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('请提供非空文本')
    return value.strip()


def keywords(values, aliases):
    if not isinstance(values, list) or not values:
        raise ValueError('至少提供一个具体关键词')
    keys = set()
    for value in values:
        k = norm(text(value))
        if not any(c.isalnum() for c in k):
            raise ValueError('关键词不能只有标点')
        keys.add(aliases.get(k, k))
    return sorted(keys)


def dictionary(db):
    return dict(db.execute('SELECT alias,keyword FROM bank_aliases'))


def auto_tags(value, aliases):
    # 英文按词匹配，避免把 DPO 认成 GDPO 或把 RL 认成 RLHF。
    tags = set()
    for token in TOKEN.findall(unicodedata.normalize('NFKC', value)):
        k = token.upper()
        if len(k) > 1 and k not in ('THE', 'OF', 'AND', 'TO', 'IN', 'ON', 'OFF', 'IS', 'FOR'):
            tags.add(aliases.get(k, k))
    compact = norm(value)
    for alias, canonical in aliases.items():
        if (not alias.isascii() or ' ' in canonical or len(alias) > 10) and alias in compact:
            tags.add(canonical)
    return tags


def add_tags(db, code, tags):
    db.executemany('INSERT OR IGNORE INTO bank_keywords(code,keyword) VALUES(?,?)',
                   [(code, k) for k in sorted(tags)])


def initialize():
    with store.connect(search.ADMIN) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='bank_decisions'").fetchone():
            return
        db.execute('SELECT item FROM review_current_items LIMIT 0')
        db.executescript(Path(__file__).with_suffix('.sql').read_text(encoding='utf-8'))
        aliases = {norm(a): k for k, group in ALIASES.items() for a in [k, *group]}
        db.executemany('INSERT INTO bank_aliases VALUES(?,?)', aliases.items())
        tags = defaultdict(set)
        for code, topic, title in db.execute('SELECT code,topic,question FROM standard_questions'):
            tags[code].update(keywords([topic], aliases))
            tags[code].update(auto_tags(topic + ' ' + title, aliases))
        for code, raw in db.execute('SELECT code,text FROM questions JOIN question_map USING(id,seq)'):
            tags[code].update(auto_tags(raw, aliases))
        for code, labels in tags.items():
            add_tags(db, code, labels)
        if db.execute('PRAGMA foreign_key_check').fetchone() or db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('归题表完整性检查失败')


def modules(db):
    sections = {'PR':'项目与科研','CO':'编程与算法','ML':'机器学习与数学','LM':'大模型基础',
                'PT':'预训练与后训练','RL':'强化学习','RM':'奖励与对齐','EV':'评测与实验',
                'AG':'智能体','RA':'检索与问答','MM':'多模态','SY':'系统与工程',
                'DB':'数据库','CS':'计算机基础','HR':'行为面试','OT':'其他'}
    sections.update(db.execute('SELECT DISTINCT substr(code,1,2),section FROM standard_questions ORDER BY 1'))
    return sections


def pending(db, item=None, batch=None):
    sql, args = 'SELECT q.* FROM bank_queue q WHERE 1', []
    if item is not None:
        sql += ' AND q.item=?'
        args.append(item)
    if batch:
        if not db.execute('SELECT 1 FROM search_batches WHERE batch=?', (batch,)).fetchone():
            raise ValueError('批次不存在')
        sql += ' AND EXISTS(SELECT 1 FROM batch_notes b WHERE b.batch=? AND b.id=q.id)'
        args.append(batch)
    row = db.execute(sql + ' ORDER BY n,episode,item LIMIT 1', args).fetchone()
    if item is not None and not row:
        raise ValueError('条目已归题、版本已变化，或不是该范围内的有效面试题')
    return row


def describe(db, row):
    refs = [r[0] for r in db.execute('SELECT source FROM review_evidence WHERE version=? AND item=?',
                                    (row['version'], row['item']))]
    identity = dict(db.execute("""SELECT field,content FROM review_items WHERE experience=?
        AND field IN ('公司','团队','岗位')""", (row['experience'],)))
    return dict(条目=row['item'], 笔记=row['n'], 经历=row['episode'], 归属=identity,
                轮次=row['round'], 问法=row['content'], 表述=row['wording'], 类型=row['question_type'],
                知识方向=row['topic'], 上下文=row['context'], 来源=refs)


def candidates(db, row, keys):
    # 用标准题和原问法补充匹配未预先标注的中文短语。归题中的新题源也参与后续检索。
    db.create_function('规范问法', 1, wording, deterministic=True)
    db.create_function('规范词', 1, norm, deterministic=True)
    labels = defaultdict(set)
    samples = defaultdict(list)
    params = ','.join('?' for _ in keys)
    for code, tag in db.execute(f'SELECT code,keyword FROM bank_keywords WHERE keyword IN ({params})', keys):
        labels[code].add(tag)
    exact = wording(row['content'])
    chinese = [norm(k) for k in keys if not k.isascii()]
    conditions = ['规范问法(txt)=?'] + ['instr(规范词(txt),?)>0'] * len(chinese)
    # 将命中的原问法一并带回，便于识别题干较宽的历史分组。
    conditions.append(f'code IN (SELECT code FROM bank_keywords WHERE keyword IN ({params}))')
    sql = """WITH wording_list(code,txt) AS (
        SELECT code,question FROM standard_questions
        UNION ALL SELECT code,topic FROM standard_questions
        UNION ALL SELECT m.code,q.text FROM questions q JOIN question_map m USING(id,seq)
        UNION ALL SELECT d.code,i.content FROM bank_decisions d JOIN review_items i USING(item)
    ) SELECT code,txt FROM wording_list WHERE """ + ' OR '.join(conditions)
    aliases = dictionary(db)
    for code, value in db.execute(sql, [exact, *chinese, *keys]):
        if wording(value) == exact:
            labels[code].add('相同问法')
        labels[code].update(k for k in chinese if k in norm(value))
        hits = set(keys) & auto_tags(value, aliases)
        if hits or wording(value) == exact or any(key in norm(value) for key in chinese):
            samples[code].append(value)
    if not labels:
        return []
    result = []
    params = ','.join('?' for _ in labels)
    for code, topic, title in db.execute(f'SELECT code,topic,question FROM standard_questions WHERE code IN ({params})',
                                         list(labels)):
        examples = dict.fromkeys(s for s in samples[code] if s not in (title, topic))
        result.append(dict(题号=code, 分类=topic, 标准题=title, 命中=sorted(labels[code]),
                           问法示例=sorted(examples, key=lambda s: wording(s) != exact)[:2]))
    return sorted(result, key=lambda r: ('相同问法' not in r['命中'], -len(r['命中']), r['题号']))


def revision(db):
    return db.execute('SELECT coalesce(max(seq),0) FROM bank_decisions').fetchone()[0]


def match(item, values):
    with store.connect(search.ADMIN, readonly=True) as db:
        db.execute('BEGIN')
        row = pending(db, item)
        keys = keywords(values, dictionary(db))
        return dict(条目=item, 关键词=keys, 库版本=revision(db), 题源=describe(db, row),
                    候选=candidates(db, row, keys))


def submit(data):
    if not isinstance(data, dict):
        raise ValueError('请提交单条归题结果')
    action = data.get('决定')
    required = {'条目','库版本','关键词','决定','理由'}
    if action == '归入':
        required.add('题号')
    elif action == '新建':
        required.update(('模块','分类','标准题'))
    else:
        raise ValueError('决定须为归入或新建')
    if set(data) != required or any(type(data[k]) is not int for k in ('条目','库版本')):
        raise ValueError('归题字段或编号格式不符')
    with store.connect(search.ADMIN) as db:
        db.execute('BEGIN IMMEDIATE')
        row = pending(db, data['条目'])
        if revision(db) != data['库版本']:
            raise ValueError('题库已更新，请重新 match 后再判断')
        aliases = dictionary(db)
        keys = keywords(data['关键词'], aliases)
        reason = text(data['理由'])
        if action == '归入':
            code = text(data['题号']).upper()
            if code not in {c['题号'] for c in candidates(db, row, keys)}:
                raise ValueError('题号不在候选中，请补充关键词并重新 match')
        else:
            prefix, topic, title = (text(data[k]) for k in ('模块','分类','标准题'))
            prefix = prefix.upper()
            section = modules(db).get(prefix)
            if not section:
                raise ValueError('请使用现有模块编号')
            if not any(c.isalnum() for c in title):
                raise ValueError('标准题不能只有标点')
            db.create_function('规范问法', 1, wording, deterministic=True)
            same = db.execute('SELECT code FROM standard_questions WHERE 规范问法(question)=?',
                              (wording(title),)).fetchone()
            if same:
                raise ValueError(f'已有相同题干 {same[0]}，请核对归属')
            last = db.execute("""SELECT max(cast(substr(code,3) AS INTEGER)) FROM standard_questions
                WHERE substr(code,1,2)=?""", (prefix,)).fetchone()[0]
            code = f'{prefix}{(last or 0)+1:02}'
            db.execute('INSERT INTO standard_questions(code,section,topic,question,focus) VALUES(?,?,?,?,?)',
                       (code, section, topic, title, ''))
            add_tags(db, code, set(keywords([topic], aliases)) | auto_tags(topic + ' ' + title, aliases))
        db.execute('INSERT INTO bank_decisions(item,code,decision,reason,decided_at) VALUES(?,?,?,?,?)',
                   (row['item'], code, action, reason, search.now()))
        db.executemany('INSERT INTO bank_item_keywords(item,keyword) VALUES(?,?)',
                       [(row['item'], key) for key in keys])
        add_tags(db, code, set(keys) | auto_tags(row['content'], aliases))
    return code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    actions.add_parser('init')
    actions.add_parser('status')
    prepare = actions.add_parser('prepare')
    prepare.add_argument('--batch')
    prepare.add_argument('--item', type=int)
    lookup = actions.add_parser('match')
    lookup.add_argument('item', type=int)
    lookup.add_argument('keywords', nargs='+')
    actions.add_parser('submit')
    show = actions.add_parser('show')
    show.add_argument('code')
    args = parser.parse_args()
    try:
        if args.action == 'init':
            initialize()
        elif args.action == 'match':
            print(json.dumps(match(args.item, args.keywords), ensure_ascii=False))
        elif args.action == 'submit':
            print('已保存', submit(json.load(sys.stdin)))
        else:
            with store.connect(search.ADMIN, readonly=True) as db:
                db.execute('BEGIN')
                if args.action == 'status':
                    total, sources = db.execute('SELECT count(*),sum(wordings) FROM bank_counts').fetchone()
                    left, notes = db.execute('SELECT count(*),count(DISTINCT id) FROM bank_queue').fetchone()
                    print(f'标准题 {total} 道，当前题源 {sources or 0} 条，待归题 {left} 条，涉及 {notes} 篇。')
                elif args.action == 'prepare':
                    row = pending(db, args.item, args.batch)
                    if row is None:
                        print('当前没有待归题的面试题。')
                        return
                    print((search.ROOT/'prompts'/'AI题库归题提示词.md').read_text(encoding='utf-8'))
                    print(json.dumps(dict(模块=modules(db), 题源=describe(db, row)), ensure_ascii=False))
                elif args.action == 'show':
                    code = args.code.upper()
                    question = db.execute('SELECT * FROM bank_counts WHERE code=?', (code,)).fetchone()
                    if not question:
                        raise ValueError('未找到标准题')
                    print(code, question['question'], f"共 {question['wordings']} 条问法，来自 {question['notes']} 篇笔记")
                    print('关键词', *[k[0] for k in db.execute('SELECT keyword FROM bank_keywords WHERE code=? ORDER BY keyword', (code,))])
                    for r in db.execute('SELECT * FROM bank_sources WHERE code=? ORDER BY n,legacy_seq,item', (code,)):
                        print(f"#{r['n']}", r['round'], r['text'], r['source'])
    except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
