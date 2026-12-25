# Muse Skills：多云主机监控 + AI 动态福利信息流 + Agent 作战看板

三个从真实日常使用中沉淀出来的可复用 Skill（给 Muse / AI Agent 的方法论 + 可运行模板），解决三个具体问题：

1. **主机散落在各个云、各个账号，记不住谁在哪、到期没、还活着没。**
2. **AI 新闻和免费福利天天刷，但要么不新、要么重复、要么领不到，还没人帮你跟进。**
3. **任务分给多个 AI Agent 后看不见谁在做、做到哪一步、额度还剩多少，手工建的任务还不真执行。**

| Skill | 一句话 | 目录 |
|---|---|---|
| 多云主机监控 | 常驻采集器轮询各家只读 API 汇总成统一快照，面板只负责展示；账单类计费 API 落盘缓存，监控不自己烧钱 | [`multi-cloud-host-monitor/`](multi-cloud-host-monitor/) |
| AI 动态与羊毛福利 | 信源分级 + 打分聚簇去重 + 来源日期上卡 + 一键派单领取/研究，带回执与领取护栏 | [`ai-news-freebies-feed/`](ai-news-freebies-feed/) |
| Agent 作战看板 | 任务分给谁、进行到哪一步、各 Agent 剩余额度一屏看清；看板上直接派单执行，手工建的任务默认真跑，回执回对话 | [`agent-operations-board/`](agent-operations-board/) |

## Skill 一：多云主机监控（multi-cloud-host-monitor）

架构：**collector collects, panel displays**。一台常开机器（免费云主机/VPS/小主机）跑纯 Python 标准库、零依赖的 `collector.py`，定时轮询 Altare、InstaBox、Kaggle、Colab、AWS 的只读 API，加上无 API 服务（Simular 等）的手动记录，产出统一 JSON 快照；Muse 空间、网页面板或任意前端拉快照按「服务商 → 账号 → 主机」三层展示。同一服务商多账号就是多条配置。

踩过的坑都写进了规则里：

- AWS Cost Explorer 按请求计费，轮询太勤监控本身就成了账单大头 —— 成本/额度查询落盘缓存、24 小时刷新、失败负缓存。
- 已删除的主机赖在面板上、账号改名产生重复 —— 稳定 ID 做键、同步清理、连跑两次零增删才算对。
- 手动记录伪装实时、编造 CPU 百分比 —— 手动源必须标注「非实时 + 最后核对日期」，拿不到的数字明说。
- 数字口径不清（毛成本还是净成本、哪份额度、何时到期）—— 每个数字带口径和时间。

目录内含：`SKILL.md`（方法论）、`README.md`（安装/配置/安全）、`collector.py`（脱敏可运行采集器）、`accounts.example.json`、`collector.env.example`、`skill.yaml`。

## Skill 二：AI 动态与羊毛福利（ai-news-freebies-feed）

参考 AIHOT 式做法并在真实使用中补齐短板的一条信息流流水线：

- **信源三级**：官方一手 / 官方账号与准官方 / 媒体与个人；官方 RSS 直抓、聚合精选、中英文定向搜索、确定性免费层目录多通道互补，单通道断供不空白。
- **打分聚簇去重**：预筛 + 0–100 精选分，同一事件只出一条、多来源并列，热度按独立来源数算。
- **日期纪律**：每条标注来源与来源日期，动态超窗丢弃，无日期沉底；额度/截止日期来源没写就标「未确认」，不编造。
- **一键派单**：福利点「让 Agent 帮我领取」、动态点「让 Agent 研究一下」，载荷自带全部上下文；点击即在对话回执、完成先发对话结果再回写记录，卡在用户步骤标「等你处理」不记失败。
- **领取护栏**：先回官网核实；验证码/密码/绑卡/付费停下等用户本人；不转述验证码、不绕验证、不开通付费订阅。

目录内含：`SKILL.md`（方法论）、`README.md`、`templates/`（信源分级、评分去重、派单护栏、条目结构、刷新清单模板）、`skill.yaml`。本 skill 是方法论与模板，不含现成前后端实现。

