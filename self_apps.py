# -*- coding: utf-8 -*-
"""
自研应用接入
============
把伟哥投屏 / 伟哥直播 / 星幕 / 心屋这些自己做的 APP 也挂进商店，
跟当贝那批应用一样能搜、能装、能更新。

目录结构（都跟着仓库走，公网直取）：
    self/apk/<slug>.apk      安装包
    self/icon/<slug>.png     图标（从 APK 里抽出来的）
    self/apps.json           清单

用法：
    python self_apps.py scan                 # 扫 self_apk/ 里所有 apk，有新版就收录
    python self_apps.py add a.apk b.apk      # 收录指定 apk
    python self_apps.py list                 # 看看现在收了哪些

收录后会自动：解析包名版本 → 复制成 self/apk/<slug>.apk → 抽图标 → 更新 apps.json。
再跑 export.py 或等 Actions，电视上就能看到新版本。
"""
import json
import os
import shutil
import sys
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

SELF_DIR = os.path.join(BASE_DIR, "self")
APK_DIR = os.path.join(SELF_DIR, "apk")
ICON_DIR = os.path.join(SELF_DIR, "icon")
MANIFEST = os.path.join(SELF_DIR, "apps.json")

# 公网直链：阿里云自建镜像为主（国内直连稳），GitHub 系只做备用。
# ★2026-12-05：原先主源是 ghproxy/jsDelivr，实测用户宽带两个域名全 000（被墙），
#   端上表现为「商店能刷出列表，但每个都下载失败」。改为主源走自建 OTA 静态目录：
#   http://120.26.233.93/ota/wg_apk_<slug>.apk  /  wg_icon_<slug>.png
MIRROR = "http://120.26.233.93/ota/"
CDN = "https://cdn.jsdelivr.net/gh/lidawei1985/weige-store@main/self/"
GH_PROXY = "https://ghproxy.net/"   # 任意 github 直链前缀
RAW = "https://raw.githubusercontent.com/lidawei1985/weige-store/main/self/"

# 包名 -> (文件名, 分类, 简介)。没收录的包名会自动用包名当文件名。
KNOWN = {
    "io.github.jqssun.airplay": ("weige-screen", "工具",
                                 "自己家的投屏接收端，手机一点就推到电视上，不用登录不用投币"),
    "com.weige.live": ("weige-live", "影音",
                       "自己家的电视直播，频道自己维护，没有广告和购物台"),
    "com.yinghuo.tv": ("xingmu", "影音",
                       "星幕影视，自己家的片源聚合，无广告无弹窗，遥控器直接操作"),
    "com.zhuiyi.tv": ("xinwu", "影音",
                      "心屋影院，自己家的影视库，海报墙 + 收藏 + 续播"),
    "com.weige.fresh": ("weige-fresh", "工具",
                        "伟哥保鲜，占位小工具"),
    "com.weige.appstore": ("weige-store", "工具",
                           "伟哥应用商店自己，换电视时用它把其它应用装回来"),
}


def _mkdirs():
    for d in (SELF_DIR, APK_DIR, ICON_DIR):
        os.makedirs(d, exist_ok=True)


def _compress_icon(path, max_side=512, quality_target=150 * 1024):
    """图标统一压到 ≤512px、目标 ≤150KB（图标会打进商店 APK 的 assets，压大了纯浪费）。
    失败不抛错（没装 Pillow 时静默跳过，不影响收录流程）。"""
    try:
        from PIL import Image
    except ImportError:
        return
    try:
        img = Image.open(path)
        w, h = img.size
        if max(w, h) > max_side:
            scale = max_side / float(max(w, h))
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))),
                             Image.LANCZOS)
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if "A" in img.mode or "transparency" in img.info
                              else "RGB")
        img.save(path, "PNG", optimize=True)
        if os.path.getsize(path) > quality_target and img.mode == "RGBA":
            # 还太大就丢 alpha 量化到 256 色
            img = img.convert("RGB").quantize(colors=256, method=Image.MEDIANCUT)
            img.save(path, "PNG", optimize=True)
    except Exception as e:
        print("  [warn] 图标压缩失败 %s: %s" % (os.path.basename(path), e))


def load():
    try:
        with open(MANIFEST, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"apps": []}


def save(data):
    _mkdirs()
    data["apps"].sort(key=lambda a: a.get("order", 99))
    tmp = MANIFEST + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, MANIFEST)


def _slug(pkg):
    if pkg in KNOWN:
        return KNOWN[pkg][0]
    return pkg.replace(".", "_")


