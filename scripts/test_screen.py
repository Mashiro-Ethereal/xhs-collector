"""用临时搜索批次验证初筛输入、断点和采集队列，不请求网络。"""
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import screen
import search
import search_db as store
from test_search import init_database, seed_batch


def hit(n, title, rank=1):
    return dict(url=f'https://example.org/item/{n:024x}?token=secret',
                author_url='https://example.org/user/profile/example?token=secret',
                author='匿名示例', title=title, rank=rank, published_at='2026-12-01')


def decision(n, choice, why):
    return {'编号': n, '决策': choice, '理由': why}


class ScreenTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        admin = self.root / '00_采集管理'
        self.folder = admin / '采集批次/甲_搜索'
        self.folder.mkdir(parents=True)
        self.enterContext(patch.object(search, 'ADMIN', admin))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        init_database(admin)
        seed_batch(admin,'乙_搜索',{'乙 实习':[hit(n,'旧标题') for n in (1,2,3)]})
        a = hit(2, '发一下面经涨人品')
        results = [[a, hit(3, '已有面经', 2), hit(4, '乙公司后训练一面', 3)],
                   [a, hit(5, 'Agent 后端开发面经', 2)]]
        seed_batch(admin,self.folder.name,dict(zip(['甲 基模 面经','甲 A 面试'],results)))
        self.archive(3)

    def archive(self, n):
        with store.connect(search.ADMIN) as db:
            db.execute('INSERT INTO capture(id) VALUES(?)',(f'{n:024x}',))

    def queued(self):
        with store.connect(search.ADMIN) as db:
            return [r[0] for r in db.execute("""SELECT n FROM fetch_queue WHERE reuse=0
                    ORDER BY CASE decision WHEN '优先采集' THEN 0 ELSE 1 END,n""")]

    def decisions(self):
        with store.connect(search.ADMIN) as db:
            return dict(db.execute('SELECT n,decision FROM batch_notes JOIN notes USING(id) WHERE batch=? AND decision IS NOT NULL',(self.folder.name,)))

    def test_current_hits_resume_and_queue(self):
        with patch.object(screen, 'PAGE', 2):
            screen.run(self.folder)
            with store.connect(search.ADMIN) as db:
                note = db.execute('SELECT n,id FROM notes WHERE n=2').fetchone()
                r = screen.candidate(db,self.folder.name,note)
            self.assertEqual(r['标题'], '发一下面经涨人品')
            self.assertEqual(r['本批命中'], [['甲 基模 面经', 1], ['甲 A 面试', 1]])
            self.assertEqual(r['历史命中'], [['乙 实习', 1]])
            self.assertTrue(r['同作者其他笔记'])
            self.assertNotIn('secret', str(r))
            self.assertNotIn('匿名示例', self.out.getvalue())
            screen.run(self.folder, [decision(2, '普通采集', '岗位未知，命中具体面试词'),
                                     decision(4, '优先采集', '跨厂后训练面经')])
            self.assertEqual(self.queued(),[])
            screen.run(self.folder)
            screen.run(self.folder, [decision(5, '排除', '明确后端开发岗')])
        self.assertEqual(self.queued(),[4,2])
        self.assertEqual(self.decisions(),{2:'普通采集',3:'复用详情',4:'优先采集',5:'排除'})
        self.archive(4)
        screen.run(self.folder)
        self.assertEqual(self.queued(),[2])

    def test_invalid_page_does_not_publish_or_lose_progress(self):
        screen.run(self.folder)
        good = decision(2, '普通采集', '疑似面经')
        screen.run(self.folder, [good])
        saved = self.decisions()
        other = decision(4, '优先采集', '后训练面经')
        for entries in ([good], [other, other], [decision(1, '排除', '其他批次')],
                        [decision(3, '排除', '已归档')], [decision(4, '排除', ' ')],
                        [decision(5, '未知', '无效决策')]):
            with self.assertRaises(ValueError):
                screen.run(self.folder, entries)
        self.assertEqual(saved, self.decisions())
        self.assertEqual(self.queued(),[])

    def test_missing_hits(self):
        with store.connect(search.ADMIN) as db:
            db.execute('DELETE FROM search_hits WHERE batch=? AND pos=2',(self.folder.name,))
        with self.assertRaisesRegex(ValueError, '不一致'):
            screen.run(self.folder)
        self.assertEqual(self.decisions(),{})


if __name__ == '__main__':
    unittest.main()
