import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from podscribe import config, main, setup_helper, task_state


class LocalTests(unittest.TestCase):
    def test_local_key_preserved(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(config, 'CONFIG_DIR', Path(folder)), \
                patch.object(config, 'CONFIG_FILE', Path(folder) / 'config.json'), \
                patch.dict(os.environ, DASHSCOPE_API_KEY='env'):
            config.save_config({'dashscope_api_key': 'file'})
            config.save_config({'use_ai': False})
            self.assertEqual(setup_helper.check_and_setup(), 'env')
            del os.environ['DASHSCOPE_API_KEY']
            self.assertEqual(setup_helper.check_and_setup(), 'file')

    @patch('podscribe.main.add_record')
    @patch('podscribe.podcast_downloader.extract_audio_url', return_value=('audio', 'title'))
    @patch('podscribe.transcriber.submit_transcription', return_value='task-id')
    @patch('podscribe.transcriber.resume_transcription', return_value={'text': 'raw', 'sentences': []})
    def test_cli_resume_at_edit(self, poll, submit, extract, record):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(task_state, 'STATE_DIR', Path(folder)), \
                patch.object(task_state, 'STATE_FILE', Path(folder) / 'last_task.json'), \
                patch.object(main.console, 'print'), patch.object(main.console, 'status'):
            cfg = dict(output_dir=folder, output_formats=['txt'])
            with patch('podscribe.ai_postprocess.postprocess_text', side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    main._process_episode('url', cfg, 1, 1)
            state = task_state.load_state()
            self.assertEqual(state['task_id'], 'task-id')
            self.assertEqual(state['raw_result']['text'], 'raw')
            with patch('podscribe.ai_postprocess.postprocess_text', return_value=('raw', 1)):
                self.assertTrue(main._process_episode('url', cfg, 1, 1, state))
            self.assertEqual(submit.call_count, 1)
            self.assertEqual(poll.call_count, 1)
            self.assertEqual((Path(folder) / 'title.txt').read_text(), 'raw')
