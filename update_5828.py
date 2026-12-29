import json
import re
import ssl
import socket
import threading
import urllib.request
import urllib.error
from urllib.parse import urljoin, urlsplit, urlunsplit, quote
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

# 1. 上游源（Actions 内优先直连 raw 原站，失败回退 jsdmirror）
UPSTREAM_URLS = [
    "https://raw.githubusercontent.com/58285474/tvbox/main/output/单仓聚合.json",
    "https://cdn.jsdmirror.com/gh/58285474/tvbox@main/output/单仓聚合.json",
]

# 2. 独立输出文件（完全不影响原来的 auto.json）
OUTPUT_FILE = "5828_auto.json"
INCLUDE_BASE = False
BASE_CONFIG_URL = "https://raw.githubusercontent.com/kyomomoxia/626/main/1228.json"

# 3. 广告、高危强退包与失效站黑名单
AD_KEYWORDS = [
    "公众号", "扫码", "加群", "福利", "广告", "防失联",
    "二维码", "赞赏", "打赏", "公告", "说明", "更新",
]
BLOCK_KEYWORDS = [
    "gaoops", "jhkx", "华谊",
]

# 4. 过滤网盘与非影视直连杂项
SKIP_NON_DIRECT = [
    "网盘", "云盘", "夸克", "阿里", "UC", "115", "天翼", "迅雷", "移动", "百度",
    "玩偶", "木偶", "蜡笔", "闪电", "二小", "虎斑", "小米", "多多", "欧歌盘",
    "TG", "磁力", "Alist", "WebDAV", "配置", "本地", "推送", "直播",
    "YouTube", "油管", "弹幕", "听书", "相声", "戏曲", "MV", "音乐",
]

MAX_SITES = 120

# 5. 你的固定兜底主包与品牌信息
MY_SPIDER = (
    "https://cdn.jsdmirror.com/gh/kyomomoxia/626@main/res_1229.txt"
    ";md5;182f3ff054e1a255420840f83b553fe4"
)
MY_WALLPAPER = "https://t.alcy.cc/fj"
MY_LOGO = (
    "http://img.alicdn.com/bao/uploaded/i2/"
    "O1CN01o1cUjZ1h03ZzqqW2W_!!2-mytaobao.png"
)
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

SSL_CTX = ssl._create_unverified_context()
CACHE_LOCK = threading.Lock()
URL_CACHE = {}


def safe_encode_url(url):
    parts = urlsplit(url.strip())
    path = quote(parts.path, safe="/:@!$&'()*+,;=-._~%")
    query = quote(parts.query, safe="=&/:@!$'()*+,;=-._~%")
    return urlunsplit((parts.scheme, parts.netloc, path, query, parts.fragment))


def strip_json_comments(text):
    """仅删除引号外的注释与尾逗号，不误伤规则字符串里的 /* 字符"""
    c_pat = re.compile(r'("[^"\\]*(?:\\.[^"\\]*)*")|//[^\r\n]*|/\*.*?\*/', re.S)
    text = c_pat.sub(lambda m: m.group(1) if m.group(1) is not None else "", text)
    comma_pat = re.compile(r'("[^"\\]*(?:\\.[^"\\]*)*")|,\s*([}\]])', re.S)
    return comma_pat.sub(
        lambda m: m.group(1) if m.group(1) is not None else m.group(2), text
    )


