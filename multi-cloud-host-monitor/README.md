# 多云主机监控采集器（Multi-Cloud Host Monitor）

常驻在一台常开机器上，定时轮询多个云服务商的只读 API，把所有账号、所有主机汇总成一份统一 JSON 快照；面板（Muse 空间、网页、表格等任意前端）从采集器拉快照展示。

架构：**采集器负责采，面板负责看**。服务商密钥只存在采集器一侧，面板只保存采集器地址和一个快照令牌。

支持：Altare、InstaBox、Kaggle、Colab、AWS、Simular（手动记录），以及任意无 API 服务的手动记录；同一服务商可配多个账号。

## 文件

| 文件 | 说明 |
|---|---|
| `collector.py` | 采集器本体，纯 Python 3 标准库，零第三方依赖 |
| `accounts.example.json` | 账号配置模板，复制为 `accounts.json` 后填你自己的只读凭据 |
| `collector.env.example` | 环境变量模板，复制为 `collector.env` 后填写 |
| `SKILL.md` | 给 AI Agent 的方法论：架构、计费缓存、对账与安全规则 |

## 快速开始（本机试跑）

```bash
cp accounts.example.json accounts.json   # 编辑：删掉不用的服务商，填自己的只读凭据
cp collector.env.example collector.env   # 编辑：至少把 SNAPSHOT_TOKEN 换成长随机串
set -a; . ./collector.env; set +a
python3 collector.py
```

另开一个终端验证：

```bash
curl http://127.0.0.1:8080/health
curl -H "Authorization: Bearer <你的 SNAPSHOT_TOKEN>" http://127.0.0.1:8080/api/snapshot
```

建议先只保留一条 `manual` 示例记录跑通链路，再逐个接入真实账号。

## 部署到常开机器

任何能跑 Python 3 且能被面板访问到的机器都可以（免费云主机、VPS、家庭小主机）：

1. 上传 `collector.py` 和填好凭据的 `accounts.json`（或用环境变量 `ACCOUNTS_JSON` 传入配置字符串）。
2. 设置环境变量：`PORT`（平台分配给你的监听端口）、`POLL_SECONDS`（默认 300）、`SNAPSHOT_TOKEN`（长随机串）。
3. 启动命令：`python3 collector.py`；用平台的进程守护/重启策略保证它常驻。
4. 面板里填采集器地址 `http://<你的采集器地址>:<端口>` 和同一个 `SNAPSHOT_TOKEN`。

注意：有些托管沙箱的主端口被 SSH 等服务占用，需要在平台的网络设置里另开一个端口给采集器，并把 `PORT` 设成那个端口。

## 接口契约

- `GET /health`：健康检查（公开，只回 `ok` 和快照生成时间）。
- `GET /api/snapshot`：全部账号/主机/告警快照，需 `Authorization: Bearer <SNAPSHOT_TOKEN>`。
- `POST /api/report`：主机自报状态（同样需鉴权），请求体 `{ name, note, status, spec, provider, accountId, accountAlias }`，适合没有 API 但能跑脚本的主机主动上报。

快照结构：`{ generatedAt, accounts[], instances[], alerts[] }`。每台主机统一字段：`provider / accountId / accountAlias / name / status / spec / quota / expiresAt / consoleUrl / note / source / checkedAt`。状态枚举：`running / sleeping / stopped / queued / offline / unknown / error`。告警由采集器根据状态异常与 30 天内到期自动派生。

## 环境变量

| 变量 | 说明 | 默认 |
|---|---|---|
| `PORT` | 监听端口 | `8080` |
| `POLL_SECONDS` | 轮询间隔秒数 | `300` |
| `SNAPSHOT_TOKEN` | 快照/上报接口鉴权令牌，自己生成长随机串 | 空 = 不鉴权（不推荐，仅限本机调试） |
| `ACCOUNTS_JSON` | 账号配置 JSON 字符串；不设则读同目录 `accounts.json` | — |

## 各服务商接入要点（全部只读）

- **Altare**：在控制台生成团队 API Token 填入 `token`；采集器自动查团队并列出服务器。采集器若就跑在 Altare 上，再加一条 `provider: "local"` 记录，`instanceName` 填你给这台机器起的名字，采集器会读自身 CPU/内存/磁盘/运行时长。
- **InstaBox**：建 API Key 时 scope 只给 `machines:read`，填入 `apiKey`。
- **Kaggle**：Settings → API 生成 Key，`username` + `apiKey` 一起填。注意：Kaggle API 不提供 GPU 周配额，配额仍需网页核对，面板上请如实标注。
- **Colab**：在自己的 Google Cloud 项目启用 Colab API、建 OAuth 客户端、完成授权后把 `clientId / clientSecret / refreshToken` 填入。Colab 会话是临时的，状态尽力而为。
- **AWS**：建一个只读 IAM 用户，策略至少覆盖 EC2 只读（如托管策略 `AmazonEC2ReadOnlyAccess`）；如需成本与抵扣额度，再单独授予 Cost Explorer / Billing 的只读权限。`regions` 只填你真有机器的区域。
- **Simular / 其他无公开只读 API 的服务**：用 `provider: "manual"`（或 `"simular"`）+ `manualInstances` 手动记录状态、规格、额度、到期日。**手动记录不是实时数据**，面板上必须标注「手动记录 · 非实时」和最后核对日期。

## 安全提醒

- **计费 API 先算账再轮询**：AWS Cost Explorer 等账单类接口按请求计费。采集器已把成本/额度查询做成落盘缓存、默认 24 小时刷新一次、失败负缓存；不要拆掉缓存，也不要把 `POLL_SECONDS` 调到分钟级以下去刷账单接口。账单异常上涨时先查自己的轮询量。
- **令牌最小权限**：每个服务商都用只读 scope / 只读策略的专用令牌，不要用主账号密码或全权限 Key。令牌泄露（发到聊天、截图、提交进仓库）立即作废重建。
- **密钥不进仓库**：`accounts.json`、`collector.env` 已被 `.gitignore` 排除；公开分享前再自己 grep 一遍确认没有真实邮箱、账号名、令牌和私人主机地址。
- **快照接口必须鉴权**：`SNAPSHOT_TOKEN` 用长随机串；采集器地址不要裸奔在公网无鉴权。
- **只读边界**：本采集器不做启动/停止/删除等任何写操作。需要控制功能时单独设计、单独授权，不要顺手给只读令牌加权限。

## 限制

- 手动源非实时；Kaggle GPU 配额、Colab 会话等拿不到的数据只能标注「需网页核对」，不要编造。
- 免费宿主可能休眠或回收，面板应显示快照生成时间，过期要显眼标注。
- 本仓库只含采集器与方法论，不含面板前端；展示层按上面的快照契约自行实现。

## 许可证

MIT，见仓库根目录 `LICENSE`。