## Skill 三：Agent 作战看板（agent-operations-board）

一个人指挥多个 AI Agent（Muse 指挥审查、Capy/freecode 托管执行、用户本人也是执行者）时的作战面：图标化 Agent 卡带剩余额度环（百分比统一剩余口径），任务按等你处理/进行中/待派发/已完成分区，每条带当前步骤和时间线。

踩过的坑都写进了规则里：

- 手工新建任务只记一条不执行 —— 默认「创建并立即执行」，派单带回执回对话，防重复点。
- 进行中/待派发一直不动 —— 状态必须诚实，有真实动作才标进行中，卡住标等你处理并写明等什么；派发是主 Agent 的事。
- 数据刷新整页重刷、弹窗滚动串到背景、手机上任务列横滑藏到屏幕外 —— 原地 diff 刷新、弹窗滚动隔离、手机竖排全宽，逐个给了修法和验证方法。
- 其他会话的任务不进看板 —— 全会话常设同步规则 + 周期对账。
- Capy/freecode 托管实务：API 派单、Dock 隔离账号、每日额度路线、密钥只进安全存储、产物审查后交付。

目录内含：`SKILL.md`（方法论）、`README.md`、`skill.yaml`。本 skill 是方法论，看板本体按其数据模型与动作清单用全栈空间/应用搭建。

## 安装方法

### 方式 A：装进 Muse 技能目录

```bash
git clone <本仓库地址>
cp -r muse-skills/multi-cloud-host-monitor ~/workspace/custom-skills/
cp -r muse-skills/ai-news-freebies-feed ~/workspace/custom-skills/
cp -r muse-skills/agent-operations-board ~/workspace/custom-skills/
```

之后在对话里让 Muse「用多云主机监控 skill 帮我接入我的云账号」或「按 AI 动态福利 skill 建一条信息流」即可。

### 方式 B：给其他 Agent / 直接当文档用

把对应目录的 `SKILL.md` 作为系统提示或项目规则喂给你的 Agent；多云监控的 `collector.py` 可独立运行（见其 `README.md` 快速开始），信息流按 `templates/` 落地流水线。

### 配置你自己的账号（多云监控）

```bash
cd multi-cloud-host-monitor
cp accounts.example.json accounts.json   # 填你自己的只读凭据，删掉不用的服务商
cp collector.env.example collector.env   # SNAPSHOT_TOKEN 换成长随机串
set -a; . ./collector.env; set +a
python3 collector.py
curl -H "Authorization: Bearer <你的 SNAPSHOT_TOKEN>" http://127.0.0.1:8080/api/snapshot
```

所有凭据都用只读权限创建（InstaBox 只给 `machines:read`、AWS 只读 IAM 策略等），细节见该目录 `README.md`。`accounts.json` 与 `collector.env` 已被 `.gitignore` 排除，不要提交。

## 演示视频

> 演示视频待录制后放在这里：`<演示视频链接占位，发布时替换>`

计划演示内容（约 2–3 分钟）：

1. 多云监控面板总览：多服务商、多账号主机状态与告警，点开一台看规格/额度/到期。
2. 采集器部署：填一份示例配置、启动、curl 快照接口，面板刷新出新数据。
3. AI 动态福利信息流：今日头条、福利卡片的来源日期与精选分。
4. 一键派单：点「让 Agent 帮我领取」，对话里收到回执，处理完收到完整结果；演示卡在验证码时如何标「等你处理」。

录制时请使用示例/占位账号，不要在视频里露出真实邮箱、令牌或私人主机地址。

## 安全说明

- 本仓库全部为脱敏内容：无真实邮箱、账号名、令牌、订阅地址、私人主机地址；所有凭据位置都是占位符，由使用者填自己的。
- 采集器只读，不做启动/停止/删除；账单类计费 API 有缓存护栏。
- 领取类派单有硬护栏：验证码/绑卡/付费停下等用户本人，不绕验证。

## 许可证

MIT，见 [`LICENSE`](LICENSE)。
