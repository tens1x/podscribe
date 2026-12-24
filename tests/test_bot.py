import io
import json
import os
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from threading import Event
from unittest.mock import Mock, patch

import requests

from podscribe import ai_postprocess, worker, telegram_bot
from podscribe.exports import render
from podscribe.podcast_downloader import episode_urls
from podscribe.telegram_bot import Telegram, TelegramError, dispatch
from podscribe.transcriber import resume_transcription, TaskFailed

ID = '0123456789abcdef01234567'
URL = 'https://www.xiaoyuzhoufm.com/episode/' + ID
RAW = {'text': '你好。早上好。', 'sentences': [
    {'begin_time': 0, 'end_time': 2000, 'speaker_id': 0, 'text': '你好。'},
    {'begin_time': 64300, 'end_time': 67000, 'speaker_id': 1, 'text': '早上好。'}]}
EDIT = {'title': '开场 & 序', 'summary': '两人问好', 'paragraphs': ['你好！', '早上好！']}
BOOK = {'title': '示范 <播客>', 'url': URL, 'raw': RAW, 'edits': [EDIT]}


def message(uid=19, text=URL, mid=1):
    return {'update_id': mid, 'message': {'from': {'id': uid}, 'chat': {'id': uid, 'type': 'private'},
                                        'text': text}}


def button(data, uid=19):
    return {'update_id': 12, 'callback_query': {'id': 'cb', 'data': data, 'from': {'id': uid},
            'message': {'chat': {'id': uid, 'type': 'private'}}}}


class BotTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.lib = worker.Library(Path(folder.name) / 'test.sqlite3')
        self.bot = Telegram('private-token', 19)
        self.bot.request = Mock()
        self.wake = Event()

    def send(self, update):
        dispatch(update, self.bot, self.lib, self.wake)

    def test_private(self):
        self.send(message(uid=20))
        self.send(button('epub:' + ID, 20))
        group = message()
        group['message']['chat']['type'] = 'group'
        self.send(group)
        self.assertEqual(self.lib.recent(), [])
        self.bot.request.assert_not_called()
        self.bot.owner = None
        self.send(message())
        self.send(message(text='/id'))
        self.assertEqual(self.bot.request.call_count, 1)
        self.assertFalse(self.wake.is_set())

    @patch('podscribe.telegram_bot.sys.stdin.isatty', return_value=True)
    @patch('podscribe.telegram_bot.secrets.token_urlsafe', return_value='one-time')
    @patch('podscribe.telegram_bot.getpass.getpass', return_value='123456:abcdefghijklmnopqrstuvwxyz')
    @patch.dict(os.environ, DASHSCOPE_API_KEY='test-dashscope-key')
    @patch('builtins.print')
    def test_pair_only_via_private_start(self, printing, masked_input, challenge, tty):
        private = message(text='/start one-time')
        group = message(uid=44, text='/start one-time')
        group['message']['chat']['type'] = 'group'
        config_path = self.lib.path.parent / 'bot.env'
        with patch.object(telegram_bot, 'CONFIG', config_path), patch.object(
                Telegram, 'request', side_effect=[{'username': 'demo'}, {'url': ''},
                                                   [message(uid=77, text='/start wrong'), group, private]]):
            telegram_bot.setup()
        self.assertIn('TELEGRAM_OWNER_ID=19', config_path.read_text())
        self.assertNotIn('test-dashscope-key', str(printing.call_args_list))
        self.assertNotIn('abcdefghijklmnopqrstuvwxyz', str(printing.call_args_list))

    @patch('podscribe.telegram_bot.sys.stdin.isatty', return_value=True)
    @patch('podscribe.telegram_bot.getpass.getpass', return_value='123456:abcdefghijklmnopqrstuvwxyz')
    def test_setup_does_not_replace_webhook(self, masked_input, tty):
        config_path = self.lib.path.parent / 'bot.env'
        with patch.object(telegram_bot, 'CONFIG', config_path), patch.object(
                Telegram, 'request', side_effect=[{'username': 'demo'}, {'url': 'https://example.org'}]):
            with self.assertRaises(SystemExit):
                telegram_bot.setup()
        self.assertFalse(config_path.exists())

    def test_telegram_failure_masks_token(self):
        bot = Telegram('secret', 19)
        with patch('requests.post', side_effect=requests.Timeout('botsecret')):
            with self.assertRaises(TelegramError) as e:
                bot.say('text')
            self.assertNotIn('secret', str(e.exception))

    def test_share_and_duplicate(self):
        incoming = message(text='标题')
        incoming['message']['entities'] = [{'type': 'text_link', 'url': URL + '?share=x'}]
        self.send(incoming)
        self.send(incoming)
        self.send(message(text='收听 ' + URL + '，推荐 ' + URL, mid=2))
        self.assertTrue(self.wake.is_set())
        self.assertEqual(self.lib.claim()[0], ID)
        self.assertIsNone(self.lib.claim())
        self.assertEqual(self.bot.request.call_count, 2)
        self.assertEqual(episode_urls(URL.replace('www.', 'evil.')), [])

    def test_callbacks(self):
        self.send(message())
        self.lib.save(ID, BOOK, 'ready')
        self.send(button('md:' + ID))
        self.assertIn('早上好。', self.bot.request.call_args.kwargs['files']['document'][1].decode())
        self.send(message(mid=8))
        self.assertIn('两人问好', self.bot.request.call_args.kwargs['caption'])
        self.assertIsNone(self.lib.claim())

    @patch('podscribe.worker.resume_transcription', return_value=RAW)
    @patch('podscribe.worker.submit_transcription')
    @patch('podscribe.worker.edit_section', side_effect=requests.Timeout())
    def test_restore(self, edit, submit, poll):
        self.send(message())
        eid, book = self.lib.claim()
        book['task'] = 'waiting'
        self.lib.save(eid, book)
        self.lib.recover()
        worker.prepare(self.lib, *self.lib.claim(), True)
        submit.assert_not_called()
        poll.assert_called_once_with('waiting')
        state, book = self.lib.get(ID)
        self.assertEqual(state, 'ready')
        self.assertEqual(book['edits'], [None])
        self.assertEqual(book['raw'], RAW)

    @patch('podscribe.worker.submit_transcription')
    def test_ambiguous_submission_not_automatically_repeated(self, submit):
        self.send(message())
        eid, book = self.lib.claim()
        book['submitting'] = True
        with self.assertRaises(RuntimeError):
            worker.prepare(self.lib, eid, book, False)
        submit.assert_not_called()

    def test_failed_needs_retry_button(self):
        self.send(message())
        eid, book = self.lib.claim()
        book['error'] = worker.failure(book, TaskFailed())
        self.lib.save(eid, book, 'failed')
        self.send(message(mid=4))
        self.assertIsNone(self.lib.claim())
        self.send(button('retry:' + ID))
        self.assertTrue(self.lib.claim()[1]['no_speakers'])

    @patch.dict(os.environ, DASHSCOPE_API_KEY='test', PODSCRIBE_POLISH='true')
    @patch('time.sleep')
    @patch('requests.sessions.Session.request')
    def test_end_to_end(self, http, sleep):
        api = []
        def reply(method, url, **kw):
            api.append(url)
            if 'xiaoyuzhoufm' in url:
                return Mock(text='<script id="__NEXT_DATA__">{"props":{"pageProps":{"episode":'
                            '{"title":"播客","enclosure":{"url":"https://media.xyzcdn.net/a.m4a"}}}}}</script>')
            if url.endswith('/asr/transcription'):
                self.assertEqual(kw['json']['model'], 'qwen-audio-3.1-asr-flash-filetrans')
                self.assertEqual(kw['json']['input']['file_urls'], ['https://media.xyzcdn.net/a.m4a'])
                data = {'output': {'task_id': 'task'}}
            elif '/tasks/' in url:
                data = {'output': {'task_status': 'SUCCEEDED', 'results': [
                    {'transcription_url': 'https://result.test/file'}]}}
            elif 'result.test' in url:
                data = {'transcripts': [RAW]}
            elif url.endswith('/chat/completions'):
                self.assertEqual(kw['json']['model'], 'qwen3.8-flash')
                data = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(EDIT)}}]}
            else:
                self.fail(url)
            return Mock(json=lambda: data)

        http.side_effect = reply
        self.send(message())
        stop = Event()
        self.bot.request.side_effect = lambda *a, **kw: stop.set()
        worker.consume(self.lib, self.bot, True, stop, self.wake)
        self.assertEqual(self.lib.get(ID)[0], 'ready')
        self.assertEqual(self.bot.request.call_args.args, ('sendDocument',))
        self.send(message(mid=9))
        self.assertEqual(len(api), 5)

    def test_epub(self):
        with zipfile.ZipFile(io.BytesIO(render(BOOK, 'epub'))) as z:
            self.assertEqual(z.namelist()[0], 'mimetype')
            self.assertEqual(z.getinfo('mimetype').compress_type, zipfile.ZIP_STORED)
            self.assertEqual(z.read('mimetype'), b'application/epub+zip')
            for name in z.namelist():
                if name.endswith(('.opf', '.xml', '.xhtml')):
                    ET.fromstring(z.read(name))
            page = z.read('EPUB/c1.xhtml').decode()
            for phrase in ('说话人 2', '00:01:04', '早上好！', '开场 &amp; 序'):
                self.assertIn(phrase, page)
            self.assertIn('00:01:04,300', render(BOOK, 'srt').decode())

    def test_long_epub(self):
        raw = {'text': '测试' * 25000, 'sentences': []}
        with zipfile.ZipFile(io.BytesIO(render(dict(BOOK, raw=raw, edits=[]), 'epub'))) as z:
            parts = [z.read(i).decode() for i in z.namelist() if i.startswith('EPUB/c')]
            self.assertGreater(len(parts), 10)
            self.assertEqual(sum(p.count('测试') for p in parts), 25000)

    @patch('requests.post')
    def test_truncated(self, post):
        post.return_value.json.return_value = {'choices': [{'finish_reason': 'length'}]}
        raw = '原始稿。' * 900
        result, bad = ai_postprocess.postprocess_text(raw)
        self.assertEqual(bad, 2)
        self.assertEqual(result.replace('\n', ''), raw)

    @patch.dict(os.environ, DASHSCOPE_API_KEY='test')
    @patch('time.sleep')
    @patch('requests.get')
    def test_terminal(self, get, sleep):
        get.return_value.json.return_value = {'output': {'task_status': 'CANCELED'}}
        with self.assertRaises(TaskFailed):
            resume_transcription('task')
