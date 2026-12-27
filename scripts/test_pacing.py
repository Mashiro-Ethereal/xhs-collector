"""用虚拟时钟和临时库验证跨任务调度，禁止实际浏览器调用。"""
import io
from contextlib import redirect_stdout
import tempfile
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import fetch
import pacing
import search
import search_db as store
from test_search import init_database, response


class PacingTests(unittest.TestCase):
    def setUp(self):
        self.admin = Path(self.enterContext(tempfile.TemporaryDirectory()))
        init_database(self.admin)
        self.enterContext(patch.object(search, 'ADMIN', self.admin))
        self.enterContext(patch.object(search, 'BATCHES', self.admin/'采集批次'))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.clock = 10000
        self.enterContext(patch.object(pacing.time, 'time', lambda:self.clock))
        self.enterContext(patch.object(pacing.time, 'sleep', self.advance))
        self.command = self.enterContext(patch.object(fetch, 'command', return_value={'ok':True,'data':[]}))
        self.request = self.enterContext(patch.object(search, 'request', return_value=response(1)))

    def advance(self, seconds):
        self.clock += seconds

    def events(self):
        with store.connect(self.admin, True) as db:
            return db.execute('SELECT * FROM collection_events ORDER BY seq').fetchall()

    def test_start_cadence_and_recovery(self):
        search.run('run','甲')
        with pacing.access(self.admin, '详情', '1'):
            self.advance(12)
        fetch.call('xiaohongshu','comments','https://example.com/1?token=secret')
        self.advance(90)
        fetch.call('xiaohongshu','download','https://example.com/1')
        history = self.events()
        self.assertEqual([e['started'] for e in history],[10000,10010,10020,10080,10170])
        self.assertEqual(history[-2]['wait'],48)
        self.assertEqual(history[-2]['target'],'1')
        self.assertEqual(history[-1]['wait'],0)

    def test_timeout_containing_script_is_not_a_block(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            with pacing.access(self.admin,'详情','1'):
                raise subprocess.TimeoutExpired(['eval','captcha 300013 token=secret'],180)
        event = self.events()[0]
        self.assertEqual(event['error'],'TimeoutExpired')
        self.assertFalse(event['gate'])
        self.assertFalse(event['until_at'])

    def test_media_uses_no_detail_slot(self):
        with pacing.access(self.admin,'详情','1'):
            self.advance(7)
        with pacing.access(self.admin,'原图直取','1'):
            self.advance(2)
        with pacing.access(self.admin,'评论附图','1'):
            self.advance(3)
        with pacing.access(self.admin,'详情','2'):
            pass
        self.assertEqual([e['wait'] for e in self.events()],[0,0,0,48])
        self.assertEqual(self.events()[-1]['details'],2)

    def test_rest_persists_across_calls(self):
        for n in range(21):
            with pacing.access(self.admin, '详情', str(n)):
                self.advance(8)
        history = self.events()
        self.assertEqual(history[19]['wait'],52)
        self.assertEqual(history[20]['wait'],300)

    def test_cooldown_and_repeat(self):
        for _ in range(2):
            with self.assertRaisesRegex(pacing.Pause,'300013'):
                with pacing.access(self.admin,'详情','1'):
                    raise pacing.cli_error('安全限制 300013')
            last = self.events()[-1]
            self.assertEqual(last['until_at']-last['finished'],600)
            self.advance(599)
            with self.assertRaises(pacing.Pause):
                fetch.call('xiaohongshu','comments','https://example.com/1')
            self.command.assert_not_called()
            self.advance(1)

    def test_verify_gates_search_until_confirmed(self):
        self.request.side_effect = [b'{"ok":false,"error":{"message":"Security Verification"}}',
                                    response(1),response(2)]
        with self.assertRaisesRegex(ValueError,'需要验证'):
            search.run('run','乙')
        self.advance(7200)
        with self.assertRaises(pacing.Pause):
            fetch.call('xiaohongshu','download','https://example.com/1')
        self.command.assert_not_called()
        with pacing.access(self.admin,'人工确认',''):
            pass
        search.run('run','乙')
        self.assertEqual(self.request.call_count,3)

    def test_page_errors_preserve_category_only(self):
        row = dict(id='1'*24, url='https://example.com/?token=secret')
        self.command.side_effect = [dict(ok=True), dict(ok=True,data={'error':'安全限制 300013'})]
        with patch.object(fetch, 'script', return_value='/*DETAIL_OPTIONS*/'):
            with self.assertRaisesRegex(pacing.Pause, '300013'):
                fetch.page(row,False)
        self.assertEqual(self.events()[-1]['error'],'限流 300013')
        self.assertNotIn('secret',str(dict(self.events()[-1])))
        self.assertIsInstance(pacing.cli_error({'code':'AUTH_REQUIRED'}),pacing.Pause)
        self.assertFalse(pacing.restriction('页面空白'))
