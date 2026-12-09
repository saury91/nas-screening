#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""musicdl adapter：把 CharlesPikachu/musicdl 包成当前项目已支持的 Meting 风格 HTTP 接口。

设计约束：
  * 不把 musicdl 塞进 NAS server/ 或 APK —— server/ 仍保持纯标准库、无 pip。
  * 三端共用同一套接口；手机 / TV 的 MusicApi.kt 不需要改代码。
  * Web 的 server/services/musicbox.py 要求歌曲 id 必须是纯数字，所以这里统一发数字 id。
  * 不内置任何音源地址、不内置任何歌单，全部由环境变量 / 本地配置提供。
  * 音频与封面只缓存在用户自己的本地目录，仓库不提交任何媒体内容。

仅用于个人、非商业自用。musicdl 是 PolyForm Noncommercial 许可，禁止商业使用与再分发。
"""
from __future__ import annotations

import collections
import contextlib
import hashlib
import html
import io
import ipaddress
import json
import os
import random
import re
import shutil
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOME = Path.home()
CACHE_DIR = Path(os.getenv("MUSICDL_CACHE_DIR", str(HOME / ".local/share/nas-screening/musicdl-adapter"))).expanduser()
AUDIO_DIR = CACHE_DIR / "audio"
COVER_DIR = CACHE_DIR / "covers"
DB_PATH = CACHE_DIR / "catalog.sqlite3"
PLAYLISTS_PATH = Path(
    os.getenv("MUSICDL_PLAYLISTS", str(HOME / ".config/nas-screening/musicdl-playlists.json"))
).expanduser()

HOST = os.getenv("MUSICDL_ADAPTER_HOST", "127.0.0.1")
PORT = int(os.getenv("MUSICDL_ADAPTER_PORT", "8078"))
PUBLIC_BASE = os.getenv("MUSICDL_PUBLIC_BASE", "").strip().rstrip("/")
# 默认这 12 个客户端是 2026-12 对 musicdl 全部 57 个客户端逐个实测后能稳定出结果的，
# 顺序按实测延迟从快到慢（见 README §8.1 的音源状态表）。网易/QQ 由下面的原生接口负责，
# 不再让 musicdl 客户端重复跑一遍（网易那条会挂十几秒）。Apple 不带 media-user-token
# 只回 30 秒试听片段，所以不进默认值，需要时自己写进 MUSICDL_SOURCES。
SOURCES = [s.strip() for s in os.getenv(
    "MUSICDL_SOURCES",
    "MiguMusicClient,BilibiliMusicClient,StreetVoiceMusicClient,BuguyyMusicClient,"
    "GequkeMusicClient,GequhaiMusicClient,SgogoMusicClient,XMFWAVMusicClient,"
    "YinyuedaoMusicClient,QianqianMusicClient,JamendoMusicClient,LeedodoMusicClient",
).split(",") if s.strip()]
# 明确不参与「多源合并搜索」的客户端：网易走原生公开搜索、QQ 只做发现、Fangpi 单次要 17 秒。
# 想连它们一起搜就把这个变量设成空字符串。
SEARCH_SKIP = {s.strip() for s in os.getenv(
    "MUSICDL_SEARCH_SKIP", "NeteaseMusicClient,QQMusicClient,FangpiMusicClient"
).split(",") if s.strip()}
SEARCH_SIZE = max(1, min(30, int(os.getenv("MUSICDL_SEARCH_SIZE", "12"))))
# 首页精选栏每栏显示多少首；真榜单动辄上百首，默认给 30 首，别用搜索结果那点数量。
SECTION_SIZE = max(1, min(60, int(os.getenv("MUSICDL_SECTION_SIZE", "30"))))
# Web 后端 musicbox._json 的超时是 15 秒，adapter 必须比它早返回。
SEARCH_TIMEOUT = float(os.getenv("MUSICDL_SEARCH_TIMEOUT", "12"))
# 网易/波点出结果后，留给其余 musicdl 音源的时间；再多就是拿首屏速度换数量了。
EXTRA_TIMEOUT = float(os.getenv("MUSICDL_EXTRA_TIMEOUT", "4"))
VIRTUAL_ENABLED = os.getenv("MUSICDL_VIRTUAL_PLAYLISTS", "1").strip() != "0"

# musicdl 没有歌单发现接口。没有自建歌单时，用这些关键词实时搜出曲目，
# 伪装成推荐歌单，保证音乐 tab 首次打开不是空白。
VIRTUAL_SHELVES = [
    ("华语热歌", "华语", "华语"),
    ("流行金曲", "流行", "流行"),
    ("摇滚现场", "摇滚", "摇滚"),
    ("民谣时光", "民谣", "民谣"),
    ("轻音乐", "轻音乐", "轻音乐"),
    ("经典老歌", "经典老歌", "怀旧"),
    ("钢琴纯音", "钢琴", "轻音乐"),
    ("粤语经典", "经典粤语", "华语"),
    ("国语情歌", "国语 情歌", "华语"),
    ("华语新歌", "华语新歌", "华语"),
    ("网络热歌", "网络热歌", "流行"),
    ("欧美流行", "欧美流行", "流行"),
    ("经典摇滚", "经典摇滚", "摇滚"),
    ("独立摇滚", "独立摇滚", "摇滚"),
    ("城市民谣", "城市民谣", "民谣"),
    ("校园民谣", "校园民谣", "民谣"),
    ("吉他指弹", "吉他指弹", "轻音乐"),
    ("纯音乐", "纯音乐", "轻音乐"),
    ("八零年代", "80年代", "怀旧"),
    ("粤语老歌", "粤语老歌", "怀旧"),
    ("影视金曲", "影视金曲", "怀旧"),
    ("古风", "古风", "国风"),
    ("国风", "国风", "国风"),
    ("电音", "电音", "电子"),
    ("中文说唱", "中文说唱", "说唱"),
]
PLAYLIST_TIMEOUT = float(os.getenv("MUSICDL_PLAYLIST_TIMEOUT", "60"))
DOWNLOAD_TIMEOUT = float(os.getenv("MUSICDL_DOWNLOAD_TIMEOUT", "180"))
CONNECT_TIMEOUT = float(os.getenv("MUSICDL_CONNECT_TIMEOUT", "5"))
READ_TIMEOUT = float(os.getenv("MUSICDL_READ_TIMEOUT", "15"))
REQUEST_TIMEOUT = max(CONNECT_TIMEOUT, READ_TIMEOUT)
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

# 播放直连：冷缓存时先 302 到上游公开直链（拿不到才退回整曲下载），同时后台预热本地缓存。
STREAM_REDIRECT = os.getenv("MUSICDL_STREAM_REDIRECT", "1").strip() != "0"
# 直链探测只取 2 字节，1.5 秒拿不到就当这个源需要请求头，交给阻塞下载兜底。
STREAM_PROBE_TIMEOUT = max(0.3, float(os.getenv("MUSICDL_STREAM_PROBE_TIMEOUT", "1.5")))
STREAM_HINT_TTL = 300
# 拿不到公开直链时要整曲下载（实测 8–25 秒）。播放器等不起这么久，
# 最多同步等这么久，剩下的交给后台：本轮先 404 跳下一首，下轮直接读本地文件。
STREAM_WAIT = float(os.getenv("MUSICDL_STREAM_WAIT", "1.5"))
# src=all 的合并搜索每次要打七八个源；60 秒内同关键词同 limit 直接复用。
SEARCH_CACHE_TTL = 60
SEARCH_CACHE_MAX = 200
# 缓存按容量上限 LRU 淘汰：默认 2GB 音频 / 300MB 封面，最近 10 分钟动过的文件不碰。
AUDIO_CACHE_MB = int(os.getenv("MUSICDL_AUDIO_CACHE_MB", "2048"))
# 后台整曲预热的并发上限：每首都要下载 10MB 上下，并发太高会把
# 适配器这个单进程 Python 的 CPU 占满，歌单/封面请求跟着变慢。
# 0 表示不做后台预热（只按需回源）。
WARM_MAX = max(0, int(os.getenv("MUSICDL_WARM_MAX", "2")))
COVER_CACHE_MB = int(os.getenv("MUSICDL_COVER_CACHE_MB", "300"))
CACHE_MIN_AGE = 600
TRIM_INTERVAL = 60.0

_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="musicdl-adapter")
# 多源搜索给独立线程池：十几个音源同时发车，不能把下载用的 _POOL 占满。
# 再按实测耗时分两条道：慢源（下面默认这几个都是 7 秒起）单独一个池，
# 免得 8 个并发搜索时 16 个线程全被它们占着，快源的结果反而排不上队。
# 实测（2026-12 本机，单源 晴天）：Sgogo 24.5s / Yinyuedao 18.9s / XMFWAV 15.9s
# / Bilibili 7.6s / Buguyy 7.2s；其余 5 秒内。可用 MUSICDL_SLOW_SOURCES 覆盖。
_SEARCH_POOL = ThreadPoolExecutor(
    max_workers=max(4, int(os.getenv("MUSICDL_SEARCH_WORKERS", "16"))),
    thread_name_prefix="musicdl-search")
_SEARCH_SLOW_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="musicdl-search-slow")
SLOW_SOURCES = {s.strip() for s in os.getenv(
    "MUSICDL_SLOW_SOURCES",
    "BilibiliMusicClient,BuguyyMusicClient,SgogoMusicClient,XMFWAVMusicClient,YinyuedaoMusicClient",
).split(",") if s.strip()}
# 慢源同时在飞的上限：8 路并发时最多 8 个慢源任务，其余这一轮直接放弃。
SLOW_QUEUE_MAX = max(1, int(os.getenv("MUSICDL_SLOW_QUEUE_MAX", "8")))
_SLOW_PERMITS = threading.BoundedSemaphore(SLOW_QUEUE_MAX)
# 缓存清理串行跑，不跟下载抢 _POOL。
_MAINT_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="musicdl-maint")
# 302 之后的本地预热是「顺手做」的：只给 2 条道，别把按需下载要用的 _POOL 占满。
_WARM_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="musicdl-warm")
_CLIENT = None
_CLIENT_LOCK = threading.Lock()
_DOWNLOAD_LOCKS = {}
_DOWNLOAD_LOCKS_GUARD = threading.Lock()

_MIME = {
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac",
    ".flac": "audio/flac", ".wav": "audio/wav", ".ogg": "audio/ogg",
    ".opus": "audio/ogg", ".webm": "audio/webm",
}
_IMAGE_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def sniff_bytes(head):
    """按文件头判断音频类型：有些上游用 text/html 甚至 application/octet-stream 发 MP3。"""
    if not head:
        return None
    if head[:4] == b"fLaC":
        return "audio/flac"
    if head[:4] == b"OggS":
        return "audio/ogg"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head[4:8] == b"ftyp":
        return "audio/mp4"
    if head[:3] == b"ID3" or head[:1] == b"\xff":
        return "audio/mpeg"
    return None


def sniff_mime(path):
    """musicdl 各客户端落盘的扩展名并不总对（千千的 FLAC 会存成 .mp3），按文件头纠正。"""
    try:
        with open(path, "rb") as fp:
            head = fp.read(12)
    except OSError:
        return None
    return sniff_bytes(head)


def log(msg):
    print("[musicdl-adapter] %s" % msg, file=sys.stderr, flush=True)


def numeric_id(seed):
    """生成纯数字 id：Web 后端 musicbox.stream_target() 会做 sid.isdigit() 校验。"""
    digest = hashlib.sha1(str(seed).encode("utf-8", "replace")).hexdigest()[:15]
    return str(int(digest, 16))


def song_info_cls():
    from musicdl.modules.utils import SongInfo
    return SongInfo


def music_client():
    """惰性创建 musicdl 客户端；没装依赖时给出可执行的错误。"""
    global _CLIENT
    if _CLIENT is not None:
        return _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is not None:
            return _CLIENT
        try:
            from musicdl import musicdl as pkg
            from musicdl.modules import MusicClientBuilder
        except ImportError as exc:
            raise RuntimeError("未安装 musicdl，请先执行：pip install -r musicdl-adapter/requirements.txt") from exc

        registered = MusicClientBuilder.REGISTERED_MODULES
        sources = [s for s in SOURCES if s in registered]
        if not sources:
            raise RuntimeError("MUSICDL_SOURCES 中没有有效音源，可用值见 musicdl.modules.MusicClientBuilder.REGISTERED_MODULES")

        try:
            extra_cfg = json.loads(os.getenv("MUSICDL_CLIENT_CFG", "{}") or "{}")
        except ValueError as exc:
            raise RuntimeError("MUSICDL_CLIENT_CFG 不是合法 JSON") from exc
        if not isinstance(extra_cfg, dict):
            raise RuntimeError("MUSICDL_CLIENT_CFG 必须是 JSON 对象")

        init_cfg = {}
        requests_overrides = {}
        clients_threadings = {}
        for source in sources:
            cfg = {
                "search_size_per_source": SEARCH_SIZE,
                "work_dir": str(AUDIO_DIR / source),
                "disable_print": True,
                "maintain_session": True,
                "max_retries": 2,
            }
            cfg.update(extra_cfg.get(source) or {})
            init_cfg[source] = cfg
            requests_overrides[source] = {"timeout": (CONNECT_TIMEOUT, READ_TIMEOUT)}
            clients_threadings[source] = 2

        _CLIENT = pkg.MusicClient(
            music_sources=sources,
            init_music_clients_cfg=init_cfg,
            requests_overrides=requests_overrides,
            clients_threadings=clients_threadings,
        )
        return _CLIENT


class Store:
    """SongInfo 注册表：id -> 可恢复的 SongInfo + 本地音频路径。"""

    def __init__(self, path=DB_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS songs (
                    id TEXT PRIMARY KEY,
                    fingerprint TEXT UNIQUE,
                    payload TEXT NOT NULL,
                    path TEXT,
                    created INTEGER NOT NULL
                )
            """)
            self.db.commit()

    def put(self, song, fingerprint):
        payload = json.dumps(song.todict(), ensure_ascii=False, default=str)
        with self.lock:
            row = self.db.execute("SELECT id FROM songs WHERE fingerprint=?", (fingerprint,)).fetchone()
            if row:
                return row["id"]
            sid = numeric_id(fingerprint)
            n = 1
            while self.db.execute("SELECT 1 FROM songs WHERE id=?", (sid,)).fetchone():
                sid = numeric_id("%s#%d" % (fingerprint, n))
                n += 1
            self.db.execute(
                "INSERT INTO songs(id, fingerprint, payload, path, created) VALUES(?,?,?,?,?)",
                (sid, fingerprint, payload, None, int(time.time())),
            )
            self.db.commit()
            return sid

    def get(self, sid):
        with self.lock:
            row = self.db.execute("SELECT payload, path FROM songs WHERE id=?", (str(sid or ""),)).fetchone()
        if not row:
            return None, ""
        try:
            song = song_info_cls().fromdict(json.loads(row["payload"]))
        except Exception as exc:
            log("恢复 SongInfo 失败: %s" % exc)
            return None, ""
        return song, row["path"] or ""

    def set_path(self, sid, path):
        with self.lock:
            self.db.execute("UPDATE songs SET path=? WHERE id=?", (path, str(sid)))
            self.db.commit()

    def count(self):
        with self.lock:
            return int(self.db.execute("SELECT COUNT(*) FROM songs").fetchone()[0])


