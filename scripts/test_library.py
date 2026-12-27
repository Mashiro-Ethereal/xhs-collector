"""隔离库中验证新公司、重复命中及无历史专题的网页发布。"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import library
import search_db as store
from test_search import init_database, seed_batch, response


class WebTests(unittest.TestCase):
    def test_new_company_and_reused_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_database(root)
            with store.connect(root) as db:
                store.configure(db, '公司', '丙 & 丁', {'公司':'丙 & 丁','目标团队':['甲组'],'人才计划':['计划一']})
                db.executescript("""
                    CREATE TABLE standard_questions(code TEXT PRIMARY KEY,section TEXT,topic TEXT,question TEXT,focus TEXT);
                    CREATE TABLE questions(id TEXT,seq INTEGER,round TEXT,source TEXT,tag TEXT,text TEXT,PRIMARY KEY(id,seq));
                    CREATE TABLE question_map(id TEXT,seq INTEGER,code TEXT,PRIMARY KEY(id,seq));
                """)
                for name in ['full_review','dedup','intel_summary','jobs']:
                    db.executescript((library.here/(name+'.sql')).read_text())
            seed_batch(root, '甲_1', {'词一':json.loads(response(1))['data']})
            seed_batch(root, '丙 & 丁_2', {'词二':json.loads(response(1,2))['data']})
            with store.connect(root, True) as db:
                library.build(db, root)
            def payload(title):
                page=(root/(title+'.html')).read_text()
                return json.JSONDecoder().raw_decode(page.split('const data=',1)[1])[0]
            page=payload('求职知识库')
            self.assertEqual(len(page['rows']),2)
            new=next(f for f in page['firms'] if f['name']=='丙 & 丁')
            self.assertEqual((new['hits'],new['notes'],new['teams'],new['plans']),(2,0,['甲组'],['计划一']))
            self.assertEqual(page['batches'][1]['new'],1)
            row=payload('全部笔记')['rows'][0]
            self.assertEqual(row['target'],['甲','丙 & 丁'])
            self.assertEqual(row['company'],['未明确'])
            self.assertFalse((root/'丙 & 丁求职情报.html').exists())
            self.assertEqual(payload('统一题库')['bank'],[])
            self.assertEqual(payload('招聘机会')['jobs'],[])
            self.assertEqual(payload('公司情报')['intel'],[])
