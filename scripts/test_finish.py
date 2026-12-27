"""临时库跑通采后整理，模拟平台与模型，实际校验、提交、构建网页。"""
import io
import json
import os
import sys
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

import dedup
import fetch
import finish
import full_review
import intel_summary
import jobs
import screen
import search
import search_db as store
import test_jobs
from test_fetch import snapshot
from test_full_review import fact, question

decide = finish.decide


class FinishTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_jobs.JobsTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.rows = self.fixture.rows
        self.base = search.ADMIN
        self.enterContext(patch.dict(os.environ, CODEX_THREAD_ID='test'))
        with store.connect(search.ADMIN) as db:
            db.executescript("""
                CREATE TABLE standard_questions(code TEXT PRIMARY KEY,section TEXT,topic TEXT,question TEXT,focus TEXT);
                CREATE TABLE questions(id TEXT,seq INTEGER,round TEXT,source TEXT,tag TEXT,text TEXT,PRIMARY KEY(id,seq));
                CREATE TABLE question_map(id TEXT,seq INTEGER,code TEXT,PRIMARY KEY(id,seq));
                INSERT INTO standard_questions VALUES('CO01','代码','算法','怎么算平方根？','');
            """)
        dedup.initialize()
        intel_summary.initialize()
        self.batch = search.run('run','甲')
        folder = search.BATCHES/self.batch
        screen.run(folder)
        screen.run(folder,[dict(编号=n,决策='普通采集',理由='测试') for n in [1,2]])
        self.fixture.page.side_effect = self.page
        self.auto = self.enterContext(patch.object(finish,'decide',side_effect=self.answer))

    def page(self,row,retry):
        p = snapshot(row)
        p['data'].update(date='今天',content='怎么算平方根？乙公司 A 组招聘实习。')
        p['data']['items'][0].update(author='作者',time='今天',reply_to='')
        return p

    def answer(self,task):
        stage,n,_ = task
        with store.connect(search.ADMIN,True) as db:
            if stage=='全文研判':
                row = full_review.select_notes(db,number=n)[0]
                return dict(编号=n,上版=row['version'] or 0,评论数=row['comments'],采集序号=row['fetch_seq'],
                    技术面经=True,求职情报=True,已读媒体=['图1'],理由='面经和招聘',来源=['正文'],
                    经历=[dict(信息=[fact(value='乙'),fact('团队','A'),
                        dict(字段='其他',内容='招聘机会，直招',口径='招聘者自述',来源=['正文'])],问题=[question()])])
            if stage=='归题':
                m=dedup.match(n,['平方根'])
                return dict(条目=n,库版本=m['库版本'],关键词=m['关键词'],决定='归入',题号='CO01',理由='同一算法题')
            if stage=='招聘信息整理':
                d=self.fixture.draft(n)
                d['岗位列表'][0]['公司']='乙'
                return d
            self.assertEqual(stage,'公司情报汇总')
            return dict(任务=n,结论=[dict(类型='资料结论',内容='本次团队直接招聘',证据=list(intel_summary.sources(db,n)))])

    def cli(self,mod,*args):
        with patch.object(sys,'argv',[mod.__name__,*args]):
            return mod.main()

    def test_auto_publish_resume_and_replay(self):
        with patch.dict(os.environ,CODEX_THREAD_ID='',CODEX_SESSION_ID=''):
            self.assertEqual(self.cli(fetch,'run',self.batch,'1'),0)
            self.assertEqual(self.cli(finish,self.batch,'1','--auto'),0)
        self.assertEqual([x.args[0][0] for x in self.auto.call_args_list],
            ['全文研判','归题','招聘信息整理','公司情报汇总','公司情报汇总'])
        def data(page):
            txt=(self.base/(page+'.html')).read_text()
            return json.JSONDecoder().raw_decode(txt.split('const data=',1)[1])[0]
        self.assertEqual(data('统一题库')['bank'][0]['sources'][0]['n'],1)
        self.assertEqual(data('招聘机会')['jobs'][0]['company'],'乙')
        self.assertEqual({(x['company'],x['team']) for x in data('公司情报')['intel']},{('乙',''),('乙','A')})
        self.assertIn('算法',(self.base/'招聘机会库.md').read_text())
        self.assertEqual(self.rows('PRAGMA foreign_key_check'),[])
        self.assertEqual(finish.run(self.batch,[1]),0)
        self.assertEqual(self.rows('SELECT count(*) FROM review_versions'),[(1,)])
        self.assertEqual(self.auto.call_count,5)
        self.assertEqual(self.fixture.page.call_count,1)
        with self.assertRaisesRegex(ValueError,'缺少详情'):
            finish.run(self.batch,[])

    def test_session_and_invalid_input(self):
        self.assertEqual(self.cli(fetch,'run',self.batch,'1','--finish'),3)
        self.assertFalse((self.base/'公司情报.html').exists())
        self.auto.assert_not_called()
        with self.assertRaisesRegex(ValueError,'当前待办'):
            finish.run(self.batch,[1],answer={'编号':2})
        data = self.answer(('全文研判',1,[]))
        with patch.object(sys,'stdin',io.StringIO(json.dumps(data))):
            self.assertEqual(self.cli(finish,self.batch,'1','--submit'),3)
        self.assertIn('dedup.py prepare --item',self.fixture.out.getvalue().replace("'", ''))
        self.assertFalse((self.base/'招聘机会库.md').exists())
        with patch.object(finish.library,'build',side_effect=OSError('构建中断')):
            with self.assertRaisesRegex(OSError,'构建中断'):
                finish.run(self.batch,[1],session=False)
        self.assertNotIn('整理完成',self.fixture.out.getvalue().replace("'", ''))
        self.assertEqual(finish.run(self.batch,[1]),0)
        self.assertEqual(self.fixture.page.call_count,1)
        self.assertEqual(self.rows('select count(*) from job_reviews'),[(1,)])

    def test_check_pause_and_comments(self):
        with patch.object(fetch,'run',return_value=1):
            self.assertEqual(self.cli(fetch,'run',self.batch,'1'),1)
        self.assertEqual(self.cli(fetch,'run',self.batch,'1'),0)
        self.assertEqual(self.cli(fetch,'check',self.batch,'1'),0)
        self.assertNotIn('整理续办',self.fixture.out.getvalue().replace("'", ''))
        self.assertEqual(self.cli(fetch,'comments',self.batch,'1','--finish'),3)
        self.assertIn('full_review.py prepare 1',self.fixture.out.getvalue().replace("'", ''))

    def test_jobs_pending_and_sync_before_publish(self):
        self.cli(fetch,'run',self.batch,'1')
        self.fixture.review(1)
        self.assertEqual(self.cli(jobs,'refresh','1'),3)
        self.assertIn('jobs.py prepare 1',self.fixture.out.getvalue().replace("'", ''))
        self.assertEqual(finish.run(None,[1],session=False),0)
        self.assertEqual(self.rows('SELECT n FROM job_inbox WHERE stage="已收录"'),[(1,)])

    def test_unclear_question_stays_pending_but_other_stages_run(self):
        self.cli(fetch,'run',self.batch,'1')
        def unclear(task):
            if task[0]=='归题':
                return dict(条目=task[1],待核='原帖名词有歧义')
            return self.answer(task)
        self.auto.side_effect=unclear
        self.assertEqual(finish.run(self.batch,[1],session=False),4)
        self.assertEqual(self.rows('select n from bank_queue'),[(1,)])
        self.assertEqual(self.rows('select count(*) from intel_current'),[(2,)])
        self.assertEqual(self.rows('select count(*) from job_current'),[(1,)])
        self.assertNotIn('整理完成',self.fixture.out.getvalue())
        self.auto.side_effect=self.answer
        self.assertEqual(finish.run(self.batch,[1],session=False),0)
        self.assertEqual(self.rows('select count(*) from bank_sources'),[(1,)])

    def test_terminal_adapter_and_failure(self):
        self.cli(fetch,'run',self.batch,'1')
        self.auto.side_effect=decide
        outputs = []
        def cli(args,**opts):
            self.assertEqual(args[args.index('--sandbox')+1],'read-only')
            self.assertEqual(opts['cwd'],search.ROOT)
            task=self.auto.call_args.args[0]
            outputs.append(opts['input'])
            result=self.answer(task)
            Path(args[args.index('-o')+1]).write_text(json.dumps(result))
            return CompletedProcess(args,0)
        with patch('finish.subprocess.run',return_value=CompletedProcess([],1)):
            with self.assertRaisesRegex(ValueError,'未返回有效结果'):
                finish.run(self.batch,[1],session=False)
        self.assertFalse((self.base/'公司情报.html').exists())
        (search.ADMIN/'AI情报汇总提示词.md').write_text('测试')
        with patch('finish.subprocess.run',side_effect=cli):
            self.assertEqual(finish.run(self.batch,[1],session=False),0)
        self.assertIn('full_review.py',outputs[0])
        self.assertIn('招聘机会，直招',outputs[-1])

    def test_retracted_team_and_unrelated_scope(self):
        self.cli(fetch,'run',self.batch)
        self.assertEqual(finish.run(self.batch,[1],session=False),0)
        self.fixture.review(2,include=False)
        p=self.answer(('全文研判',2,[]))
        p['经历'][0]['信息'][0]=fact(value='丙')
        full_review.submit(p)
        with store.connect(search.ADMIN) as db:
            intel_summary.sync(db)
        self.fixture.review(1,include=False)
        self.assertEqual(finish.run(self.batch,[1],session=False),0)
        self.assertEqual(self.rows('select distinct company from intel_queue'),[('丙',)])
        self.assertEqual(self.rows('select count(*) from intel_current'),[(0,)])
        self.assertEqual(self.rows('select n from bank_queue'),[(2,)])
