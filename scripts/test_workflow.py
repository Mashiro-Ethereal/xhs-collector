"""从空目录开始，使用模拟的搜索响应和详情页走完本地流程。"""
import io
import json
import demo
import search_db as store
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import detail_media
import fetch
import reader
import screen
import search
from test_search import response
from test_fetch import IMAGE, snapshot


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        admin = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'data'
        self.enterContext(patch.object(search, 'ADMIN', admin))
        self.enterContext(patch.object(search, 'BATCHES', admin / '采集批次'))
        self.enterContext(redirect_stdout(io.StringIO()))
        search.initialize()

    def configure(self, *options):
        with patch.object(sys, 'argv', ['search.py', 'configure', '徒步', *options]):
            search.main()

    def test_fresh_install_and_manual_selection(self):
        self.configure('-q', '西山 徒步', '-q', '西山  徒步', '--limit', '2', '--latest',
                       '--comments', 'full')
        search.initialize()
        with patch.object(search, 'request', return_value=response(1, 2)) as request:
            batch = search.run('run', '徒步')
        request.assert_called_once_with('西山 徒步', 2, latest=True)
        self.configure('-q', '新搜索词')
        folder = search.BATCHES / batch
        screen.list_notes(batch)
        with self.assertRaises(ValueError):
            screen.run(folder, selected=[1, 9])
        screen.run(folder, selected=[2])
        rows = fetch.queue(folder, [])
        self.assertEqual([r['n'] for r in rows], [2])
        self.assertTrue(rows[0]['full_comments'])
        note = snapshot(rows[0])
        note['data']['title'] = '路线<script>alert(1)</script>'
        with patch.object(fetch, 'page', return_value=note), patch.object(
                detail_media, 'image', side_effect=lambda item: detail_media.store(item[0], IMAGE, 'image')):
            self.assertEqual(fetch.run(folder, 'run', []), 0)
        self.assertEqual(fetch.run(folder, 'check', []), 0)
        reader.build()
        html = (search.ADMIN / 'index.html').read_text()
        self.assertIn('路线&lt;script&gt;', html)
        self.assertNotIn('<script>alert(1)', html)
        self.assertIn('图1.webp', html)
        self.assertNotIn('token=', html)

    def test_interview_template(self):
        self.configure('--interview', '--team', '甲', '--plan', '乙')
        plan = search.load_plan('徒步')
        self.assertIn('徒步 甲 面试', plan['queries'])
        self.assertIn('徒步 乙 面经', plan['queries'])
        self.assertEqual(plan['config']['评论模式'], 'interview')

    def test_demo_starts_from_empty_bank(self):
        root = search.ADMIN / 'demo'
        demo.build(root)
        with store.connect(root, True) as db:
            self.assertEqual(tuple(db.execute('SELECT code,wordings,notes FROM bank_counts').fetchone()),
                             ('CO01', 2, 2))
            self.assertEqual(db.execute('SELECT count(*) FROM job_current').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM intel_current').fetchone()[0], 2)
            self.assertEqual(list(db.execute('PRAGMA foreign_key_check')), [])
        contents = (root / '统一题库.html').read_text().split('const data=', 1)[1]
        data = json.JSONDecoder().raw_decode(contents)[0]
        self.assertEqual(data['knowledge']['links']['CO01'], ['binary-search/bounds'])
        self.assertEqual(data['study']['items']['CO01']['level'], 'P0')
        with store.connect(search.ADMIN, True) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM notes').fetchone()[0], 0)

    def test_installed_adapter_and_reader_syntax(self):
        js = fetch.script().replace('/*DETAIL_OPTIONS*/', '{blocked,interview:true}')
        subprocess.run(['node', '--check'], input=js, text=True, check=True)
