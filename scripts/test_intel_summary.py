"""隔离库中的情报汇总、撤回、重审和题源隔离测试。"""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import full_review
import intel_summary as intel
import search
import search_db as store
from test_search import init_database


class IntelTests(unittest.TestCase):
    def setUp(self):
        self.admin = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(search,'ADMIN',self.admin))
        init_database(self.admin)
        full_review.initialize()
        (self.admin/'AI情报汇总提示词.md').write_text('测试',encoding='utf-8')
        intel.initialize()

    def review(self, n, episodes, intel_flag=1):
        uid = f'{n:024x}'
        with store.connect(self.admin) as db:
            db.execute("INSERT OR IGNORE INTO notes(id,n,title) VALUES(?,?,'笔记')",(uid,n))
            db.execute("INSERT OR IGNORE INTO capture(id,captured,top_level,replies) VALUES(?,'t',0,0)",(uid,))
            seq = db.execute("""INSERT INTO fetch_log(id,at,operation,status,archived,issue)
                VALUES(?,'t','run','完整',0,'')""",(uid,)).lastrowid
            version = db.execute("""INSERT INTO review_versions(id,fetch_seq,captured,reviewed_at,
                technical,intelligence,reason) VALUES(?,?,'t','t',0,?,'本人经历')""",(uid,seq,intel_flag)).lastrowid
            for pos, facts in enumerate(episodes,1):
                key = db.execute('INSERT INTO review_experiences(version,position) VALUES(?,?)',(version,pos)).lastrowid
                for field,value in facts.items():
                    voice,content = value if isinstance(value,tuple) else ('作者自述',value)
                    item = db.execute('INSERT INTO review_items(experience,field,content,voice) VALUES(?,?,?,?)',
                                       (key,field,content,voice)).lastrowid
                    db.execute("INSERT INTO review_evidence(version,item,source) VALUES(?,?,'正文')",(version,item))

    def sync(self):
        with store.connect(self.admin) as db:
            db.execute('BEGIN IMMEDIATE')
            return intel.sync(db)

    def rows(self,sql):
        with store.connect(self.admin,True) as db:
            return [tuple(r) for r in db.execute(sql)]

    def packet(self,company,team,topic):
        with store.connect(self.admin,True) as db:
            intel.prepare(db,company,team,topic)
        return json.loads(self.out.getvalue().splitlines()[-1])

    def submit(self,packet,kind='资料结论',refs=None):
        if refs is None:
            refs = [x['证据'] for x in packet['资料']]
        with store.connect(self.admin) as db:
            db.execute('BEGIN IMMEDIATE')
            intel.sync(db)
            intel.submit(db,dict(任务=packet['任务'],结论=[dict(类型=kind,内容='逐条核对',证据=refs)]))

    def test_incremental_and_stale(self):
        a = dict(公司='甲',团队='A',转正要求='满半年',面试流程='二面')
        self.review(1,[a,dict(公司='乙',团队='B',转正机会='未知')])
        self.assertEqual(self.sync(),6)
        p = self.packet('甲','A','转正与名额')
        interview = self.packet('甲','A','面试流程')
        self.submit(interview)
        self.assertEqual(self.sync(),0)
        self.review(1,[dict(a,转正要求='满半年且有名额'),dict(公司='乙',团队='B',转正机会='未知')])
        with self.assertRaises(ValueError):
            self.submit(p)
        self.assertEqual(self.sync(),2)
        self.assertEqual(self.rows('SELECT task FROM intel_current'),[(interview['任务'],)])
        fresh = self.packet('甲','A','转正与名额')
        self.assertEqual(fresh['资料'][0]['内容'],'满半年且有名额')
        self.submit(fresh)
        with self.assertRaises(ValueError):
            self.submit(fresh)
        self.review(1,[dict(a,转正要求='满半年且有名额'),dict(公司='乙',团队='B',转正机会='未知')])
        self.assertEqual(self.sync(),0)
        self.assertEqual(len(self.rows('SELECT task FROM intel_current')),2)

    def test_team_change_and_withdraw(self):
        self.review(1,[dict(公司='甲',团队='A',算力资源='按需')])
        self.sync()
        p = self.packet('甲','A','研究与资源')
        self.submit(p)
        self.review(1,[dict(公司='甲',团队='B',算力资源='按需')])
        self.assertEqual(self.sync(),3)
        self.assertFalse(self.rows('SELECT * FROM intel_current'))
        self.assertEqual(self.rows("SELECT state FROM intel_status WHERE team='A'"),[('已撤回',)])
        self.review(1,[],0)
        self.assertEqual(self.sync(),2)
        self.assertFalse(self.rows('SELECT * FROM intel_queue'))
        self.assertEqual(self.rows('SELECT count(*) FROM intel_citations'),[(1,)])
        self.assertFalse(self.rows('PRAGMA foreign_key_check'))

    def test_unknown_and_conflicting(self):
        self.review(1,[dict(公司='甲',团队='未明确',团队业务='业务模型')])
        self.review(2,[dict(公司='甲',团队='A',团队业务=('作者推测','基模'))])
        self.review(3,[dict(公司=('研判推断','乙'),团队='A',薪资待遇='无法核实')])
        self.review(4,[dict(公司='丙',团队='A',岗位='研发')],0)
        self.sync()
        team = self.packet('甲','A','团队与岗位')
        company = self.packet('甲','','团队与岗位')
        self.assertEqual(len(team['资料']),1)
        self.assertEqual(len(company['资料']),2)
        self.assertEqual(self.rows('SELECT DISTINCT company FROM intel_queue'),[('甲',)])
        with self.assertRaises(ValueError):
            self.submit(team)
        with self.assertRaises(ValueError):
            self.submit(team,kind='待核实',refs=[x['证据'] for x in company['资料']])
        self.submit(company,'说法分歧')
        self.assertEqual(len(self.rows('SELECT * FROM intel_citations')),2)
        self.assertEqual(self.rows("SELECT count(*) FROM intel_facts WHERE company=''"),[(1,)])

    def test_new_comment_hides_obsolete_claim(self):
        self.review(1,[dict(公司='甲',团队='A',实习体验='导师指导')])
        self.sync()
        self.submit(self.packet('甲','A','实习体验'))
        with store.connect(self.admin) as db:
            db.execute('UPDATE capture SET replies=1')
        self.assertEqual(self.sync(),0)
        self.assertFalse(self.rows('SELECT * FROM intel_current'))
        self.assertEqual(self.rows('SELECT DISTINCT state FROM intel_status'),[('等待研判',)])

    def test_target_department_change(self):
        self.review(1,[dict(公司='甲',部门='研究院',团队='后训练',转正机会='面谈')])
        self.sync()
        self.submit(self.packet('甲','后训练','转正与名额'))
        with store.connect(self.admin) as db:
            db.execute("INSERT INTO collection_settings VALUES('公司','甲','目标团队',1,'研究院')")
        self.assertEqual(self.sync(),3)
        self.assertEqual(self.rows("SELECT team FROM intel_queue ORDER BY team"),[('',),('研究院',)])
        self.assertFalse(self.rows("SELECT * FROM intel_current"))
        self.assertEqual(self.sync(),0)

    def test_all_fields_mapped(self):
        self.assertEqual(set(full_review.FIELDS),set(intel.TOPIC))


if __name__=='__main__':
    unittest.main()
