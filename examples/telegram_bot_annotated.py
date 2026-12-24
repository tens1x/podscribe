# PodScribe  |  从双击启动到 Telegram 账号绑定
#
# 阅读路线
#   1. 先看下面的 Windows 启动脚本，了解第一次为什么会出现向导。
#   2. 搜索 def setup()，看隐藏输入、生成专属链接、等待确认、保存配置。
#   3. 搜索 def main()，看下次启动时怎样跳过向导并读取配置。
#   4. 想了解绑定后如何收链接、发电子书，再看 serve()、dispatch() 和 document()。
#
# 这是 podscribe/telegram_bot.py 的完整注释副本，仍依赖本项目的其他模块。
# 阅读时不必运行。已有机器人在线时，请勿再启动第二个实例。
# 在项目根目录用 PowerShell 仅查看用法（不会连接 Telegram 或写入配置）：
#   .\.runtime\venv\Scripts\python.exe -X utf8 -m examples.telegram_bot_annotated --help
#
# 一、双击 start-bot.cmd 后发生了什么
# 下面用 # 收录批处理原文，Python 会跳过这一段。行首的 # 不属于批处理语法。
#
# 关闭命令回显，让变量只在这个脚本里生效。%~dp0 是启动脚本所在目录。
#     @echo off
#     setlocal
#     cd /d "%~dp0"
#
# 优先用项目自己的 Python。第一次运行时如果找不到，就新建虚拟环境。
#     set "PY=.runtime\venv\Scripts\python.exe"
#     if not exist "%PY%" (
#       py -3 -m venv .runtime\venv
#       if errorlevel 1 goto fail
#     )
#
# 检查 Python 版本。>nul 2>&1 隐去检查输出，失败时转到统一的错误提示。
#     "%PY%" -c "import sys;assert sys.version_info>=(3,10)" >nul 2>&1
#     if errorlevel 1 (
#       echo Python 3.10+ is required. Install Python 3.12 or use Docker.
#       goto fail
#     )
#
# 尝试导入依赖。缺少模块时，用同一个 Python 安装当前项目和 bot 扩展依赖。
#     "%PY%" -c "import dotenv,requests,reportlab" >nul 2>&1
#     if errorlevel 1 (
#       "%PY%" -m pip install ".[bot]"
#       if errorlevel 1 goto fail
#     )
#
# 先清空启动参数。三个 if 串起来表示要同时满足三个条件才进入向导：
# 个人 bot.env 不存在、项目 .env 不存在、环境里也没定义 Token。
# 这里仅检查文件是否存在，空的 .env 也会让它跳过向导。
#     set "SETUP="
#     if not exist "%USERPROFILE%\.podscribe\bot.env" if not exist ".env" if not defined TELEGRAM_BOT_TOKEN set "SETUP=--setup"
#
# -X utf8 启用 UTF-8，-m 运行项目中的 Python 模块。首次附加 --setup，之后通常留空。
#     "%PY%" -X utf8 -m podscribe.telegram_bot %SETUP%
#     if errorlevel 1 goto fail
#     exit /b 0
#
# 失败时保留窗口，方便查看错误信息。
#     :fail
#     echo Check the message above. Do not share API keys or tokens.
#     pause
#     exit /b 1

# 二、Python 机器人源码（只添加注释）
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

# 这些功能由项目其他模块提供。向导只用 load_config() 读取旧配置。
# 生成电子书、提取单集链接、排队转录分别交给 exports、podcast_downloader 和 worker。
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
# Path.home() 指当前用户的主目录。Windows 下对应 %USERPROFILE%\.podscribe\bot.env。
CONFIG = Path.home() / '.podscribe' / 'bot.env'


# Telegram 的请求地址含有 Token。报错时只保留错误码，避免把完整地址打印到窗口。
class TelegramError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(f'Telegram HTTP {code}')


