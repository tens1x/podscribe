"""Personal Telegram long-poll bot. No web server or public port required."""
import argparse
import getpass
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sys
from threading import Event, Thread
import time

from dotenv import load_dotenv
import requests

from podscribe.config import load_config
from podscribe.exports import render
from podscribe.podcast_downloader import episode_urls
from podscribe.worker import Library, consume

HELP = ('把小宇宙的公开单集链接发给我，可以带分享标题。每条消息发一期。\n'
        '完成后会发回章节要点和 EPUB。iPhone 上打开文件，点分享，选「图书」。\n'
        '/recent 最近的节目与进度　/id 我的数字 ID')
LABELS = {'queued': '排队中', 'working': '处理中', 'ready': '已完成', 'failed': '需重试'}
MIME = {'epub': 'application/epub+zip', 'pdf': 'application/pdf',
        'md': 'text/markdown', 'srt': 'application/x-subrip'}
CONFIG = Path.home() / '.podscribe' / 'bot.env'


class TelegramError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(f'Telegram HTTP {code}')


class Telegram:
    def __init__(self, token, owner):
        self.base = 'https://api.telegram.org/bot' + token + '/'
        self.owner = owner

    def request(self, method, files=None, **params):
        # Telegram embeds the token in its URL. Never bubble up the raw exception.
        for attempt in range(2):
            try:
                response = requests.post(self.base + method, data=params, files=files,
                                         timeout=(10, 60), allow_redirects=False)
                data = response.json()
                if data.get('ok'):
                    return data['result']
                code = data.get('error_code', response.status_code)
                if code == 429 and not attempt:
                    time.sleep(min(60, int(data.get('parameters', {}).get('retry_after', 3))))
                    continue
                raise TelegramError(code)
            except (requests.RequestException, ValueError, KeyError, AttributeError):
                raise TelegramError(0) from None

    def updates(self, offset, timeout=30):
        return self.request('getUpdates', offset=offset, timeout=timeout,
                            allowed_updates='["message","callback_query"]')

    def say(self, text, rows=None):
        args = {'chat_id': self.owner, 'text': text, 'link_preview_options': '{"is_disabled":true}'}
        if rows:
            args['reply_markup'] = keyboard(rows)
        self.request('sendMessage', **args)

    def present(self, eid, book):
        if book.get('error'):
            self.say(book['error'], [[('确认重试', 'retry:' + eid)]])
            return
        self.document(eid, book, 'epub')

    def document(self, eid, book, fmt):
        data = render(book, fmt)
        title = book['title'][:70]
        filename = re.sub(r'[\x00-\x1f\\/:*?"<>|]', '', title).strip() or eid
        caption = '《' + title + '》'
        args = {}
        if fmt == 'epub':
            edits = book['edits']
            notes = [s['summary'][:100] for s in edits if s][:3]
            if notes:
                caption += '\n\n' + '\n'.join('· ' + s for s in notes)
            if edits.count(None):
                caption += f'\n\n{edits.count(None)} 节未完成润色，已保留原稿。'
            caption += '\n\n在 iPhone 上点开附件，选择「分享 → 图书」。'
            buttons = [('PDF', 'pdf:' + eid), ('原稿 MD', 'md:' + eid)]
            if book['raw']['sentences']:
                buttons.append(('字幕 SRT', 'srt:' + eid))
            args['reply_markup'] = keyboard([buttons])
        self.request('sendDocument', chat_id=self.owner, caption=caption,
                     files={'document': (filename + '.' + fmt, data, MIME[fmt])}, **args)


def keyboard(rows):
    return json.dumps({'inline_keyboard': [
        [{'text': label, 'callback_data': command} for label, command in row] for row in rows
    ]}, ensure_ascii=False)


