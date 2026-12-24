# PodScribe 私人 Telegram 机器人

## 先试一条短节目

1. 在 Telegram 中打开官方 [@BotFather](https://t.me/BotFather)，发送 /newbot，按提示设置名字和用户名。请为 PodScribe 新建专用机器人，避免与别的程序争用同一个 Token。
2. 准备 [阿里云百炼北京地域 API Key](https://bailian.console.aliyun.com/#/api-key)。北京按量付费 Key 如果已有两个模型的权限即可继续用，不需要单独申请两个 Key。语音模型是 qwen-audio-3.1-asr-flash-filetrans，章节整理用 qwen3.8-flash。不要用 Coding Plan 等专用套餐的 Key。
3. 本机 Windows 双击项目根目录的 start-bot.cmd。首次启动需要 Python 3.10 以上和可用的网络。也可以用下方命令。向导在本机隐藏输入机器人 Token 和百炼 Key。如果已经通过环境变量或本地命令行配置了百炼 Key，会直接读取。请勿将密钥、配对链接、数据库或终端截图发给其他人。
4. 用自己的 Telegram 打开终端显示的配对链接，在五分钟内点 Start。绑定后只有这个数字账号的私聊可触发识别。向导仅连接专属新机器人；若已有 Webhook 会退出，不会删除原设置。
5. 在 iPhone 小宇宙的公开单集点分享，能直接选 Telegram 时发给该机器人。分享卡片无法解析时，用「复制链接」粘贴到私聊。一次发一期。先用短节目确认收到 EPUB，打开附件，点「分享 → 图书」。消息按钮可另取 PDF、带时间戳的 Markdown 原稿、SRT 字幕。
6. 再发同一链接确认返回已有电子书，发送 /recent 查看最近八期。电脑关机或退出程序会暂停本机服务。只需试跑即可，不用先买服务器。

### 手动运行

```sh
python -m pip install ".[bot]"
python -m podscribe.telegram_bot --setup
```

后续启动使用 python -m podscribe.telegram_bot，无需再加 --setup。--check 只检查 Telegram、Webhook、配置项和本地数据库，不发起模型请求，不能代替真实转录。

向导配置在 ~/.podscribe/bot.env。也能自行设置环境变量或把 .env.example 复制成 .env 填写。优先级为系统环境变量、向导配置、当前目录 .env。不要同时使用两套不同的身份。只配 TELEGRAM_BOT_TOKEN 时，仅支持私聊 /id 获取本人数字 ID。配置 TELEGRAM_OWNER_ID 和 DASHSCOPE_API_KEY 后重启才能转录。设置 PODSCRIBE_POLISH=false 可跳过模型整理。

## 电脑关机后继续使用

先确认目标主机能稳定访问 api.telegram.org、www.xiaoyuzhoufm.com 和 dashscope.aliyuncs.com。需要可持续运行的 Linux 主机，安装 Docker Engine 和 Compose v2 即可。无需对外开放机器人端口，不要求域名、Webhook 或特定托管平台。不要开多个副本。

在旧电脑按 Ctrl+C 停止程序，再把干净的 PodScribe-Telegram.zip 传到自己的主机，解压后在项目目录执行以下命令。首次配对时输入同一机器人的密钥，重新点 Start。配对命令不在命令行参数或镜像中保存密钥。

```sh
docker compose build
docker compose run --rm bot podscribe-bot --setup-only
docker compose run --rm bot podscribe-bot --check
docker compose up -d
docker compose logs --tail 30 bot
```

回复 /recent 后再用短节目测试。重新配对不会自动迁移本机历史。若要保留历史，请先停掉旧实例，使用私有通道把旧机 ~/.podscribe/data 中对应的 SQLite 数据库复制到新实例 /data/.podscribe/data，确保文件属于 UID 10001，并在启动前做好备份。使用相同机器人和账号才能复用数据库。

配置和原稿以明文保存在私有 Docker 卷 library 的 /data/.podscribe 下。使用 docker compose down 停止，保留卷。更新代码时在相同目录执行 docker compose up -d --build。不要删除数据卷，丢失后需重新配对，旧节目也可能重新计费。

## 排查

- 连接失败或 401、404 提示，检查 Bot Token 和目标机器网络。409 通常表示其他进程正在轮询。已有 Webhook 时请使用专属新机器人。
- 第一次提交失败，核对百炼地域、余额、模型权限，检查音频是否公开、能否由百炼下载。当前支持带 24 位单集 ID 的 xiaoyuzhoufm.com/episode/ 链接。登录后、会员或无权访问的节目不处理。
- 状态已保存时会复用任务 ID 或原稿。识别明确失败后，点确认重试将关闭说话人区分并重新付费提交。网络中断造成提交结果不确定时，先核对百炼账单。超长节目请注意结果有效期和单声道说话人分离限制。
- 如果模型整理失败，相关章节显示原稿。说话人编号由模型生成。默认附件仅展示阅读版，原稿单独下载。自装 Linux 环境若缺中文字体，设置 PODSCRIBE_FONT 指向支持中文的 TrueType 字体文件，Docker 已安装文泉驿正黑。
- 不通过第三方机器人查询身份。Telegram 机器人会接收链接并发送稿件，百炼会处理音频 URL 和待整理的文字。不要发送敏感或无权转写的内容。如果凭证泄露，请在对应平台撤销后替换。
