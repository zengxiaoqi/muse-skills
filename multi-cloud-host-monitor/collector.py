#!/usr/bin/env python3
"""
多云主机监控采集器（部署在 Altare 常驻运行）

- 定时轮询各云服务商 API，汇总成统一 JSON 快照
- 面板（Muse 空间）通过 GET /api/snapshot 拉取，Bearer Token 鉴权
- 只用 Python 标准库，无第三方依赖，Altare Python 模板直接可跑
- 密钥只放环境变量或 accounts.json（勿提交到公开仓库）

账号配置：环境变量 ACCOUNTS_JSON（JSON 字符串）或同目录 accounts.json
格式见 accounts.example.json。同一服务商多个账号 = 多条记录。
本文件为可公开分享的脱敏版：不含任何真实账号、令牌或私人主机地址，
所有凭据都由使用者通过环境变量 / accounts.json 自行填入（见 README）。
"""
import base64
import hashlib
import hmac
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "300"))
PORT = int(os.environ.get("PORT", "8080"))
SNAPSHOT_TOKEN = os.environ.get("SNAPSHOT_TOKEN", "")

STATUS_MAP = {
    "running": "running", "active": "running", "online": "running",
    "started": "running", "ready": "running",
    "sleeping": "sleeping", "suspended": "sleeping", "paused": "sleeping",
    "hibernated": "sleeping", "idle": "sleeping",
    "stopped": "stopped", "stop": "stopped", "terminated": "stopped",
    "shutting-down": "stopped", "deleted": "stopped",
    "queued": "queued", "pending": "queued", "starting": "queued",
    "creating": "queued", "provisioning": "queued",
    "offline": "offline", "unreachable": "offline",
    "error": "error", "failed": "error", "crashed": "error",
}


