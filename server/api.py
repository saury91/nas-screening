# -*- coding: utf-8 -*-
"""HTTP 接口层。

只做三件事：解析参数 → 调服务层 → 序列化响应。
业务逻辑一律在 services / providers 里，新增接口不需要动服务代码。
"""
import gzip
import hashlib
import traceback
import json
import mimetypes
import os
import re
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler

from .cache import cache_drop, cache_peek
from .config import (CATEGORIES, CAT_ORDER, CAT_SLUG, DB_PATH, LYRIC_API,
                     LYRIC_REFERER, PUBLIC_BASE_URL, SLUG_CAT, STATIC)
from .db import (dbrun, delete_fav, delete_history, note_search, pref_json,
                 source_get, sources_list, toggle_fav, touch_history)
from .log import log
from .providers import (active_sites, add_source, all_sites, import_config,
                        remove_source, set_cat, set_enabled, set_pri,
                        test_source)
from .providers import magnet
from .providers.cms import fetch_vod
from .services import cast, catalog, config_io, discover, live, music, musicbox, probe, proxy
from .services.qbt import QBT

# 单用户本机模式：没有登录、没有 PIN、没有会话。
# 历史数据里的 owner "admin" 保持不变，否则老的观看记录/收藏会看不见。
LOCAL_USER = {"id": "admin", "name": "本机", "avatar": "", "role": "admin",
              "hasPin": False, "createdAt": 0, "lastSeen": 0}

# 内网升级包目录：data/apps/tv.apk + tv.json
APPS_DIR = os.path.join(os.path.dirname(DB_PATH), "apps")

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".mp4": "video/mp4",
}


def _json(obj, code=200):
    return code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), \
        "application/json; charset=utf-8"


def _err(msg, code=400):
    return _json({"ok": False, "error": msg, "msg": msg}, code)