STORE = Store()


def fingerprint_of(song):
    parts = (
        getattr(song, "source", None),
        getattr(song, "identifier", None),
        getattr(song, "song_name", None),
        getattr(song, "album", None),
    )
    return "|".join("" if p is None else str(p) for p in parts)


# 关键词搜索经常混进伴奏、DJ 改版这类不适合当「推荐」的结果，展示前统一剔掉。
_JUNK_WORDS = ("伴奏", "dj版", "dj律动版", "dj京仔", "完整混音版")


def junk_title(title):
    text = str(title or "").lower()
    return any(word in text for word in _JUNK_WORDS)


def junk_song(song):
    return junk_title(getattr(song, "song_name", ""))


def register_song(song):
    return STORE.put(song, fingerprint_of(song))


def playlists():
    """读取用户自建歌单目录：[{id,name,url,category,cover,description}]。"""
    try:
        raw = json.loads(PLAYLISTS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (ValueError, OSError) as exc:
        log("读取歌单目录失败 %s: %s" % (PLAYLISTS_PATH, exc))
        return []
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        out.append({
            "id": numeric_id("playlist|" + url),
            "name": str(item.get("name") or url).strip(),
            "url": url,
            "category": str(item.get("category") or "我的歌单").strip() or "我的歌单",
            "cover": str(item.get("cover") or "").strip(),
            "description": str(item.get("description") or "").strip(),
        })
    return out


def virtual_playlists(origin=""):
    if not VIRTUAL_ENABLED:
        return []
    out = []
    for name, keyword, category in VIRTUAL_SHELVES:
        out.append({
            "id": numeric_id("virtual|" + keyword),
            "name": name,
            "url": "musicdl://search?keyword=" + urllib.parse.quote(keyword),
            "keyword": keyword,
            "category": category,
            # 虚拟歌单没有真实封面，用本地生成的渐变图，避免前端出现一屏黑方块。
            "cover": absolute(origin, "/cover", text=name) if origin else "",
            "description": "按「%s」实时搜索生成" % keyword,
        })
    return out


def all_playlists(origin=""):
    """自建歌单优先，后面补上虚拟歌单；两边都不配才为空。"""
    real = playlists()
    if not VIRTUAL_ENABLED:
        return real
    seen = {(p.get("name"), p.get("category")) for p in real}
    return real + [p for p in virtual_playlists(origin) if (p.get("name"), p.get("category")) not in seen]


# ═══════════════════ 网易云公开歌单接口 ═══════════════════
# musicdl 只负责「按关键词搜歌」和「按 URL 解析歌单」。它的搜索在本项目实际
# 网络里会为每条结果反复重试几十个第三方镜像（网易搜索基本不可用，只剩咪咕），
# 但网易自己的歌单接口又快又全是明文 JSON：推荐歌单、分类歌单、榜单、歌单曲目
# 各一次请求就能拿全，曲目数是几十到几百首，不是搜索结果那 12 首。
# 所以歌单发现与曲目列表直接走这几条公开接口，播放仍复用同一套 /stream。
NETEASE_API = os.getenv("MUSICDL_NETEASE_API", "https://music.163.com").rstrip("/")
NETEASE_TIMEOUT = float(os.getenv("MUSICDL_NETEASE_TIMEOUT", "10"))
NETEASE_ENABLED = os.getenv("MUSICDL_NETEASE_PLAYLISTS", "1").strip() != "0"
NETEASE_DIRECT = "NeteaseDirect"          # 真歌单曲目的 source，没有对应的 musicdl 客户端
NETEASE_CATS = [
    ("语种", ("华语", "欧美", "日语", "韩语", "粤语")),
    ("风格", ("流行", "摇滚", "民谣", "电子", "说唱", "轻音乐", "爵士", "古风")),
    ("场景", ("清晨", "夜晚", "学习", "工作", "驾车", "运动", "旅行", "酒吧")),
    ("情感", ("怀旧", "清新", "浪漫", "伤感", "治愈", "放松", "孤独", "安静")),
]

_NCACHE = {}
_NCACHE_LOCK = threading.Lock()
# 推荐接口的「上一次返回过」窗口：先进先出，最多 200 个歌单 id。
# 只服务 /netease/playlist/recommend，分类/歌单详情/精选栏都不读这里。
_NETEASE_RECENT = collections.deque()
_NETEASE_RECENT_SET = set()
_NETEASE_RECENT_LOCK = threading.Lock()


def netease_json(path, data=None, params=None, timeout=None):
    """调网易公开接口。只读、无登录，返回明文 JSON。"""
    url = NETEASE_API + path
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    body = urllib.parse.urlencode(data).encode("utf-8") if data else None
    req = urllib.request.Request(url, data=body, headers={
        "User-Agent": UA,
        "Referer": NETEASE_API + "/",
        "Accept": "application/json, text/plain, */*",
    })
    with urllib.request.urlopen(req, timeout=timeout or NETEASE_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def netease_cached(key, ttl, builder):
    now = time.time()
    with _NCACHE_LOCK:
        hit = _NCACHE.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = builder()
    if value:
        with _NCACHE_LOCK:
            if len(_NCACHE) > 200:
                _NCACHE.clear()
            _NCACHE[key] = (time.time(), value)
    return value


def netease_pl_row(p):
    """歌单对象归一。推荐接口用 picUrl，分类接口用 coverImgUrl。"""
    pid = str(p.get("id") or "").strip()
    name = str(p.get("name") or "").strip()
    if not pid or not name:
        return None
    cover = str(p.get("picUrl") or p.get("coverImgUrl") or "").strip()
    return {
        "id": pid,
        "name": name,
        "cover": cover,
        "trackCount": int(p.get("trackCount") or p.get("songCount") or 0),
        "playCount": int(p.get("playCount") or p.get("playcount") or 0),
    }


def netease_recommend(limit=14):
    """推荐歌单。无登录时 personalized 返回的是热门精选，足够当首页推荐。

    每次重建时多取一些，并跳过上一次返回过的 id；不足 limit 时再用被跳过的
    旧 id 按原顺序补齐，保证条数不缩水。整体为空才走 playlist/list 回退。
    """
    limit = max(1, min(50, limit))

    def build():
        want = min(30, max(limit * 2, limit + 8))
        d = netease_json("/api/personalized/playlist", params={"limit": want})
        rows = [r for r in (netease_pl_row(p) for p in (d.get("result") or [])) if r]
        if rows:
            with _NETEASE_RECENT_LOCK:
                seen = set(_NETEASE_RECENT_SET)
            fresh = [r for r in rows if r["id"] not in seen]
            picked = fresh[:limit]
            if len(picked) < limit:
                have = {r["id"] for r in picked}
                for r in rows:
                    if len(picked) >= limit:
                        break
                    if r["id"] not in have:
                        picked.append(r)
                        have.add(r["id"])
            with _NETEASE_RECENT_LOCK:
                for r in fresh[:limit]:
                    rid = r["id"]
                    if rid in _NETEASE_RECENT_SET:
                        continue
                    _NETEASE_RECENT.append(rid)
                    _NETEASE_RECENT_SET.add(rid)
                while len(_NETEASE_RECENT) > 200:
                    _NETEASE_RECENT_SET.discard(_NETEASE_RECENT.popleft())
            return picked
        d = netease_json("/api/playlist/list",
                         params={"cat": "全部", "order": "hot", "offset": 0, "limit": limit})
        return [r for r in (netease_pl_row(p) for p in (d.get("playlists") or [])) if r]

    return netease_cached(("rec", limit), 900, build)


def netease_category(cat, limit=24, offset=0):
    """按分类取真歌单：cat 就是「华语」「摇滚」这类中文分类名。

    offset 用于「加载更多」：网易 /api/playlist/list 原生支持 offset/limit 翻页，
    不传就一直只拿第一页，分类歌单看起来永远只有一屏。
    """
    limit = max(1, min(60, limit))
    offset = max(0, int(offset or 0))

    def build():
        d = netease_json("/api/playlist/list",
                         params={"cat": cat or "全部", "order": "hot",
                                 "offset": offset, "limit": limit})
        return [r for r in (netease_pl_row(p) for p in (d.get("playlists") or [])) if r]

    return netease_cached(("cat", cat, limit, offset), 1800, build)


def netease_songinfo(raw):
    """把 song/detail 的原始 JSON 变成 SongInfo，播放走 outer 直链。"""
    sid = raw.get("id")
    name = str(raw.get("name") or "").strip()
    if not sid or not name or junk_title(name):
        return None
    artists = raw.get("ar") or raw.get("artists") or []
    singers = ",".join(str(a.get("name") or "").strip() for a in artists if a.get("name"))
    album = raw.get("al") or raw.get("album") or {}
    seconds = int((raw.get("dt") or raw.get("duration") or 0) // 1000) or None
    return song_info_cls()(
        source=NETEASE_DIRECT,
        identifier=str(sid),
        song_name=name,
        singers=singers,
        album=str(album.get("name") or ""),
        duration_s=seconds,
        cover_url=str(album.get("picUrl") or ""),
        lyric="",              # 歌词按需再取，别在列表页一次性打几百次请求
        ext="mp3",
        download_url=NETEASE_API + "/song/media/outer/url?id=%s.mp3" % sid,
    )


def netease_songs(ids, limit=300):
    """批量取曲目元信息。song/detail 用 GET 传 c 参数，一次最多 100 首比较稳。"""
    wanted = [str(x) for x in ids if x][:limit]
    songs = []
    for i in range(0, len(wanted), 100):
        chunk = wanted[i:i + 100]
        c = json.dumps([{"id": int(x)} for x in chunk], separators=(",", ":"))
        try:
            d = netease_json("/api/v3/song/detail", params={"c": c})
        except Exception as exc:
            log("批量取曲目失败: %s" % exc)
            continue
        for raw in (d.get("songs") or []):
            song = netease_songinfo(raw)
            if song:
                songs.append(song)
    return songs


def netease_playlist(pid, limit=300):
    """真歌单：详情接口只带 10 首预览，其余按 trackIds 批量补齐。"""
    pid = str(pid or "").strip()

    def build():
        d = netease_json("/api/v6/playlist/detail", data={"id": pid})
        pl = d.get("playlist") or d.get("result") or {}
        if not pl:
            return None
        ids = [t.get("id") for t in (pl.get("trackIds") or []) if t.get("id")]
        songs = netease_songs(ids, limit)
        if not songs:
            for raw in (pl.get("tracks") or []):
                song = netease_songinfo(raw)
                if song:
                    songs.append(song)
        return {
            "id": str(pl.get("id") or pid),
            "name": str(pl.get("name") or "").strip(),
            "cover": str(pl.get("coverImgUrl") or "").strip(),
            "description": str(pl.get("description") or "").strip(),
            "trackCount": int(pl.get("trackCount") or len(songs)),
            "playCount": int(pl.get("playCount") or 0),
            "songs": songs,
        }

    return netease_cached(("pl", pid, limit), 1800, build)


def netease_lyric(sid):
    try:
        d = netease_json("/api/song/lyric", params={"id": sid, "lv": 1, "kv": 1, "tv": -1})
        return str((d.get("lrc") or {}).get("lyric") or "")
    except Exception as exc:
        log("取歌词 %s 失败: %s" % (sid, exc))
        return ""


def netease_search_songs(keyword, limit=10):
    """网易公开搜索：比 musicdl 那套会死循环的搜索快一个数量级。"""
    keyword = str(keyword or "").strip()
    if not keyword:
        return []
    try:
        d = netease_json("/api/cloudsearch/pc",
                         params={"s": keyword, "type": 1, "limit": max(1, min(30, limit)),
                                 "offset": 0})
    except Exception as exc:
        log("网易搜索 %s 失败: %s" % (keyword, exc))
        return []
    rows = (d.get("result") or {}).get("songs") or []
    return [s for s in (netease_songinfo(r) for r in rows) if s]


def _norm_title(text):
    return re.sub(r"[\s（）()【】\[\]《》·,，.。!！?？~～\-—_'\"“”‘’]+", "", str(text or "")).lower()


def cross_match(song):
    """QQ 曲目拿不到直链：用「歌名 + 歌手」去网易找同曲，标题必须命中。"""
    title = str(getattr(song, "song_name", "") or "").strip()
    if not title:
        return None
    artist = str(getattr(song, "singers", "") or "").split(",")[0].strip()
    want = _norm_title(title)
    for cand in netease_search_songs((title + " " + artist).strip(), 10):
        if _norm_title(getattr(cand, "song_name", "")) == want:
            return cand
    return None


def song_lyric(song):
    """歌词：真歌单曲目按需从网易歌词接口取，取到后挂回 SongInfo 供下次直接读。"""
    if song is None:
        return ""
    lyric = str(getattr(song, "lyric", "") or "")
    if lyric:
        return lyric
    sid = str(getattr(song, "identifier", "") or "")
    if getattr(song, "source", "") == QQ_DIRECT:
        # QQ 曲目本身没有歌词，先跨源找到网易同曲再说
        matched = cross_match(song)
        if matched is None:
            return ""
        song = matched
        sid = str(getattr(song, "identifier", "") or "")
    if getattr(song, "source", "") == BODIAN_DIRECT:
        lyric = bodian_lyric(sid)
        if lyric:
            song.lyric = lyric
        return lyric
    if getattr(song, "source", "") != NETEASE_DIRECT or not sid.isdigit():
        return ""
    lyric = netease_lyric(sid)
    if lyric:
        song.lyric = lyric
    return lyric


# ═══════════════════ QQ 音乐公开接口 ═══════════════════
# 和网易一样：QQ 的榜单/歌单接口匿名可读（明文 JSON），但匿名 vkey 返回的
# purl 是空串，拿不到音频。所以 QQ 只做「发现」——榜单、歌单、曲目元信息，
# 播放时用「歌名 + 歌手」跨源找回网易同曲（拿不到再回退咪咕）。
QQ_API = os.getenv("MUSICDL_QQ_API", "https://u.y.qq.com/cgi-bin/musicu.fcg").rstrip("/")
QQ_LEGACY = os.getenv("MUSICDL_QQ_LEGACY", "https://c.y.qq.com").rstrip("/")
QQ_ENABLED = os.getenv("MUSICDL_QQ_CHARTS", "1").strip() != "0"
QQ_DIRECT = "QQDirect"
QQ_COVER = "https://y.gtimg.cn/music/photo_new/T002R300x300M000%s.jpg"
# 首页精选栏：三个平台交替，一眼就能看出不是单源
SECTION_MIX = [
    ("netease", "3778678", "网易热歌榜"),
    ("qq", "26", "QQ热歌榜"),
    ("bodian", "charts", "波点多榜精选"),
    ("netease", "19723756", "网易飙升榜"),
]
# 前端「切换数据源」：src=all 时按 SECTION_MIX 交替，单源时用下表各给 4 张真榜单。
SECTION_SRC_MIX = {
    "netease": [("netease", "3778678", "网易热歌榜"),
                ("netease", "19723756", "网易飙升榜"),
                ("netease", "2884035", "网易原创榜"),
                ("netease", "3779629", "网易新歌榜")],
    "qq": [("qq", "26", "QQ热歌榜"),
           ("qq", "62", "QQ飙升榜"),
           ("qq", "27", "QQ新歌榜"),
           ("qq", "4", "QQ流行指数")],
    "bodian": [("bodian", "charts", "波点多榜精选")],
}


# 只有曲目搜索、没有歌单/榜单/分类的音乐源。歌单发现仍然只靠网易/QQ/波点，
# 这几家只出现在搜索区的数据源 chip 里，免得切过去看到空栏目。
SRC_CLIENTS = {
    "migu": "MiguMusicClient",
    "bilibili": "BilibiliMusicClient",
    "streetvoice": "StreetVoiceMusicClient",
    "qianqian": "QianqianMusicClient",
}


def pick_src(value):
    """把 query 里的 src 收敛到 all|netease|qq|bodian|SRC_CLIENTS 的键，乱传就当 all。"""
    text = str(value or "").strip().lower()
    return text if text in ("netease", "qq", "bodian") or text in SRC_CLIENTS else "all"


def qq_request(payload, timeout=None):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(QQ_API, data=body, headers={
        "User-Agent": UA,
        "Referer": "https://y.qq.com/",
        "Content-Type": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout or NETEASE_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def qq_cover(album_mid):
    return QQ_COVER % album_mid if album_mid else ""


def qq_songinfo(raw):
    mid = str(raw.get("mid") or raw.get("songmid") or "").strip()
    name = str(raw.get("name") or raw.get("title") or raw.get("songname") or "").strip()
    if not mid or not name or junk_title(name):
        return None
    artists = raw.get("singer") or []
    singers = ",".join(str(a.get("name") or "").strip() for a in artists if a.get("name"))
    album = raw.get("album") or {}
    seconds = int(raw.get("interval") or 0) or None
    return song_info_cls()(
        source=QQ_DIRECT,
        identifier=mid,
        song_name=name,
        singers=singers,
        album=str(album.get("name") or ""),
        duration_s=seconds,
        cover_url=qq_cover(str(album.get("mid") or "")),
        lyric="",
        ext="mp3",
        download_url="",
    )


def qq_chart(topid, size=30, label=""):
    """QQ 榜单。返回 {id,name,cover,trackCount,songs}，结构与网易一致。"""
    size = max(1, min(60, size))

    def build():
        d = qq_request({"req_0": {"module": "musicToplist.ToplistInfoServer",
                                  "method": "GetDetail",
                                  "param": {"topId": int(topid), "offset": 0,
                                            "num": max(size, 30), "period": ""}}})
        data = (d.get("req_0") or {}).get("data") or {}
        raws = data.get("songInfoList") or []
        songs = [s for s in (qq_songinfo(r) for r in raws[:size]) if s]
        if not songs:
            return None
        cover = ""
        for raw in raws:
            cover = qq_cover(str((raw.get("album") or {}).get("mid") or ""))
            if cover:
                break
        return {"id": str(topid), "name": label, "cover": cover,
                "trackCount": len(songs), "playCount": 0, "songs": songs}

    return netease_cached(("qqchart", str(topid), size), 1800, build)


def _qq_legacy_json(path, params):
    url = QQ_LEGACY + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://y.qq.com/"})
    with urllib.request.urlopen(req, timeout=NETEASE_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def qq_playlist_page(category=10000000, offset=0, limit=24, ttl=1800):
    """QQ 分类歌单的一页。返回 {items:[...], total:上游总数}。

    sin/ein 是 QQ 自己的偏移量（左闭右开按实测会多回一条），sum 是该分类总数，
    前端靠 total 决定还有没有「加载更多」。推荐页的随机偏移会传更短的 ttl，
    避免每个随机 offset 都在 _NCACHE 里留一条 30 分钟的记录。
    """
    category = int(category or 10000000)
    offset = max(0, int(offset or 0))
    limit = max(1, min(60, int(limit or 24)))

    def build():
        params = {"picmid": 1, "rnd": 0.1, "g_tk": 5381, "loginUin": 0, "hostUin": 0,
                  "format": "json", "inCharset": "utf8", "outCharset": "utf-8",
                  "notice": 0, "platform": "yqq.json", "needNewCode": 0,
                  "categoryId": category, "sortId": 5,
                  "sin": offset, "ein": offset + limit}
        d = _qq_legacy_json("/splcloud/fcgi-bin/fcg_get_diss_by_tag.fcg", params)
        data = d.get("data") or {}
        rows = data.get("list") or []
        out = []
        for p in rows[:limit]:
            ref = str(p.get("dissid") or "").strip()
            name = str(p.get("dissname") or "").strip()
            if not ref or not name:
                continue
            out.append({"id": provider_ref("qq", ref), "name": name,
                        "cover": _force_https(str(p.get("imgurl") or "")),
                        "trackCount": 0, "playCount": int(p.get("listennum") or 0),
                        "provider": "qq", "ref": ref})
        return {"items": out, "total": int(data.get("sum") or 0)}

    return netease_cached(("qqpage", category, offset, limit), ttl, build)


# 推荐页的「上一次返回」签名，用来在随机撞车时再抽一次。
_QQ_REC_LAST = frozenset()
_QQ_REC_LOCK = threading.Lock()


def _qq_rec_category():
    """从官方分类树随机取一个真实子分类；拿不到树就退回热门分类 10000000。"""
    ids = []
    for group in qq_category_tree() or []:
        for sub in group.get("sub") or []:
            cid = str(sub.get("id") or "").strip()
            if cid:
                ids.append(cid)
    return random.choice(ids) if ids else "10000000"


def _qq_rec_page(category, total, limit, first_items):
    """在总量上限内随机一页；随机 offset 用 60 秒短缓存，控制新增缓存条目。"""
    if total <= limit:
        return first_items[:limit]
    window = min(total, 600)
    max_offset = max(0, window - limit)
    offset = random.randrange(0, max_offset + 1, limit)   # 与 limit 对齐
    page = qq_playlist_page(category, offset, limit, ttl=60) or {}
    items = page.get("items") or []
    return items[:limit] if items else first_items[:limit]


def qq_playlists(limit=8, category=None):
    """QQ 推荐歌单：随机分类 + 随机偏移，不再永远返回热门分类第一页。

    先探一页拿 total，再在 [0, min(total, 600) - limit] 内取与 limit 对齐的
    offset 拉真实一页；total 为 0、随机页为空或整体失败时逐级回退第一页/热门分类。
    """
    limit = max(1, min(30, int(limit or 8)))
    cat = str(category) if category is not None else _qq_rec_category()
    global _QQ_REC_LAST

    def fetch(c):
        got = qq_playlist_page(c, 0, max(limit, 30)) or {}
        return got, (got.get("items") or [])

    got, first = fetch(cat)
    total = int(got.get("total") or 0)
    picked = _qq_rec_page(cat, total, limit, first) if first else []
    if not picked and cat != "10000000":
        got, first = fetch("10000000")
        picked = first[:limit]
    if not picked:
        picked = first[:limit]

    # 随机撞上同一批（或大半重合）时再抽一次，保证连续推荐有新鲜感。
    with _QQ_REC_LOCK:
        last = _QQ_REC_LAST
    if last and picked:
        ids = {p["id"] for p in picked}
        if len(ids & last) > limit // 2:
            retry = _qq_rec_page(cat, total, limit, first) if first else []
            if retry:
                picked = retry
    with _QQ_REC_LOCK:
        _QQ_REC_LAST = frozenset(p["id"] for p in picked)
    return picked[:limit]


def qq_category_tree():
    """QQ 官方分类树：热门/语种/流派/主题/心情/场景，子类 id 是 categoryId。

    Web 端的分类 chip 直接把 id 传回来，所以这里必须给数字 id（网易那边是中文名）。
    """
    def build():
        params = {"format": "json", "outCharset": "utf-8", "inCharset": "utf8",
                  "notice": 0, "platform": "yqq.json", "needNewCode": 0}
        d = _qq_legacy_json("/splcloud/fcgi-bin/fcg_get_diss_tag_conf.fcg", params)
        groups = []
        for cat in (d.get("data") or {}).get("categories") or []:
            subs = []
            for it in cat.get("items") or []:
                if str(it.get("usable", 1)) in ("0", "False", "false"):
                    continue
                cid = str(it.get("categoryId") or "").strip()
                # QQ 返回的分类名是给网页 innerHTML 用的转义串（「R&#38;B」），
                # 原样透传的话客户端 Text 会把它当字面量画出来，所以这里解开一次
                name = html.unescape(str(it.get("categoryName") or "")).strip()
                if cid and name:
                    subs.append({"name": name, "id": cid})
            if subs:
                # 和网易分支同一个连线格式：每组 {name, sub:[{name,id}]}
                groups.append({"name": html.unescape(str(cat.get("categoryGroupName") or "")).strip(),
                               "sub": subs})
        return groups or None

    return netease_cached(("qqtree",), 3600, build) or []


def qq_search_songs(keyword, limit=10):
    """QQ 匿名搜索：只做发现（匿名拿不到直链，播放由前端跨源找回网易同曲）。"""
    keyword = str(keyword or "").strip()
    if not keyword:
        return []
    limit = max(1, min(50, limit))

    def build():
        params = {"format": "json", "inCharset": "utf8", "outCharset": "utf-8",
                  "notice": 0, "platform": "yqq.json", "needNewCode": 0,
                  "w": keyword, "p": 1, "n": limit, "cr": 1, "t": 0,
                  "aggr": 1, "lossless": 0, "new_json": 1}
        d = _qq_legacy_json("/soso/fcgi-bin/client_search_cp", params)
        rows = (((d.get("data") or {}).get("song") or {}).get("list") or [])
        out = []
        for raw in rows:
            mid = str(raw.get("songmid") or raw.get("mid") or "").strip()
            name = str(raw.get("songname") or raw.get("name") or "").strip()
            if not mid or not name or junk_title(name):
                continue
            singers = ",".join(str(a.get("name") or "").strip()
                               for a in (raw.get("singer") or []) if a.get("name"))
            seconds = int(raw.get("interval") or 0) or None
            out.append(song_info_cls()(
                source=QQ_DIRECT,
                identifier=mid,
                song_name=name,
                singers=singers,
                album=str(raw.get("albumname") or "").strip(),
                duration_s=seconds,
                cover_url=qq_cover(str(raw.get("albummid") or "")),
                lyric="",
                ext="mp3",
                download_url="",
            ))
            if len(out) >= limit:
                break
        return out or None

    return netease_cached(("qqsearch", keyword, limit), 300, build) or []


def qq_playlist(disstid, limit=200):
    """QQ 歌单详情：CgiGetDiss 一次给全（上限 400）。"""
    limit = max(1, min(400, limit))

    def build():
        d = qq_request({"comm": {"ct": 24, "cv": 0},
                        "req_1": {"module": "music.srfDissInfo.DissInfo",
                                  "method": "CgiGetDiss",
                                  "param": {"disstid": int(disstid), "dirid": 0, "tag": 1,
                                            "song_begin": 0, "song_num": limit, "userinfo": 1}}})
        data = (d.get("req_1") or {}).get("data") or {}
        info = data.get("dirinfo") or {}
        raws = data.get("songlist") or []
        songs = [s for s in (qq_songinfo(r) for r in raws) if s]
        if not songs:
            return None
        cover = ""
        for raw in raws:
            cover = qq_cover(str((raw.get("album") or {}).get("mid") or ""))
            if cover:
                break
        return {"id": str(disstid), "name": str(info.get("title") or "").strip(),
                "cover": cover, "description": str(info.get("desc") or "").strip(),
                "trackCount": int(info.get("songnum") or len(songs)),
                "playCount": 0, "songs": songs}

    return netease_cached(("qqplist", str(disstid), limit), 1800, build)


# ═══════════════════ 波点音乐公开接口 ═══════════════════
# 波点（酷我旗下 App）的 bd-api.kuwo.cn 同样匿名可读，只要带上 kuwotest 签名：
# 搜索、榜单、宝藏歌单库、歌单曲目各一次请求就能拿全；曲目直链走
# mobi.kuwo.cn 的 convert_url_with_sign，返回的是 http，必须升 https 才能播
# （http 直接 403，https 206 audio/*）。所以波点既是第三个「发现」源，
# 也是第二个「能直接播」的源，不用跨源找网易同曲。
BODIAN_API = os.getenv("MUSICDL_BODIAN_API", "https://bd-api.kuwo.cn").rstrip("/")
BODIAN_ENABLED = os.getenv("MUSICDL_BODIAN", "1").strip() != "0"
BODIAN_TIMEOUT = float(os.getenv("MUSICDL_BODIAN_TIMEOUT", "10"))
BODIAN_DIRECT = "BodianDirect"
_BODIAN_SIGN_KEY = "kuwotest"
_BODIAN_DEV = hashlib.md5(os.urandom(16)).hexdigest()
_BODIAN_HEADERS = {
    "user-agent": "Dart/3.3 (dart:io)",
    "plat": "win", "channel": "W1", "ver": "1.1.5", "svrver": "13",
    "api-ver": "application/json", "content-type": "application/json",
}
_BODIAN_MOBI = "https://mobi.kuwo.cn/mobi.s"
_BODIAN_PLAY_SOURCE = "kwplayerhd_ar_4.3.0.8_tianbao_T1A_qirui.apk"
# 酷我 m 站只认移动端 UA：换成桌面 UA 会返回「音乐查询失败」
_BODIAN_MOBI_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
                   "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 "
                   "Mobile/15E148 Safari/604.1")
# 波点榜单每个榜只回 5 首预览，把较「主流」的榜排在前面，凑成一栏 30 首。
_BODIAN_CHART_ORDER = [16, 93, 104, 17, 26, 187, 154, 158, 284, 278, 290, 164, 180]
# moduleId=1..12 探针结果：只有 2（宝藏歌单库）返回的是带 id/name/pic/playNum 的歌单卡片。
# 1/12 的 songList 是「歌集」（title+songs），3 是单曲，5 是榜单，其余是 banner/lab/video。
_BODIAN_PLAYLIST_MODULES = (2,)
_BODIAN_MOD_LAST = None
_BODIAN_MOD_LOCK = threading.Lock()


def _bd_sign(path, params, body_text=""):
    """波点签名：kuwotest + 参数中字母数字排序拼接，再加 md5(body+key)，最后拼 path。"""
    query = urllib.parse.urlencode(params)
    seed = _BODIAN_SIGN_KEY + "".join(sorted(ch for ch in query if ch.isalnum()))
    if body_text:
        seed += hashlib.md5((body_text + _BODIAN_SIGN_KEY).encode("utf-8")).hexdigest()
    return hashlib.md5((seed + path).encode("utf-8")).hexdigest()


def bd_json(path, params=None, timeout=None):
    """调波点接口，返回 data；code 非 200 直接抛错，交给上层记日志降级。"""
    params = dict(params or {})
    params.setdefault("timestamp", str(int(time.time() * 1000)))
    params.setdefault("uid", "-1")
    params.setdefault("token", "")
    headers = dict(_BODIAN_HEADERS)
    headers["devid"] = _BODIAN_DEV
    headers["qimei36"] = _BODIAN_DEV
    headers["sign"] = _bd_sign(path, params)
    url = BODIAN_API + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout or BODIAN_TIMEOUT) as resp:
        raw = json.loads(resp.read().decode("utf-8", "replace"))
    code = raw.get("code")
    if code not in (200, "200", None):
        raise RuntimeError("波点接口 %s 返回 %s: %s" % (path, code, raw.get("msg")))
    return raw.get("data")


def bodian_cover(url):
    """封面：接口给 800/700 大图，列表只要 300，顺便把 qpic 的 http 升成 https。"""
    text = _force_https(str(url or ""))
    return text.replace("/700/", "/300/").replace("/800/", "/300/")


def _plain_text(text):
    """榜单/歌单简介里混着 <br> 和 &nbsp;，转成前端能直接显示的多行纯文本。"""
    out = html.unescape(str(text or ""))
    for tag in ("<br />", "<br/>", "<br>", "</br>"):
        out = out.replace(tag, "\n")
    return out.strip()


def bodian_song(raw):
    rid = str(raw.get("id") or raw.get("rid") or "").strip()
    name = html.unescape(str(raw.get("name") or raw.get("songName") or "")).strip()
    if not rid or not name or junk_title(name):
        return None
    artists = raw.get("artists") or []
    singers = ",".join(str(a.get("name") or "").strip() for a in artists if a.get("name"))
    if not singers:
        singers = html.unescape(str(raw.get("artist") or "")).strip()
    seconds = int(raw.get("duration") or 0) or None
    return song_info_cls()(
        source=BODIAN_DIRECT,
        identifier=rid,
        song_name=name,
        singers=singers,
        album=html.unescape(str(raw.get("album") or "")).strip(),
        duration_s=seconds,
        cover_url=bodian_cover(raw.get("albumPic") or raw.get("albumPic120") or raw.get("pic")),
        lyric="",
        ext="mp3",
        download_url="",
    )


def bodian_search_songs(keyword, limit=12):
    """波点搜索（背后是酷我曲库），比 musicdl 那套逐镜像重试快得多。"""
    keyword = str(keyword or "").strip()
    if not keyword:
        return []
    limit = max(1, min(60, limit))

    def build():
        data = bd_json("/api/search/music/list",
                       {"pn": 0, "rn": limit, "keyword": keyword, "correct": "1"})
        rows = (data or {}).get("resultList") or []
        out = []
        for raw in rows:
            song = bodian_song(raw)
            if song is None:
                continue
            out.append(song)
            if len(out) >= limit:
                break
        return out

    return netease_cached(("bdsearch", keyword, limit), 300, build)


def bodian_chart_meta(size=30, label="波点多榜精选"):
    """把波点各榜的预览曲（每榜 5 首）合并去重成一条「榜单」,供精选栏使用。"""
    size = max(1, min(100, size))

    def build():
        data = bd_json("/api/service/home/bang", {"moduleId": 5})
        bangs = []
        for group in data or []:
            bangs.extend(group.get("bangList") or [])
        rank = {bid: i for i, bid in enumerate(_BODIAN_CHART_ORDER)}
        bangs.sort(key=lambda b: rank.get(int(b.get("id") or 0), len(rank)))
        seen, songs, cover = set(), [], ""
        for bang in bangs:
            if not cover:
                cover = _force_https(str(bang.get("pic") or ""))
            for raw in bang.get("musics") or []:
                song = bodian_song(raw)
                if song is None:
                    continue
                fp = fingerprint_of(song)
                if fp in seen:
                    continue
                seen.add(fp)
                songs.append(song)
                if len(songs) >= size:
                    break
            if len(songs) >= size:
                break
        if not songs:
            return None
        return {"id": "charts", "name": label, "cover": cover,
                "description": "波点热歌/新歌/飙升等榜单的前几首合并去重",
                "trackCount": len(songs), "playCount": 0, "songs": songs}

    return netease_cached(("bdchart", size), 1800, build)


def _bodian_rec_module():
    """可用歌单模块里随机挑一个；只有一个时就是它，多个时避开上一次。"""
    mods = _BODIAN_PLAYLIST_MODULES
    if len(mods) < 2:
        return mods[0]
    global _BODIAN_MOD_LAST
    with _BODIAN_MOD_LOCK:
        choices = [m for m in mods if m != _BODIAN_MOD_LAST] or list(mods)
        mod = random.choice(choices)
        _BODIAN_MOD_LAST = mod
    return mod


def bodian_playlists(limit=8):
    """宝藏歌单库：多模块轮换取真歌单。

    只有 moduleId=2 会回歌单卡片，且它本身按请求个性化（每次 6~9 张不同歌单）。
    因此这里不再把结果缓存 30 分钟，否则连续推荐永远是同一批。
    """
    limit = max(1, min(30, limit))

    def fetch(module_id):
        data = bd_json("/api/service/home/module", {"moduleId": module_id})
        rows = (data or {}).get("songList") or []
        out = []
        for p in rows[:limit]:
            pid = str(p.get("id") or "").strip()
            name = str(p.get("name") or "").strip()
            if not pid or not name:
                continue
            # 歌单库里有外部歌单，曲目接口要按 sourceType 区分（13 是 QQ 来源）
            source = str(p.get("sourceType") or "13")
            ref = "%s|%s" % (pid, source)
            out.append({
                "id": provider_ref("bodian", ref),
                "name": html.unescape(name),
                "cover": _force_https(str(p.get("pic") or "")),
                "trackCount": int(p.get("musicCount") or 0),
                "playCount": int(p.get("playNum") or 0),
                "provider": "bodian", "ref": ref,
            })
        return out

    module_id = _bodian_rec_module()
    out = fetch(module_id)
    if not out and module_id != 2:
        out = fetch(2)
    # module 2 每次可能只回 5~6 张，短了再抽一轮并去重，默认 8 条能凑满。
    seen = {p["id"] for p in out}
    attempts = 0
    while len(out) < min(limit, 8) and attempts < 3:
        attempts += 1
        added = 0
        for p in fetch(2):
            if p["id"] in seen:
                continue
            seen.add(p["id"])
            out.append(p)
            added += 1
            if len(out) >= min(limit, 8):
                break
        if not added:
            break
    return out[:limit]


def bodian_playlist(pid, source="13", limit=200):
    """波点歌单详情：info 给元信息，musicList 按 100 首一页翻到够数。"""
    limit = max(1, min(400, limit))

    def build():
        info = bd_json("/api/service/playlist/info/%s" % pid, {"source": source}) or {}
        songs, seen = [], set()
        page = 1
        while len(songs) < limit:
            data = bd_json("/api/service/playlist/%s/musicList" % pid,
                           {"source": source, "pn": page,
                            "rn": min(100, limit - len(songs) + 20)})
            rows = (data or {}).get("list") or []
            if not rows:
                break
            for raw in rows:
                song = bodian_song(raw)
                if song is None:
                    continue
                fp = fingerprint_of(song)
                if fp in seen:
                    continue
                seen.add(fp)
                songs.append(song)
                if len(songs) >= limit:
                    break
            total = int((data or {}).get("total") or 0)
            if total and page * 100 >= total:
                break
            page += 1
            if page > 8:
                break
        if not songs:
            return None
        cover = bodian_cover(info.get("pic"))
        if not cover:
            for song in songs:
                cover = str(getattr(song, "cover_url", "") or "")
                if cover:
                    break
        return {"id": str(pid), "name": html.unescape(str(info.get("name") or "")).strip() or "波点歌单",
                "cover": cover,
                "description": _plain_text(info.get("description")),
                "trackCount": int(info.get("musicCount") or len(songs)),
                "playCount": int(info.get("playNum") or 0), "songs": songs}

    return netease_cached(("bdplist", str(pid), str(source), limit), 1800, build)


def bodian_lyric(rid):
    """波点歌词：m 站 songinfoandlrc，返回 [{lineLyric,time}]，自己拼成 LRC。"""
    try:
        url = "https://m.kuwo.cn/newh5/singles/songinfoandlrc?" + urllib.parse.urlencode(
            {"musicId": str(rid)})
        req = urllib.request.Request(url, headers={
            "User-Agent": _BODIAN_MOBI_UA,
            "Referer": "https://m.kuwo.cn/yinyue/%s" % rid,
            "Accept": "application/json",
        })
        with urllib.request.urlopen(req, timeout=BODIAN_TIMEOUT) as resp:
            data = (json.loads(resp.read().decode("utf-8", "replace")) or {}).get("data") or {}
        lines = []
        for row in data.get("lrclist") or []:
            text = str(row.get("lineLyric") or "").strip()
            try:
                at = max(0.0, float(row.get("time") or 0))
            except (TypeError, ValueError):
                at = 0.0
            minutes, seconds = divmod(at, 60)
            lines.append("[%02d:%05.2f]%s" % (int(minutes), seconds, text))
        return "\n".join(lines)
    except Exception as exc:
        log("取波点歌词 %s 失败: %s" % (rid, exc))
        return ""


def bodian_audio_url(rid, br="320kmp3"):
    """曲目直链：先要 320k mp3，拿不到 mp3 再退 128k，返回 (https 地址, 格式)。"""
    def fetch(bitrate):
        query = {"f": "web", "user": str(random.randint(1000000, 9999999)),
                 "source": _BODIAN_PLAY_SOURCE, "type": "convert_url_with_sign",
                 "br": bitrate, "rid": str(rid)}
        url = _BODIAN_MOBI + "?" + urllib.parse.urlencode(query)
        req = urllib.request.Request(url, headers={"User-Agent": "Dart/2.19 (dart:io)",
                                                   "plat": "ar", "channel": "aliopen"})
        with urllib.request.urlopen(req, timeout=BODIAN_TIMEOUT) as resp:
            return (json.loads(resp.read().decode("utf-8", "replace")) or {}).get("data") or {}

    data = fetch(br)
    fmt = str(data.get("format") or "").lower()
    if not str(data.get("url") or "").startswith("http") or ("." + fmt) not in _MIME:
        data = fetch("128kmp3")
        fmt = str(data.get("format") or "").lower()
    return _force_https(str(data.get("url") or "")), fmt


# 歌单 id 映射：QQ 的 disstid 和网易的短数字 id 都是纯数字，会撞，
# 所以统一用 18 位哈希 id，再查回 (provider, 原始 id)。
_PROVIDERS = {}
_PROVIDERS_LOCK = threading.Lock()
_PROVIDERS_LOADED = False


def _load_providers():
    global _PROVIDERS_LOADED
    if _PROVIDERS_LOADED:
        return
    _PROVIDERS_LOADED = True
    try:
        raw = json.loads((CACHE_DIR / "providers.json").read_text(encoding="utf-8"))
    except Exception:
        return
    if isinstance(raw, dict):
        _PROVIDERS.update({str(k): v for k, v in raw.items() if isinstance(v, list)})


def provider_ref(provider, ref):
    _load_providers()
    pid = numeric_id("%s|%s" % (provider, ref))
    with _PROVIDERS_LOCK:
        if _PROVIDERS.get(pid) != [provider, str(ref)]:
            _PROVIDERS[pid] = [provider, str(ref)]
            try:
                (CACHE_DIR / "providers.json").write_text(
                    json.dumps(_PROVIDERS, ensure_ascii=False), encoding="utf-8")
            except OSError as exc:
                log("保存歌单映射失败: %s" % exc)
    return pid


def provider_lookup(pid):
    _load_providers()
    item = _PROVIDERS.get(str(pid or ""))
    if isinstance(item, list) and len(item) == 2:
        return item[0], item[1]
    return None



def origin_of(handler):
    if PUBLIC_BASE:
        return PUBLIC_BASE
    proto = handler.headers.get("X-Forwarded-Proto", "http").split(",")[0].strip() or "http"
    host = handler.headers.get("Host") or ("%s:%d" % (HOST, PORT))
    return "%s://%s" % (proto, host)


def absolute(origin, path, **params):
    query = urllib.parse.urlencode(params)
    return origin + path + ("?" + query if query else "")


def search_one(client, source, keyword):
    mc = client.music_clients[source]
    # musicdl 的 rich 进度条不受 disable_print 控制，会刷满服务日志；在这里吞掉。
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return mc.search(
            keyword=keyword,
            num_threadings=client.clients_threadings[source],
            request_overrides=client.requests_overrides[source],
            rule=client.search_rules[source],
        )


def parse_playlist_one(client, source, url):
    mc = client.music_clients[source]
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return mc.parseplaylist(url, request_overrides=client.requests_overrides[source])


def collect_first(tasks, timeout, label):
    """多源并行，按完成顺序取第一个非空结果；超时不阻塞后续请求。"""
    found = []
    futures = [(_POOL.submit(fn, *args), label) for fn, args in tasks]
    try:
        for future in as_completed([f for f, _ in futures], timeout=timeout):
            if found:
                future.cancel()
                continue
            try:
                got = future.result() or []
            except Exception as exc:
                log("%s 失败: %s" % (label, exc))
                continue
            if got:
                found = got
                for other, _ in futures:
                    if other is not future:
                        other.cancel()
                break
    except TimeoutError:
        for future, _ in futures:
            future.cancel()
    return found


_VIRTUAL_CACHE = {}
_VIRTUAL_TTL = 600


def song_key(song):
    """跨平台去重键：歌名 + 第一歌手。同一首周杰伦会被咪咕/酷我系/B 站重复返回。"""
    title = _norm_title(getattr(song, "song_name", ""))
    artist = _norm_title(str(getattr(song, "singers", "") or "").split(",")[0])
    return title, artist


def merge_songs(rows, extra, limit):
    """把 extra 接到 rows 后面，按「歌名 + 第一歌手」去重，最多留 limit 条。"""
    seen = {song_key(song) for song in rows}
    out = list(rows)
    for song in extra or []:
        if len(out) >= limit:
            break
        key = song_key(song)
        if not key[0] or key in seen or junk_song(song):
            continue
        seen.add(key)
        out.append(song)
    return out[:limit]


def relevant_song(song, keyword):
    """补充音源的结果必须和关键词沾边，否则「泰勒」会补出「扎西德勒」这种噪音。"""
    want = _norm_title(keyword)
    if not want:
        return True
    title = _norm_title(getattr(song, "song_name", ""))
    artist = _norm_title(getattr(song, "singers", ""))
    return bool(title) and (want in title or title in want or want in artist)


def rank_results(songs, keyword):
    """精确同名 > 歌名包含关键词 > 其它，同级保持各源返回顺序。"""
    want = _norm_title(keyword)
    if not want:
        return songs

    def weight(song):
        title = _norm_title(getattr(song, "song_name", ""))
        if title == want:
            return 0
        return 1 if want in title or title in want else 2

    return sorted(songs, key=weight)


def search_many(keyword, limit, timeout=None, sources=None, skip=SEARCH_SKIP):
    """多源并行搜索并**合并**结果（旧的 collect_first 是第一个赢，其它源全白跑）。

    边完成边收：命中够数或到 deadline 就取消剩下的请求。所有音乐源都有公开直链，
    所以合并进来的曲目都能直接播放。
    """
    client = music_client()
    timeout = SEARCH_TIMEOUT if timeout is None else max(0.1, float(timeout))
    wanted = sources if sources is not None else SOURCES
    clients = getattr(client, "music_clients", {}) or {}
    picked = [s for s in wanted if s in clients and s not in skip]
    if not picked:
        return []
    # 每个源最多贡献几条，避免手最快的那个源把结果占满（那样又变回单源了）。
    per_source = max(1, min(8, (limit + 4) // 5))
    per_source = max(per_source, -(-limit // len(picked)))
    # 慢源队列也要有上限：它们一跑就是 20 秒，deadline 之后 cancel 也只管得到还没开跑的，
    # 不设闸门的话 8 路并发几轮下来队列会一直涨。拿不到名额就在这一轮里放弃该慢源，
    # 反正它在 4 秒的预算内本来就出不了结果；单源搜索（picked 只有一个）不受限制。
    futures = {}
    for source in picked:
        if source in SLOW_SOURCES:
            bounded = len(picked) > 1
            if bounded and not _SLOW_PERMITS.acquire(blocking=False):
                continue
            future = _SEARCH_SLOW_POOL.submit(search_one, client, source, keyword)
            if bounded:
                future.add_done_callback(lambda _f: _SLOW_PERMITS.release())
        else:
            future = _SEARCH_POOL.submit(search_one, client, source, keyword)
        futures[future] = source
    if not futures:
        return []
    merged, seen = [], set()
    deadline = time.time() + timeout
    try:
        for future in as_completed(list(futures), timeout=timeout):
            # as_completed 的 timeout 只保证「等下一个结果」不超时，只要上游断断续续
            # 有返回就会一直拖着；这里必须自己盯墙钟。
            if time.time() >= deadline or len(merged) >= limit:
                break
            try:
                got = future.result() or []
            except Exception as exc:
                log("搜索 %s 失败: %s" % (futures[future], exc))
                continue
            taken = 0
            for song in got:
                if taken >= per_source or len(merged) >= limit:
                    break
                key = song_key(song)
                if not key[0] or key in seen or junk_song(song):
                    continue
                seen.add(key)
                merged.append(song)
                taken += 1
    except TimeoutError:
        log("多源搜索 %.1fs 只收 %d 首，剩余音源放弃" % (timeout, len(merged)))
    finally:
        for future in futures:
            future.cancel()
    return rank_results(merged, keyword)


def search_songs(keyword, limit, timeout=None):
    return search_many(keyword, limit, timeout=timeout)


# src=all 合并搜索的进程内缓存。键是「规范化关键词 + limit」：前端重复点同一个
# 搜索词（或几个端同时打开）不该每次都重跑 4 秒的多源合并。
_SEARCH_CACHE = collections.OrderedDict()
_SEARCH_BUILD_LOCKS = {}
_SEARCH_LOCK = threading.Lock()


def search_cache_get(key):
    with _SEARCH_LOCK:
        hit = _SEARCH_CACHE.get(key)
        if not hit:
            return None
        if time.time() - hit[0] >= SEARCH_CACHE_TTL:
            _SEARCH_CACHE.pop(key, None)
            return None
        return list(hit[1])


def search_cache_put(key, rows):
    """只缓存非空结果；满了按先进先出淘汰最老的一条。"""
    if not rows:
        return
    with _SEARCH_LOCK:
        _SEARCH_CACHE[key] = (time.time(), list(rows))
        _SEARCH_CACHE.move_to_end(key)
        while len(_SEARCH_CACHE) > SEARCH_CACHE_MAX:
            _SEARCH_CACHE.popitem(last=False)


def _search_build_lock(key):
    """同一关键词的并发请求只让一个去打通上游，其余等它填缓存。"""
    with _SEARCH_LOCK:
        lock = _SEARCH_BUILD_LOCKS.get(key)
        if lock is None:
            if len(_SEARCH_BUILD_LOCKS) > 256:
                _SEARCH_BUILD_LOCKS.clear()
            lock = threading.Lock()
            _SEARCH_BUILD_LOCKS[key] = lock
        return lock


def all_source_search(keyword, limit):
    """src=all：网易 60%、波点最多 80%、剩下给其它 musicdl 音源，结果缓存 60 秒。"""
    cache_key = (str(keyword or "").strip().lower(), int(limit))
    hit = search_cache_get(cache_key)
    if hit is not None:
        return hit
    with _search_build_lock(cache_key):
        hit = search_cache_get(cache_key)
        if hit is not None:
            return hit
        rows = _all_source_search_uncached(keyword, limit)
        search_cache_put(cache_key, rows)
        return rows


def _all_source_search_uncached(keyword, limit):
    started = time.time()
    rows = []
    if NETEASE_ENABLED:
        # 优先走网易公开搜索（秒回）；musicdl 那套搜索会逐个试镜像，
        # 动辄十几秒才返回，只在公开搜索空手时兜底。
        try:
            rows = netease_search_songs(keyword, max(1, limit * 3 // 5))
        except Exception as exc:
            log("网易搜索 %s 失败: %s" % (keyword, exc))
    if BODIAN_ENABLED and len(rows) < limit:
        # 网易结果不够时用波点（酷我曲库）补齐，跨平台能搜到不同的版本
        try:
            extra = bodian_search_songs(keyword, max(1, limit * 4 // 5 - len(rows)))
        except Exception as exc:
            log("波点搜索 %s 失败: %s" % (keyword, exc))
            extra = []
        rows = merge_songs(rows, extra, limit)
    if len(rows) < limit:
        # 咪咕 / B 站 / StreetVoice 等并行搜、合并、去重；只收和关键词相关的结果。
        left = max(1.0, min(EXTRA_TIMEOUT, SEARCH_TIMEOUT - (time.time() - started)))
        extra = search_many(keyword, limit - len(rows), timeout=left)
        rows = merge_songs(rows, [s for s in extra if relevant_song(s, keyword)], limit)
    if not rows:
        rows = search_songs(keyword, limit)
    # 不加全量重排：网易/波点自己的相关度比「歌名完全相等」更准
    # （比如「泰勒」的前排是 Taylor Swift，而不是歌名叫《泰勒》的翻唱）。
    return rows


def source_search_songs(src, keyword, limit=30):
    """musicdl 单源搜索（咪咕/B站/街声/千千）。缓存 10 分钟，来回切 chip 不用重等。"""
    source = SRC_CLIENTS.get(src)
    keyword = str(keyword or "").strip()
    if not source or not keyword:
        return []
    limit = max(1, min(50, limit))

    def build():
        return search_many(keyword, limit, sources=[source], skip=set())

    return netease_cached(("msrc", src, keyword, limit), 600, build)


def virtual_songs(meta, limit=20):
    key = meta["id"]
    hit = _VIRTUAL_CACHE.get(key)
    if hit and time.time() - hit[0] < _VIRTUAL_TTL:
        return hit[1]
    songs = search_songs(meta["keyword"], limit)
    if songs:
        if len(_VIRTUAL_CACHE) > 40:
            _VIRTUAL_CACHE.clear()
        _VIRTUAL_CACHE[key] = (time.time(), songs)
    return songs


_SECTIONS = {"at": 0, "data": None}
_SECTIONS_TTL = 1800
_SECTIONS_PARTIAL_TTL = 90   # 上游偶发超时导致栏数不足时，别把残缺结果锁半小时
_SECTIONS_LOCK = threading.Lock()
_SECTION_MAX = 4          # 固定按 4 栏构建缓存，避免先来一个 limit=3 的请求把缓存锁成 3 栏
_CHART_SEC = {"at": 0, "data": None}
# 首页精选栏优先用区分度高的关键词：同义词（流行/华语）搜出来常常是同一批歌。
_SECTION_ORDER = ["华语热歌", "摇滚现场", "粤语经典", "民谣时光", "轻音乐", "经典老歌",
                  "钢琴纯音", "古风", "电音", "中文说唱", "流行金曲"]


def section_metas():
    metas = virtual_playlists()
    rank = {name: i for i, name in enumerate(_SECTION_ORDER)}
    return sorted(metas, key=lambda m: rank.get(m["name"], len(rank)))


def virtual_sections(limit=4, size=12):
    """兜底精选栏：网易接口不可用时，用关键词搜出来的曲目顶上。"""
    if not VIRTUAL_ENABLED:
        return []

    def fresh():
        hit = _SECTIONS["data"]
        if not hit:
            return None
        ttl = _SECTIONS_TTL if _SECTIONS.get("full") else _SECTIONS_PARTIAL_TTL
        return hit if time.time() - _SECTIONS["at"] < ttl else None

    hit = fresh()
    if hit:
        return hit[:limit]
    # 首次并发多个栏目会同时打上游，用锁挡住重复构建，避免同一批搜索跑两遍。
    with _SECTIONS_LOCK:
        hit = fresh()
        if hit:
            return hit[:limit]
        metas = section_metas()[:_SECTION_MAX]
        if not metas:
            return []
        with ThreadPoolExecutor(max_workers=min(4, len(metas))) as pool:
            futures = [pool.submit(virtual_songs, meta, size) for meta in metas]
            pairs = []
            for meta, future in zip(metas, futures):
                try:
                    songs = future.result()
                except Exception:
                    songs = []
                pairs.append((meta, songs))
        if any(songs for _, songs in pairs):
            _SECTIONS.update({
                "at": time.time(),
                "data": pairs,
                "full": all(songs for _, songs in pairs),
            })
        return pairs


_CHART_SRC = {}


def home_sections(limit=4, size=SECTION_SIZE, src="all"):
    """首页精选栏：[{id,name,cover,trackCount,songs:[...]}]。

    src=all 时按 SECTION_MIX 在网易、QQ、波点之间交替，一眼就能看出不是单源；
    src=netease/qq/bodian 时只给该平台自己的榜单。三个平台都不可用才回退到
    关键词搜索（那种兜底每栏只有十几首）。
    """
    limit = max(1, min(8, int(limit or _SECTION_MAX)))
    src = pick_src(src)
    cache = _CHART_SEC if src == "all" else _CHART_SRC.setdefault(src, {"at": 0, "data": None})
    hit = cache.get("data")
    # size 也必须进缓存判据：先来一个 size=4 的请求，不能把 30 首的栏目锁成 4 首。
    if (hit and cache.get("size") == size
            and time.time() - cache["at"] < cache.get("ttl", _SECTIONS_TTL)):
        return hit[:limit]
    mix = SECTION_MIX if src == "all" else SECTION_SRC_MIX.get(src, [])
    out = []
    want = 0
    for provider, ref, label in mix[:_SECTION_MAX]:
        if provider == "qq" and not QQ_ENABLED:
            continue
        if provider == "bodian" and not BODIAN_ENABLED:
            continue
        if provider == "netease" and not NETEASE_ENABLED:
            continue
        want += 1
        try:
            if provider == "qq":
                meta = qq_chart(int(ref), size, label)
            elif provider == "bodian":
                meta = bodian_chart_meta(size, label)
            else:
                meta = netease_playlist(ref, limit=max(size + 10, 40))
        except Exception as exc:
            log("取精选栏 %s 失败: %s" % (label, exc))
            continue
        if not meta or not meta["songs"]:
            continue
        out.append({
            "id": provider_ref(provider, ref) if provider in ("qq", "bodian") else meta["id"],
            "name": label or meta["name"],
            "cover": meta["cover"],
            "playCount": meta.get("playCount") or 0,
            "trackCount": meta.get("trackCount") or len(meta["songs"]),
            "songs": meta["songs"][:size],
        })
    if out:
        # 有栏目没建起来（上游超时）就只缓存 90 秒，下次请求立刻重试；
        # 全齐才按 30 分钟缓存。
        cache.update({"at": time.time(), "data": out, "size": size,
                      "ttl": _SECTIONS_TTL if len(out) >= want else 90})
        return out[:limit]
    # 指定了单源就不要掉到关键词虚拟歌单：那种兜底和选中的平台无关，
    # 用户切到「QQ」却看到网易搜出来的歌会更困惑。
    if src != "all":
        return []
    pairs = virtual_sections(limit, size)
    return [{"id": meta["id"], "name": meta["name"], "cover": meta.get("cover") or "",
             "playCount": 0, "trackCount": len(songs), "songs": songs}
            for meta, songs in pairs]


def to_track(song, origin):
    sid = register_song(song)
    return {
        "id": sid,
        "name": str(getattr(song, "song_name", "") or "").strip(),
        "artist": str(getattr(song, "singers", "") or "").strip(),
        "pic": absolute(origin, "/cover", id=sid),
    }


def to_playlist(meta, origin):
    cover = meta.get("cover") or meta.get("coverImgUrl") or ""
    if cover.startswith(("http://", "https://")) and not cover.startswith(origin + "/"):
        cover = absolute(origin, "/cover", url=cover)
    return {
        "id": meta["id"],
        "name": meta["name"],
        "coverImgUrl": cover,
        "trackCount": int(meta.get("trackCount") or 0),
        "playCount": int(meta.get("playCount") or 0),
    }


def ensure_cover_url(url):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("封面地址必须是 http(s)")
    if os.getenv("MUSICDL_ALLOW_PRIVATE_COVER") == "1":
        return
    host = parsed.hostname.lower()
    if host in ("localhost", "::1"):
        raise ValueError("不允许访问本机封面地址")
    try:
        literal = ipaddress.ip_address(host)
        if literal.is_private or literal.is_loopback or literal.is_link_local:
            raise ValueError("不允许访问内网封面地址")
    except ValueError as exc:
        if "不允许" in str(exc):
            raise
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except OSError as exc:
        raise ValueError("无法解析封面域名") from exc
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ValueError("不允许访问内网封面地址")


def shelf_cover_svg(text):
    """虚拟歌单封面：按名字生成一张稳定的深色渐变图。"""
    label = (text or "歌单").strip()[:14]
    hue = int(hashlib.sha1(label.encode("utf-8", "replace")).hexdigest()[:6], 16) % 360
    hue2 = (hue + 48) % 360
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 300" width="300" height="300">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="hsl(%d,42%%,30%%)"/>'
        '<stop offset="1" stop-color="hsl(%d,38%%,10%%)"/>'
        '</linearGradient></defs>'
        '<rect width="300" height="300" fill="url(#g)"/>'
        '<circle cx="228" cy="72" r="96" fill="hsl(%d,58%%,58%%)" opacity="0.16"/>'
        '<circle cx="52" cy="236" r="70" fill="hsl(%d,58%%,58%%)" opacity="0.10"/>'
        '<text x="26" y="256" font-family="-apple-system,BlinkMacSystemFont,\'PingFang SC\','
        '\'Noto Sans SC\',sans-serif" font-size="32" font-weight="600" fill="#f6f2ea">%s</text>'
        '</svg>' % (hue, hue2, hue, hue2, html.escape(label))
    )
    return svg.encode("utf-8")


def cached_cover(url):
    ext = Path(urllib.parse.urlparse(url).path).suffix.lower()
    if ext not in _IMAGE_MIME:
        ext = ".jpg"
    path = COVER_DIR / (hashlib.sha1(url.encode("utf-8", "replace")).hexdigest() + ext)
    if path.exists() and path.stat().st_size > 0:
        return path.read_bytes(), _IMAGE_MIME[ext]
    ensure_cover_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        data = resp.read(5 * 1024 * 1024)
    path.write_bytes(data)
    schedule_trim()
    return data, _IMAGE_MIME[ext]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不让 urllib 自动跟随 302：网易的 Location 是 http，需要先改成 https。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIRECT = urllib.request.build_opener(_NoRedirect)


def _force_https(url):
    parts = urllib.parse.urlparse(url)
    host = parts.hostname or ""
    if parts.scheme == "http" and (host.endswith("music.126.net")
                                   or host.endswith("qpic.y.qq.com")
                                   or host.endswith("kuwo.cn")):
        return urllib.parse.urlunparse(parts._replace(scheme="https"))
    return url


def resolve_audio_url(url, timeout=None):
    """把网易 outer 地址换成最终 CDN 地址，并强制 https。

    outer 接口 302 到 http://m701.music.126.net/...，这个明文地址实测直接 403；
    同一路径换成 https 就正常返回 audio/mpeg。其它源原样返回。
    """
    if not isinstance(url, str) or not url.startswith("http"):
        return url
    url = _force_https(url)
    if "music.163.com/song/media/outer/" not in url:
        return url
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": NETEASE_API + "/"})
    try:
        with _NO_REDIRECT.open(req, timeout=timeout or CONNECT_TIMEOUT) as resp:
            return _force_https(resp.geturl())
    except urllib.error.HTTPError as exc:
        location = (exc.headers or {}).get("Location") if exc.headers else None
        return _force_https(location) if location else url
    except Exception:
        return url


def save_url_to(url, path):
    """直连下载到本地；内容不是音频就当失败（网易对会员曲会回 404 页面）。"""
    if not isinstance(url, str) or not url.startswith("http"):
        return False
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": NETEASE_API + "/"})
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            mime = str(resp.headers.get("Content-Type") or "")
            if resp.status >= 400 or not mime.startswith("audio"):
                log("直连地址不是音频: %s %s" % (resp.status, mime))
                return False
            with open(path, "wb") as fp:
                shutil.copyfileobj(resp, fp, 128 * 1024)
    except Exception as exc:
        log("直连下载失败 %s: %s" % (Path(path).name, exc))
        return False
    return path.exists() and path.stat().st_size > 0


def migu_cover_song(client, song):
    """真歌单里总有些歌没有公开播放地址（会员曲），用咪咕同名搜索兜底。"""
    if "MiguMusicClient" not in getattr(client, "music_sources", []):
        return None
    name = str(getattr(song, "song_name", "") or "").strip()
    if not name:
        return None
    artist = str(getattr(song, "singers", "") or "").split(",")[0].strip()
    found = collect_first([(search_one, (client, "MiguMusicClient", (name + " " + artist).strip()))],
                          SEARCH_TIMEOUT, "咪咕兜底")
    if not found:
        return None
    exact = [c for c in found if str(getattr(c, "song_name", "") or "").strip() == name]
    return (exact or found)[0]


def download_one(client, song, sid):
    if getattr(song, "source", "") == BODIAN_DIRECT and not getattr(song, "download_url", ""):
        # 波点曲目列表里不带直链：播放时才换签名地址（地址有时效，不能提前缓存）
        try:
            url, fmt = bodian_audio_url(getattr(song, "identifier", ""))
        except Exception as exc:
            log("解析波点直链 %s 失败: %s" % (sid, exc))
            url, fmt = "", ""
        if url:
            song.download_url = url
            if ("." + fmt) in _MIME:
                song.ext = fmt
    ext = (str(getattr(song, "ext", "") or "mp3")).lstrip(".").lower() or "mp3"
    if ext not in _MIME:
        ext = "mp3"
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", str(getattr(song, "song_name", "") or "track"))[:100]
    path = AUDIO_DIR / ("%s-%s.%s" % (safe, sid, ext))
    remember_active(path, True)
    try:
        return _download_into(client, song, sid, path)
    finally:
        remember_active(path, False)


def _download_into(client, song, sid, path):
    song.work_dir = str(path.parent)
    song._save_path = str(path)
    mc = client.music_clients.get(getattr(song, "source", ""))
    if not mc:
        # 真歌单曲目没有 musicdl 客户端：先抓直链（QQ 曲目没有直链，直接跳过），
        # 再跨源找回同曲，最后才用咪咕同名曲兜底。
        if not save_url_to(resolve_audio_url(getattr(song, "download_url", "")), path):
            alt = cross_match(song) if getattr(song, "source", "") == QQ_DIRECT else None
            if alt is not None and save_url_to(resolve_audio_url(alt.download_url), path):
                pass
            else:
                alt = migu_cover_song(client, song)
                if alt is None:
                    return ""
                alt.work_dir, alt._save_path = str(path.parent), str(path)
                song = alt
                mc = client.music_clients.get(alt.source)
    if mc is not None:
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                mc.download(
                    [song],
                    num_threadings=1,
                    request_overrides=client.requests_overrides.get(song.source, {}),
                    auto_supplement_song=False,
                )
        except Exception as exc:
            log("下载 %s 失败: %s" % (sid, exc))
    if path.exists() and path.stat().st_size > 0:
        STORE.set_path(sid, str(path))
        schedule_trim()
        return str(path)
    return ""


def lock_for(sid):
    with _DOWNLOAD_LOCKS_GUARD:
        lock = _DOWNLOAD_LOCKS.get(sid)
        if lock is None:
            lock = threading.Lock()
            _DOWNLOAD_LOCKS[sid] = lock
        return lock


def _usable_file(path):
    return bool(path) and os.path.exists(path) and os.path.getsize(path) > 0


def _download(song, sid):
    """在下载线程里再取客户端：首次构造 musicdl 要 3–4 秒，
    这笔钱不能由「播放请求」这条线程付，否则那首歌唱之前先卡 4 秒。"""
    return download_one(music_client(), song, sid)


def ensure_audio(sid, song, wait=None):
    """取本地播放文件。

    wait 秒内拿不到就先返回空串，**下载继续在后台跑**：整曲下载实测 8–25 秒，
    播放器等不起，先 404 让它跳下一首，下一轮播放直接命中本地文件。

    同一首已经在下载时不再排队等（之前锁是按 sid 持有的，排队会把
    播放器的 3 次重试全堵成一条 25 秒的长请求）。
    """
    local = STORE.get(sid)[1]
    if _usable_file(local):
        return local
    with _WARMING_LOCK:
        if sid in _WARMING:
            return ""
        # 后台兜底下载要跑 musicdl 全源搜索（十几秒、很吃 CPU）。
        # 一屏几十首全放不了时，如果每首都在后台起一个，适配器会被自己的
        # 搜索打满，连「这首有没有直链」这种毫秒级接口都排不上队。
        if len(_WARMING) >= WARM_MAX:
            return ""
        _WARMING.add(sid)
    try:
        future = _POOL.submit(_download, song, sid)
    except Exception as exc:
        with _WARMING_LOCK:
            _WARMING.discard(sid)
        log("取播放文件 %s 提交失败: %s" % (sid, exc))
        return ""

    def _done(_f, _sid=sid):
        with _WARMING_LOCK:
            _WARMING.discard(_sid)

    future.add_done_callback(_done)
    try:
        return future.result(timeout=DOWNLOAD_TIMEOUT if wait is None else max(0.1, wait))
    except FutureTimeoutError:
        return ""
    except Exception as exc:
        log("取播放文件 %s 失败: %s" % (sid, exc))
        return ""


# 直链探测结果：sid -> (过期时间, 地址)；空串也缓存，别每次播放都去撞墙。
_STREAM_HINTS = {}
_STREAM_HINTS_LOCK = threading.Lock()
# 正在后台预热的 sid，避免一次连播把同一首歌提交几十遍。
_WARMING = set()
_WARMING_LOCK = threading.Lock()


def _public_audio_url(song):
    """能匿名 200/206 播的直链就直接给客户端；要 Referer/Cookie 的返回空串。

    只读 2 字节做探测：探测本身要是比下载还慢就没意义了。
    """
    if getattr(song, "episodes", None):
        return ""
    if str(getattr(song, "protocol", "HTTP") or "HTTP").upper() != "HTTP":
        return ""
    url = str(getattr(song, "download_url", "") or "")
    if not url.startswith("http") and getattr(song, "source", "") == BODIAN_DIRECT:
        # 波点曲目列表不带直链，播放时才换签名地址（地址有时效，不能提前缓存）
        try:
            url, _ = bodian_audio_url(str(getattr(song, "identifier", "") or ""))
        except Exception as exc:
            log("解析波点直链 %s 失败: %s" % (getattr(song, "identifier", ""), exc))
            url = ""
    if not url.startswith("http"):
        return ""
    url = _force_https(url)
    if "music.163.com/song/media/outer/" in url:
        # 这一步只是拿 302 的 Location：探不通就说明这首放不了，
        # 用探测自己的时限，别按回源下载的 4 秒拖。
        url = resolve_audio_url(url, timeout=STREAM_PROBE_TIMEOUT)
    if not url.startswith("http"):
        return ""
    # m3u8 是播放列表，浏览器 <audio> 播不了，交给本地下载（musicdl 会 remux 成 mp3）。
    if urllib.parse.urlparse(url).path.lower().endswith((".m3u8", ".m3u")):
        return ""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-1"})
    try:
        with urllib.request.urlopen(req, timeout=STREAM_PROBE_TIMEOUT) as resp:
            mime = str(resp.headers.get("Content-Type") or "").lower()
            ok = resp.status in (200, 206) and (mime.startswith("audio")
                                                or mime.startswith("application/octet-stream"))
            if ok:
                resp.read(2)
                return url
    except Exception:
        pass
    return ""


def stream_hint(sid, song):
    now = time.time()
    with _STREAM_HINTS_LOCK:
        hit = _STREAM_HINTS.get(sid)
        if hit and hit[0] > now:
            return hit[1]
    url = _public_audio_url(song)
    with _STREAM_HINTS_LOCK:
        if len(_STREAM_HINTS) > 400:
            _STREAM_HINTS.clear()
        _STREAM_HINTS[sid] = (now + (STREAM_HINT_TTL if url else 60), url)
    return url


# 网易/QQ 会员曲的替换结果：sid -> (过期时间, 波点同曲)；找不到也缓存 60 秒，
# 免得同一首放不了时每次播放都再搜一遍。
_ALT_SONGS = {}
_ALT_LOCK = threading.Lock()
ALT_TTL = 1800


def alternate_song(sid, song):
    """网易/QQ 曲目拿不到公开直链时，用「歌名 + 歌手」在波点找同曲。

    实测网易会员曲的 outer 直链会 302 到 music.163.com/404 的一个网页：
    探测、转发、整曲下载都只会读回 HTML。而波点（酷我曲库）是公开接口，
    一次同名搜索 0.3–1 秒，返回的直链能匿名 206，基本都能命中。

    只对 NETEASE_DIRECT / QQ_DIRECT 生效，其它源有直链就照旧走自己的路。
    """
    if not BODIAN_ENABLED:
        return None
    if str(getattr(song, "source", "") or "") not in (NETEASE_DIRECT, QQ_DIRECT):
        return None
    with _ALT_LOCK:
        hit = _ALT_SONGS.get(sid)
        if hit and hit[0] > time.time():
            return hit[1]
    name = str(getattr(song, "song_name", "") or "").strip()
    artist = str(getattr(song, "singers", "") or "").split(",")[0].strip()
    alt = None
    if name:
        try:
            found = bodian_search_songs((name + " " + artist).strip(), 8)
        except Exception as exc:
            log("波点同曲搜索 %s 失败: %s" % (name, exc))
            found = []
        # 同名不同歌的太多了（伴奏、DJ 版、翻唱），歌手也得对得上再算
        same = [c for c in found
                if not artist or artist in str(getattr(c, "singers", "") or "")]
        exact = [c for c in same
                 if str(getattr(c, "song_name", "") or "").strip() == name]
        alt = (exact or same or [None])[0]
    with _ALT_LOCK:
        if len(_ALT_SONGS) > 300:
            _ALT_SONGS.clear()
        _ALT_SONGS[sid] = (time.time() + (ALT_TTL if alt else 60), alt)
    return alt


def warm_audio(sid, song):
    """302 之后在后台把整曲落到本地，下次播放走本地文件（带 Range）。"""
    with _WARMING_LOCK:
        if sid in _WARMING:
            return
        if len(_WARMING) >= WARM_MAX:   # 连着播几十首时别把预热队列堆成山
            return
        _WARMING.add(sid)

    def run():
        try:
            with lock_for(sid):
                local = STORE.get(sid)[1]
                if local and os.path.exists(local) and os.path.getsize(local) > 0:
                    return
                download_one(music_client(), song, sid)
        except Exception as exc:
            log("后台缓存 %s 失败: %s" % (sid, exc))
        finally:
            with _WARMING_LOCK:
                _WARMING.discard(sid)

    try:
        _WARM_POOL.submit(run)
    except Exception as exc:
        with _WARMING_LOCK:
            _WARMING.discard(sid)
        log("后台缓存 %s 提交失败: %s" % (sid, exc))


# 下载中的文件登记在这里，清理缓存时绝不删。
_ACTIVE_FILES = set()
_ACTIVE_LOCK = threading.Lock()
_TRIM_AT = 0.0
_TRIM_LOCK = threading.Lock()


def remember_active(path, active):
    with _ACTIVE_LOCK:
        if active:
            _ACTIVE_FILES.add(str(path))
        else:
            _ACTIVE_FILES.discard(str(path))


def _locked_sids():
    with _DOWNLOAD_LOCKS_GUARD:
        return {sid for sid, lock in _DOWNLOAD_LOCKS.items() if lock.locked()}


def trim_cache(directory, limit_mb, label=""):
    """按容量上限做 LRU：先删最久没动过的，最近 10 分钟改过的和正在下载的都跳过。"""
    if limit_mb <= 0:
        return 0
    limit = limit_mb * 1024 * 1024
    entries, total = [], 0
    try:
        for path in Path(directory).rglob("*"):
            try:
                if not path.is_file():
                    continue
                st = path.stat()
            except OSError:
                continue
            entries.append((st.st_mtime, st.st_size, path))
            total += st.st_size
    except OSError:
        return 0
    if total <= limit:
        return 0
    cutoff = time.time() - CACHE_MIN_AGE
    locked_sids = _locked_sids()
    with _ACTIVE_LOCK:
        active_files = set(_ACTIVE_FILES)
    entries.sort()
    removed, freed = 0, 0
    for mtime, size, path in entries:
        if total <= limit:
            break
        if mtime > cutoff or str(path) in active_files:
            continue
        # 文件名是「歌名-sid.ext」，sid 还有下载锁就说明有请求正在写它
        stem = path.stem
        if locked_sids and stem.rsplit("-", 1)[-1] in locked_sids:
            continue
        try:
            path.unlink()
        except OSError:
            continue
        total -= size
        freed += size
        removed += 1
    if removed:
        log("缓存清理 %s: 删 %d 个文件 / %.0fMB，剩余 %.0fMB（上限 %dMB）"
            % (label or directory, removed, freed / 1048576, total / 1048576, limit_mb))
    return removed


def trim_caches(force=False):
    global _TRIM_AT
    with _TRIM_LOCK:
        now = time.time()
        if not force and now - _TRIM_AT < TRIM_INTERVAL:
            return
        _TRIM_AT = now
    trim_cache(AUDIO_DIR, AUDIO_CACHE_MB, "audio")
    trim_cache(COVER_DIR, COVER_CACHE_MB, "covers")


def schedule_trim():
    """下载/写封面之后异步跑一次，别让目录扫描拖慢请求本身。"""
    try:
        _MAINT_POOL.submit(trim_caches)
    except Exception:
        pass


def parse_range(value, size):
    """返回 (start, end)；越界返回 None；格式错误抛 ValueError。"""
    if not value or not str(value).startswith("bytes=") or size <= 0:
        return None
    spec = str(value)[6:]
    if "," in spec:
        raise ValueError("不支持多段 Range")
    start_s, _, end_s = spec.partition("-")
    try:
        if start_s == "":
            suffix = int(end_s)
            if suffix <= 0:
                raise ValueError
            start = max(0, size - suffix)
            end = size - 1
        else:
            start = int(start_s)
            end = int(end_s) if end_s else size - 1
    except ValueError as exc:
        raise ValueError("非法 Range") from exc
    if start < 0 or end < start or start >= size:
        raise ValueError("Range 越界")
    return start, min(end, size - 1)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "musicdl-adapter/1.0"

    def log_message(self, fmt, *args):
        log("%s - %s" % (self.address_string(), fmt % args))

    def _head(self):
        return getattr(self, "_head_only", False)

    def do_HEAD(self):
        # 同一个 keep-alive 连接可能继续发 GET，标志用完后必须清掉。
        self._head_only = True
        try:
            self.do_GET()
        finally:
            self._head_only = False

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Range, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _write(self, data):
        """写 body；客户端拖进度条时会直接断开，别把 BrokenPipe 抛到 handler 外面。"""
        if self._head():
            return
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self._write(body)

    def _text(self, text, status=200):
        body = (text or "").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self._write(body)

    def _redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()

    def _bytes(self, data, mime, cache=True):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self._cors()
        self.end_headers()
        self._write(data)

    def _file(self, path, mime, size=None):
        size = os.path.getsize(path) if size is None else size
        start, end = 0, size - 1
        status = 200
        if size <= 0:
            self.send_response(416)
            self.send_header("Content-Range", "bytes */0")
            self.send_header("Content-Length", "0")
            self._cors()
            self.end_headers()
            return
        try:
            rng = parse_range(self.headers.get("Range"), size)
        except ValueError:
            self.send_response(416)
            self.send_header("Content-Range", "bytes */%d" % size)
            self.send_header("Content-Length", "0")
            self._cors()
            self.end_headers()
            return
        if rng:
            start, end = rng
            status = 206
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self._cors()
        self.end_headers()
        if self._head():
            return
        try:
            with open(path, "rb") as fp:
                fp.seek(start)
                remaining = end - start + 1
                while remaining > 0:
                    chunk = fp.read(min(64 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            # 拖动进度条 / 切歌时客户端随时会断开，这是正常现象，不要打 traceback。
            self.close_connection = True

    def _proxy_audio(self, song):
        url = resolve_audio_url(getattr(song, "download_url", ""))
        if not isinstance(url, str) or not url.startswith("http"):
            self._json({"error": "该曲目没有可用的音频地址"}, 404)
            return
        headers = {"User-Agent": UA}
        headers.update(dict(getattr(song, "default_download_headers", None) or {}))
        cookies = getattr(song, "default_download_cookies", None) or {}
        if cookies:
            headers["Cookie"] = "; ".join("%s=%s" % (k, v) for k, v in cookies.items() if v is not None)
        rng = self.headers.get("Range")
        if rng:
            headers["Range"] = rng
        req = urllib.request.Request(url, headers=headers)
        try:
            resp = urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT)
        except urllib.error.HTTPError as exc:
            resp = exc
        except Exception as exc:
            self._json({"error": "上游音频不可达: %s" % exc}, 502)
            return
        with resp:
            status = getattr(resp, "code", 200)
            # 先读一小段判内容：网易对会员曲会回 200 + 一个网页，
            # 原样转发出去播放器会把 HTML 当音频解析，表现为「卡住不出声」。
            head = b""
            try:
                head = resp.read(65536)
            except Exception:
                pass
            magic = sniff_bytes(head)
            mime = magic or str(resp.headers.get("Content-Type") or "")
            if status >= 400 or not mime.lower().startswith("audio"):
                log("直连地址不是音频: %s %s" % (status, resp.headers.get("Content-Type") or "-"))
                self._json({"error": "上游没有可用音源"}, 404)
                return
            total = resp.headers.get("Content-Length")
            self.send_response(status)
            self.send_header("Content-Type", mime)
            if total:
                # 开头这段先读出来判类型了，发送时补在最前面，总长度不变
                self.send_header("Content-Length", total)
            for key in ("Content-Range", "Accept-Ranges", "ETag", "Last-Modified"):
                value = resp.headers.get(key)
                if value:
                    self.send_header(key, value)
            self._cors()
            self.end_headers()
            if not self._head():
                try:
                    if head:
                        self.wfile.write(head)
                    shutil.copyfileobj(resp, self.wfile, 64 * 1024)
                except (BrokenPipeError, ConnectionResetError):
                    pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query, keep_blank_values=True).items()}
        origin = origin_of(self)
        try:
            if path == "/health":
                self._json({"ok": True, "sources": SOURCES, "songs": STORE.count()})
            elif path.endswith("/netease/playlist/recommend"):
                limit = max(1, min(30, int(query.get("limit") or 14)))
                src = pick_src(query.get("src"))
                rows = []
                if src in ("all", "netease") and NETEASE_ENABLED:
                    try:
                        rows = netease_recommend(limit)
                    except Exception as exc:
                        log("取网易推荐歌单失败: %s" % exc)
                if src == "qq":
                    if QQ_ENABLED:
                        try:
                            rows = qq_playlists(limit)
                        except Exception as exc:
                            log("取 QQ 推荐歌单失败: %s" % exc)
                elif src == "bodian":
                    if BODIAN_ENABLED:
                        try:
                            rows = bodian_playlists(limit)
                        except Exception as exc:
                            log("取波点推荐歌单失败: %s" % exc)
                elif src == "all":
                    buckets = [rows]
                    if QQ_ENABLED:
                        try:
                            buckets.append(qq_playlists(limit))
                        except Exception as exc:
                            log("取 QQ 推荐歌单失败: %s" % exc)
                    if BODIAN_ENABLED:
                        try:
                            buckets.append(bodian_playlists(limit))
                        except Exception as exc:
                            log("取波点推荐歌单失败: %s" % exc)
                    # 交替合并：网易一张、QQ 一张、波点一张，前端一眼就能看出不是单源
                    merged, seen = [], set()
                    for i in range(max(len(b) for b in buckets)):
                        for bucket in buckets:
                            if i < len(bucket) and bucket[i]["id"] not in seen:
                                seen.add(bucket[i]["id"])
                                merged.append(bucket[i])
                    rows = merged
                # 三个平台的公开接口都不可用时才回退：自建歌单 + 关键词虚拟歌单。
                # 只做搜索的来源（咪咕/B站/街声/千千）不参与发现，直接回空，
                # 否则切过去会看到与所选平台无关的歌单。
                if not rows and src == "all":
                    rows = all_playlists(origin)
                self._json([to_playlist(p, origin) for p in rows[:limit]])
            elif path == "/getPlaylistCategory":
                src = pick_src(query.get("src"))
                if src == "qq":
                    groups = qq_category_tree() if QQ_ENABLED else []
                    if groups:
                        self._json([{"category": groups}])
                        return
                elif src == "bodian":
                    if BODIAN_ENABLED:
                        self._json([{"category": [{"name": "波点", "sub": [
                            {"name": "宝藏歌单", "id": "charts"}]}]}])
                        return
                elif src in ("netease", "all") and NETEASE_ENABLED:
                    # 分类树直接给网易的分类名，点进去拿到的是真歌单（有封面、有曲目数）
                    self._json([{"category": [
                        {"name": group, "sub": [{"name": name, "id": name} for name in names]}
                        for group, names in NETEASE_CATS
                    ]}])
                    return
                groups = []
                if src not in ("all", "netease"):
                    # 只做搜索的来源没有分类树；回空，别把自建歌单伪装成它的分类
                    self._json([])
                    return
                for meta in all_playlists(origin):
                    name = meta["category"]
                    group = next((g for g in groups if g["name"] == name), None)
                    if group is None:
                        group = {"name": name, "sub": []}
                        groups.append(group)
                    group["sub"].append({"name": meta["name"], "id": meta["id"]})
                self._json([{"category": groups or [{"name": "我的歌单", "sub": []}]}])
            elif path.endswith("/netease/playlist/category"):
                cat = (query.get("type") or "").strip()
                limit = max(1, min(60, int(query.get("limit") or 24)))
                try:
                    offset = max(0, int(query.get("offset") or 0))
                except ValueError:
                    offset = 0
                src = pick_src(query.get("src"))
                if src == "qq":
                    rows = []
                    if QQ_ENABLED and cat:
                        try:
                            cid = int(cat)
                        except ValueError:
                            cid = 10000000
                        try:
                            rows = qq_playlist_page(cid, offset, limit).get("items") or []
                        except Exception as exc:
                            log("取 QQ 分类歌单 %s 失败: %s" % (cat, exc))
                    self._json([to_playlist(p, origin) for p in rows[:limit]])
                    return
                if src == "bodian":
                    rows = []
                    if BODIAN_ENABLED:
                        try:
                            rows = bodian_playlists(limit)
                        except Exception as exc:
                            log("取波点分类歌单失败: %s" % exc)
                    # 波点只有「宝藏歌单」一库，不分页
                    self._json([to_playlist(p, origin)
                                for p in ([] if offset else rows[:limit])])
                    return
                rows = []
                if src in ("all", "netease") and NETEASE_ENABLED and cat:
                    try:
                        rows = netease_category(cat, limit, offset)
                    except Exception as exc:
                        log("取分类歌单 %s 失败: %s" % (cat, exc))
                if rows:
                    self._json([to_playlist(p, origin) for p in rows[:limit]])
                    return
                if src not in ("all", "netease"):
                    # 只做搜索的来源没有分类歌单，不能把自建歌单当成它的分类返回
                    self._json([])
                    return
                if offset:
                    # 自建/虚拟歌单一次性给全，没有第二页
                    self._json([])
                    return
                rows = all_playlists(origin)
                if cat:
                    # Web 前端会把分类树里每个子分类的 id 传回来；id 可能是歌单 id，
                    # 也可能是分组名（华语/流行…），两种都认。
                    by_id = [p for p in rows if p["id"] == cat]
                    if by_id:
                        group = by_id[0]["category"]
                        rows = by_id + [p for p in rows
                                        if p["category"] == group and p["id"] != cat]
                    else:
                        rows = [p for p in rows if p["category"] == cat]
                self._json([to_playlist(p, origin) for p in rows[:limit]])
            elif path.endswith("/netease/home/sections"):
                limit = max(1, min(8, int(query.get("limit") or 4)))
                size = max(1, min(60, int(query.get("size") or SECTION_SIZE)))
                src = pick_src(query.get("src"))
                out = []
                used = set()
                for sec in home_sections(limit, size, src):
                    tracks = []
                    for song in (sec.get("songs") or []):
                        fp = fingerprint_of(song)
                        title = str(getattr(song, "song_name", "") or "").strip()
                        if not title or fp in used or junk_song(song):
                            continue
                        used.add(fp)
                        tracks.append(to_track(song, origin))
                    if not tracks:
                        continue
                    cover = sec.get("cover") or ""
                    out.append({
                        "id": sec["id"],
                        "name": sec["name"],
                        "cover": (absolute(origin, "/cover", url=cover) if cover.startswith("http")
                                  else absolute(origin, "/cover", text=sec["name"])),
                        "trackCount": int(sec.get("trackCount") or len(tracks)),
                        "tracks": tracks[:size],
                    })
                self._json(out)
            elif path.endswith("/netease/search/song"):
                kw = (query.get("keywords") or "").strip()
                if not kw:
                    self._json([])
                    return
                limit = max(1, min(50, int(query.get("limit") or 40)))
                src = pick_src(query.get("src"))
                if src != "all":
                    # 指定单源就只查这一家，不做配额/合并——切换数据源的意义就是
                    # 让用户看到「只用这个平台」的结果。
                    rows = []
                    try:
                        if src == "netease" and NETEASE_ENABLED:
                            rows = netease_search_songs(kw, limit)
                        elif src == "bodian" and BODIAN_ENABLED:
                            rows = bodian_search_songs(kw, limit)
                        elif src == "qq" and QQ_ENABLED:
                            rows = qq_search_songs(kw, limit)
                        elif src in SRC_CLIENTS:
                            # 咪咕/B站/街声/千千：走 musicdl 该客户端，只搜这一家。
                            rows = source_search_songs(src, kw, limit)
                    except Exception as exc:
                        log("%s 搜索 %s 失败: %s" % (src, kw, exc))
                        rows = []
                    self._json([to_track(song, origin) for song in rows[:limit]])
                    return
                # all：配额与多源合并都在 all_source_search 里，带 60 秒进程内缓存。
                rows = all_source_search(kw, limit)
                self._json([to_track(song, origin) for song in rows])
            elif path == "/meting":
                self._meting(query, origin)
            elif path == "/lyric":
                sid = query.get("id") or ""
                song, _ = STORE.get(sid)
                self._json({"lrc": {"lyric": song_lyric(song)}})
            elif path == "/stream":
                self._stream(query)
            elif path == "/cover":
                self._cover(query)
            else:
                self._json({"error": "not found"}, 404)
        except RuntimeError as exc:
            self._json({"error": str(exc)}, 503)
        except (BrokenPipeError, ConnectionResetError):
            # 客户端提前挂断（拖进度条、切歌）不是错误，静默关连接即可。
            self.close_connection = True
        except Exception as exc:
            log("处理 %s 失败: %s" % (self.path, exc))
            self._json({"error": str(exc)}, 500)

    def _meting(self, query, origin):
        kind = (query.get("type") or "").strip()
        sid = (query.get("id") or "").strip()
        if kind == "playlist":
            # 18 位哈希 id 先查 provider 映射（QQ 歌单在这里）；
            # 网易真歌单是短数字（3778678），不会和哈希撞。
            real = None
            mapped = provider_lookup(sid)
            if mapped:
                provider, ref = mapped
                try:
                    if provider == "qq" and QQ_ENABLED:
                        real = qq_playlist(ref, limit=400)
                    elif provider == "bodian" and BODIAN_ENABLED:
                        if ref == "charts":
                            real = bodian_chart_meta(100, "波点多榜精选")
                        else:
                            pid, _, source = ref.partition("|")
                            real = bodian_playlist(pid, source or "13", limit=400)
                    elif provider == "netease" and NETEASE_ENABLED:
                        real = netease_playlist(ref, limit=400)
                except Exception as exc:
                    log("解析 %s 歌单 %s 失败: %s" % (provider, ref, exc))
            elif NETEASE_ENABLED and sid.isdigit() and len(sid) <= 12:
                try:
                    real = netease_playlist(sid, limit=400)
                except Exception as exc:
                    log("解析网易歌单 %s 失败: %s" % (sid, exc))
            if real:
                seen, tracks = set(), []
                for song in real["songs"]:
                    fp = fingerprint_of(song)
                    if fp in seen or junk_song(song):
                        continue
                    seen.add(fp)
                    tracks.append(to_track(song, origin))
                cover = real["cover"]
                if cover.startswith("http"):
                    cover = absolute(origin, "/cover", url=cover)
                self._json({
                    "name": real["name"],
                    "coverImgUrl": cover,
                    "description": real["description"],
                    "trackCount": real["trackCount"] or len(tracks),
                    "tracks": tracks[:400],
                })
                return
            meta = next((p for p in all_playlists(origin) if p["id"] == sid), None)
            if not meta:
                self._json({"name": "", "coverImgUrl": "", "description": "", "trackCount": 0, "tracks": []})
                return
            if meta.get("keyword"):
                found = virtual_songs(meta, limit=20)
            else:
                client = music_client()
                tasks = [(parse_playlist_one, (client, s, meta["url"])) for s in client.music_sources]
                found = collect_first(tasks, PLAYLIST_TIMEOUT, "歌单解析")
            seen, tracks = set(), []
            for song in found:
                fp = fingerprint_of(song)
                if fp in seen or not str(getattr(song, "song_name", "") or "").strip() or junk_song(song):
                    continue
                seen.add(fp)
                tracks.append(to_track(song, origin))
            cover = meta.get("cover") or ""
            if cover.startswith(("http://", "https://")) and not cover.startswith(origin + "/"):
                cover = absolute(origin, "/cover", url=cover)
            self._json({
                "name": meta["name"],
                "coverImgUrl": cover,
                "description": meta["description"],
                "trackCount": len(tracks),
                "tracks": tracks[:400],
            })
        elif kind == "url":
            song, _ = STORE.get(sid)
            if not song:
                self._json({"error": "未知歌曲 id"}, 404)
                return
            self._redirect(absolute(origin, "/stream", id=sid))
        elif kind == "lrc":
            song, _ = STORE.get(sid)
            self._text(song_lyric(song))
        elif kind == "song":
            song, _ = STORE.get(sid)
            if not song:
                self._json({}, 404)
                return
            self._json(to_track(song, origin))
        elif kind == "pic":
            song, _ = STORE.get(sid)
            cover = str(getattr(song, "cover_url", "") or "") if song else ""
            if not cover:
                self._json({"error": "无封面"}, 404)
                return
            self._redirect(absolute(origin, "/cover", url=cover))
        else:
            self._json({"error": "不支持的 type"}, 400)

    def _stream(self, query):
        sid = (query.get("id") or "").strip()
        t0 = time.time()
        song, local = STORE.get(sid)
        if not song:
            self._json({"error": "未知歌曲 id"}, 404)
            return
        if _usable_file(local):
            # 本地文件完整：照旧自己发，Range/seek 全由 _file 负责。
            ext = Path(local).suffix.lower()
            self._file(local, sniff_mime(local) or _MIME.get(ext, "audio/mpeg"))
            return
        # 冷缓存：整曲下载实测要 15 秒，先 302 到上游公开直链让客户端立刻出声，
        # 同时后台把整曲落到本地，下次播放（包括拖动进度条）就走本地文件。
        if STREAM_REDIRECT:
            hint = stream_hint(sid, song)
            if time.time() - t0 > 0.5:
                log("stream %s 探测 %.2fs → %s" % (sid, time.time() - t0, "直链" if hint else "无"))
            if hint:
                warm_audio(sid, song)
                self._redirect(hint)
                return
        # 网易/QQ 的直链要会员 Cookie：探不通就是真放不了，换个源找同名曲。
        # 这一步必须排在某「本地下载」之前 —— 那首的下载也只会读回一个 404 网页，
        # 白等十几秒，还把后台队列占满，连带后面的歌一起卡。
        if str(getattr(song, "source", "") or "") in (NETEASE_DIRECT, QQ_DIRECT):
            alt = alternate_song(sid, song)
            if alt is not None:
                if STREAM_REDIRECT:
                    hint = _public_audio_url(alt)
                    if time.time() - t0 > 0.5:
                        log("stream %s 同曲 %.2fs → %s" % (sid, time.time() - t0,
                                                          "直链" if hint else "无"))
                    if hint:
                        warm_audio(sid, alt)
                        self._redirect(hint)
                        return
                path = ensure_audio(sid, alt, wait=STREAM_WAIT)
                if path:
                    ext = Path(path).suffix.lower()
                    self._file(path, sniff_mime(path) or _MIME.get(ext, "audio/mpeg"))
                    return
            self._json({"error": "暂无可用音源"}, 404)
            return
        # 没有公开直链：只剩「本地下载」一条路，等不起（见 ensure_audio）。
        path = ensure_audio(sid, song, wait=STREAM_WAIT)
        if time.time() - t0 > 0.5:
            log("stream %s 取文件 %.2fs → %s" % (sid, time.time() - t0, "本地" if path else "无"))
        if path:
            ext = Path(path).suffix.lower()
            self._file(path, sniff_mime(path) or _MIME.get(ext, "audio/mpeg"))
            return
        # 直链存在但要 Referer/Cookie（部分音源）：边读边转，首字节很快。
        # 网易 outer 地址不在此列：它要么刚才就探通了，要么是会员曲只会回网页，
        # 再转一次只是白等（resolve_audio_url 自己还要 4 秒）。
        download_url = str(getattr(song, "download_url", "") or "")
        if download_url.startswith("http") and "music.163.com/song/media/outer/" not in download_url:
            self._proxy_audio(song)
            return
        self._json({"error": "暂无可用音源"}, 404)

    def _cover(self, query):
        text = (query.get("text") or "").strip()
        if text:
            self._bytes(shelf_cover_svg(text), "image/svg+xml")
            return
        sid = (query.get("id") or "").strip()
        url = (query.get("url") or "").strip()
        if sid:
            song, _ = STORE.get(sid)
            url = str(getattr(song, "cover_url", "") or "") if song else ""
        if not url:
            self._json({"error": "无封面"}, 404)
            return
        try:
            data, mime = cached_cover(url)
        except Exception as exc:
            log("封面代理失败: %s" % exc)
            self._json({"error": "封面不可达"}, 502)
            return
        self._bytes(data, mime)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    # 默认 backlog 只有 5：一屏封面/连播十几条并发进来，超出的连接会被内核
    # 直接丢掉再 SYN 重传，客户端侧就是莫名其妙的 4 秒、8 秒。
    request_queue_size = 128


def main():
    for directory in (CACHE_DIR, AUDIO_DIR, COVER_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    # 启动先按容量上限清一次历史缓存，免得旧版本攒下来的几百 MB 一直躺着。
    try:
        trim_caches(force=True)
    except Exception as exc:
        log("启动清理缓存失败: %s" % exc)
    server = Server((HOST, PORT), Handler)
    log("listening on http://%s:%d" % (HOST, PORT))
    log("cache dir: %s" % CACHE_DIR)
    log("cache limits: audio %dMB / covers %dMB" % (AUDIO_CACHE_MB, COVER_CACHE_MB))
    log("playlists: %s" % PLAYLISTS_PATH)

    # musicdl 客户端第一次构造要加载几十个音源模块（秒级），
    # 不预热的话这笔钱由「第一首播放」替它付，表现为开机第一次点歌特别慢。
    def warm_client():
        try:
            music_client()
        except Exception as exc:
            log("预热 musicdl 客户端失败: %s" % exc)

    threading.Thread(target=warm_client, name="warm-client", daemon=True).start()
    if VIRTUAL_ENABLED:
        # 首页精选栏首次构建要打 4 组上游搜索（约 3–15 秒），启动就预热，
        # 免得用户第一次打开音乐页对着骨架屏干等。
        def warm():
            try:
                home_sections(_SECTION_MAX, SECTION_SIZE)
                log("精选栏预热完成")
            except Exception as exc:
                log("精选栏预热失败: %s" % exc)

        threading.Thread(target=warm, name="warm-sections", daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