def norm_status(raw):
    if raw is None:
        return "unknown"
    if isinstance(raw, bool):
        return "running" if raw else "stopped"
    return STATUS_MAP.get(str(raw).strip().lower(), "unknown")


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def http_json(url, headers=None, data=None, method=None, timeout=30):
    req = urllib.request.Request(url, headers=headers or {}, data=data,
                                 method=method or ("POST" if data else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", "replace")
    return json.loads(body) if body.strip() else {}


def instance(account, iid, name, status, spec="", quota="", expires_at="",
             console_url="", note="", source="实时采集"):
    return {
        "id": f"{account['id']}:{iid}",
        "provider": account.get("displayProvider", account["provider"]),
        "accountId": account["id"],
        "accountAlias": account.get("alias", account["id"]),
        "name": name,
        "status": norm_status(status),
        "spec": spec,
        "quota": quota,
        "expiresAt": expires_at,
        "consoleUrl": console_url,
        "note": note,
        "source": source,
        "checkedAt": now_iso(),
    }


# ---------------- 各服务商适配器（全部只读） ----------------

def collect_instabox(account):
    key = account["apiKey"]
    data = http_json("https://api.instabox.sh/v1/machines",
                     {"Authorization": f"Bearer {key}"})
    items = data.get("machines") or data.get("items") or data.get("data") or []
    out = []
    for m in items:
        spec_bits = []
        if m.get("vcpus"):
            spec_bits.append(f"{m['vcpus']} vCPU")
        mem = m.get("memMiB") or m.get("memoryMiB")
        if mem:
            spec_bits.append(f"{round(mem / 1024)} GiB")
        if m.get("gpuType"):
            spec_bits.append(f"GPU {m['gpuType']}")
        out.append(instance(
            account, m.get("id", m.get("name", "?")),
            m.get("name") or str(m.get("id", "machine")),
            m.get("status") or m.get("state"),
            spec=" / ".join(spec_bits),
            console_url="https://instabox.sh",
        ))
    return out


def collect_altare(account):
    token = account["token"]
    headers = {"Authorization": f"Bearer {token}"}
    base = "https://console.altare.gg/api"
    team = account.get("teamId")
    if not team:
        me = http_json(f"{base}/api-tokens/self", headers)
        team = (me.get("team") or {}).get("id") or me.get("teamId")
    data = http_json(f"{base}/tenants/{team}/servers", headers)
    items = data.get("items") or data.get("servers") or []
    out = []
    for s in items:
        spec_bits = []
        if s.get("cpuPercent"):
            spec_bits.append(f"{s['cpuPercent'] / 100:g} 核")
        if s.get("memoryMb"):
            spec_bits.append(f"{round(s['memoryMb'] / 1024, 1):g} GB 内存")
        if s.get("diskMb"):
            spec_bits.append(f"{round(s['diskMb'] / 1024, 1):g} GB 磁盘")
        status = s.get("status") or s.get("state") or s.get("powerState")
        if status is None and "running" in s:
            status = s["running"]
        out.append(instance(
            account, s.get("id", s.get("name", "?")),
            s.get("name") or str(s.get("id", "server")), status,
            spec=" / ".join(spec_bits),
            console_url="https://console.altare.gg",
            note=s.get("ip") or "",
        ))
    return out


def collect_kaggle(account):
    user, key = account["username"], account["apiKey"]
    auth = base64.b64encode(f"{user}:{key}".encode()).decode()
    headers = {"Authorization": f"Basic {auth}"}
    qs = urllib.parse.urlencode({"user": user, "pageSize": 50})
    data = http_json(f"https://www.kaggle.com/api/v1/kernels/list?{qs}", headers)
    items = data if isinstance(data, list) else data.get("kernels", [])
    out = []
    for k in items:
        ref = k.get("ref") or k.get("slug") or k.get("title", "?")
        out.append(instance(
            account, ref, k.get("title") or ref,
            k.get("status") or "unknown",
            spec="GPU 会话（配额需网页核对）",
            console_url=f"https://www.kaggle.com/code/{ref}",
            note="Kaggle API 不提供 GPU 周配额，状态以网页为准",
        ))
    return out


def collect_colab(account):
    form = urllib.parse.urlencode({
        "client_id": account["clientId"],
        "client_secret": account["clientSecret"],
        "refresh_token": account["refreshToken"],
        "grant_type": "refresh_token",
    }).encode()
    tok = http_json("https://oauth2.googleapis.com/token", data=form)
    headers = {"Authorization": f"Bearer {tok['access_token']}"}
    data = http_json("https://colaboratory.googleapis.com/v1beta/runtimes",
                     headers)
    items = data.get("runtimes") or []
    out = []
    for r in items:
        name = r.get("name", "runtime")
        spec = r.get("accelerator") or r.get("runtimeSpec") or "Colab runtime"
        out.append(instance(
            account, name.split("/")[-1], name, "running",
            spec=str(spec),
            console_url="https://colab.research.google.com",
        ))
    if not out:
        out.append(instance(account, "none", "无正在运行的 runtime",
                            "stopped", spec="免费版闲置约90分钟断开",
                            console_url="https://colab.research.google.com"))
    return out


def _aws_sign(key, msg):
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def _aws_signed_post(access, secret, region, service, host, body,
                     content_type, extra_headers=None):
    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    headers_map = {"content-type": content_type, "host": host,
                   "x-amz-date": amz_date}
    if extra_headers:
        headers_map.update({k.lower(): v for k, v in extra_headers.items()})
    signed = ";".join(sorted(headers_map))
    canonical_headers = "".join(f"{k}:{headers_map[k]}\n"
                                for k in sorted(headers_map))
    payload_hash = hashlib.sha256(body.encode()).hexdigest()
    canonical = "\n".join(["POST", "/", "", canonical_headers, signed,
                           payload_hash])
    scope = f"{date_stamp}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope,
                         hashlib.sha256(canonical.encode()).hexdigest()])
    k = _aws_sign(("AWS4" + secret).encode(), date_stamp)
    k = _aws_sign(k, region)
    k = _aws_sign(k, service)
    k = _aws_sign(k, "aws4_request")
    signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    headers = {"Content-Type": content_type, "X-Amz-Date": amz_date,
               "Authorization": (f"AWS4-HMAC-SHA256 Credential={access}/{scope}, "
                                 f"SignedHeaders={signed}, Signature={signature}")}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(f"https://{host}/", data=body.encode(),
                                 headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", "replace")


def _aws_ce(access, secret, target, payload):
    text = _aws_signed_post(
        access, secret, "us-east-1", "ce", "ce.us-east-1.amazonaws.com",
        json.dumps(payload), "application/x-amz-json-1.1",
        {"X-Amz-Target": f"AWSInsightsIndexService.{target}"})
    return json.loads(text)


_aws_cost_cache = {"at": 0.0, "value": ""}
# 缓存必须落盘：只存内存的话采集器一重启就清零、立刻重新查一次
# Cost Explorer（每请求 $0.01），重启频繁时又会变成变相轮询收费。
_AWS_COST_CACHE_FILE = os.environ.get(
    "AWS_COST_CACHE_FILE",
    os.path.join(os.path.dirname(os.path.abspath(__file__)),
                 "aws-cost-cache.json"))


def _aws_cost_cache_load():
    if _aws_cost_cache["at"]:
        return
    try:
        with open(_AWS_COST_CACHE_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        _aws_cost_cache.update(at=float(saved["at"]),
                               value=str(saved.get("value", "")))
    except Exception:
        pass


def _aws_cost_cache_save():
    try:
        tmp = _AWS_COST_CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_aws_cost_cache, f)
        os.replace(tmp, _AWS_COST_CACHE_FILE)
    except Exception:
        pass


def _aws_month_cost(access, secret):
    """本月费用（抵扣前）+ 预测月末 + 剩余抵扣金。失败返回旧缓存或空串。

    Cost Explorer API 每请求收费 $0.01，绝不能跟 5 分钟轮询走：
    结果落盘缓存 24 小时，每天最多查一次（约 $0.02/天）；查询失败
    也记时间戳（负缓存），否则失败会每 5 分钟重试、照样按次收费。
    """
    _aws_cost_cache_load()
    if time.time() - _aws_cost_cache["at"] < 86400:
        return _aws_cost_cache["value"]
    try:
        today = datetime.now(timezone.utc).date()
        start = today.replace(day=1).isoformat()
        end = (today + timedelta(days=1)).isoformat()
        data = _aws_ce(access, secret, "GetCostAndUsage", {
            "TimePeriod": {"Start": start, "End": end},
            "Granularity": "MONTHLY",
            "Metrics": ["UnblendedCost"],
            "GroupBy": [{"Type": "DIMENSION", "Key": "RECORD_TYPE"}],
        })
        gross = 0.0
        for period in data.get("ResultsByTime", []):
            for group in period.get("Groups", []):
                if "Credit" in group.get("Keys", []):
                    continue
                gross += float(group["Metrics"]["UnblendedCost"]["Amount"])
        parts = [f"本月费用 {gross:.2f} USD"]
        month_end = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
        # MONTHLY 粒度对月中起始的区间会校验失败，改用 DAILY；失败时把
        # AWS 返回的错误记进日志（不含密钥），别再静默吞掉。
        for granularity in ("DAILY", "MONTHLY"):
            try:
                fc = _aws_ce(access, secret, "GetCostForecast", {
                    "TimePeriod": {"Start": today.isoformat(),
                                   "End": month_end.isoformat()},
                    "Metric": "UNBLENDED_COST",
                    "Granularity": granularity,
                })
                forecast = gross + float(fc["Total"]["Amount"])
                parts.append(f"预测月末 {forecast:.2f} USD")
                break
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")[:300]
                print(f"[{now_iso()}] GetCostForecast {granularity} "
                      f"HTTP {e.code}: {detail}", flush=True)
            except Exception as e:
                print(f"[{now_iso()}] GetCostForecast {granularity} "
                      f"failed: {e!r}", flush=True)
        credits = _aws_credits(access, secret)
        if credits:
            parts.append(credits)
        value = " · ".join(parts)
        _aws_cost_cache.update(at=time.time(), value=value)
        _aws_cost_cache_save()
        return value
    except Exception:
        # 负缓存：保留旧值、只推进时间戳，24 小时内不再重试收费查询。
        _aws_cost_cache["at"] = time.time()
        _aws_cost_cache_save()
        return _aws_cost_cache["value"]


def _aws_credits(access, secret):
    """剩余服务抵扣金与到期日（Billing GetCredits）。失败返回空串。"""
    try:
        sts = _aws_signed_post(
            access, secret, "us-east-1", "sts", "sts.amazonaws.com",
            "Action=GetCallerIdentity&Version=2011-06-15",
            "application/x-www-form-urlencoded")
        account_id = ET.fromstring(sts).findtext(
            ".//{https://sts.amazonaws.com/doc/2011-06-15/}Account")
        if not account_id:
            return ""
        start = int(time.time()) - 364 * 24 * 3600
        text = _aws_signed_post(
            access, secret, "us-east-1", "billing",
            "billing.us-east-1.api.aws",
            json.dumps({"accountId": account_id, "startDate": start}),
            "application/x-amz-json-1.1",
            {"X-Amz-Target": "AWSBilling.GetCredits"})
        data = json.loads(text)
        remaining = 0.0
        expiry = ""
        for credit in data.get("credits", []):
            amount = credit.get("remainingAmount") or {}
            remaining += float(amount.get("currencyAmount", 0))
            exp = credit.get("expirationDate") or credit.get("endDate")
            if exp:
                try:
                    exp_date = datetime.fromtimestamp(
                        float(exp), timezone.utc).date().isoformat()
                except (TypeError, ValueError, OSError):
                    exp_date = str(exp)[:10]
                if float(amount.get("currencyAmount", 0)) > 0 and (
                        not expiry or exp_date < expiry):
                    expiry = exp_date
        if remaining <= 0:
            return ""
        label = f"剩余抵扣金 {remaining:.2f} USD"
        if expiry:
            label += f"（{expiry} 到期）"
        return label
    except Exception as e:
        return ""


def collect_aws(account):
    """EC2 DescribeInstances + Cost Explorer 本月费用（SigV4，只读）。"""
    access, secret = account["accessKeyId"], account["secretAccessKey"]
    out = []
    for region in account.get("regions", ["us-east-1"]):
        host = f"ec2.{region}.amazonaws.com"
        body = "Action=DescribeInstances&Version=2016-11-15"
        now = datetime.now(timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        payload_hash = hashlib.sha256(body.encode()).hexdigest()
        canonical = "\n".join([
            "POST", "/", "",
            f"content-type:application/x-www-form-urlencoded\nhost:{host}\n"
            f"x-amz-date:{amz_date}\n",
            "content-type;host;x-amz-date", payload_hash,
        ])
        scope = f"{date_stamp}/{region}/ec2/aws4_request"
        to_sign = "\n".join([
            "AWS4-HMAC-SHA256", amz_date, scope,
            hashlib.sha256(canonical.encode()).hexdigest(),
        ])
        k = _aws_sign(("AWS4" + secret).encode(), date_stamp)
        k = _aws_sign(k, region)
        k = _aws_sign(k, "ec2")
        k = _aws_sign(k, "aws4_request")
        signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Amz-Date": amz_date,
            "Authorization": (
                f"AWS4-HMAC-SHA256 Credential={access}/{scope}, "
                f"SignedHeaders=content-type;host;x-amz-date, "
                f"Signature={signature}"),
        }
        req = urllib.request.Request(f"https://{host}/", data=body.encode(),
                                     headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            xml_text = resp.read().decode("utf-8", "replace")
        ns = {"ec2": "http://ec2.amazonaws.com/doc/2016-11-15/"}
        root = ET.fromstring(xml_text)
        for item in root.findall(".//ec2:instancesSet/ec2:item", ns):
            def text(path):
                el = item.find(path, ns)
                return el.text if el is not None else ""
            name = text("ec2:instanceId")
            for tag in item.findall(".//ec2:tagSet/ec2:item", ns):
                if (tag.findtext("ec2:key", "", ns) == "Name"
                        and tag.findtext("ec2:value", "", ns)):
                    name = tag.findtext("ec2:value", "", ns)
            out.append(instance(
                account, text("ec2:instanceId"), name,
                text("ec2:instanceState/ec2:name"),
                spec=f"{text('ec2:instanceType')} · {region}",
                console_url=f"https://{region}.console.aws.amazon.com/ec2/",
                note=text("ec2:ipAddress") or text("ec2:privateIpAddress"),
            ))
    cost = _aws_month_cost(access, secret)
    if cost:
        for inst in out:
            inst["quota"] = cost
    for inst in out:
        cpu = _aws_cpu(access, secret, inst["id"].split(":")[-1],
                       account.get("regions", ["us-east-1"])[0])
        if cpu:
            inst["note"] = (inst["note"] + " · " + cpu).strip(" ·")
    return out


def _aws_cpu(access, secret, instance_id, region):
    """CloudWatch CPUUtilization 最近15分钟平均。失败返回空串。"""
    try:
        end = datetime.now(timezone.utc)
        start = end - timedelta(minutes=20)
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        body = urllib.parse.urlencode({
            "Action": "GetMetricStatistics", "Version": "2010-08-01",
            "Namespace": "AWS/EC2", "MetricName": "CPUUtilization",
            "Dimensions.member.1.Name": "InstanceId",
            "Dimensions.member.1.Value": instance_id,
            "StartTime": start.strftime(fmt), "EndTime": end.strftime(fmt),
            "Period": "300", "Statistics.member.1": "Average",
        })
        text = _aws_signed_post(access, secret, region, "monitoring",
                                f"monitoring.{region}.amazonaws.com", body,
                                "application/x-www-form-urlencoded")
        ns = {"cw": "http://monitoring.amazonaws.com/doc/2010-08-01/"}
        values = [float(el.text) for el in
                  ET.fromstring(text).findall(".//cw:Average", ns)]
        if values:
            return f"CPU {values[-1]:.1f}%"
    except Exception as exc:
        print(f"[{now_iso()}] CloudWatch CPU failed: {exc}", flush=True)
    return ""


def collect_manual(account):
    """手动记录型账号（Simular Box 等暂无公开只读 API 的服务）。"""
    out = []
    for m in account.get("manualInstances", []):
        out.append(instance(
            account, m.get("id", m.get("name", "?")), m.get("name", "?"),
            m.get("status", "unknown"), spec=m.get("spec", ""),
            quota=m.get("quota", ""), expires_at=m.get("expiresAt", ""),
            console_url=m.get("consoleUrl", ""), note=m.get("note", ""),
            source="手动记录",
        ))
    return out


def _cgroup_cpu_pct():
    """cgroup cpu.stat 两次采样算 CPU 使用率（占1核百分比）。"""
    def usage():
        for base in ("/sys/fs/cgroup", "/sys/fs/cgroup/cpuacct"):
            try:
                for line in open(f"{base}/cpu.stat"):
                    if line.startswith("usage_usec"):
                        return int(line.split()[1])
            except OSError:
                continue
            try:
                return int(open(f"{base}/cpuacct.usage").read()) // 1000
            except (OSError, ValueError):
                continue
        return None
    first = usage()
    if first is None:
        return None
    time.sleep(1)
    second = usage()
    if second is None:
        return None
    return max(0.0, (second - first) / 10000.0)


def collect_local(account):
    """采集器所在机器自身（Altare 沙箱）：读 /proc 实时状态。"""
    import shutil
    mem_total = mem_avail = 0
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    mem_total = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    mem_avail = int(line.split()[1])
    except OSError:
        pass
    uptime_h = 0.0
    try:
        with open("/proc/uptime") as f:
            uptime_h = float(f.read().split()[0]) / 3600
    except OSError:
        pass
    # 沙箱里 /proc 与 / 是宿主机的，不能当配额用；优先读 cgroup 限额
    def cg(name):
        for base in ("/sys/fs/cgroup", "/sys/fs/cgroup/memory"):
            try:
                with open(f"{base}/{name}") as f:
                    return f.read().strip()
            except OSError:
                continue
        return ""
    mem_max = cg("memory.max") or cg("memory.limit_in_bytes")
    mem_cur = cg("memory.current") or cg("memory.usage_in_bytes")
    spec = account.get("spec", "Ubuntu 24.04 沙箱")
    parts = []
    cpu_pct = _cgroup_cpu_pct()
    if cpu_pct is not None:
        parts.append(f"CPU {cpu_pct:.1f}%")
    if mem_max.isdigit() and mem_cur.isdigit() and int(mem_max) < 1 << 62:
        parts.append(f"内存 {int(mem_cur)/1e9:.2f}/{int(mem_max)/1e9:.1f} GB")
    try:
        total = 0
        for root, dirs, files in os.walk("/root"):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        parts.append(f"磁盘已用 {total/1e9:.2f} GB")
    except OSError:
        pass
    parts.append(f"已运行 {uptime_h:.1f} 小时")
    note = " · ".join(parts)
    return [instance(account, account.get("instanceId", "self"),
                     account.get("instanceName", "your-collector-host"), "running",
                     spec=spec, console_url="https://console.altare.gg",
                     note=note)]


COLLECTORS = {
    "local": collect_local,
    "instabox": collect_instabox,
    "altare": collect_altare,
    "kaggle": collect_kaggle,
    "colab": collect_colab,
    "aws": collect_aws,
    "simular": collect_manual,
    "manual": collect_manual,
}


def load_accounts():
    raw = os.environ.get("ACCOUNTS_JSON", "")
    if raw:
        return json.loads(raw)
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "accounts.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return []


def derive_alerts(instances):
    alerts = []
    today = datetime.now(timezone.utc).date()
    for inst in instances:
        if inst["status"] in ("error", "offline"):
            alerts.append({"level": "high", "instanceId": inst["id"],
                           "message": f"{inst['name']} 状态异常（{inst['status']}）"})
        if inst.get("expiresAt"):
            try:
                exp = datetime.fromisoformat(
                    inst["expiresAt"].replace("Z", "+00:00")).date()
                days = (exp - today).days
                if days < 0:
                    alerts.append({"level": "high", "instanceId": inst["id"],
                                   "message": f"{inst['name']} 已过期"})
                elif days <= 30:
                    alerts.append({"level": "medium", "instanceId": inst["id"],
                                   "message": f"{inst['name']} {days} 天后到期"})
            except ValueError:
                pass
    return alerts


def build_snapshot():
    accounts = load_accounts()
    instances, account_states = [], []
    for account in accounts:
        fn = COLLECTORS.get(account.get("provider", "manual"),
                            collect_manual)
        try:
            got = fn(account)
            instances.extend(got)
            account_states.append({
                "id": account["id"], "provider": account["provider"],
                "alias": account.get("alias", account["id"]),
                "status": "ok", "instanceCount": len(got),
                "checkedAt": now_iso(), "error": "",
            })
        except Exception as exc:  # 单个账号失败不拖垮整体
            account_states.append({
                "id": account["id"], "provider": account["provider"],
                "alias": account.get("alias", account["id"]),
                "status": "error", "instanceCount": 0,
                "checkedAt": now_iso(), "error": str(exc)[:300],
            })
    with _lock:
        reports = dict(_reports)
    for name, rep in reports.items():
        match = next((i for i in instances if i["name"] == name), None)
        if match:
            match["note"] = rep["note"]
            match["status"] = rep.get("status", match["status"])
        else:
            instances.append({
                "id": f"report:{name}", "provider": rep.get("provider", "altare"),
                "accountId": rep.get("accountId", "report"),
                "accountAlias": rep.get("accountAlias", ""),
                "name": name, "status": rep.get("status", "running"),
                "spec": rep.get("spec", ""), "quota": "",
                "expiresAt": "", "consoleUrl": "https://console.altare.gg",
                "note": rep["note"], "source": "主机上报",
                "checkedAt": rep.get("at", now_iso()),
            })
    return {
        "generatedAt": now_iso(),
        "accounts": account_states,
        "instances": instances,
        "alerts": derive_alerts(instances),
    }


_snapshot = {"generatedAt": "", "accounts": [], "instances": [], "alerts": []}
_lock = threading.Lock()
_reports = {}  # name -> {note, status, spec, provider, accountAlias, at}


def poll_loop():
    global _snapshot
    while True:
        try:
            snap = build_snapshot()
            with _lock:
                _snapshot = snap
            print(f"[{now_iso()}] snapshot ok: "
                  f"{len(snap['instances'])} instances, "
                  f"{len(snap['alerts'])} alerts", flush=True)
        except Exception as exc:
            print(f"[{now_iso()}] snapshot failed: {exc}", flush=True)
        time.sleep(POLL_SECONDS)


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._send_json({}, 204)

    def do_GET(self):
        if self.path == "/health":
            with _lock:
                gen = _snapshot["generatedAt"]
            self._send_json({"ok": True, "generatedAt": gen})
            return
        if self.path == "/api/snapshot":
            if SNAPSHOT_TOKEN:
                auth = self.headers.get("Authorization", "")
                if auth != f"Bearer {SNAPSHOT_TOKEN}":
                    self._send_json({"error": "unauthorized"}, 401)
                    return
            with _lock:
                snap = dict(_snapshot)
            if not snap["generatedAt"]:
                # 首次轮询还没完成时同步采一次，避免面板拿到空快照
                snap = build_snapshot()
                with _lock:
                    globals()["_snapshot"] = snap
            self._send_json(snap)
            return
        self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        if self.path != "/api/report":
            self._send_json({"error": "not found"}, 404)
            return
        if SNAPSHOT_TOKEN:
            auth = self.headers.get("Authorization", "")
            if auth != f"Bearer {SNAPSHOT_TOKEN}":
                self._send_json({"error": "unauthorized"}, 401)
                return
        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
            name = str(data["name"])[:80]
            with _lock:
                _reports[name] = {
                    "note": str(data.get("note", ""))[:300],
                    "status": str(data.get("status", "running"))[:20],
                    "spec": str(data.get("spec", ""))[:200],
                    "provider": str(data.get("provider", "altare"))[:40],
                    "accountId": str(data.get("accountId", "report"))[:60],
                    "accountAlias": str(data.get("accountAlias", ""))[:80],
                    "at": now_iso(),
                }
            self._send_json({"ok": True})
        except Exception as exc:
            self._send_json({"error": str(exc)[:200]}, 400)

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=poll_loop, daemon=True).start()
    print(f"collector listening on 0.0.0.0:{PORT}, "
          f"poll every {POLL_SECONDS}s", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