def dispatch(update, bot, lib, wake):
    cb = update.get('callback_query')
    msg = (cb.get('message') if cb else update.get('message')) or {}
    sender = (cb or msg).get('from', {})
    uid = sender.get('id')
    chat = msg.get('chat', {})
    if not uid or sender.get('is_bot') or chat.get('type') != 'private' or chat.get('id') != uid:
        return
    text = (msg.get('text') or msg.get('caption') or '').strip()
    if not cb and text in ('/id', '/start') and not bot.owner:
        bot.request('sendMessage', chat_id=uid, text=f'你的数字 ID 是 {uid}。服务尚未绑定账号。')
        return
    if uid != bot.owner:
        return
    retry = False
    if cb:
        bot.request('answerCallbackQuery', callback_query_id=cb['id'])
        match = re.fullmatch(r'(epub|pdf|md|srt|retry|open):([0-9a-f]{24})', cb.get('data', ''))
        if not match:
            return
        cmd, eid = match.groups()
        state, book = lib.get(eid)
        if not book:
            bot.say('未找到这期节目，请重新发送链接。')
            return
        if state == 'ready':
            bot.document(eid, book, cmd if cmd in MIME else 'epub')
            return
        if state != 'failed':
            bot.say(LABELS[state] + '，完成后会发回文件。')
            return
        if cmd != 'retry':
            bot.present(eid, book)
            return
        retry, text = True, book['url']
    elif text in ('/start', '/help') or text.startswith('/start '):
        bot.say(HELP)
        return
    elif text == '/id':
        bot.say(f'你的数字 ID 是 {uid}。')
        return
    elif text in ('/recent', '/status'):
        rows = [[(LABELS[status] + ' · ' + (title or eid)[:28], 'open:' + eid)]
                for eid, status, title in lib.recent()]
        bot.say('最近的节目 · 点标题查看' if rows else '还没有记录，发一条公开单集链接即可。', rows)
        return
    else:
        # iOS can share a title with the episode hidden behind a rich-text link.
        entities = msg.get('entities', []) + msg.get('caption_entities', [])
        text += ' ' + ' '.join(e['url'] for e in entities if e.get('type') == 'text_link' and e.get('url'))
    urls = episode_urls(text)
    if len(urls) != 1:
        bot.say(HELP)
        return
    eid = urls[0].rsplit('/', 1)[-1]
    result = lib.enqueue(urls[0], update['update_id'], retry)
    if result == 'new':
        wake.set()
        bot.say('已加入队列。你可以先离开，完成后会收到电子书。')
    elif result in ('ready', 'failed'):
        bot.present(eid, lib.get(eid)[1])
    elif result != 'duplicate':
        bot.say('这期节目已在处理中，无需重复发送。')


def setup():
    if not sys.stdin.isatty():
        sys.exit('请在自己的交互式终端运行配置向导。')
    if CONFIG.exists():
        sys.exit('已有配置，请在本机编辑 ~/.podscribe/bot.env。')
    token = getpass.getpass('粘贴新机器人的 Bot Token（隐藏输入）: ').strip()
    if not re.fullmatch(r'\d+:[A-Za-z0-9_-]{20,}', token):
        sys.exit('Bot Token 格式不正确。')
    bot = Telegram(token, None)
    name = bot.request('getMe')['username']
    if bot.request('getWebhookInfo').get('url'):
        sys.exit('该机器人已有 Webhook，请使用专属的新机器人。')
    key = os.getenv('DASHSCOPE_API_KEY') or (load_config() or {}).get('dashscope_api_key')
    if not key or key == 'your_api_key_here':
        key = getpass.getpass('粘贴百炼北京 API Key（隐藏输入）: ').strip()
    if not re.fullmatch(r'[A-Za-z0-9_.-]{12,}', key):
        sys.exit('请检查百炼 API Key。')
    challenge = secrets.token_urlsafe(16)
    print(f'用自己的 Telegram 打开下方一次性链接，点击 Start。不要分享此链接。\n'
          f'https://t.me/{name}?start={challenge}')
    end = time.monotonic() + 300
    offset = None
    while time.monotonic() < end:
        for update in bot.updates(offset, 10):
            offset = update['update_id'] + 1
            msg = update.get('message', {})
            chat = msg.get('chat', {})
            if (chat.get('type') == 'private' and chat.get('id') == msg.get('from', {}).get('id')
                    and msg.get('text') == '/start ' + challenge):
                uid = chat['id']
                CONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with CONFIG.open('x', encoding='utf8') as f:
                    CONFIG.chmod(0o600)
                    f.write(f'TELEGRAM_BOT_TOKEN={token}\nTELEGRAM_OWNER_ID={uid}\nDASHSCOPE_API_KEY={key}\n')
                print(f'已绑定账号 {uid}。配置保存在 {CONFIG}。')
                return
    sys.exit('五分钟内未收到绑定消息，未保存密钥，请重新配置。')