# 把 Telegram 接口封装成一个对象。配对前 owner 为 None，配对后是账号的数字 ID。
class Telegram:
    def __init__(self, token, owner):
        self.base = 'https://api.telegram.org/bot' + token + '/'
        self.owner = owner

    # method 是接口名，例如 getMe。**params 收集每个接口各自需要的参数。
    def request(self, method, files=None, **params):
        # Telegram embeds the token in its URL. Never bubble up the raw exception.
        for attempt in range(2):
            try:
                # 这里的 (10, 60) 是连接和读取超时（秒）。它和下方 getUpdates 的等待时间各自独立。
                response = requests.post(self.base + method, data=params, files=files,
                                         timeout=(10, 60), allow_redirects=False)
                data = response.json()
                if data.get('ok'):
                    return data['result']
                code = data.get('error_code', response.status_code)
                # 429 表示请求过于频繁。按返回的秒数等待，最多等 60 秒，只重试一次。
                if code == 429 and not attempt:
                    time.sleep(min(60, int(data.get('parameters', {}).get('retry_after', 3))))
                    continue
                raise TelegramError(code)
            except (requests.RequestException, ValueError, KeyError, AttributeError):
                raise TelegramError(0) from None

    # 长轮询是程序主动向 Telegram 等消息。offset 告诉服务器从哪条更新开始取。
    def updates(self, offset, timeout=30):
        return self.request('getUpdates', offset=offset, timeout=timeout,
                            allowed_updates='["message","callback_query"]')

    def say(self, text, rows=None):
        args = {'chat_id': self.owner, 'text': text, 'link_preview_options': '{"is_disabled":true}'}
        if rows:
            args['reply_markup'] = keyboard(rows)
        self.request('sendMessage', **args)

    # 后台处理结束后，默认回传 EPUB。处理失败时给出可以手动确认的重试按钮。
    def present(self, eid, book):
        if book.get('error'):
            self.say(book['error'], [[('确认重试', 'retry:' + eid)]])
            return
        self.document(eid, book, 'epub')

    def document(self, eid, book, fmt):
        # render 返回文件内容。把标题中不宜用作文件名的字符去掉，标题为空时用单集 ID。
        data = render(book, fmt)
        title = book['title'][:70]
        filename = re.sub(r'[\x00-\x1f\\/:*?"<>|]', '', title).strip() or eid
        caption = '《' + title + '》'
        args = {}
        if fmt == 'epub':
            edits = book['edits']
            # 最多摘出三条要点。某节未完成润色时，书中仍保留该节的原始转录。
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


# 按钮显示名称与实际命令分开存放。比如用户看到 PDF，程序收到 pdf:加单集 ID。
def keyboard(rows):
    return json.dumps({'inline_keyboard': [
        [{'text': label, 'callback_data': command} for label, command in row] for row in rows
    ]}, ensure_ascii=False)


# 处理一条 Telegram 更新。它可能是用户发的消息，也可能是一次按钮点击。
def dispatch(update, bot, lib, wake):
    cb = update.get('callback_query')
    msg = (cb.get('message') if cb else update.get('message')) or {}
    # 点击按钮时，消息本身通常来自机器人，真正点击按钮的人要从回调的 from 字段取。
    sender = (cb or msg).get('from', {})
    uid = sender.get('id')
    chat = msg.get('chat', {})
    # 只处理真人与机器人的私聊，并核对私聊 ID 和发送者 ID。
    if not uid or sender.get('is_bot') or chat.get('type') != 'private' or chat.get('id') != uid:
        return
    text = (msg.get('text') or msg.get('caption') or '').strip()
    if not cb and text in ('/id', '/start') and not bot.owner:
        bot.request('sendMessage', chat_id=uid, text=f'你的数字 ID 是 {uid}。服务尚未绑定账号。')
        return
    # 这是绑定后每条消息都会经过的权限检查。其他人即使知道机器人用户名也无法提交转录。
    if uid != bot.owner:
        return
    retry = False
    if cb:
        bot.request('answerCallbackQuery', callback_query_id=cb['id'])
        # 只接收约定好的操作和 24 位十六进制单集 ID。
        match = re.fullmatch(r'(epub|pdf|md|srt|retry|open):([0-9a-f]{24})', cb.get('data', ''))
        if not match:
            return
        cmd, eid = match.groups()
        state, book = lib.get(eid)
        if not book:
            bot.say('未找到这期节目，请重新发送链接。')
            return
        # 已有成品就重新导出，需要重试的失败任务则等待用户明确点击。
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
        # iPhone 分享时，网址有时藏在可点击的标题里。把它补到文本中一起解析。
        entities = msg.get('entities', []) + msg.get('caption_entities', [])
        text += ' ' + ' '.join(e['url'] for e in entities if e.get('type') == 'text_link' and e.get('url'))
    urls = episode_urls(text)
    if len(urls) != 1:
        bot.say(HELP)
        return
    eid = urls[0].rsplit('/', 1)[-1]
    # 持久化任务后通知后台线程。重复提交时根据已有状态返回成品或提示。
    result = lib.enqueue(urls[0], update['update_id'], retry)
    if result == 'new':
        wake.set()
        bot.say('已加入队列。你可以先离开，完成后会收到电子书。')
    elif result in ('ready', 'failed'):
        bot.present(eid, lib.get(eid)[1])
    elif result != 'duplicate':
        bot.say('这期节目已在处理中，无需重复发送。')


