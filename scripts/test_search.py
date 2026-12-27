"""临时 SQLite 库和模拟 OpenCLI 响应，不写入工作库。"""
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import search
import search_db as store


def response(*numbers):
    hits = [dict(url=f'https://www.xiaohongshu.com/explore/{n:024x}', title=str(n), rank=i)
            for i, n in enumerate(numbers, 1)]
    return json.dumps(dict(ok=True, data=hits)).encode()


def init_database(admin):
    with sqlite3.connect(admin / store.DB) as db:
        db.executescript(store.SCHEMA)
        for topic in ('甲','乙'):
            store.configure(db, '主题', topic, {'主题':topic, '搜索词':['词1','词2'], '每词条数':'20'})
    db.close()


def seed_batch(admin, name, groups):
    plan = dict(config={'主题': name.split('_')[0]}, queries=list(groups), limit=20, created=search.now())
    with store.connect(admin) as db:
        with db:
            store.create_batch(db, name, plan)
            for i, hits in enumerate(groups.values(), 1):
                store.insert_hits(db,name,i,search.parse_hits(dict(ok=True,data=hits)))
                db.execute('UPDATE search_terms SET hit_count=? WHERE batch=? AND pos=?',(len(hits),name,i))
        store.publish(db, name)


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.admin = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = self.admin / '采集批次'
        init_database(self.admin)
        self.enterContext(patch.object(search, 'BATCHES', self.archive))
        self.enterContext(patch.object(search, 'ADMIN', self.admin))
        self.enterContext(patch.object(search.time, 'sleep'))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.request = self.enterContext(patch.object(search, 'request'))

    def test_templates(self):
        templates = {'公司':['{公司} 基模'], '目标团队':['{公司} {组名} 转正'], '人才计划':['{公司} {计划名} 博士']}
        config = {'公司': '甲', '目标团队': ['A', 'B', 'A'], '人才计划': ['一', '二']}
        queries = search.make_plan(config, templates)['queries']
        self.assertIn('甲 B 转正', queries)
        self.assertIn('甲 二 博士', queries)
        self.assertEqual(len(queries), len(set(queries)))
        self.assertTrue(all(q.startswith('甲 ') for q in queries))
        self.assertEqual(len(search.make_plan({'公司': '甲'}, templates)['queries']), len(templates['公司']))

    def test_resume_and_cross_company(self):
        self.request.side_effect = [response(1), ValueError('暂停'), response(2),
                                    response(2, 3), response(1, 3)]
        with self.assertRaises(ValueError):
            search.run('run','甲')
        with store.connect(self.admin) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM notes').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT error FROM search_terms WHERE pos=2').fetchone()[0],'暂停')
        search.run('run','乙')
        first = search.run('run','甲')
        search.run('merge', first)
        self.assertEqual(self.request.call_count, 5)
        search.status()
        with store.connect(self.admin) as db:
            rows = db.execute('SELECT notes.title,n,count(*) FROM notes JOIN search_hits USING(id) GROUP BY n ORDER BY n')
            self.assertEqual(list(map(tuple,rows)), [('2',1,2), ('3',2,2), ('1',3,2)])
            self.assertEqual(db.execute('SELECT sum(is_new) FROM batch_notes WHERE batch=?',(first,)).fetchone()[0],1)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            self.assertEqual(db.execute('SELECT error FROM search_errors').fetchone()[0],'暂停')
        self.assertFalse(list(self.admin.rglob('*.json*')))

    def test_missing_hits_cannot_publish(self):
        self.request.side_effect = [response(1),ValueError('网络')]
        with self.assertRaises(ValueError):
            search.run('run','甲')
        with store.connect(self.admin) as db:
            name = db.execute('SELECT batch FROM search_batches').fetchone()[0]
        with self.assertRaisesRegex(ValueError,'缺少第 2 组'):
            search.run('merge',name)
        with store.connect(self.admin) as db:
            self.assertFalse(db.execute('SELECT * FROM notes').fetchall())

    def test_repeat_and_empty(self):
        self.request.side_effect = [response(1,1),b'{"ok":false,"error":{"code":"EMPTY_RESULT"}}']
        name = search.run('run','甲')
        search.run('resume',name)
        with store.connect(self.admin) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM search_hits').fetchone()[0],2)
            self.assertEqual(db.execute('SELECT count(*) FROM notes').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count(*) FROM batch_notes').fetchone()[0],1)


if __name__ == '__main__':
    unittest.main()
