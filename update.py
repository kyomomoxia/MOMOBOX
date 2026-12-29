import json
import re
import urllib.request
from datetime import datetime, timezone, timedelta

# 1. 上游源列表（后续可随时增删）
UPSTREAMS = [
    {
        "tag": "潇洒",
        "url": "https://cnb.cool/fish2035/xs/-/git/raw/main/api.json",
    },
    {
        "tag": "PG",
        "url": "https://cnb.cool/fish2035/pg/-/git/raw/main/jsm.json",
    },
]

# 2. 广告/私货关键词黑名单（命中则直接剔除）
AD_KEYWORDS = [
    "公众号", "扫码", "加群", "福利", "广告", "防失联",
    "二维码", "赞赏", "打赏", "公告", "说明", "更新", "推",
]

# 3. 你自己的固定底包与品牌信息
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


def fetch_json(url):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "okhttp/3.15"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")

    # 清理 TVBox 配置中常见的注释
    raw = re.sub(r"/\*.*?\*/", "", raw, flags=re.S)
    clean_lines = [
        line for line in raw.splitlines()
        if not line.lstrip().startswith("//")
    ]
    return json.loads("\n".join(clean_lines))


def is_ad_site(site):
    name = str(site.get("name", ""))
    key = str(site.get("key", ""))
    text = f"{name} {key}"
    return any(kw in text for kw in AD_KEYWORDS)


def main():
    merged_sites = []
    seen_keys = set()
    parses = []
    flags = []
    ijk = []
    rules = []
    ads = []

    for src in UPSTREAMS:
        tag = src["tag"]
        url = src["url"]
        try:
            data = fetch_json(url)
            print(f"[成功] 拉取 {tag}: {url}")
        except Exception as e:
            print(f"[跳过] 拉取 {tag} 失败: {e}")
            continue

        upstream_spider = data.get("spider", "")

        # 复用首个成功源的解析与播放器基础配置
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
            if is_ad_site(site):
                continue

            key = site.get("key")
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)

            # 关键：给依赖爬虫包的站点单独挂上原上游的 jar，不污染顶层主包
            if site.get("type") == 3 and not site.get("jar") and upstream_spider:
                site["jar"] = upstream_spider

            merged_sites.append(site)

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

    print(f"[完成] 共写入 {len(merged_sites)} 个干净站点到 auto.json")


if __name__ == "__main__":
    main()