def salvage_tvbox_json(text):
    """上游文件局部语法损坏时的兜底提取器：逐条抢救有效站点"""
    decoder = json.JSONDecoder(strict=False)
    result = {
        "sites": [], "parses": [], "flags": [],
        "ijk": [], "rules": [], "ads": [],
    }
    m_sp = re.search(r'"spider"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"', text)
    if m_sp:
        try:
            result["spider"] = json.loads(f'"{m_sp.group(1)}"')
        except Exception:
            result["spider"] = m_sp.group(1)

    for field in ("sites", "parses", "flags", "ijk", "rules", "ads"):
        m = (
            re.search(rf'^\s*"{field}"\s*:\s*\[', text, re.M)
            or re.search(rf'"{field}"\s*:\s*\[', text)
        )
        if not m:
            continue
        pos = m.end()
        n = len(text)
        while pos < n:
            while pos < n and text[pos] in " \t\r\n,":
                pos += 1
            if pos >= n or text[pos] == "]":
                break
            try:
                obj, end_pos = decoder.raw_decode(text, pos)
                if field != "sites" or (isinstance(obj, dict) and obj.get("key")):
                    result[field].append(obj)
                pos = end_pos
            except Exception:
                next_obj = text.find("{", pos + 1)
                next_end = text.find("]", pos + 1)
                if next_obj == -1 or (next_end != -1 and next_end < next_obj):
                    break
                pos = next_obj

    if not result["sites"]:
        raise ValueError("兜底提取未找到有效站点")
    return result


def fetch_json(url):
    req = urllib.request.Request(
        safe_encode_url(url),
        headers={"User-Agent": "okhttp/3.15"},
    )
    with urllib.request.urlopen(req, timeout=25, context=SSL_CTX) as resp:
        raw = resp.read().decode("utf-8-sig", errors="ignore")

    try:
        return json.loads(raw, strict=False)
    except json.JSONDecodeError:
        pass

    cleaned = strip_json_comments(raw)
    try:
        return json.loads(cleaned, strict=False)
    except json.JSONDecodeError as e:
        print(f"[容错] 标准解析受阻({e})，启动逐条抢救模式...")
        return salvage_tvbox_json(cleaned)


def resolve_token(token, base_url):
    s = token.strip()
    skip_head = (
        "http://", "https://", "file://", "assets://",
        "clan://", "csp_", "proxy://",
    )
    if not s or s.startswith(skip_head):
        return token

    parts = s.split(";", 1)
    path_part = parts[0]
    looks_rel = path_part.startswith(REL_PREFIXES) or (
        path_part.endswith(FILE_EXTS)
        and " " not in path_part
        and "{" not in path_part
    )
    if looks_rel:
        full_url = urljoin(safe_encode_url(base_url), path_part)
        return f"{full_url};{parts[1]}" if len(parts) > 1 else full_url
    return token


def resolve_url(value, base_url):
    if not isinstance(value, str):
        return value
    s = value.strip()
    if s.startswith("{") and s.endswith("}"):
        try:
            parsed = json.loads(s)
            return json.dumps(fix_nested(parsed, base_url), ensure_ascii=False)
        except Exception:
            pass
    if "$$$" in s:
        return "$$$".join(resolve_token(p, base_url) for p in s.split("$$$"))
    return resolve_token(s, base_url)


def fix_nested(obj, base_url):
    if isinstance(obj, str):
        return resolve_url(obj, base_url)
    if isinstance(obj, dict):
        return {k: fix_nested(v, base_url) for k, v in obj.items()}
    if isinstance(obj, list):
        return [fix_nested(v, base_url) for v in obj]
    return obj


def rewrite_github_for_cn(value):
    """GitHub 原链自动转国内加速：普通规则走 jsdmirror，.jar 走 gh-proxy"""
    if not isinstance(value, str):
        return value

    pat = r"^https?://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/(.+)$"

    def convert_one(token):
        s = token.strip()
        parts = s.split(";", 1)
        pure = parts[0]
        m = re.match(pat, pure)
        if not m:
            return token
        user, repo, branch, path = m.groups()
        if pure.lower().endswith(".jar"):
            new_url = f"https://gh-proxy.org/{pure}"
        else:
            new_url = f"https://cdn.jsdmirror.com/gh/{user}/{repo}@{branch}/{path}"
        return f"{new_url};{parts[1]}" if len(parts) > 1 else new_url

    if "$$$" in value:
        return "$$$".join(convert_one(p) for p in value.split("$$$"))
    return convert_one(value)