# 三、首次配置向导  |  这里就是终端中出现输入提示的地方
# 调用顺序为 main() → setup() → 返回 main()。只有绑定成功才会写入新配置。
def setup():
    # 第 1 步  确认用户能在当前终端交互输入，并避免覆盖已经存在的个人配置。
    if not sys.stdin.isatty():
        sys.exit('请在自己的交互式终端运行配置向导。')
    if CONFIG.exists():
        sys.exit('已有配置，请在本机编辑 ~/.podscribe/bot.env。')
    # 第 2 步  getpass 在正常交互终端中关闭输入回显，粘贴后看不到字符是正常现象。
    # strip() 去掉复制时带入的首尾空白。密钥只在运行时输入，无需写进源代码。
    token = getpass.getpass('粘贴新机器人的 Bot Token（隐藏输入）: ').strip()
    # fullmatch 要求整串符合“数字、冒号、至少 20 个允许的字符”。这里只检查外形。
    if not re.fullmatch(r'\d+:[A-Za-z0-9_-]{20,}', token):
        sys.exit('Bot Token 格式不正确。')
    # 此时还不知道谁是主人。调用 getMe 实际验证 Token，并取回后面拼链接要用的用户名。
    bot = Telegram(token, None)
    name = bot.request('getMe')['username']
    # Webhook 会把消息推送到指定网址，与当前的长轮询方式冲突。发现已有设置时直接退出。
    if bot.request('getWebhookInfo').get('url'):
        sys.exit('该机器人已有 Webhook，请使用专属的新机器人。')
    # 第 3 步  优先使用环境变量，其次读取 ~/.podscribe/config.json 中的旧版百炼配置。
    # 本程序在 setup() 返回后才加载两个 .env 文件，注意读取顺序。
    key = os.getenv('DASHSCOPE_API_KEY') or (load_config() or {}).get('dashscope_api_key')
    # 没有可用值或读到示例占位符时，才会出现第二个隐藏输入框。
    if not key or key == 'your_api_key_here':
        key = getpass.getpass('粘贴百炼北京 API Key（隐藏输入）: ').strip()
    # 这里只检查百炼 Key 的字符和长度。能否调用所选模型，要到实际转录时才能确认。
    if not re.fullmatch(r'[A-Za-z0-9_.-]{12,}', key):
        sys.exit('请检查百炼 API Key。')
    # 第 4 步  生成 16 个随机字节并编码成能放进网址的短字符串。
    # 链接里放的是本次随机码，不包含 Bot Token 或百炼 Key。
    # 拿到链接的人有机会抢先绑定，所以只在自己的 Telegram 打开。
    challenge = secrets.token_urlsafe(16)
    print(f'用自己的 Telegram 打开下方一次性链接，点击 Start。不要分享此链接。\n'
          f'https://t.me/{name}?start={challenge}')
    # 第 5 步  用单调时钟计算五分钟期限，避免系统时间被手动调整影响倒计时。
    # 循环在每次发请求前检查期限，最后一次网络等待可能让实际耗时略长。
    end = time.monotonic() + 300
    offset = None
    while time.monotonic() < end:
        # 每次让 Telegram 最多等 10 秒，有消息会提前返回。超时没有消息就继续等。
        for update in bot.updates(offset, 10):
            # 加 1 表示下一次从这条之后开始取。即使消息与配对无关，也不会在循环里反复处理它。
            offset = update['update_id'] + 1
            msg = update.get('message', {})
            chat = msg.get('chat', {})
            # 点链接再点 Start，Telegram 会发送“/start 空格 随机码”。
            # 必须是私聊、聊天 ID 与发送者一致、指令完整匹配。单发 /start 无法完成绑定。
            if (chat.get('type') == 'private' and chat.get('id') == msg.get('from', {}).get('id')
                    and msg.get('text') == '/start ' + challenge):
                # 第 6 步  取出这条私聊的数字 ID 作为主人。以后验证 ID，不依赖可能改名的用户名。
                uid = chat['id']
                CONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                # 用 x 模式独占创建。即使等待期间另一个进程刚建了配置文件，也不会覆盖它。
                with CONFIG.open('x', encoding='utf8') as f:
                    # 在支持 Unix 权限的系统上，700 限制目录访问，600 只允许所有者读写文件。
                    # Windows 的访问权限由系统另行管理。bot.env 是明文文件，请勿分享或提交到仓库。
                    CONFIG.chmod(0o600)
                    # 写入三行“变量名=值”。下一次启动由 main() 读取，不需要重新输入或点击链接。
                    f.write(f'TELEGRAM_BOT_TOKEN={token}\nTELEGRAM_OWNER_ID={uid}\nDASHSCOPE_API_KEY={key}\n')
                print(f'已绑定账号 {uid}。配置保存在 {CONFIG}。')
                return
    # 循环正常走完说明未收到匹配消息。写文件的代码在成功分支里，所以超时不会保存新密钥。
    sys.exit('五分钟内未收到绑定消息，未保存密钥，请重新配置。')


