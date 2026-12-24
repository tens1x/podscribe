"""Create a source-only distribution. Credentials and local data are never globbed."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parents[1]
target = root / 'dist' / 'PodScribe-Telegram.zip'
target.parent.mkdir(exist_ok=True)
files = ['Dockerfile', '.dockerignore', 'compose.yaml', '.env.example', '.gitignore',
         'README.md', 'deploy/README.md', 'pyproject.toml', 'start-bot.cmd', 'deploy/package.py',
         'tests/test_bot.py', 'tests/test_local.py']
modules = ['__init__', 'ai_postprocess', 'config', 'exports', 'history', 'main',
           'podcast_downloader', 'reading', 'setup_helper', 'srt_formatter', 'task_state',
           'telegram_bot', 'transcriber', 'worker']
with ZipFile(target, 'w', ZIP_DEFLATED) as archive:
    for name in files + ['podscribe/' + module + '.py' for module in modules]:
        archive.write(root / name, name)
print(target)
