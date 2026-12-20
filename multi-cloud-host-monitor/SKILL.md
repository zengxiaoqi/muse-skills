# Multi-Cloud Host Monitor（多云主机监控）

把散落在多个云服务商、多个账号下的主机收进一个面板：常驻采集器定时轮询各家只读 API，汇总成统一 JSON 快照；展示层（Muse 空间、网页面板或任何能拉 JSON 的前端）只负责显示。架构一句话：**collector collects, panel displays** —— 密钥只留在采集器一侧，面板永远不直连各家 API。

本目录自带可直接运行的脱敏版采集器 `collector.py`（纯 Python 标准库，零第三方依赖）、配置模板 `accounts.example.json` 与 `collector.env.example`。安装与配置见同目录 `README.md`。

## 架构与分工

- 采集器部署在一台常开的机器上（免费云主机、VPS、家里的小主机都可以），定时轮询，产出统一快照 `GET /api/snapshot`，结构为 `{ generatedAt, accounts[], instances[], alerts[] }`。
- 面板只做三件事：拉快照、按 服务商 → 账号 → 主机 三层渲染、展示告警。面板不保存任何服务商密钥，只保存采集器地址和快照令牌。
- 每台主机统一字段：`provider / accountId / accountAlias / name / status / spec / quota / expiresAt / consoleUrl / note / source / checkedAt`；状态枚举统一为 `running / sleeping / stopped / queued / offline / unknown / error`，各家原始状态在适配器里映射，不要把原始字符串透传到面板。
- 同一服务商多个账号 = 配置里多条记录，`id` 不同即可；账号标签要写清是哪个账号、用什么方式登录，不要用笼统的「账号1」糊弄过去（示例配置里的别名只是占位，填你自己的可辨识标签，但不要把邮箱等个人信息写进要公开的配置）。

## 支持的服务商与接入方式（全部只读）

- **Altare**：控制台生成团队 API Token，采集器自动查团队并列出服务器；采集器本身若跑在 Altare 上，再加一条 `local` 记录读自身 `/proc` 与 cgroup 限额。
- **InstaBox**：建 API Key 时 scope 只给 `machines:read`。
- **Kaggle**：Settings → API 生成 Key。注意 Kaggle API 不提供 GPU 周配额，配额仍需去网页核对，面板上要如实标注，不要编造百分比。
- **Colab**：需在自己的 Google Cloud 项目启用 Colab API、建 OAuth 客户端并授权拿到 refresh token；会话是临时的，状态只能尽力而为。
- **AWS**：建只读 IAM 用户（见 README 的最小权限说明），`regions` 只填你真有机器的区域，区域越多轮询越慢、请求越多。
- **Simular / 其他无公开只读 API 的服务**：用 `manual` 手动记录（`manualInstances`），并在面板上明确标注「手动记录 · 非实时 · 最后核对日期」，绝不能伪装成实时采集。
- 新增服务商时照现有适配器写一个 `collect_<provider>(account)` 函数并注册进 `COLLECTORS`，返回统一字段的实例列表即可。

## 计费 API 必须缓存：监控不能自己烧钱

- 上线前先查每个被轮询接口的计价方式，账单/成本/预测类接口优先查 —— 「只是读」不等于免费，有些按请求收费。
- AWS Cost Explorer 按请求计费（量级约每请求 0.01 美元，以官方定价为准）。本采集器的做法：成本与抵扣额度结果**落盘缓存**、默认 24 小时才刷新一次，失败时保留旧值并推进时间戳做负缓存，避免重启或报错变成变相高频轮询。改代码时不要把这层缓存拆掉。
- 缓存必须落盘而不是只放内存：采集器一重启内存缓存就清零，重启频繁时等于反复付费查询。
- 慢变数据（成本、额度、到期日）和快变数据（运行状态）分开节奏；面板上给慢变数字标注数据时间和口径（如毛成本还是抵扣后净成本、额度是全部抵扣还是某个计划的抵扣、到期日是额度到期还是计划结束，取更早的那个作安全期限）。
- 账单异常上涨时，先查自己的轮询量，再怀疑被监控的主机。

## 库存与身份对账

- 主机和账号用服务商的稳定 ID 做键，不要用可改名的显示名做键；改名不该产生重复账号或重复主机。
- 每次同步要删掉/墓碑化服务商已不再返回的主机（已删除的主机不能赖在面板上），但手动记录和采集失败账号的主机不能被误删；快照为空时视为采集故障，不要据此清空面板。
- 清理修复后连跑两次同步，第二次应零增删；面板主机数要与各服务商控制台逐账号对得上，再对外宣称正确。
- 状态推断要有证据：某家 API 没有 running 字段不等于主机停了；结合可达端口、心跳、最近轮询时间推断，并把证据和数据年龄显示在状态旁边；信号都失效才标 `unknown`，并说明缺哪路信号。

## 验证可见面，而不是只看后端

- 改完采集器或同步逻辑，打开用户真正看的面板刷新一次，确认新值出现在预期的卡片/行上，而不是只存在于后端 JSON。
- 资源用量（CPU/内存/磁盘/运行时长）能报的要报；报不了的（如 API 只给状态和规格、临时会话无用量接口）要明说原因，不要留无声空白，更不要编造百分比。
- 采集失败的账号要在面板上显示错误与时间，不能静默消失，也不能拖垮其他账号的快照（单账号异常隔离）。

## 安全底线

- 所有适配器只读：不启动、不停止、不删除、不改配置。控制类操作若以后要加，单独设计、单独授权、单独确认。
- 密钥只放采集器的环境变量或 `accounts.json`，两者都不进公开仓库（仓库 `.gitignore` 已排除）；快照接口必须带 `SNAPSHOT_TOKEN` 鉴权，令牌用长随机串。
- 给每个服务商的令牌都按最小权限创建（只读 scope / 只读 IAM 策略），并定期轮换；令牌一旦出现在聊天、截图或提交记录里，立即作废重建。
- 采集器对外只暴露 `/health`（公开、只回时间）和带鉴权的 `/api/snapshot`、`/api/report`；不要顺手把其他内部服务的代理端点挂在同一个公开端口上。

## 限制（先说清，再使用）

- 手动源永远不是实时的；Kaggle GPU 配额、Colab 会话状态等拿不到的数字只能标注「需网页核对」。
- 免费托管的采集器宿主本身可能休眠、被回收或改端口；面板要显示快照时间，过期快照要显眼标注，不要拿旧数据冒充现状。
- 本 skill 提供采集器与方法论，不含任何现成的面板前端代码；展示层按快照契约自行实现（Muse 空间、静态页、表格都行）。

## Available connectors

- Use `muse.connector_search` to find other connectors and `muse.skill_search` to find related skills.
- If nothing here fits, look on the web for a maintained API or MCP server and set it up with [Custom Connectors and MCPs](/opt/muse/skills/custom-connector-setup/SKILL.md), or build a custom connector.

## Alternatives for better results

- 先用一条 `manual` 记录把采集器 → 面板整条链路跑通，再逐个接入真实服务商账号，每接一个就在面板上核对一遍。