def rewrite_nested_cn(obj):
    if isinstance(obj, str):
        s = obj.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                return json.dumps(
                    rewrite_nested_cn(json.loads(s)), ensure_ascii=False
                )
            except Exception:
                pass
        return rewrite_github_for_cn(obj)
    if isinstance(obj, dict):
        return {k: rewrite_nested_cn(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [rewrite_nested_cn(v) for v in obj]
    return obj


def normalize_name(name):
    return re.sub(r"[\W_]+", "", str(name)).lower()


def has_keyword(site, keywords):
    parts = [
        site.get("name", ""), site.get("key", ""),
        site.get("jar", ""), site.get("api", ""),
    ]
    text = " ".join(str(x) for x in parts).lower()
    return any(kw.lower() in text for kw in keywords)


def probe_url(url, strict=True):
    pure = url.split(";", 1)[0].strip()
    if not pure.startswith(("http://", "https://")):
        return True

    cache_key = (pure, strict)
    with CACHE_LOCK:
        if cache_key in URL_CACHE:
            return URL_CACHE[cache_key]

    ok = False
    encoded = safe_encode_url(pure)
    for method in ("HEAD", "GET"):
        try:
            headers = {"User-Agent": "okhttp/3.15"}
            if method == "GET":
                headers["Range"] = "bytes=0-128"
            req = urllib.request.Request(encoded, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=7, context=SSL_CTX) as resp:
                ok = 200 <= resp.status < 400
                break
        except urllib.error.HTTPError as e:
            if method == "HEAD" and e.code in (403, 405, 501):
                continue
            ok = (not strict) and (e.code in (401, 403))
            break
        except (urllib.error.URLError, socket.timeout, TimeoutError, Exception):
            ok = False
            break

    with CACHE_LOCK:
        URL_CACHE[cache_key] = ok
    return ok


def check_cms_api(api_url):
    sep = "&" if "?" in api_url else "?"
    test_url = safe_encode_url(f"{api_url}{sep}ac=list")
    try:
        req = urllib.request.Request(
            test_url, headers={"User-Agent": "okhttp/3.15"}
        )
        with urllib.request.urlopen(req, timeout=8, context=SSL_CTX) as resp:
            if not (200 <= resp.status < 400):
                return False
            body = resp.read(4096).decode("utf-8", errors="ignore")
            flags = ('"class"', '"list"', "<class", "<list", "vod_id")
            return any(k in body for k in flags)
    except Exception:
        return False


def extract_target_site_url(ext):
    data = None
    if isinstance(ext, dict):
        data = ext
    elif isinstance(ext, str) and ext.strip().startswith("{"):
        try:
            data = json.loads(ext)
        except Exception:
            return None
    if isinstance(data, dict):
        for k in ("主页url", "url", "site", "host", "api"):
            v = data.get(k)
            if isinstance(v, str) and v.startswith(("http://", "https://")):
                return v
    return None


def verify_site(site):
    s_type = site.get("type")
    api = str(site.get("api", "")).strip()
    jar = site.get("jar", "")
    ext = site.get("ext", "")

    if isinstance(jar, str) and jar.startswith(("http://", "https://")):
        if not probe_url(jar, strict=True):
            return False, "jar失效"

    if s_type in (0, 1) and api.startswith(("http://", "https://")):
        if not check_cms_api(api):
            return False, "采集站失效"
        return True, "采集站存活"

    if api.startswith(("http://", "https://")):
        if not probe_url(api, strict=True):
            return False, "api脚本失效"

    if isinstance(ext, str) and ext.startswith(("http://", "https://")):
        first_url = ext.split("$$$", 1)[0]
        if first_url.lower().endswith(FILE_EXTS):
            if not probe_url(first_url, strict=True):
                return False, "规则文件失效"
        else:
            if not probe_url(first_url, strict=False):
                return False, "目标接口失效"
    else:
        target_url = extract_target_site_url(ext)
        if target_url and not probe_url(target_url, strict=False):
            return False, "目标网站失效"

    return True, "通过"


def main():
    merged_sites = []
    seen_keys = set()
    seen_names = set()
    parses, flags, ijk, rules, ads = [], [], [], [], []
    base_count = 0

    if INCLUDE_BASE:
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
                if has_keyword(site, AD_KEYWORDS) or has_keyword(site, BLOCK_KEYWORDS):
                    continue
                key = site.get("key")
                norm_name = normalize_name(site.get("name", ""))
                if not key or key in seen_keys:
                    continue
                seen_keys.add(key)
                if norm_name:
                    seen_names.add(norm_name)
                merged_sites.append(site)
                base_count += 1
            print(f"[底座] 已保留 1228.json 站点: {base_count} 个")
        except Exception as e:
            print(f"[警告] 读取底座失败: {e}")

    data, used_url = None, ""
    for url in UPSTREAM_URLS:
        try:
            data = fetch_json(url)
            used_url = url
            print(f"[拉取成功] {url}")
            break
        except Exception as e:
            print(f"[拉取失败] {url} -> {e}")

    if not data:
        raise RuntimeError("所有上游链接均拉取失败，终止更新以防覆写为空文件")

    if not parses:
        parses = data.get("parses", [])
    if not flags:
        flags = data.get("flags", [])
    if not ijk:
        ijk = data.get("ijk", [])
    if not rules:
        rules = data.get("rules", [])
    if not ads:
        ads = data.get("ads", [])

    upstream_spider = resolve_url(data.get("spider", ""), used_url)
    raw_sites = data.get("sites", [])
    print(f"[上游原始站点数] {len(raw_sites)} 个")

    candidates = []
    skipped_filter = 0
    skipped_dup = 0

    for site in raw_sites:
        if not isinstance(site, dict):
            continue
        is_bad = (
            has_keyword(site, AD_KEYWORDS)
            or has_keyword(site, BLOCK_KEYWORDS)
            or has_keyword(site, SKIP_NON_DIRECT)
        )
        if is_bad:
            skipped_filter += 1
            continue

        key = site.get("key")
        norm_name = normalize_name(site.get("name", ""))
        if not key or key in seen_keys or (norm_name and norm_name in seen_names):
            skipped_dup += 1
            continue

        if "jar" in site:
            site["jar"] = resolve_url(site["jar"], used_url)
        if "api" in site:
            site["api"] = resolve_url(site["api"], used_url)
        if "ext" in site:
            site["ext"] = fix_nested(site["ext"], used_url)

        api_str = str(site.get("api", ""))
        need_jar = (
            site.get("type") == 3
            and api_str.startswith("csp_")
            and not site.get("jar")
            and upstream_spider
        )
        if need_jar:
            site["jar"] = upstream_spider

        seen_keys.add(key)
        if norm_name:
            seen_names.add(norm_name)
        candidates.append(site)

    print(
        f"[初筛完成] 进入检测: {len(candidates)} 个 | "
        f"过滤: {skipped_filter} | 去重: {skipped_dup}"
    )

    passed_sites = []
    fail_stats = {}

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(verify_site, candidates))

    for site, (ok, reason) in zip(candidates, results):
        if ok:
            if "jar" in site:
                site["jar"] = rewrite_github_for_cn(site["jar"])
            if "api" in site:
                site["api"] = rewrite_github_for_cn(site["api"])
            if "ext" in site:
                site["ext"] = rewrite_nested_cn(site["ext"])
            passed_sites.append(site)
        else:
            fail_stats[reason] = fail_stats.get(reason, 0) + 1

    if MAX_SITES > 0:
        passed_sites = passed_sites[:MAX_SITES]

    merged_sites.extend(passed_sites)

    now_cn = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    output = {
        "spider": MY_SPIDER,
        "wallpaper": MY_WALLPAPER,
        "logo": MY_LOGO,
        "warningText": f"5828自动检测线 ({now_cn})\n接口请勿传播",
        "lives": MY_LIVES,
        "sites": merged_sites,
        "parses": parses,
        "flags": flags,
        "ijk": ijk,
        "rules": rules,
        "ads": ads,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"[淘汰明细] {fail_stats}")
    print(
        f"[完成] 写入 {OUTPUT_FILE} 共 {len(merged_sites)} 个站点 "
        f"(底座 {base_count} + 5828存活 {len(passed_sites)})"
    )


if __name__ == "__main__":
    main()