def _fallback_icon(apk_path, out_png, name):
    """apkmeta 合不出图标时兜底：优先找 apk 里最大的 launcher png，再不行画一张文字图"""
    import zipfile
    best = None
    try:
        with zipfile.ZipFile(apk_path) as z:
            cands = []
            for n in z.namelist():
                ln = n.lower()
                if not ln.endswith(".png"):
                    continue
                if ("mipmap" in ln or "launcher" in ln or "ic_icon" in ln):
                    cands.append((z.getinfo(n).file_size, n))
            cands.sort(reverse=True)
            for _sz, n in cands[:6]:
                blob = z.read(n)
                if blob[:8] == b"\x89PNG\r\n\x1a\n":
                    best = blob
                    break
        if best:
            with open(out_png, "wb") as f:
                f.write(best)
            return True
    except Exception:
        pass

    try:
        from PIL import Image, ImageDraw, ImageFont
        S = 432
        im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.23),
                            fill=(59, 130, 246, 255))
        ch = (name or "伟")[0]
        try:
            f = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", int(S * 0.5))
        except Exception:
            f = ImageFont.load_default()
        bb = d.textbbox((0, 0), ch, font=f)
        d.text(((S - (bb[2] - bb[0])) / 2 - bb[0], (S - (bb[3] - bb[1])) / 2 - bb[1]),
               ch, font=f, fill=(255, 255, 255, 255))
        im.resize((256, 256), Image.LANCZOS).save(out_png)
        return True
    except Exception:
        return False


def add(apk_path, verbose=True):
    """收录一个 APK；同包名且版本没变时跳过，返回 'added' / 'updated' / 'skip'。"""
    import apkmeta

    apk_path = os.path.abspath(apk_path)
    if not os.path.exists(apk_path):
        if verbose:
            print("  找不到文件:", apk_path)
        return "skip"

    icon_tmp = os.path.join(ICON_DIR, "_tmp.png")
    _mkdirs()
    try:
        info = apkmeta.parse_apk(apk_path, icon_tmp)
    except Exception as e:
        if verbose:
            print("  解析失败 %s: %s" % (os.path.basename(apk_path), e))
        return "skip"

    pkg = info.get("pkg") or ""
    if not pkg:
        if verbose:
            print("  读不出包名，跳过:", os.path.basename(apk_path))
        return "skip"

    slug, cat, desc = KNOWN.get(pkg, (_slug(pkg), "工具", ""))
    data = load()
    apps = data.get("apps", [])
    cur = next((a for a in apps if a.get("pkg") == pkg), None)
    ver = info.get("versionName") or ""
    code = int(info.get("versionCode") or 0)

    if cur is not None:
        old_code = int(cur.get("code") or 0)
        same_ver = (cur.get("ver") == ver)
        # 版本名逐段数字比较（0.2.2.20261022_1808 > 0.2.2.20261022_1708）
        def _vkey(s):
            parts = []
            for p in (s or "").split("."):
                p = p.strip()
                if p.isdigit():
                    parts.append((1, int(p), ""))
                else:
                    parts.append((0, 0, p))
            return tuple(parts)
        newer = False
        if old_code > 0 and code > 0 and code != old_code:
            newer = code > old_code
        elif old_code == code:
            newer = _vkey(ver) > _vkey(cur.get("ver"))
        # 版本号没变但文件内容变了（同版本重新打包）→ 也算要更新
        if not newer and same_ver:
            dst_cur = os.path.join(APK_DIR, slug + ".apk")
            if os.path.exists(dst_cur):
                import hashlib
                h_new = hashlib.md5(open(apk_path, "rb").read()).hexdigest()
                h_old = hashlib.md5(open(dst_cur, "rb").read()).hexdigest()
                if h_new != h_old:
                    newer = True
        if cur.get("ver") and not newer:
            if verbose:
                print("  %-12s 已有更新版本 %s，本次 %s 更旧，跳过"
                      % (info.get("name", pkg), cur.get("ver"), ver))
            return "skip"

    # 落盘
    dst_apk = os.path.join(APK_DIR, slug + ".apk")
    shutil.copyfile(apk_path, dst_apk)
    dst_icon = os.path.join(ICON_DIR, slug + ".png")
    # 设计稿优先：self/design/<slug>.png 是人工放的高清图，永远盖过 APK 里抽的
    design = os.path.join(SELF_DIR, "design", slug + ".png")
    if os.path.exists(design):
        shutil.copyfile(design, dst_icon)
        _compress_icon(dst_icon)
        has_icon = True
    else:
        has_icon = os.path.exists(icon_tmp)
        if has_icon:
            shutil.move(icon_tmp, dst_icon)
            _compress_icon(dst_icon)
        else:
            # apkmeta 合不出（adaptive icon 被混淆过），自己再找一遍
            has_icon = (os.path.exists(dst_icon)
                        or _fallback_icon(apk_path, dst_icon, info.get("name") or slug))
            if has_icon and os.path.exists(dst_icon):
                _compress_icon(dst_icon)

    entry = {
        "pkg": pkg,
        "slug": slug,
        "name": info.get("name") or slug,
        "ver": ver,
        "code": code,
        "size": os.path.getsize(dst_apk),
        "cat": cat,
        "desc": desc,
        "day": time.strftime("%Y-%m-%d"),
        "order": len(apps),
        "icon": bool(has_icon),
    }
    # 老条目如果有 Release url（>100MB 大文件走 Release 的），更新时必须保留，
    # 否则云端 collect() 找不到仓库里的 APK 会把整个条目丢掉（2026-10-29 踩过）
    if cur is not None and cur.get("url"):
        entry["url"] = cur["url"]
    if entry["size"] > 95 * 1024 * 1024 and not entry.get("url"):
        print("  [warn] %s %.0fMB 超 git 100MB 且没有 url 字段！"
              % (pkg, entry["size"] / 1048576.0))
        print("         必须先 gh release upload 到 weige-store 仓库，"
              "再往 self/apps.json 该条目补 url，否则线上索引会丢这条")
    if cur is not None:
        apps.remove(cur)
        entry["order"] = cur.get("order", len(apps))
    apps.append(entry)
    data["apps"] = apps
    save(data)

    if verbose:
        print("  %s %-12s %-10s %s"
              % ("更新" if cur else "新增", entry["name"], entry["ver"],
                 "%.1fMB" % (entry["size"] / 1048576.0)))
    return "updated" if cur else "added"


