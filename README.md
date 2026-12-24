# PodScribe

小宇宙播客转文字工具。输入播客链接，自动提取音频并转录为文本。

- 语音识别：Qwen-Audio 3.1 ASR（阿里通义千问语音大模型）
- 命令行输出：TXT 纯文本 / SRT 带时间戳字幕
- Telegram 输出：EPUB 电子书 / PDF / Markdown 原稿 / SRT 字幕
- AI 后处理：自动加标点、分段（基于通义千问 LLM）

## 在 iPhone 上用 Telegram

按照 [机器人配置与部署说明](deploy/README.md) 绑定自己的账号。私聊机器人发送一条公开小宇宙单集链接，收到带章节要点的 EPUB 后，在 iPhone 点「分享 → 图书」。消息下方可以另取 PDF、Markdown 原稿和 SRT 字幕。发送 /recent 找回最近八期。只处理绑定账号的私聊。电脑试用时需要保持程序运行，部署到常开服务器后可以关闭电脑。

机器人与命令行共用 `qwen-audio-3.1-asr-flash-filetrans` 和 `qwen3.8-flash`。自动生成的说话人编号、时间戳和章节摘要可能存在误差，请以原音频为准。

## 本地命令行前置要求

- macOS / Linux / Windows
- Python 3.10+
- 阿里云百炼平台 API Key

### 获取 API Key

1. 打开 [百炼控制台](https://bailian.console.aliyun.com/)，注册/登录阿里云账号
2. 进入 [API-KEY 管理](https://bailian.console.aliyun.com/#/api-key)
3. 创建 API Key（选择北京地域）

> API Key 以 `sk-` 开头。同一个 Key 同时用于语音识别（Qwen-Audio 3.1 ASR）和 AI 后处理（Qwen LLM），无需分别申请。
>
> 本地优先读取环境变量 `DASHSCOPE_API_KEY`，其次读取 `~/.podscribe/config.json`。命令行不会自动加载 .env 文件。

## 安装

```bash
# 1. 安装 pipx（如果还没装）
brew install pipx        # macOS
sudo apt install pipx    # Linux
python -m pip install --user pipx  # Windows

# 2. 安装 PodScribe
pipx install .  # 在本项目目录下安装当前版本
```

## 使用

```bash
podscribe
```

首次运行会引导你配置 API Key。之后进入交互式界面：

```
╭───────────────────────────────────────╮
│  🎙  PodScribe  v0.3.0               │
│  Podcast → Text, powered by AI       │
│                                       │
│  Format: txt + srt                    │
│  Output: ~/PodScribe                  │
│  AI post: on                          │
╰───────────────────────────────────────╯
? What would you like to do?
› Start transcription
  Edit config
  View history
  Quit
```

### 转写流程

1. 选择 **Start transcription**
2. 粘贴小宇宙播客链接（支持带标题的分享文本或多条单集链接，重复链接自动合并）
3. 自动完成：解析页面 → 转写音频 → AI 润色 → 保存文件

### 子命令

```bash
podscribe config    # 直接进入设置
podscribe history   # 查看历史记录
```

## 功能特性

| 功能 | 说明 |
|------|------|
| 语音转文字 | Qwen-Audio 3.1 ASR，支持中文（含方言）、英语等多语种 |
| SRT 字幕 | 带句级时间戳，可直接用于视频字幕 |
| AI 后处理 | 自动修标点、去语气词、分段落 |
| 批量转写 | 一次粘贴多个链接，依次转写 |
| 断点续传 | 中断后再次运行可恢复上次任务 |
| 音频下载 | 可选保存原始音频文件到指定目录 |
| 交互式界面 | 上下箭头选择、空格多选、彩色输出 |

## 配置项

在 **Edit config** 菜单中可修改：

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| Output formats | txt + srt | 选择输出 TXT、SRT 或两者 |
| Save audio | off | 是否保存原始音频文件 |
| Audio directory | ~/PodScribe/audio | 音频保存路径 |
| AI post-process | on | 是否用 LLM 润色转写结果 |
| Output directory | ~/PodScribe | 转写结果保存路径 |

## 配置和数据

- 本地首次交互输入的 API Key 以明文写入 `~/.podscribe/config.json`，历史在同目录的 `history.json`。中断时，当前工作目录的 `.podscribe/last_task.json` 可能含原稿。成功后清除该断点文件。不要同时在同一目录启动多个命令行任务。
- 机器人使用 SQLite 保存进度和稿件。百炼接收音频地址和需要整理的文本，Telegram 接收你发来的链接和返回的文件。详见 [部署与数据保留](deploy/README.md)。
- 只处理自己有权转写的内容。不要上传密钥、状态文件或转写结果到公开仓库。

## 开发

```bash
python -m pip install -e ".[bot]"
python -m unittest discover -s tests -v
python -m podscribe.telegram_bot --help
python deploy/package.py
```