def _origin_of(headers):
    """当前请求的对外来源（scheme://host）。"""
    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    host = (headers.get("X-Forwarded-Host") or headers.get("Host") or "")
    host = host.split(",")[0].strip()
    if not host:
        return ""
    proto = (headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
    return (proto if proto in ("http", "https") else "http") + "://" + host


_MEDIA_KEYS = ("cover", "url")

# 取不到音源的曲目 id：确认失败后记住一段时间，后续请求直接 404。
# 播放器取址/探测/播放会连打三四次，没有这个缓存每首都要完整等一轮超时。
_BAD_AUDIO = {}
_BAD_AUDIO_TTL = 180


def _audio_mime(b):
    """按文件头认音频格式：上游发错 Content-Type 时用它兜底。"""
    if not b:
        return ""
    if b[:3] == b"ID3" or b[:1] == b"\xff":
        return "audio/mpeg"
    if b[:4] == b"fLaC":
        return "audio/flac"
    if b[:4] == b"OggS":
        return "audio/ogg"
    if b[4:8] == b"ftyp":
        return "audio/mp4"
    return ""


def _same_origin(obj, origin):
    """把封面/音频地址递归改成本站地址。

    音乐适配层按它自己的 Host 拼地址（http://192.168.0.11:8078/cover?...），
    这种地址只在内网通：手机用流量、或走域名反代访问时封面全空、音频取不到。
    这里统一换成「当前访问地址 + /api/proxy?u=…」，客户端只认 NAS 一个端口。
    外部 CDN 的绝对地址原样保留（外网本来就能访问）。
    """
    if not origin or obj is None:
        return obj
    base = musicbox.api_base()

    def fix(v):
        if not isinstance(v, str) or not v:
            return v
        if base and v.startswith(base):
            return origin + "/api/proxy?u=" + urllib.parse.quote(v, safe="")
        if v.startswith("/") and not v.startswith("//"):
            return origin + v
        return v

    if isinstance(obj, dict):
        return {k: (fix(v) if k in _MEDIA_KEYS and isinstance(v, str)
                    else _same_origin(v, origin)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_same_origin(v, origin) for v in obj]
    return obj


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ProjectionRoom/3.0"

    # ── 响应工具 ──────────────────────────────────────────────
    def log_message(self, fmt, *args):
        try:
            sys.stderr.write("[%s] %-15s %s %s -> %s\n" % (
                time.strftime("%H:%M:%S"), self.client_address[0],
                self.command, self.path, (args[1] if len(args) > 1 else "")))
            sys.stderr.flush()
        except Exception:
            pass

    def _cors_origin(self):
        """只在同源时回显 Origin。

        以前一律发 `*`：局域网里任何网页都能 fetch 到 /api/*，
        读走观看记录、甚至 POST 删片源。同源回显后跨站请求拿不到响应。
        """
        o = self.headers.get("Origin") or ""
        host = self.headers.get("Host") or ""
        if not o or not host:
            return None
        try:
            if urllib.parse.urlparse(o).netloc == host:
                return o
        except Exception:
            pass
        return None

    # ── 身份 ──────────────────────────────────────────────
    def me(self):
        """单用户模式：永远是本机用户。"""
        return LOCAL_USER

    def _write_guard(self):
        """写接口的跨站防护。

        CORS 只管「跨站读不到响应」，管不住「跨站把请求发出去」：
        `application/x-www-form-urlencoded` 的表单 POST 不触发预检，
        局域网里任何网页都能借用户的浏览器删片源、加种子、改配置。
        所以写接口两道闸：只收 JSON（非简单请求）+ 同源校验。
        命令行 / App 不发 Origin，照常放行。
        """
        ctype = (self.headers.get("Content-Type") or "").lower()
        if "application/json" not in ctype:
            return "写接口只接受 application/json"
        if (self.headers.get("Origin") or "") and self._cors_origin() is None:
            return "跨站请求被拒绝"
        if (self.headers.get("Sec-Fetch-Site") or "").lower() in ("cross-site", "same-site"):
            return "跨站请求被拒绝"
        return ""

    def _log_req(self, code):
        """只记慢请求和失败：每请求一行会把 NAS 上的日志刷满，也没人看。

        排查「为什么详情页要转 6 秒」这类问题时，慢请求日志就是唯一的线索；
        4xx/5xx 记下来是因为它们通常意味着前端和接口对不上了。
        """
        try:
            t0 = getattr(self, "_t0", 0)
            if not t0:
                return
            ms = int((time.time() - t0) * 1000)
            if code < 400 and ms < 800:
                return
            log("%s %s → %d %dms" % (self.command,
                                     (self.path or "")[:120], code, ms))
        except Exception:
            pass

    def _send(self, code, body, ctype="application/json; charset=utf-8",
              cache="no-store", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        hdr = [("Content-Type", ctype), ("Cache-Control", cache),
               ("X-Content-Type-Options", "nosniff")]
        origin = self._cors_origin()
        if origin:
            hdr.append(("Access-Control-Allow-Origin", origin))
            hdr.append(("Vary", "Origin"))
        if extra:
            hdr.extend(extra)
        # 文本类响应压缩：浏览一页 49KB → 18KB，弱网/远端访问差别很明显
        if (len(body) > 1024
                and "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
                and any(t in ctype for t in ("json", "text/", "javascript",
                                             "svg", "xml", "mpegurl"))
                and not any(k.lower() == "content-encoding" for k, _ in hdr)):
            body = gzip.compress(body, 5)
            hdr.append(("Content-Encoding", "gzip"))
        try:
            self.send_response(code)
            for k, v in hdr:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except Exception:
            pass
        self._log_req(code)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        ctype = (self.headers.get("Content-Type") or "").lower()
        if "application/json" in ctype:
            try:
                d = json.loads(raw.decode("utf-8", "replace"))
                return d if isinstance(d, dict) else {}
            except Exception:
                return {}
        try:
            q = urllib.parse.parse_qs(raw.decode("utf-8", "replace"))
            return {k: v[0] for k, v in q.items()}
        except Exception:
            return {}

    # ── 静态资源 ──────────────────────────────────────────────
    def _serve_file(self, path, cache="public, max-age=300", download=False, extra=None):
        root = os.path.realpath(STATIC)
        full = os.path.realpath(os.path.join(root, path.lstrip("/")))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return self._send(404, b'{"error":"not found"}',
                              "application/json; charset=utf-8")
        try:
            st = os.stat(full)
        except Exception:
            return self._send(404, b'{"error":"not found"}')
        etag = '"%x-%x"' % (int(st.st_mtime), st.st_size)
        # 304：字体/播放器这些大文件没必要每次重下
        if etag in (self.headers.get("If-None-Match") or ""):
            try:
                self.send_response(304)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", cache)
                self.send_header("Content-Length", "0")
                self.end_headers()
            except Exception:
                pass
            return
        ext = os.path.splitext(full)[1].lower()
        ctype = MIME.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        try:
            with open(full, "rb") as f:
                data = f.read()
        except Exception:
            return self._send(500, b'{"error":"read fail"}',
                              "application/json; charset=utf-8")
        hdr = [("ETag", etag),
               ("Last-Modified", self.date_time_string(st.st_mtime))]
        if download:
            hdr.append(("Content-Disposition", "inline"))
        if extra:
            hdr.extend(extra)
        self._send(200, data, ctype, cache, hdr)

    def _range_file(self, full, ctype="audio/mpeg", download_name=""):
        """带 Range 的音频输出，播放器才能拖动进度条。"""
        try:
            size = os.path.getsize(full)
        except Exception:
            return self._send(404, b'{"error":"not found"}')
        start, end = 0, size - 1
        rng = self.headers.get("Range") or ""
        m = re.match(r"bytes=(\d*)-(\d*)", rng)
        partial = False
        if m:
            partial = True
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
            elif m.group(2):
                start = max(0, size - int(m.group(2)))
        if start > end or start >= size:
            return self._send(416, b"", ctype,
                              extra=[("Content-Range", "bytes */%d" % size)])
        length = end - start + 1
        hdr = [("Accept-Ranges", "bytes"),
               ("Content-Range", "bytes %d-%d/%d" % (start, end, size))]
        origin = self._cors_origin()
        if origin:
            hdr.append(("Access-Control-Allow-Origin", origin))
            hdr.append(("Vary", "Origin"))
        if download_name:
            hdr.append(("Content-Disposition", 'inline; filename="%s"' %
                        urllib.parse.quote(download_name)))
        try:
            self.send_response(206 if partial else 200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            for k, v in hdr:
                self.send_header(k, v)
            self.end_headers()
            with open(full, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except Exception:
            pass

    # ── GET ──────────────────────────────────────────────────
    def _origin(self):
        return _origin_of(self.headers)

    def _proxy_stream(self, u, range_header, extra=None, timeout=30,
                      soft_fail=False, on_fail=None):
        """分片透传：读一块发一块。

        以前是「整段读完 → 一次性发出」，首字节要等整个分片下载完；
        播放器在弱网/远距离片源上就会看起来一直在缓冲。
        timeout 是上游等待上限：音乐源取不到音频时会卡十几秒再回网页，必须提前断开。
        soft_fail=True 时失败回 404 而不是 502：播放器对 5xx 会反复重试，
        对「这首没有音源」这种确定失败应该立刻放弃并跳下一首。
        on_fail 在确定失败时回调，用来记住「这首取不到」，下次直接 404。
        """
        try:
            r = proxy.open_stream(u, range_header, timeout=timeout, extra_headers=extra)
        except Exception as e:
            # 播放器拿到 502 只会显示"播放失败"，真正原因得留在日志里
            log("代理上游失败：%s（%s）" % (str(e)[:120], u[:90]))
            if soft_fail:
                # 超时/连不上**不记黑名单**：上游慢一次不代表这首没音源，
                # 记进去就会把能放的歌一起拉黑（实测过：4 秒上限把整张歌单打死）。
                return self._send(404, json.dumps(
                    {"error": "上游响应超时"}, ensure_ascii=False).encode("utf-8"))
            return self._send(502, json.dumps({"error": str(e)[:160]},
                                              ensure_ascii=False).encode("utf-8"))
        try:
            status = r.status
            # 头部阶段用短时限（快速跳过取不到的歌），正文继续读时放宽：
            # 外网/弱网下单个分片读得慢是正常的，不能按头部时限掐断。
            try:
                if r.conn.sock is not None:
                    r.conn.sock.settimeout(30)
            except Exception:
                pass
            ctype = r.headers.get("Content-Type") or "application/octet-stream"
            length = r.headers.get("Content-Length")
            crange = r.headers.get("Content-Range")
            # 地址不带 .m3u8 但内容其实是清单（?channelId=xxx 这类）：
            # 必须先读出来改写，否则里面的相对分片地址会解析到我们自己的域名下。
            if "mpegurl" in ctype.lower():
                body = r.read(4 * 1024 * 1024)
                r.close()
                txt = body.decode("utf-8", "replace")
                if "#EXTM3U" in txt:
                    txt = proxy.rewrite_playlist(txt, r.geturl() or u)
                    return self._send(200, txt.encode("utf-8"),
                                      "application/vnd.apple.mpegurl", cache="no-store")
                return self._send(200, body, ctype, cache="no-store")
            # 音乐适配器的 /stream 用 text/html 发 MP3：浏览器按 MIME 判类型会拒播，
            # 安卓端也有一半播放器不认。按文件头纠正一次（正文先读出来，后面补发）。
            head = b""
            if ctype.lower().startswith("text/"):
                head = r.read(65536)
                magic = _audio_mime(head)
                if magic:
                    ctype = magic
                elif head.lstrip()[:1] == b"<":
                    # 上游取不到音频时会回一个 200 的 HTML 错误页。
                    # 直接当 200 转给播放器，它会把网页当音频解析，表现为长时间卡住。
                    log("上游返回网页而非音频：%s" % u[:100])
                    if on_fail:
                        on_fail()
                    return self._send(404, json.dumps(
                        {"error": "上游无可用音源"}, ensure_ascii=False).encode("utf-8"))
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if length:
                self.send_header("Content-Length", length)
            else:
                # 没有长度就只能靠关连接标识结束
                self.send_header("Connection", "close")
                self.close_connection = True
            if crange:
                self.send_header("Content-Range", crange)
                self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            if self.command == "HEAD":
                return
            if head:
                self.wfile.write(head)
            left = (int(length) - len(head)) if length else None
            while True:
                buf = r.read(65536)
                if not buf:
                    break
                self.wfile.write(buf)
                if left is not None:
                    left -= len(buf)
                    if left <= 0:
                        break
            try:
                self.wfile.flush()
            except Exception:
                pass
        except (BrokenPipeError, ConnectionResetError):
            pass                    # 用户切集/退出，正常现象
        except Exception as e:
            log("代理分片中断：%s" % str(e)[:120])
        finally:
            try:
                r.close()
            except Exception:
                pass

    def do_HEAD(self):
        return self.do_GET()

    def do_OPTIONS(self):
        origin = self._cors_origin()
        self.send_response(204)
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self._t0 = time.time()
        p = urllib.parse.urlparse(self.path)
        path = p.path
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(p.query).items()}
        try:
            if path in ("/tv", "/tv/"):
                # 电视浏览器里手输地址很痛苦，给一个短路径 + 大按钮
                return self._serve_file("tv.html", cache="no-cache")
            if path == "/sw.js":
                # service worker 必须从根路径提供，才能接管整个站点（默认只能管 /static/）。
                # 头里的 Service-Worker-Allowed 是给 nginx 之类的反代也照此处理的提示。
                return self._serve_file("sw.js", cache="no-cache",
                                        extra=[("Service-Worker-Allowed", "/")])
            if path.startswith("/static/"):
                rel = path[len("/static/"):]
                # 应用代码不缓存：升级后刷新即生效，避免旧 JS 和新 API 打架
                cache = "no-cache" if rel.startswith("app/") else "public, max-age=2592000"
                return self._serve_file(rel, cache=cache)
            if path == "/api/proxy":
                u = qs.get("u") or ""
                if not u:
                    return self._send(400, b'{"error":"missing u"}')
                rng = self.headers.get("Range")
                # 分片流式转发：边下边发，播放器不用等整段下载完
                if not proxy.is_playlist(u):
                    return self._proxy_stream(u, rng)
                try:
                    st, body, ctype, extra = proxy.fetch(u, rng)
                except Exception as e:
                    return self._send(502, json.dumps({"error": str(e)[:160]},
                                                     ensure_ascii=False).encode("utf-8"))
                return self._send(st, body, ctype, cache="no-store",
                                  extra=list(extra.items()))
            if path == "/healthz":
                # 给容器健康检查用：不碰远程源，永远秒回
                return self._send(200, b'{"ok":true}', "application/json; charset=utf-8")
            if path == "/api/music/online/stream":
                # 音频要边下边发（浏览器靠 Range 拖动进度条），走流式通道。
                # 和 /api/proxy 一样必须在 _api_get 之外返回：
                # 那个函数只接受 (code, body, ctype) 三元组。
                u = musicbox.stream_target(qs.get("id") or "")
                if not u:
                    return self._send(400, b'{"error":"bad id"}')
                return self._proxy_stream(u, self.headers.get("Range"),
                                          extra={"Referer": musicbox.referer()},
                                          timeout=6, soft_fail=True)
            if path.startswith("/api/music/upstream/"):
                # 适配器的同源出口：App 端配置包里的 music.api 指向这里，
                # 内网/外网都只连 NAS 一个端口，不依赖 8078 是否可达。
                base = musicbox.api_base()
                if not base:
                    return self._send(404, b'{"error":"music not configured"}')
                rest = path[len("/api/music/upstream"):]
                u = base + rest + (("?" + p.query) if p.query else "")
                sid = qs.get("id") or ""
                # 只对「取音频」的请求做失败缓存：歌单/搜索的 id 也长这样，
                # 但它们的失败原因不同，不能共用一个黑名单。
                is_audio = rest.startswith("/stream") or (
                    rest.startswith("/meting/") and qs.get("type") == "url")

                def _mark_bad(_sid=sid):
                    if not _sid:
                        return
                    if len(_BAD_AUDIO) > 3000:
                        _BAD_AUDIO.clear()
                    _BAD_AUDIO[_sid] = time.time() + _BAD_AUDIO_TTL

                if is_audio and _BAD_AUDIO.get(sid, 0) > time.time():
                    # 刚确认过取不到：立刻回 404，别再让播放器等一轮超时
                    return self._send(404, json.dumps(
                        {"error": "上游无可用音源"}, ensure_ascii=False).encode("utf-8"))
                # 音频给 8 秒上限：直链正常 0.5 秒内出首字节，要整曲下载的曲子
                # 适配器自己会在 1.5 秒后先回 404（后台继续下），不用这里硬杀。
                # 上限必须小于客户端 10 秒的总预算，否则客户端先断，日志里全是取消。
                return self._proxy_stream(u, self.headers.get("Range"),
                                          extra={"Referer": musicbox.referer()},
                                          timeout=8 if is_audio else 30,
                                          soft_fail=is_audio,
                                          on_fail=_mark_bad if is_audio else None)
            if path.startswith("/api/"):
                r = self._api_get(path, qs)
                # 少数分支（升级包）自己就把响应发出去了，返回 None；
                # 这里不判空会去解包 None，抛 TypeError，变成 500
                if r is None:
                    return
                code, body, ctype = r
                if code == "__RANGE__":
                    return self._range_file(body, ctype)
                return self._send(code, body, ctype)
            if path in ("/", "/index.html"):
                return self._serve_file("index.html", cache="no-cache")
            if path == "/favicon.ico":
                return self._serve_file("favicon.svg", cache="public, max-age=86400")
            # SPA 回退：/title/xxx、/settings/sources 之类都能直接打开
            return self._serve_file("index.html", cache="no-cache")
        except BrokenPipeError:
            return
        except Exception as e:
            log("GET %s 失败：%s\n%s" % (path, e, traceback.format_exc()))
            return self._send(500, json.dumps({"error": str(e)[:200]},
                                              ensure_ascii=False))

    def _api_get(self, path, qs):
        if path == "/api/cast/targets":
            me = self.me() or {}
            return _json({"ok": True, "items": cast.targets(exclude=qs.get("id") or me.get("id", ""))})
        if path == "/api/cast/poll":
            # wait>0 走长轮询：电视挂着等，有指令立刻回来。
            # 客户端不传就是老行为（立即返回），旧版电视端不会被这个改动卡住。
            return _json({"ok": True,
                          "commands": cast.poll(qs.get("id") or "", qs.get("wait") or 0)})
        if path == "/api/app/latest":
            kind = (qs.get("kind") or "tv").replace("/", "")
            meta = os.path.join(APPS_DIR, kind + ".json")
            if not os.path.exists(meta):
                return _err("NAS 上还没有发布 %s 端的安装包" % kind, 404)
            return self._send(200, open(meta, "rb").read(),
                              "application/json; charset=utf-8")
        if path == "/api/app/download":
            kind = (qs.get("kind") or "tv").replace("/", "")
            apk = os.path.join(APPS_DIR, kind + ".apk")
            if not os.path.exists(apk):
                return _err("NAS 上还没有发布 %s 端的安装包" % kind, 404)
            with open(apk, "rb") as f:
                data = f.read()
            return self._send(200, data, "application/vnd.android.package-archive",
                              extra=[("Content-Disposition",
                                      'attachment; filename="projection-room-%s.apk"' % kind)])
        if path == "/api/config/bundle":
            # 配置包：App 拉一次存本地，之后搜索/列表/详情/播放全在本地做，
            # NAS 只负责「发一次有效地址 + 分类映射」。
            rows = [x for x in sources_list(kind="cms", enabled_only=True)
                    if (x.get("url") or "").startswith("http")]
            # 只下发确认能用的：status 为空的是刚导入还没验活，先放行一次
            rows = [x for x in rows if (x.get("status") or "") in ("", "ok")]

            # 各站的分类 ID 排法完全不同（暴风 t=20 才是电影，别家 t=6 就是），
            # App 自己不可能猜对。映射由 catalog.warm_catmaps() 在后台探，
            # 这里只读缓存 —— 配置包必须秒回，不能等 71 个源逐个探。
            def _cached_catmap(x):
                k = "catmap3|" + (x.get("name") or "")
                try:
                    c = cache_peek(k)
                    return c if isinstance(c, dict) else {}
                except Exception:
                    return {}

            maps = {x.get("name"): _cached_catmap(x) for x in rows}

            src = [{"name": x.get("name"), "api": x.get("url"),
                    "type": x.get("type") or 0, "cat": x.get("cat"),
                    "cats": (maps.get(x.get("name")) or {}).get("cats") or {},
                    # 站内分类名：App 选「地区」时用它挑对子分类
                    # （猫眼 动漫 → 动画片/国产动漫/欧美动漫/日韩动漫…）
                    "names": (maps.get(x.get("name")) or {}).get("names") or {}}
                   for x in rows]

            # 版本号要覆盖**整包内容**，不能只哈希片源。
            # 只哈希 src 的时候，改了直播表或音乐接口地址版本号不变，
            # App 看到 version 一样就不落盘 —— 配置改了等于没改。
            body = {
                "sources": src,
                # 直播频道表也一起下发：App 首次冷启动（没网）也能把频道列出来
                "live": {"groups": live.live_groups(), "items": live.live_list()},
                # 音乐聚合接口也随配置走：接口换域名/失效时改环境变量重发配置就行，
                # 不必等一个 APK 版本。没配就是空串，App 端据此显示「未配置」。
                # lyricApi / lyricReferer 同理：歌词端点也由配置下发，App 里不留默认地址。
                # api 给的是本站的 /api/music/upstream 出口（不是适配器的 8078）：
                # 手机在流量/外网下只连 NAS 一个端口，8078 不用对外暴露。
                "music": {"api": (self._origin() + "/api/music/upstream")
                                   if musicbox.configured() else "",
                          "referer": musicbox.referer(),
                          "lyricApi": LYRIC_API, "lyricReferer": LYRIC_REFERER},
            }
            ver = hashlib.sha1(
                json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()[:12]
            return _json({
                "version": ver,
                "generatedAt": int(time.time()),
                "sources": body["sources"],
                "live": body["live"],
                "music": body["music"],
                # 连不上的封面图床：App 片库直连采集站时用它避开，避免整页空白
                "badPicHosts": catalog.bad_pic_hosts(),
                "ui": {"version": os.environ.get("UI_VERSION", "")},
            })
        if path == "/api/status":
            if not QBT.ok:
                QBT.login()
            return _json({
                "qbt": QBT.ok, "qbt_msg": QBT.msg,
                "sites": len(active_sites()), "cats": CATEGORIES,
                "music": music.status(),
                "live": dbrun("SELECT COUNT(*) FROM live", fetch=True)[0][0],
                "db": True,
            })
        if path == "/api/backup":
            # 一键导出：换机 / 重装前先存一份。密码类字段一律留空。
            fav = dbrun("""SELECT kind,key,title,cover,payload,added_at
                           FROM fav ORDER BY added_at DESC""", fetch=True) or []
            his = dbrun("""SELECT kind,key,title,cover,source,ep,url,position,
                           duration,plays,genre,year,updated_at
                           FROM history ORDER BY updated_at DESC""", fetch=True) or []
            prefs = {}
            for k, v in (dbrun("SELECT k,v FROM prefs", fetch=True) or []):
                if k == "music.config":
                    try:
                        c = json.loads(v)
                        if isinstance(c.get("subsonic"), dict):
                            c["subsonic"]["pass"] = ""
                        v = json.dumps(c, ensure_ascii=False)
                    except Exception:
                        v = ""
                prefs[k] = v
            return _json({
                "app": "projection-room", "version": 1, "at": int(time.time()),
                "sources": all_sites() + sources_list("live"),
                "fav": [{"kind": r[0], "key": r[1], "title": r[2], "cover": r[3],
                         "payload": r[4], "at": r[5]} for r in fav],
                "history": [{"kind": r[0], "key": r[1], "title": r[2], "cover": r[3],
                             "source": r[4], "ep": r[5], "url": r[6],
                             "position": r[7], "duration": r[8], "plays": r[9],
                             "genre": r[10], "year": r[11], "at": r[12]} for r in his],
                "prefs": prefs,
            })
        if path == "/api/home":
            hist = dbrun("""SELECT kind,key,title,cover,source,ep,url,position,
                            duration,plays,genre,year,updated_at
                            FROM history ORDER BY updated_at DESC LIMIT 30""",
                         fetch=True) or []
            favs = dbrun("""SELECT kind,key,title,cover,payload,added_at
                            FROM fav ORDER BY added_at DESC LIMIT 60""",
                         fetch=True) or []
            st = dbrun("SELECT COUNT(*), COALESCE(SUM(plays),0) FROM history",
                       fetch=True)
            return _json({
                "history": [{"kind": r[0], "key": r[1], "title": r[2], "cover": r[3],
                             "source": r[4], "ep": r[5], "url": r[6],
                             "position": r[7], "duration": r[8], "plays": r[9],
                             "genre": r[10], "year": r[11], "at": r[12]} for r in hist],
                "fav": [{"kind": r[0], "key": r[1], "title": r[2], "cover": r[3],
                         "payload": r[4], "at": r[5]} for r in favs],
                "stat": {"titles": st[0][0] if st else 0,
                         "plays": st[0][1] if st else 0,
                         "favs": len(favs),
                         "live": dbrun("SELECT COUNT(*) FROM live", fetch=True)[0][0],
                         "sites": len(active_sites())},
                "rec": catalog.get_recommend(),
            })
        if path == "/api/library":
            kind = qs.get("kind") or "fav"
            if kind == "music":
                # 音乐收藏：payload 里存的是曲目 JSON，取出来直接还前端
                rows = dbrun("""SELECT key,title,cover,payload,added_at FROM fav
                                WHERE profile=? AND kind='music'
                                ORDER BY added_at DESC LIMIT 500""",
                             (self.me()["id"],), fetch=True) or []
                items = []
                for r in rows:
                    t = {}
                    try:
                        t = json.loads(r[3] or "{}")
                    except Exception:
                        t = {}
                    t.setdefault("id", r[0])
                    t.setdefault("title", r[1])
                    t.setdefault("cover", r[2])
                    items.append(t)
                return _json({"kind": "music", "items": items})
            if kind == "fav":
                rows = dbrun("""SELECT kind,key,title,cover,payload,added_at
                                FROM fav WHERE profile=?
                                ORDER BY added_at DESC LIMIT 200""",
                             (self.me()["id"],), fetch=True) or []
                return _json({"kind": "fav", "items": [
                    {"kind": r[0], "key": r[1], "title": r[2], "cover": r[3],
                     "payload": r[4], "at": r[5]} for r in rows]})
            rows = dbrun("""SELECT kind,key,title,cover,source,ep,url,position,
                            duration,plays,genre,year,updated_at
                            FROM history WHERE profile=?
                            ORDER BY updated_at DESC LIMIT 200""",
                         (self.me()["id"],), fetch=True) or []
            return _json({"kind": "history", "items": [
                {"kind": r[0], "key": r[1], "title": r[2], "cover": r[3],
                 "source": r[4], "ep": r[5], "url": r[6], "position": r[7],
                 "duration": r[8], "plays": r[9], "genre": r[10],
                 "year": r[11], "at": r[12]} for r in rows]})
        if path == "/api/recommend":
            return _json(catalog.get_recommend(fresh=qs.get("fresh") == "1"))
        if path == "/api/suggest":
            recent = dbrun("SELECT kw FROM searches ORDER BY last_at DESC LIMIT 10",
                           fetch=True) or []
            hot = dbrun("SELECT kw FROM searches ORDER BY cnt DESC, last_at DESC LIMIT 10",
                        fetch=True) or []
            rk = [r[0] for r in recent]
            hk = [r[0] for r in hot if r[0] not in rk][:8]
            if not (rk or hk):
                from .config import FALLBACK_HOT
                hk = FALLBACK_HOT[:]
            return _json({"recent": rk[:8], "hot": hk})
        if path == "/api/browse":
            cat = qs.get("cat") or ""
            if cat in CAT_SLUG:
                cat = CAT_SLUG[cat]
            try:
                pg = int(qs.get("pg") or 1)
            except Exception:
                pg = 1
            pg = max(1, pg)
            # 超过上限直接回空：以前会悄悄夹到 30，客户端于是永远拿到"第 30 页"，
            # 越翻越重复，看起来就像分页坏了
            if pg > 30:
                return _json({"items": [], "pg": pg, "cat": cat, "year": "",
                              "area": "", "more": False, "total": 0, "sites": 0})
            res = catalog.browse_catalog(cat, qs.get("year") or "",
                                         qs.get("area") or "", pg,
                                         site=qs.get("src") or None)
            return _json(res)
        if path == "/api/quality":
            u = qs.get("u") or ""
            if not u:
                return _json({"q": "", "res": ""})
            return _json(probe.probe(u))
        if path == "/api/detail":
            return self._detail(qs.get("n") or "", qs.get("y") or "",
                                qs.get("fresh") == "1")
        if path in ("/api/online", "/api/search"):
            kw = (qs.get("kw") or "").strip()
            if not kw:
                return _json({"items": []})
            note_search(kw)
            # sites/responded 让前端能区分「没这部片」和「片源全挂了」
            items, meta = catalog.search_online_stat(kw)
            return _json({"items": items, "sites": meta["sites"],
                          "responded": meta["responded"]})
        if path in ("/api/magnets",):
            kw = (qs.get("kw") or "").strip()
            if not kw:
                return _json({"items": []})
            note_search(kw)
            return _json({"items": magnet.do_search(kw)})
        if path == "/api/live":
            if qs.get("refresh") == "1":
                live.refresh_live()
            return _json({"groups": live.live_groups(),
                          "items": live.live_list(qs.get("g") or None,
                                                  qs.get("kw") or None),
                          "sources": live.source_stats(),
                          "auto": live.auto_status()})
        if path == "/api/live/auto":
            return _json(live.auto_status())
        if path == "/api/sources":
            kind = qs.get("kind") or ""
            rows = all_sites() if kind in ("", "cms") else []
            if kind == "live":
                stats = live.source_stats()
                rows = [dict(s, api_count=stats.get(s["name"], s.get("api_count") or 0))
                        for s in sources_list("live")]
            return _json({"items": rows, "cats": CAT_ORDER,
                          "providers": {"cms": len(active_sites()),
                                        "live": len(live.source_stats())}})
        if path == "/api/sources/discover":
            return _json(discover.status())
        if path == "/api/sources/test":
            sid = int(qs.get("id") or 0)
            site = source_get(sid)
            if not site:
                return _err("片源不存在", 404)
            # GET 只读：探活不改库，避免被预取/爬虫刷出状态
            return _json(test_source(site, record=False))
        if path == "/api/tasks":
            return _json({"items": QBT.snapshot(), "ok": QBT.ok, "msg": QBT.msg})
        if path == "/api/torrent":
            hh = qs.get("hash") or ""
            if qs.get("act") == "files":
                return _json({"items": QBT.files(hh)})
            return _err("参数错误")
        # ── 音乐 ──
        if path == "/api/music/config":
            return _json({"config": music.get_config(), "status": music.status()})
        if path == "/api/music/status":
            return _json(music.status())
        if path == "/api/music/home":
            try:
                lim = max(1, min(500, int(qs.get("limit") or 120)))
            except Exception:
                lim = 120
            return _json(music.home(limit=lim))
        if path == "/api/music/home/sections":
            try:
                lim = max(1, min(8, int(qs.get("limit") or 4)))
            except Exception:
                lim = 4
            try:
                size = max(1, min(60, int(qs.get("size") or 30)))
            except Exception:
                size = 30
            try:
                return _json({"sections": _same_origin(musicbox.home_sections(
                    limit=lim, size=size, src=qs.get("src") or ""), self._origin())})
            except Exception:
                return _json({"sections": []})
        if path == "/api/music/album":
            try:
                return _json(music.album(qs.get("id") or ""))
            except Exception as e:
                return _err(str(e)[:160], 404)
        if path == "/api/music/search":
            return _json(music.search(qs.get("kw") or ""))
        if path == "/api/music/online/home":
            return _json(music.online_home(fresh=qs.get("fresh") == "1"))
        if path == "/api/music/playlists/cats":
            return _json({"groups": musicbox.categories(src=qs.get("src") or "")})
        if path == "/api/music/playlists/recommend":
            try:
                lim = max(1, min(30, int(qs.get("limit") or 14)))
            except Exception:
                lim = 14
            try:
                return _json({"items": _same_origin(musicbox.recommend(
                    limit=lim, src=qs.get("src") or ""), self._origin())})
            except Exception:
                return _json({"items": []})
        if path == "/api/music/playlists":
            try:
                lim = max(1, min(60, int(qs.get("limit") or 24)))
            except Exception:
                lim = 24
            try:
                off = max(0, int(qs.get("offset") or 0))
            except Exception:
                off = 0
            return _json({"cat": qs.get("cat") or "", "offset": off,
                          "items": _same_origin(musicbox.category_playlists(
                              qs.get("cat") or "", limit=lim, offset=off,
                              fresh=qs.get("fresh") == "1",
                              src=qs.get("src") or ""), self._origin())})
        if path == "/api/music/playlist":
            try:
                return _json(_same_origin(
                    musicbox.playlist(qs.get("id") or ""), self._origin()))
            except Exception as e:
                return _err("歌单读不到：%s" % str(e)[:120], 502)
        if path == "/api/music/online":
            try:
                lim = max(1, min(50, int(qs.get("limit") or 30)))
            except Exception:
                lim = 30
            kw = qs.get("kw") or ""
            # 已配在线歌单源时，搜歌也走同一套接口：三端看到的结果一致，
            # 且曲目自带本机可播放的 /api/music/online/stream 地址。
            # 没配新源时保留原来的直连搜歌通道，避免破坏旧配置。
            if musicbox.configured():
                try:
                    return _json({"items": _same_origin(musicbox.search(
                        kw, limit=lim, src=qs.get("src") or ""), self._origin()),
                        "disabled": False})
                except Exception:
                    return _json({"items": [], "disabled": False})
            return _json(music.online_search(kw, limit=lim))
        if path == "/api/music/online/url":
            # 播放时现取，不复用探测阶段的缓存：直连音源的地址带时效
            u = music.online_url(qs.get("id") or "", src=qs.get("src") or "", use_cache=False)
            if not u:
                return _err("取不到播放地址，换一首试试", 404)
            return _json({"url": u})
        if path == "/api/music/lyrics":
            lines = music.lyrics(qs.get("id") or "", qs.get("src") or "",
                                 title=qs.get("title") or "", artist=qs.get("artist") or "")
            return _json({"lines": lines, "count": len(lines)})
        if path == "/api/config/export":
            # 导出一份可分享的配置；?channels=0 不带直播频道（只导源种子）
            doc = config_io.export_bundle(include_channels=qs.get("channels") != "0")
            name = "projection-room-config-%s.json" % time.strftime("%Y%m%d-%H%M")
            return self._send(200, json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8"),
                              "application/json; charset=utf-8", cache="no-store",
                              extra=[("Content-Disposition",
                                      'attachment; filename="%s"' % name)])
        if path == "/api/music/stream":
            url = music.stream_url(qs.get("id") or "")
            return _json({"url": url, "provider": (music.get_config() or {}).get("provider")})
        if path == "/api/music/file":
            full = music.local_track_path(qs.get("id") or "")
            if not full:
                return _err("音轨不存在", 404)
            ext = os.path.splitext(full)[1].lower()
            audio_mime = {".mp3": "audio/mpeg", ".flac": "audio/flac", ".m4a": "audio/mp4",
                          ".aac": "audio/aac", ".ogg": "audio/ogg", ".opus": "audio/ogg",
                          ".wav": "audio/wav"}.get(ext, "application/octet-stream")
            return ("__RANGE__", full, audio_mime)
        if path == "/api/music/cover":
            body, ctype = music.cover_bytes(qs.get("id") or "")
            if body is None:
                return _err("no cover", 404)
            return (200, body, ctype)
        return _err("not found", 404)

    def _detail(self, name, year, fresh=False):
        if not name:
            return _err("缺片名")
        ck = "detail|v5|%s|%s" % (catalog._norm_key(name), year)
        if not fresh:
            cached = cache_peek(ck)
            if cached is not None:
                from .cache import cache_valid
                if cache_valid(ck, 6 * 3600):
                    return _json(cached)
        items, meta = catalog.search_online_stat(name)
        if not meta["responded"]:
            # 一个源都没回来，不是「没这部片」：别让用户以为片子不存在
            return _json({"ok": False, "code": "sources_down", "sources_down": True,
                          "error": "片源都没响应，检查下网络再试",
                          "sites": meta["sites"]}, 503)
        KEY = catalog._norm_key(name)
        hit = None
        same = [x for x in items if catalog._norm_key(x["name"]) == KEY]
        for it in same:
            if year and it.get("year") == year:
                hit = it
                break
        if hit is None and same:
            hit = same[0]
        if hit is None:
            for it in items:
                if year and it.get("year") == year:
                    hit = it
                    break
        if hit is None and items:
            hit = items[0]
        if hit is None:
            return _err("没找到这部片子", 404)
        others = [x for x in items
                  if x is not hit and catalog._norm_key(x["name"]) == catalog._norm_key(hit["name"])]
        for o in others:
            hit["sources"].extend(o["sources"])
        best = {}
        for sc in hit["sources"]:
            k = sc["site"]
            if k not in best or sc["count"] > best[k]["count"]:
                best[k] = sc
        hit["sources"] = sorted(best.values(), key=lambda x: (x["site"], -x["count"]))
        hit["site_count"] = len(hit["sources"])
        hit["all_eps"] = max((s["count"] for s in hit["sources"]), default=0)
        hit["cached"] = False
        from .cache import cache_put
        cache_put(ck, hit)
        return _json(hit)

    # ── POST ─────────────────────────────────────────────────
    def do_POST(self):
        self._t0 = time.time()
        path = urllib.parse.urlparse(self.path).path
        blocked = self._write_guard()
        if blocked:
            return self._send(*_err(blocked, 403))
        try:
            b = self._body()
            return self._api_post(path, b)
        except Exception as e:
            log("POST %s 失败：%s\n%s" % (path, e, traceback.format_exc()))
            return self._send(500, json.dumps({"ok": False, "msg": str(e)[:200]},
                                              ensure_ascii=False))

    def _api_post(self, path, b):
        def send(obj):
            code, body, ctype = _json(obj)
            self._send(code, body, ctype)

        if path == "/api/cast/register":
            try:
                dev = cast.register(b.get("id") or "", b.get("name") or "",
                                    b.get("kind") or "tv",
                                    self.headers.get("User-Agent") or "")
            except ValueError as e:
                return send({"ok": False, "msg": str(e)})
            return send({"ok": True, "device": dev})
        if path == "/api/cast/send":
            try:
                cast.send(b.get("target") or "", b, owner=b.get("from") or "")
            except KeyError as e:
                return send({"ok": False, "msg": str(e).strip("'")})
            except ValueError as e:
                return send({"ok": False, "msg": str(e)})
            return send({"ok": True})
        if path == "/api/cast/state":
            # 电视上报播放进度。顺带续心跳，播放中的电视不用再单发 register。
            try:
                cast.report_state(b.get("id") or "", b)
            except KeyError as e:
                # 电视刚重启、名录已过期：让它重新注册，而不是把错误弹给用户
                return send({"ok": False, "code": "offline", "msg": str(e).strip("'")})
            except ValueError as e:
                return send({"ok": False, "msg": str(e)})
            return send({"ok": True})
        if path == "/api/config/import":
            doc = b.get("config") or b.get("doc")
            if doc is None:
                return send({"ok": False, "msg": "没有收到配置内容"})
            mode = b.get("mode") or "merge"
            sections = b.get("sections") or None
            try:
                if b.get("dryRun"):
                    return send(config_io.plan_import(doc, mode=mode, sections=sections))
                res = config_io.apply_import(doc, mode=mode, sections=sections)
                # 配置导入会增删片源/直播/音乐接口，聚合缓存整体作废
                for _p in ("browse|", "detail|", "home.recommend", "catmap3|"):
                    cache_drop(_p)
                return send(res)
            except config_io.ConfigError as e:
                return self._send(e.code, json.dumps(
                    {"ok": False, "msg": e.msg}, ensure_ascii=False),
                    "application/json; charset=utf-8")

        if path == "/api/history":
            key = b.get("key") or ""
            if not key:
                return send({"ok": False, "msg": "缺 key"})
            touch_history(b.get("kind") or "online", key, profile=self.me()["id"],
                          title=b.get("title", ""), cover=b.get("cover", ""),
                          source=b.get("source", ""), ep=b.get("ep", ""),
                          url=b.get("url", ""), position=b.get("position", 0),
                          duration=b.get("duration", 0), genre=b.get("genre", ""),
                          year=b.get("year", ""))
            return send({"ok": True})
        if path == "/api/fav":
            key = b.get("key") or ""
            if not key:
                return send({"ok": False, "msg": "缺 key"})
            on = toggle_fav(b.get("kind") or "online", key, b.get("title", ""),
                            b.get("cover", ""), b.get("payload", ""),
                            profile=self.me()["id"])
            return send({"ok": True, "fav": on})
        if path == "/api/fav/delete":
            key = b.get("key") or ""
            if not key:
                return send({"ok": False, "msg": "缺 key"})
            delete_fav(b.get("kind") or "online", key, profile=self.me()["id"])
            return send({"ok": True})
        if path == "/api/history/delete":
            key = b.get("key") or ""
            if not key:
                return send({"ok": False, "msg": "缺 key"})
            delete_history(b.get("kind") or "online", key, profile=self.me()["id"])
            return send({"ok": True})
        if path == "/api/live/check":
            return send(live.check_channels(b.get("group") or ""))
        if path == "/api/live/add":
            u = (b.get("url") or "").strip()
            if not u.startswith("http"):
                return send({"ok": False, "msg": "地址无效"})
            nm = (b.get("name") or "自定义直播源").strip()
            add_source("live", nm, u, type_=0, pri=5)
            n = live.refresh_live(nm, u)
            return send({"ok": True, "msg": "已导入 %d 个频道" % n})
        if path == "/api/live/refresh":
            check = bool(b.get("check"))
            n = live.refresh_live()
            if not check:
                return send({"ok": True, "msg": "已刷新 %d 个频道" % n})
            # 同步刷新也走同一个上限：超过 PROBE_LIMIT 的部分不测，
            # 由 truncated 标出来，免得接口卡上几分钟才返回。
            c = live.check_channels("", limit=live.PROBE_LIMIT, timeout=5)
            pruned = live.prune_dead(3)
            live.pref_write("live.auto.last", str(int(time.time())))
            live.pref_set_json("live.auto.result", {
                "at": int(time.time()), "fetched": n, "checked": c["checked"],
                "ok": c["ok"], "dead": c["dead"], "pruned": pruned, "manual": True,
            })
            tail = "（共 %d 条，本次只测前 %d 条）" % (c["total"], c["checked"]) \
                if c["truncated"] else ""
            return send({"ok": True, "checked": c, "pruned": pruned,
                         "msg": "刷新 %d，检测 %d，可用 %d，清理 %d%s" % (
                             n, c["checked"], c["ok"], pruned, tail)})
        if path == "/api/live/auto":
            live.set_auto(bool(b.get("enabled")))
            return send({"ok": True, "status": live.auto_status()})
        if path == "/api/live/collect":
            started = live.collect_async()
            return send({"ok": True, "started": started,
                         "msg": "已开始汇总，完成后会自动刷新列表" if started else "正在汇总中，请稍候"})
        if path == "/api/live/seeds":
            seeds = live.set_seeds(b.get("seeds") or [])
            return send({"ok": True, "seeds": seeds})
        if path == "/api/sources/import":
            url = (b.get("url") or "").strip()
            text = (b.get("json") or "").strip()
            if not url and not text:
                return send({"ok": False, "msg": "填一个配置地址，或直接粘贴 JSON"})
            try:
                res = import_config(url=url or None, text=text or None)
                return send(res)
            except Exception as e:
                return send({"ok": False, "msg": "导入失败：%s" % str(e)[:160]})
        if path == "/api/sources":
            name = (b.get("name") or "").strip()
            url = (b.get("url") or "").strip()
            if not name or not url.startswith("http"):
                return send({"ok": False, "msg": "名称和接口地址都要填"})
            kind = b.get("kind") or "cms"
            add_source(kind, name, url, type_=int(b.get("type") or 1),
                       pri=int(b.get("pri") or 5), cat=b.get("cat") or "综合")
            if kind == "live":
                live.refresh_live(name, url)
            return send({"ok": True, "msg": "已添加"})
        if path == "/api/sources/toggle":
            set_enabled(int(b.get("id") or 0), bool(b.get("enabled")))
            return send({"ok": True})
        if path == "/api/sources/pri":
            set_pri(int(b.get("id") or 0), int(b.get("pri") or 5))
            return send({"ok": True})
        if path == "/api/sources/cat":
            set_cat(int(b.get("id") or 0), b.get("cat") or "综合")
            return send({"ok": True})
        if path == "/api/sources/delete":
            sid = int(b.get("id") or 0)
            site = source_get(sid)
            if site and site["kind"] == "live":
                live.clear_source(site["name"])
            remove_source(sid)
            return send({"ok": True, "msg": "已删除"})
        if path == "/api/sources/discover":
            started = discover.run_async()
            return send({"ok": True, "started": started,
                         "msg": "已开始发现，约需 1 分钟" if started else "正在发现中"})
        if path == "/api/sources/test":
            site = source_get(int(b.get("id") or 0))
            if not site:
                return send({"ok": False, "msg": "片源不存在"})
            return send(test_source(site))
        if path == "/api/add":
            mg = b.get("magnet") or ""
            if not mg.startswith("magnet:"):
                return send({"ok": False, "msg": "没收到有效的磁力链接"})
            ok, msg = QBT.add(mg, b.get("category") or "电影")
            return send({"ok": ok, "msg": msg})
        if path == "/api/torrent":
            hh = b.get("hash") or ""
            act = b.get("act") or ""
            if not hh or act not in ("pause", "resume", "delete"):
                return send({"ok": False, "msg": "参数错误"})
            ok, msg = QBT.action(hh, act)
            return send({"ok": ok, "msg": msg})
        if path == "/api/music/config":
            try:
                music.save_config(b)
                return send({"ok": True, "config": music.get_config(),
                             "status": music.status()})
            except Exception as e:
                return send({"ok": False, "msg": str(e)[:160]})
        if path == "/api/music/test":
            if (b.get("provider") or "") == "local":
                # 只预览，不落配置：用户没点保存前不该改动现有设置
                idx = music.local_index(force=True, root=b.get("dir") or "")
                return send({"ok": not idx.get("error"),
                             "msg": idx.get("error") or "索引到 %d 张专辑 / %d 首歌" % (
                                 len(idx["albums"]), sum(a["songs"] for a in idx["albums"]))})
            return send(music.subsonic_ping(b.get("subsonic") or None))
        return send({"ok": False, "msg": "not found"})
