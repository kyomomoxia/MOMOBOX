import json
import re
import urllib.request
import urllib.error
from urllib.parse import urljoin
from datetime import datetime, timezone, timedelta

# 1. 你自己已验证稳定的底座配置（排最前面，保底可用）
BASE_CONFIG_URL = "https://raw.githubusercontent.com/kyomomoxia/626/main/1228.json"

# 2. 外部增量上游（PG 大多需配网盘 Token，默认注释掉；如需网盘源去掉 # 即可）
UPSTREAMS = [
    {
        "tag": "潇洒",
        "url": "https://cnb.cool/fish2035/xs/-/git/raw/main/api.json",
    },
    # {
    #     "tag": "PG",
    #     "url": "https://cnb.cool/fish2035/pg/-/git/raw/main/jsm.json",
    # },
]

# 3. 广告/私货黑名单（所有源生效）
AD_KEYWORDS = [
    "公众号", "扫码", "加群", "福利", "广告", "防失联",
    "二维码", "赞赏", "打赏", "公告", "说明", "更新",
]

# 4. 外部上游过滤词（剔除需网盘 Token、代理、配置中心等非直连站，不影响你自己的 1228.json）
SKIP_NON_DIRECT = [
    "网盘", "云盘", "夸克", "阿里", "UC", "115", "天翼", "迅雷", "移动", "百度",
    "玩偶", "木偶", "蜡笔", "闪电", "二小", "虎斑", "小米", "多多", "欧歌盘",
    "TG", "磁力", "Alist", "WebDAV", "配置", "本地", "推送", "豆瓣", "直播",
    "YouTube", "油管", "弹幕",
]

# 5. 你自己的固定主包与品牌信息
MY_SPIDER = "https://cdn.jsdmirror.com/gh/kyomomoxia/626@main/res_1229.txt;md5;182f3ff054e1a255420840f83b553fe4"
MY_WALLPAPER = "https://t.alcy.cc/fj"
MY_LOGO = "http://img.alicdn.com/bao/uploaded/i2/O1CN01o1cUjZ1h03ZzqqW2W_!!2-mytaobao.png"
MY_LIVES = [
    {
        "name": "精选直播",
        "type": 0,
        "url": "https://cdn.jsdmirror.com/gh/kyomomoxia/626@main/IPTV.txt",
        "playerType": 1,
        "ua": "okhttp/3.15",
    }
]

REL_PREFIXES = (
    "./", "../", "lib/", "js/", "py/", "jar/", "json/",
    "XBPQ/", "XYQ/", "XYQHiker/", "drpy_js/", "drpy_libs/", "spider/",
)
FILE_EXTS = (".jar", ".js", ".py", ".json", ".txt")
CHECK_HOSTS = ("cnb.cool", "raw.githubusercontent.com", "cdn.jsdmirror.com")


def fetch_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "okhttp/3.15"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")

    raw = re.sub(r"/\*.*?\*/", "", raw, flags=re.S)
    clean_lines = [
        line for line in raw.splitlines()
        if not line.lstrip().startswith("//")
    ]
    cleaned = "\n".join(clean_lines)
    # 兼容 TVBox 配置里偶尔多出来的尾随逗号
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
    return json.loads(cleaned)


def resolve_token(token, base_url):
    s = token.strip()
    if not s or s.startswith(("http://", "https://", "file://", "assets://", "clan://", "csp_", "proxy://")):
        return token

    parts = s.split(";", 1)
    path_part = parts[0]
    looks_relative = path_part.startswith(REL_PREFIXES) or (
        path_part.endswith(FILE_EXTS) and " " not in path_part and "{" not in path_part
    )
    if looks_relative:
        full_url = urljoin(base_url, path_part)
        return f"{full_url};{parts[1]}" if len(parts) > 1 else full_url
    return token


def resolve_url(value, base_url):
    """完整补全 ./、无前缀目录、$$$ 拼接、以及 JSON 字符串内的相对路径"""
    if not isinstance(value, str):
        return value
    s = value.strip()

    # 兼容 ext 为 JSON 字符串的情况
    if s.startswith("{") and s.endswith("}"):
        try:
            parsed = json.loads(s)
            fixed = fix_nested(parsed, base_url)
            return json.dumps(fixed, ensure_ascii=False)
        except Exception:
            pass

    if "$$$" in s:
        return "$$$".join(resolve_token(part, base_url) for part in s.split("$$$"))

    return resolve_token(s, base_url)


def fix_nested(obj, base_url):
    if isinstance(obj, str):
        return resolve_url(obj, base_url)
    if isinstance(obj, dict):
        return {k: fix_nested(v, base_url) for k, v in obj.items()}
    if isinstance(obj, list):
        return [fix_nested(v, base_url) for v in obj]
    return obj


