"""题库测试仅使用临时 SQLite 库。"""
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import dedup
import full_review
import search
import search_db as store
from test_search import init_database


class DedupTests(unittest.TestCase):
    def setUp(self):
        admin = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(search, 'ADMIN', admin))
        self.enterContext(redirect_stdout(io.StringIO()))
        init_database(admin)
        full_review.initialize()
        with store.connect(admin) as db:
            db.executescript("""
                CREATE TABLE standard_questions(code TEXT PRIMARY KEY,section TEXT,topic TEXT,question TEXT,focus TEXT);
                CREATE TABLE questions(id TEXT,seq INTEGER,round TEXT,source TEXT,tag TEXT,text TEXT,PRIMARY KEY(id,seq));
                CREATE TABLE question_map(id TEXT,seq INTEGER,code TEXT,PRIMARY KEY(id,seq));
                INSERT INTO notes(id,n,title) VALUES('old',1,'已有面经'),('new',2,'新面经');
                INSERT INTO capture(id,captured,top_level,replies) VALUES('old','t',0,0),('new','t',0,0);
                INSERT INTO fetch_log(id,at,operation,status,archived,issue)
                    VALUES('old','t','run','完整',0,''),('new','t','run','完整',0,'');
                INSERT INTO standard_questions VALUES
                    ('RL04','强化学习','GRPO与变体','GRPO 有哪些改进？',''),
                    ('RL99','强化学习','训练稳定性','RL 训练如何避免熵坍缩？',''),
                    ('LM01','模型','混合专家','MoE 路由如何实现？','');
                INSERT INTO questions VALUES('old',1,'一面','图1','强化学习','DAPO 的主要改进是什么？');
                INSERT INTO question_map VALUES('old',1,'RL04');
            """)
        dedup.initialize()

    def review(self, *questions, uid='new'):
        with store.connect(search.ADMIN) as db:
            version = db.execute("""INSERT INTO review_versions(id,fetch_seq,captured,reviewed_at,
                technical,intelligence,reason) SELECT ?,seq,'t','t',?,1,'面经' FROM fetch_log WHERE id=?""",
                (uid, int(bool(questions)), uid)).lastrowid
            e = db.execute('INSERT INTO review_experiences(version,position) VALUES(?,1)', (version,)).lastrowid
            db.execute("INSERT INTO review_items(experience,field,content,voice) VALUES(?,'公司','甲','作者自述')", (e,))
            items = []
            for question in questions:
                item = db.execute("""INSERT INTO review_items(experience,field,content,voice,round)
                                  VALUES(?,'面试题',?,'作者自述','一面')""", (e,question)).lastrowid
                db.execute("INSERT INTO review_evidence(version,item,source) VALUES(?,?,'正文')", (version,item))
                items.append(item)
            return items

    def rows(self, query):
        with store.connect(search.ADMIN, readonly=True) as db:
            return [tuple(r) for r in db.execute(query)]

    def decision(self, item, words, code=None, question='为什么使用动态采样？'):
        packet = dedup.match(item, words)
        data = {k:packet[k] for k in ('条目','库版本','关键词')}
        if code:
            return dict(data, 决定='归入', 题号=code, 理由='解答相同')
        return dict(data, 决定='新建', 模块='RL', 分类='采样', 标准题=question, 理由='单独考察采样机制')

    def test_candidates_and_old_source(self):
        item, = self.review('DAPO 的改进有哪些？')
        for alias in ('混合专家','moe','Mixture of Experts'):
            self.assertEqual(dedup.match(item,[alias])['候选'][0]['题号'],'LM01')
        for alias in ('RL','强化学习','熵塌缩'):
            self.assertIn('RL99', [c['题号'] for c in dedup.match(item,[alias])['候选']])
        packet = dedup.match(item,['dapo','ＤＡＰＯ'])
        self.assertEqual(packet['关键词'],['DAPO'])
        self.assertEqual(packet['候选'][0]['问法示例'],['DAPO 的主要改进是什么？'])
        self.assertEqual(packet['题源']['归属'],{'公司':'甲'})
        self.assertEqual(packet['题源']['来源'],['正文'])
        self.assertEqual(self.rows('SELECT count(*) FROM bank_decisions'),[(0,)])
        dedup.submit(self.decision(item,['DAPO'],'RL04'))
        self.assertEqual(self.rows("SELECT wordings,notes FROM bank_counts WHERE code='RL04'"),[(2,2)])
        self.assertFalse(self.rows('SELECT * FROM bank_queue'))
        self.assertEqual(self.rows('SELECT count(*) FROM questions'),[(1,)])

    def test_new_and_duplicate_within_note(self):
        first, second = self.review('动态采样有何必要？','为何采用动态采样？')
        previous = self.decision(second,['动态采样'])
        self.assertEqual(dedup.submit(self.decision(first,['动态采样'])),'RL100')
        with self.assertRaisesRegex(ValueError,'题库已更新'):
            dedup.submit(previous)
        dedup.submit(self.decision(second,['动态采样'],'RL100'))
        self.assertEqual(self.rows("SELECT wordings,notes FROM bank_counts WHERE code='RL100'"),[(2,1)])
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))
        dedup.initialize()
        self.assertEqual(self.rows('SELECT count(*) FROM bank_decisions'),[(2,)])

    def test_validation_and_replay(self):
        item, = self.review('DAPO 如何优化？')
        data = self.decision(item,['DAPO'],'RL04')
        for bad in (dict(data,题号='LM01'),dict(data,关键词=[]),dict(data,理由=' '),
                    self.decision(item,['DAPO'],question='GRPO有哪些改进?')):
            with self.assertRaises(ValueError):
                dedup.submit(bad)
        self.assertEqual(self.rows('SELECT count(*) FROM bank_decisions'),[(0,)])
        dedup.submit(data)
        with self.assertRaises(ValueError):
            dedup.submit(data)
        self.assertEqual(self.rows('SELECT count(*) FROM bank_decisions'),[(1,)])

    def test_rereview_and_retirement(self):
        old, = self.review('DAPO 主要改进？',uid='old')
        stale = self.decision(old,['DAPO'],'RL04')
        a,b = self.review('DAPO 有哪些改进？','为何动态采样？',uid='old')
        with self.assertRaises(ValueError):
            dedup.submit(stale)
        dedup.submit(self.decision(a,['DAPO'],'RL04'))
        self.assertEqual(self.rows('SELECT legacy_seq FROM bank_sources'),[(1,)])
        dedup.submit(self.decision(b,['采样']))
        self.assertEqual(self.rows('SELECT item FROM bank_sources ORDER BY item'),[(a,),(b,)])
        self.review(uid='old')
        self.assertFalse(self.rows('SELECT * FROM bank_sources'))
        self.assertFalse(self.rows('SELECT * FROM bank_queue'))
        self.assertEqual(self.rows('SELECT count(*) FROM bank_decisions'),[(2,)])


if __name__ == '__main__':
    unittest.main()