# 四、绑定之后  |  主线程收消息，后台线程处理耗时的转录和润色。
def serve(bot, lib):
    stop, wake = Event(), Event()
    if lib:
        # 先恢复未完成的工作。wake 用来通知后台有新任务，stop 用来通知它退出。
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
                # 无效凭证或轮询冲突需要人工处理。临时断线则逐步延长重试间隔，最长 60 秒。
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


# 五、程序入口  |  文件末尾会调用 main()，原始启动脚本传来的参数在这里解析。
def main():
    parser = argparse.ArgumentParser()
    # --setup 配置后继续运行。--setup-only 配置成功就退出。--check 检查连接后跳过收消息循环。
    parser.add_argument('--setup', action='store_true', help='Privately pair this bot with one account')
    parser.add_argument('--setup-only', action='store_true', help='Pair and exit without polling for jobs')
    parser.add_argument('--check', action='store_true', help='Check Telegram without starting a worker')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        # 向导只在显式传入配置参数时运行。若配置成功且未要求退出，就接着读刚写好的文件。
        if args.setup or args.setup_only:
            setup()
            if args.setup_only:
                return
        # load_dotenv 默认不覆盖已有变量，优先级为进程环境变量 > 个人 bot.env > 当前目录 .env。
        # interpolate=False 让文件中的值按字面读取，避免自动替换变量引用。
        load_dotenv(CONFIG, interpolate=False)
        load_dotenv(Path.cwd() / '.env', interpolate=False)
        token = os.getenv('TELEGRAM_BOT_TOKEN', '').strip()
        owner = os.getenv('TELEGRAM_OWNER_ID', '').strip()
        if not re.fullmatch(r'\d+:[A-Za-z0-9_-]{20,}', token):
            sys.exit('缺少有效 Bot Token。请运行 podscribe-bot --setup。')
        if owner and not re.fullmatch(r'[1-9]\d{0,19}', owner):
            sys.exit('TELEGRAM_OWNER_ID 应为正整数。')
        bot = Telegram(token, int(owner) if owner else None)
        # 无论首次配置还是日常启动，都用最终读取到的 Token 检查机器人身份和 Webhook 状态。
        identity = bot.request('getMe')
        if bot.request('getWebhookInfo').get('url'):
            sys.exit('该机器人已绑定 Webhook。请使用专用机器人，未更改已有设置。')
        print('Telegram 已连接 @' + identity['username'], flush=True)
        lib = None
        if owner:
            if not os.environ.get('DASHSCOPE_API_KEY', '').strip():
                sys.exit('请配置百炼北京地域 DASHSCOPE_API_KEY。')
            # 按机器人 ID 和主人 ID 分开保存任务数据库。--check 也会执行这一步。
            folder = Path(os.getenv('PODSCRIBE_DATA_DIR', '~/.podscribe/data')).expanduser()
            lib = Library(folder / f"{identity['id']}-{owner}.sqlite3")
            print('已绑定。数据库可用。百炼模型需实际转录验证。', flush=True)
        else:
            print('未绑定，仅响应 /id 和 /start，不会发起付费转录。', flush=True)
        # --check 不启动后台转录线程，也不会验证百炼模型是否可调用。
        if not args.check:
            serve(bot, lib)
    except KeyboardInterrupt:
        print('已停止。')
    except TelegramError as exc:
        hints = {401: '请检查 Bot Token', 404: '请检查 Bot Token', 409: '请停止其他正在轮询的实例'}
        sys.exit(f'Telegram 连接失败 ({exc.code})。' + hints.get(exc.code, '请检查网络。'))


# 直接运行此模块才调用 main()。把它作为模块导入时，只定义上面的函数和类。
if __name__ == '__main__':
    main()