def is_url_alive(url, cache):
    """检测托管在 CNB/GitHub/CDN 上的规则或爬虫包是否可访问"""
    if not isinstance(url, str):
        return True
    pure = url.split(";", 1)[0].strip()
    if not pure.startswith(("http://", "https://")):
        return True
    if not any(h in pure for h in CHECK_HOSTS):
        return True
    if pure in cache:
        return cache[pure]

    ok = False
    for method in ("HEAD", "GET"):
        try:
            headers = {"User-Agent": "okhttp/3.15"}
            if method == "GET":
                headers["Range"] = "bytes=0-64"
            req = urllib.request.Request(pure, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=8) as resp:
                ok = 200 <= resp.status < 400
                break
        except urllib.error.HTTPError as e:
            if method == "HEAD" and e.code in (403, 405):
                continue
            ok = False
            break
        except Exception:
            ok = False
            break

    cache[pure] = ok
    return ok


def has_keyword(site, keywords):
    text = f"{site.get('name', '')} {site.get('key', '')}"
    return any(kw.lower() in text.lower() for kw in keywords)


def main():
    merged_sites = []
    seen_keys = set()
    url_cache = {}

    parses, flags, ijk, rules, ads = [], [], [], [], []
    base_count = 0
    ext_count = 0
    dropped_non_direct = 0
    dropped_dead_rule = 0

    # 第一步：先加载你自己的 1228.json 底座
    try:
        base_data = fetch_json(BASE_CONFIG_URL)
        parses = base_data.get("parses", [])
        flags = base_data.get("flags", [])
        ijk = base_data.get("ijk", [])
        rules = base_data.get("rules", [])
        ads = base_data.get("ads", [])

        for site in base_data.get("sites", []):
            if not isinstance(site, dict):
                continue
            if has_keyword(site, AD_KEYWORDS):
                continue
            key = site.get("key")
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)
            merged_sites.append(site)
            base_count += 1
        print(f"[底座] 成功保留 1228.json 原站点: {base_count} 个")
    except Exception as e:
        print(f"[警告] 读取底座 1228.json 失败: {e}")

    # 第二步：增量拉取外部直连源
    for src in UPSTREAMS:
        tag, url = src["tag"], src["url"]
        try:
            data = fetch_json(url)
            print(f"[上游] 拉取 {tag} 成功")
        except Exception as e:
            print(f"[上游] 拉取 {tag} 失败: {e}")
            continue

        upstream_spider = resolve_url(data.get("spider", ""), url)
        if not parses and data.get("parses"):
            parses = data["parses"]
        if not flags and data.get("flags"):
            flags = data["flags"]
        if not ijk and data.get("ijk"):
            ijk = data["ijk"]
        if not rules and data.get("rules"):
            rules = data["rules"]
        if not ads and data.get("ads"):
            ads = data["ads"]

        for site in data.get("sites", []):
            if not isinstance(site, dict):
                continue
            if has_keyword(site, AD_KEYWORDS):
                continue
            if has_keyword(site, SKIP_NON_DIRECT):
                dropped_non_direct += 1
                continue

            key = site.get("key")
            if not key or key in seen_keys:
                continue

            # 补全相对路径
            if "jar" in site:
                site["jar"] = resolve_url(site["jar"], url)
            if "api" in site:
                site["api"] = resolve_url(site["api"], url)
            if "ext" in site:
                site["ext"] = fix_nested(site["ext"], url)

            # 仅对 csp_ 爬虫类站点挂上游独立 jar，JS/Python 源不乱挂
            api_str = str(site.get("api", ""))
            if site.get("type") == 3 and api_str.startswith("csp_") and not site.get("jar") and upstream_spider:
                site["jar"] = upstream_spider

            # 探活静态规则与爬虫包，丢弃 404/403 死规则
            urls_to_check = []
            if isinstance(site.get("jar"), str):
                urls_to_check.append(site["jar"])
            if api_str.startswith(("http://", "https://")):
                urls_to_check.append(api_str)
            if isinstance(site.get("ext"), str) and site["ext"].startswith(("http://", "https://")):
                urls_to_check.append(site["ext"].split("$$$", 1)[0])

            if any(not is_url_alive(u, url_cache) for u in urls_to_check):
                dropped_dead_rule += 1
                continue

            seen_keys.add(key)
            merged_sites.append(site)
            ext_count += 1

    beijing_time = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    output = {
        "spider": MY_SPIDER,
        "wallpaper": MY_WALLPAPER,
        "logo": MY_LOGO,
        "warningText": f"专业影音提示:\n接口自动维护 ({beijing_time})\n接口请勿传播",
        "lives": MY_LIVES,
        "sites": merged_sites,
        "parses": parses,
        "flags": flags,
        "ijk": ijk,
        "rules": rules,
        "ads": ads,
    }

    with open("auto.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(
        f"[完成] 总计 {len(merged_sites)} 个站点 | "
        f"底座 {base_count} + 外部直连 {ext_count} | "
        f"过滤非直连 {dropped_non_direct} | 踢除失效规则 {dropped_dead_rule}"
    )


if __name__ == "__main__":
    main()