def collect():
    """给 export.py 用：返回索引条目列表"""
    import pinyin

    data = load()
    out = []
    for a in data.get("apps", []):
        slug = a["slug"]
        # 大文件（超过 git 100MB 限制的，比如星幕桌面 152MB）走 Release，
        # 条目里带 url；小文件直接放仓库走 CDN
        ext = a.get("url", "")
        rel_apk = "apk/%s.apk" % slug
        if not ext and not os.path.exists(os.path.join(SELF_DIR, rel_apk)):
            continue
        # 图标直接引用 APK 内置的那份（客户端支持 asset: 前缀），
        # 不依赖 CDN，装到没网的电视上也有图
        icon = icon2 = ""
        if a.get("icon") and (os.path.exists(os.path.join(ICON_DIR, slug + ".png"))
                              or os.path.exists(os.path.join(SELF_DIR, "design", slug + ".png"))):
            # 主用 APK 内置图标（秒出、离线可用）；老客户端没有内置的走自建镜像兜底
            icon = "asset:self_icon/%s.png" % slug
            icon2 = MIRROR + "wg_icon_%s.png" % slug
        # 主源走自建镜像（国内直连）；GitHub（release/ghproxy）只做第二跳兜底
        mirror_url = MIRROR + "wg_apk_%s.apk" % slug
        if ext:
            apk_url, apk2_url = mirror_url, ext
        else:
            apk_url, apk2_url = mirror_url, GH_PROXY + RAW + rel_apk
        out.append({
            "id": "self:" + slug,
            "name": a.get("name", ""),
            "ver": a.get("ver", ""),
            "code": a.get("code", 0),
            "size": a.get("size", 0),
            "cat": a.get("cat", "工具"),
            "icon": icon,
            "icon2": icon2,
            "apk": apk_url,
            "apk2": apk2_url,
            "pkg": a.get("pkg", ""),
            "day": a.get("day", ""),
            "desc": a.get("desc", ""),
            "py": pinyin.initials(a.get("name", "")),
            "self": True,
        })
    return out


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "scan"
    if cmd == "scan":
        src_dir = os.path.join(BASE_DIR, "self_apk")
        if not os.path.isdir(src_dir):
            print("没有 self_apk 目录，把要收录的 apk 丢进去再跑")
            return
        files = [os.path.join(src_dir, f) for f in sorted(os.listdir(src_dir))
                 if f.lower().endswith(".apk")]
        print("扫描 %d 个安装包…" % len(files))
        n = 0
        for f in files:
            if add(f) in ("added", "updated"):
                n += 1
        print("完成：%d 个有变化" % n)
    elif cmd == "add":
        for f in sys.argv[2:]:
            add(f)
    elif cmd == "list":
        for a in load().get("apps", []):
            print("  %-14s %-22s %-10s %5.1fMB  %s"
                  % (a.get("name"), a.get("pkg"), a.get("ver"),
                     a.get("size", 0) / 1048576.0, a.get("day")))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