def serve(bot, lib):
    stop, wake = Event(), Event()
    if lib:
        lib.recover()
        polish = os.getenv('PODSCRIBE_POLISH', 'true').lower() not in ('off', 'false', '0')
        worker = Thread(target=consume, args=(lib, bot, polish, stop, wake), daemon=True)
        worker.start()
    offset = None
    backoff = 1
    try:
        while True:
            if lib and not worker.is_alive():
                sys.exit('处理线程已退出，请检查存储和磁盘空间。')
            try:
                updates = bot.updates(offset)
                backoff = 1
            except TelegramError as exc:
                if exc.code in (401, 404, 409):
                    raise
                logging.warning('Telegram connection interrupted (%s), retrying', exc.code)
                time.sleep(backoff)
                backoff = min(60, backoff * 2)
                continue
            for update in updates:
                try:
                    dispatch(update, bot, lib, wake)
                except (TelegramError, OSError, ValueError) as exc:
                    logging.warning('Could not respond (%s)', type(exc).__name__)
                    try:
                        bot.say('暂时无法发送文件。请用 /recent 取回，或选择其他格式。')
                    except TelegramError:
                        pass
                offset = update['update_id'] + 1
    finally:
        stop.set()
        wake.set()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--setup', action='store_true', help='Privately pair this bot with one account')
    parser.add_argument('--setup-only', action='store_true', help='Pair and exit without polling for jobs')
    parser.add_argument('--check', action='store_true', help='Check Telegram without starting a worker')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.setup or args.setup_only:
            setup()
            if args.setup_only:
                return
        load_dotenv(CONFIG, interpolate=False)
        load_dotenv(Path.cwd() / '.env', interpolate=False)
        token = os.getenv('TELEGRAM_BOT_TOKEN', '').strip()
        owner = os.getenv('TELEGRAM_OWNER_ID', '').strip()
        if not re.fullmatch(r'\d+:[A-Za-z0-9_-]{20,}', token):
            sys.exit('缺少有效 Bot Token。请运行 podscribe-bot --setup。')
        if owner and not re.fullmatch(r'[1-9]\d{0,19}', owner):
            sys.exit('TELEGRAM_OWNER_ID 应为正整数。')
        bot = Telegram(token, int(owner) if owner else None)
        identity = bot.request('getMe')
        if bot.request('getWebhookInfo').get('url'):
            sys.exit('该机器人已绑定 Webhook。请使用专用机器人，未更改已有设置。')
        print('Telegram 已连接 @' + identity['username'], flush=True)
        lib = None
        if owner:
            if not os.environ.get('DASHSCOPE_API_KEY', '').strip():
                sys.exit('请配置百炼北京地域 DASHSCOPE_API_KEY。')
            folder = Path(os.getenv('PODSCRIBE_DATA_DIR', '~/.podscribe/data')).expanduser()
            lib = Library(folder / f"{identity['id']}-{owner}.sqlite3")
            print('已绑定。数据库可用。百炼模型需实际转录验证。', flush=True)
        else:
            print('未绑定，仅响应 /id 和 /start，不会发起付费转录。', flush=True)
        if not args.check:
            serve(bot, lib)
    except KeyboardInterrupt:
        print('已停止。')
    except TelegramError as exc:
        hints = {401: '请检查 Bot Token', 404: '请检查 Bot Token', 409: '请停止其他正在轮询的实例'}
        sys.exit(f'Telegram 连接失败 ({exc.code})。' + hints.get(exc.code, '请检查网络。'))


if __name__ == '__main__':
    main()
