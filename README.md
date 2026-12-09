# Tripo AI 舆情与行业日报

这是一个 Python 3.11+ 的本地命令行工具：读取公开 RSS，按北京时间每天 10:30 的 24 小时窗口筛选新闻，写入 SQLite，并生成中文 Markdown 和 HTML。模型接口是可选的；没有密钥时会保留“待审核”摘要，不会凭空补新闻。

## 安装和首次演示

在项目目录运行：

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
cp .env.example .env
python -m tripo_daily.cli run --date 2026-10-08 --sample
```

样本会明确标为“样本”且使用 example.invalid，不会混入真实日报。报告在 `reports/2026-10-08.md` 和同名 HTML。查看候选而不写报告：`python -m tripo_daily.cli preview --sample`。真实采集：`python -m tripo_daily.cli run`；补跑：`... backfill --date 2026-10-01`；检查来源：`... sources check`。

## 网页版

启动本地网页：

```bash
source .venv/bin/activate
python -m tripo_daily.web
```

然后打开 http://127.0.0.1:8765。页面显示最新 HTML 日报，点击“刷新日报”会实际重新采集并生成当天报告。默认只监听本机，按 Ctrl+C 停止。

## 免费公网部署

项目已包含 `Dockerfile` 和 `render.yaml`，可部署到 Render 的 Free Web Service：将项目放到 GitHub 后，在 Render 选择 New → Web Service，连接仓库并选择 Docker，计划选择 Free，创建服务即可。平台会自动注入 `PORT`，应用监听 `0.0.0.0`。免费实例可能休眠，首次打开或刷新需要等待唤醒；SQLite 和本地报告文件适合演示与轻量使用，重启后不保证持久保存。不要把模型密钥提交到仓库，在平台环境变量中填写。

项目也包含 `vercel.json` 和 `api/index.py`，用于 Vercel Python Serverless 部署。Vercel 部署适合展示和轻量刷新；免费函数实例不保证本地 SQLite 持久化，长期使用应换成外部数据库或对象存储。

## 定时运行

macOS 用 launchd 的 `StartCalendarInterval` 设置 `Hour=10, Minute=30`，ProgramArguments 指向 `.venv/bin/tripo-daily run`，StandardOut/Err 写入项目日志；Linux 可用 systemd service + timer（`OnCalendar=*-*-* 10:30:00 Asia/Shanghai`，`Persistent=true`）。电脑关机时不会运行，需部署到持续运行主机。默认不发送邮件、企业微信或飞书。

## 配置来源和限制

公开 RSS/Atom/API 在 `config/sources.json`，当前包含 28 个已实际检查可访问的来源：OpenAI、Google DeepMind、Hugging Face、NVIDIA、Google AI、Microsoft Research、AWS、Unity、腾讯混元 GitHub Releases、arXiv，爱范儿、量子位、极客公园、VR陀螺、人民网中英文频道、Global Times 官方 RSS，以及 Google News 的中英文行业、监管、中美 AI 与芯片政策主题检索。Google News 是媒体聚合，不代表原始媒体核验；报告会标明来源类型。当前竞品包括 Meshy、影眸科技/Deemos（平台 Hyper3D，产品 Rodin）、腾讯混元/Hunyuan3D、阿里 Happy Horse，主要通过公开检索词发现；若其官网提供稳定 RSS/API，可直接加入配置。程序不绕过登录、付费墙、验证码或 robots；没有 RSS/API 的站点不能把网页结构当 API。抓取失败会记录并以非零状态退出，同时保留覆盖不完整提示。关键词和竞品可在 `tripo_daily/core.py` 配置；API 密钥只放 `.env`。运行测试：先执行 `pip install -e '.[dev]'`，再运行 `pytest`。

常见故障：网络或证书错误先运行 `sources check`；来源暂时不可用时查看报告“采集说明”；没有模型密钥属于正常的待审核模式。当前示例来源是否可访问取决于网络和对方 RSS 实际状态，本项目没有声称已验证实时新闻。

## 日报和飞书重点筛选

网站「今日要点」与飞书播报共用排序。网站最多展示 5 条，飞书每期最多推送 10 条，每条附一句与原文同语种的简介。先看北京时区日报窗口内的自身和竞品实质变化，再从 AI 3D、Physical AI 落地、Agent、算力与芯片、AI 版权及治理中选择有明确进展的报道。实际部署、量化评测、产品发布和正式政策进展优先，同一事件只占一条。论文仍按独立规则筛选，在重点中最多占两条。

重点附媒体或发布方链接。仅有 Google News 跳转链接的条目仍可在完整日报中作为线索查看。TechCrunch 和 SCMP 科技的官方 RSS 补充原文链接，摘要以来源公开提供的内容为准。遇到付费或仅提供标题的条目，简介会说明能读取的范围。

## KOL/KOC 观察

日报读取 `config/sources.json` 中的 YouTube 频道订阅、Bluesky 公开作者动态、个人博客和 Mastodon 的公开 RSS，以及 TripoSR、Hunyuan3D 和 TRELLIS.2 公开仓库的开发者议题。这些来源可直接读取，每条保留作者、原帖链接和发布时间。同一作者在多个来源发言时共用名额。

在正式环境设置 `YOUTUBE_DATA_API_KEY` 可启用 YouTube 主题检索。每次生成日报时，按 Tripo/VAST、竞品和 AI 3D 三组关键词查询窗口内的公开视频，再读取完整公开说明和付费推广标记。搜索到的新作者须给出同条件对比和量化结果。主题检索按 Google Cloud 项目配额运行。

内容须直接涉及 Tripo/VAST、已监测的竞品或 AI 3D 行业，并在公开说明中给出作者自己的测试条件和具体结果，或说明真实工作流中的操作环境与模型交付结果。带有赞助、联盟链接、折扣码等推广信号的内容，以及转载、传闻和缺乏结果的普通教程会被排除。微博和小红书人工录入条目作为线索，重点以可核验的创作者原始来源为准。

日报每期最多收录 3 条，同一作者最多 1 条，按原帖链接和话题去重。飞书卡片的 10 条重点中最多 1 条来自该栏目，简介注明作者。没有符合要求的原帖时，日报显示暂无入选内容。

## 论文发布筛选

日报在「AI 3D 与行业动态」下单列「值得关注的论文发布」。监测 arXiv、Hugging Face Daily Papers 和 Crossref 索引的正式期刊、会议论文，关注三维生成、网格材质、三维重建与渲染、交互式世界模型。筛选参考发表渠道、论文提供的公开资源、社区投票，以及新发布的模型、数据集或评测基准。社区收录时间和投票只用于发现和筛选，时效按论文原始发布时间判断。Crossref 正式论文只有出版日期时，按上一个完整自然日筛选。每日最多选入 4 篇论文，飞书重点中最多出现 2 篇。同一论文的不同版本合并展示。

## Supabase 历史存储与飞书每日推送

1. 在 Supabase 新建免费项目，打开 SQL Editor，复制执行 `supabase/schema.sql`。
2. 在 Project Settings → API 获取 Project URL 和 `service_role` key。`service_role` 只能配置在 Vercel 服务端，禁止放入网页或提交 Git。
3. 在 Vercel 项目 Settings → Environment Variables 添加 `SUPABASE_URL`、`SUPABASE_SERVICE_ROLE_KEY`。
4. 在飞书群添加自定义机器人，把 Webhook 和签名密钥分别填入 Vercel 的 `FEISHU_WEBHOOK_URL`、`FEISHU_SIGNING_SECRET`。第二个群使用独立机器人，在 Vercel 的 Production 环境设置 `FEISHU_SECONDARY_WEBHOOK_URL`，开启签名校验时再设置 `FEISHU_SECONDARY_SIGNING_SECRET`。
5. 在 Vercel 增加随机长字符串 `CRON_SECRET`，然后重新部署。

`vercel.json` 使用 Vercel Schedules 在北京时间每天 10:30 调用 `/api/cron/daily`。定时任务会生成日报、按日期写入 Supabase，并在配置飞书后推送群卡片。Supabase 未配置时网页仍可运行，但不会持久保存历史。飞书未配置时只保存日报。

Vercel Hobby 的触发窗口为北京时间 10:30–10:45，飞书送达时间还取决于日报处理耗时。函数运行上限为 180 秒，可在 Vercel 项目的 Schedules 中查看 `daily-report` 的执行记录。两群均已配置时，定时任务分别投递同一份日报。若日报已生成但发送失败，可使用带 `Authorization: Bearer $CRON_SECRET` 的请求重试当天的日报。原群调用 `/api/cron/feishu`，第二个群调用 `/api/cron/feishu?group=secondary`。
