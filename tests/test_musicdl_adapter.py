# -*- coding: utf-8 -*-
"""musicdl adapter 的三端契约测试。

用假的 SongInfo / MusicClient 跑真实 HTTP 路由，钉住几件改坏不易察觉的事：
  * 歌曲 id 必须是纯数字（Web 后端 musicbox.stream_target() 的硬约束）
  * /meting?type=url 必须 302 到绝对地址（App 用 resolveRedirect 读 Location）
  * /stream 必须支持 Range（手机/TV 的 ExoPlayer 要拖进度）
  * 歌词同时满足 Web（纯 LRC）与 App（{lrc:{lyric}}）
"""
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "musicdl-adapter" / "app.py"


@dataclass
class FakeSongInfo:
    source: str = "FakeClient"
    identifier: str = "song-1"
    song_name: str = "测试歌曲"
    singers: str = "测试歌手"
    album: str = "测试专辑"
    cover_url: str = "https://example.com/cover.jpg"
    lyric: str = "[00:00.00]测试歌词"
    ext: str = "mp3"
    duration_s: int = 0
    download_url: str = ""
    download_url_status: dict = field(default_factory=dict)
    default_download_headers: dict = field(default_factory=dict)
    default_download_cookies: dict = field(default_factory=dict)
    protocol: str = "HTTP"
    episodes: object = None
    work_dir: str = "./"
    _save_path: str = None

    def todict(self):
        return {
            "source": self.source, "identifier": self.identifier,
            "song_name": self.song_name, "singers": self.singers,
            "album": self.album, "cover_url": self.cover_url,
            "lyric": self.lyric, "ext": self.ext,
            "download_url": self.download_url,
            "download_url_status": self.download_url_status,
            "default_download_headers": self.default_download_headers,
            "default_download_cookies": self.default_download_cookies,
            "protocol": self.protocol, "episodes": self.episodes,
            "work_dir": self.work_dir, "_save_path": self._save_path,
        }

    @classmethod
    def fromdict(cls, data):
        return cls(**data)


class FakeMusicClient:
    def search(self, keyword, num_threadings=1, request_overrides=None, rule=None):
        return [FakeSongInfo()] if keyword else []

    def parseplaylist(self, url, request_overrides=None):
        return [FakeSongInfo()]

    def download(self, song_infos, num_threadings=1, request_overrides=None, auto_supplement_song=False):
        for song in song_infos:
            path = Path(song._save_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"0123456789")
        return song_infos


class FakeClient:
    def __init__(self):
        self.music_sources = ["FakeClient"]
        self.music_clients = {"FakeClient": FakeMusicClient()}
        self.requests_overrides = {"FakeClient": {}}
        self.clients_threadings = {"FakeClient": 1}
        self.search_rules = {"FakeClient": {}}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class TestMusicdlAdapter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        playlist = {
            "name": "我的测试歌单",
            "url": "https://music.163.com/playlist?id=1",
            "category": "我的歌单",
        }
        Path(cls.tmp.name, "playlists.json").write_text(json.dumps([playlist]), encoding="utf-8")

        cls.env_patcher = mock.patch.dict(os.environ, {
            "MUSICDL_CACHE_DIR": str(Path(cls.tmp.name) / "cache"),
            "MUSICDL_PLAYLISTS": str(Path(cls.tmp.name) / "playlists.json"),
            "MUSICDL_SOURCES": "FakeClient",
            "MUSICDL_ADAPTER_HOST": "127.0.0.1",
            "MUSICDL_ADAPTER_PORT": "0",
            # 默认关掉网易公开接口，单元测试不依赖外网；真歌单路径另有假响应测试
            "MUSICDL_NETEASE_PLAYLISTS": "0",
            "MUSICDL_QQ_CHARTS": "0",
            "MUSICDL_BODIAN": "0",
        })
        cls.env_patcher.start()

        utils = types.ModuleType("musicdl.modules.utils")
        utils.SongInfo = FakeSongInfo
        modules = types.ModuleType("musicdl.modules")
        modules.MusicClientBuilder = types.SimpleNamespace(
            REGISTERED_MODULES={"FakeClient": object})
        pkg = types.ModuleType("musicdl")
        pkg.musicdl = types.SimpleNamespace(MusicClient=object)
        cls.modules_patcher = mock.patch.dict(sys.modules, {
            "musicdl": pkg, "musicdl.modules": modules, "musicdl.modules.utils": utils,
        })
        cls.modules_patcher.start()

        spec = importlib.util.spec_from_file_location("musicdl_adapter_under_test", APP_PATH)
        cls.adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.adapter)

        cls.client_patcher = mock.patch.object(cls.adapter, "music_client", lambda: FakeClient())
        cls.client_patcher.start()

        cls.server = cls.adapter.Server(("127.0.0.1", 0), cls.adapter.Handler)
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.opener = urllib.request.build_opener(NoRedirect)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.adapter.STORE.db.close()
        cls.client_patcher.stop()
        cls.modules_patcher.stop()
        cls.env_patcher.stop()
        cls.tmp.cleanup()

    def get(self, path, headers=None, method="GET"):
        req = urllib.request.Request(self.base + path, headers=headers or {}, method=method)
        try:
            with self.opener.open(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            body = exc.read()
            exc.close()
            return exc.code, dict(exc.headers), body

    def sid(self):
        status, _, body = self.get("/netease/search/song?keywords=" + urllib.parse.quote("测试"))
        self.assertEqual(status, 200)
        rows = json.loads(body)
        self.assertEqual(len(rows), 1)
        return rows[0]["id"]

    def test_search_contract(self):
        status, _, body = self.get("/netease/search/song?keywords=" + urllib.parse.quote("测试"))
        self.assertEqual(status, 200)
        row = json.loads(body)[0]
        self.assertTrue(row["id"].isdigit())
        self.assertEqual(row["name"], "测试歌曲")
        self.assertEqual(row["artist"], "测试歌手")
        self.assertTrue(row["pic"].startswith(self.base + "/cover?id="))

    def test_playlist_and_categories(self):
        pid = self.adapter.numeric_id("playlist|https://music.163.com/playlist?id=1")
        status, _, body = self.get("/meting?server=netease&type=playlist&id=" + pid)
        self.assertEqual(status, 200)
        detail = json.loads(body)
        self.assertEqual(detail["name"], "我的测试歌单")
        self.assertTrue(detail["tracks"][0]["id"].isdigit())

        status, _, body = self.get("/getPlaylistCategory")
        self.assertEqual(status, 200)
        cats = json.loads(body)
        self.assertEqual(cats[0]["category"][0]["sub"][0]["id"], pid)

        # Web 前端会把分类树里子分类的 id 原样传回 type：必须能按歌单 id 命中，
        # 否则「分类歌单」会一直显示空列表。
        status, _, body = self.get("/netease/playlist/category?type=" + pid)
        self.assertEqual(status, 200)
        self.assertEqual([r["id"] for r in json.loads(body)], [pid])

        status, _, body = self.get("/netease/playlist/category?type=" + urllib.parse.quote("我的歌单"))
        self.assertEqual(status, 200)
        self.assertEqual([r["id"] for r in json.loads(body)], [pid])

    def test_home_sections(self):
        status, _, body = self.get("/netease/home/sections?limit=2&size=4")
        self.assertEqual(status, 200)
        sections = json.loads(body)
        self.assertTrue(sections)
        first = sections[0]
        self.assertTrue(first["name"])
        self.assertIn("/cover?text=", first["cover"])
        self.assertTrue(first["tracks"][0]["id"].isdigit())
        self.assertTrue(first["tracks"][0]["pic"].startswith(self.base + "/cover?id="))

        # 第二次读的是缓存：历史上这里因为把缓存列表当字典取下标而 500。
        status, _, body = self.get("/netease/home/sections?limit=2&size=4")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)), len(sections))

    def fake_netease(self, path, data=None, params=None, timeout=None):
        if path.endswith("/personalized/playlist"):
            return {"result": [{"id": 638864394, "name": "真歌单A",
                                "picUrl": "https://p1.music.126.net/a.jpg",
                                "trackCount": 96, "playCount": 123456}]}
        if path.endswith("/playlist/list"):
            return {"playlists": [{"id": 2312165875, "name": "华语真歌单",
                                   "coverImgUrl": "https://p1.music.126.net/b.jpg",
                                   "trackCount": 99, "playCount": 654321}]}
        if path.endswith("/playlist/detail"):
            pid = str((data or {}).get("id") or "")
            return {"playlist": {"id": int(pid), "name": "热歌榜",
                                 "coverImgUrl": "https://p1.music.126.net/c.jpg",
                                 "trackCount": 200, "description": "官方榜单",
                                 "trackIds": [{"id": 11}, {"id": 12}]}}
        if path.endswith("/song/detail"):
            return {"songs": [
                {"id": 11, "name": "第一首", "ar": [{"name": "甲"}],
                 "al": {"name": "专辑一", "picUrl": "https://p1.music.126.net/d.jpg"},
                 "dt": 200000},
                {"id": 12, "name": "第二首", "ar": [{"name": "乙"}], "al": {}, "dt": 180000},
            ]}
        if path.endswith("/song/lyric"):
            return {"lrc": {"lyric": "[00:01.00]真歌词"}}
        raise AssertionError("未预期的接口: " + path)

    def test_netease_real_playlists(self):
        """歌单发现必须走网易真接口：真封面、真曲目数，而不是关键词虚拟歌单。"""
        a = self.adapter
        a._NCACHE.clear()
        a._CHART_SEC.update({"at": 0, "data": None})
        with mock.patch.object(a, "NETEASE_ENABLED", True), \
                mock.patch.object(a, "netease_json", self.fake_netease):
            status, _, body = self.get("/netease/playlist/recommend?limit=2")
            self.assertEqual(status, 200)
            rows = json.loads(body)
            self.assertEqual(rows[0]["name"], "真歌单A")
            self.assertEqual(rows[0]["trackCount"], 96)
            self.assertEqual(rows[0]["playCount"], 123456)
            self.assertTrue(rows[0]["id"].isdigit())
            self.assertIn("/cover?url=", rows[0]["coverImgUrl"])

            # 分类树给的是网易的分类名，不是歌单 id
            status, _, body = self.get("/getPlaylistCategory")
            cats = json.loads(body)[0]["category"]
            self.assertEqual(cats[0]["name"], "语种")
            self.assertEqual(cats[0]["sub"][0]["id"], "华语")

            status, _, body = self.get("/netease/playlist/category?type=" + urllib.parse.quote("华语"))
            self.assertEqual(json.loads(body)[0]["name"], "华语真歌单")

            # 短数字 id 必须当成网易真歌单，曲目来自批量 song/detail
            status, _, body = self.get("/meting?server=netease&type=playlist&id=3778678")
            detail = json.loads(body)
            self.assertEqual(detail["name"], "热歌榜")
            self.assertEqual(detail["trackCount"], 200)
            self.assertEqual([t["name"] for t in detail["tracks"]], ["第一首", "第二首"])
            sid = detail["tracks"][0]["id"]
            self.assertTrue(sid.isdigit())

            # 真歌单曲目没有 musicdl 客户端，歌词要按需从网易歌词接口补
            status, _, body = self.get("/lyric?id=" + sid)
            self.assertIn("真歌词", json.loads(body)["lrc"]["lyric"])

            # 精选栏走榜单，且是真封面
            status, _, body = self.get("/netease/home/sections?limit=1&size=5")
            sec = json.loads(body)[0]
            self.assertEqual(sec["name"], "网易热歌榜")
            self.assertEqual(sec["trackCount"], 200)
            self.assertIn("/cover?url=", sec["cover"])

    def fake_qq(self, payload, timeout=None):
        req = next(r for r in payload.values() if isinstance(r, dict) and r.get("module"))
        if req.get("module") == "musicToplist.ToplistInfoServer":
            return {"req_0": {"data": {"songInfoList": [
                {"mid": "qqmid1", "name": "QQ第一首", "singer": [{"name": "丙"}],
                 "album": {"name": "QQ专辑", "mid": "alb1"}, "interval": 210},
            ]}}}
        if req.get("module") == "music.srfDissInfo.DissInfo":
            self.assertEqual(req["param"]["disstid"], 26)
            return {"req_1": {"data": {
                "dirinfo": {"title": "QQ真歌单", "desc": "匿名可读", "songnum": 2},
                "songlist": [
                    {"mid": "qqmid2", "name": "QQ歌二", "singer": [{"name": "丁"}],
                     "album": {"name": "Q专辑", "mid": "alb2"}, "interval": 180},
                ]}}}
        raise AssertionError("未预期的 QQ 接口: %r" % req)

    def test_qq_multi_source(self):
        """QQ 只做发现：榜单/歌单/曲目来自 QQ，播放时才跨源找回网易。"""
        a = self.adapter
        a._NCACHE.clear()
        a._CHART_SEC.update({"at": 0, "data": None})
        with mock.patch.object(a, "QQ_ENABLED", True), \
                mock.patch.object(a, "NETEASE_ENABLED", False), \
                mock.patch.object(a, "qq_request", self.fake_qq):
            status, _, body = self.get("/netease/home/sections?limit=1&size=5")
            self.assertEqual(status, 200)
            sec = json.loads(body)[0]
            self.assertEqual(sec["name"], "QQ热歌榜")
            self.assertTrue(sec["id"].isdigit())
            self.assertIn("/cover?url=", sec["cover"])
            self.assertEqual(sec["tracks"][0]["name"], "QQ第一首")

            # 18 位哈希 id 必须能反查回 QQ disstid，点进歌单才有曲目
            status, _, body = self.get("/meting?server=netease&type=playlist&id=" + sec["id"])
            self.assertEqual(status, 200)
            detail = json.loads(body)
            self.assertEqual(detail["name"], "QQ真歌单")
            self.assertEqual([t["name"] for t in detail["tracks"]], ["QQ歌二"])
            self.assertTrue(detail["tracks"][0]["id"].isdigit())

    def fake_qq_legacy(self, path, params):
        params = params or {}
        if path.endswith("fcg_get_diss_tag_conf.fcg"):
            return {"data": {"categories": [
                {"categoryGroupName": "语种", "items": [
                    {"categoryId": 165, "categoryName": "国语", "usable": 1},
                    {"categoryId": 166, "categoryName": "粤语", "usable": 1}]},
                {"categoryGroupName": "流派", "items": [
                    {"categoryId": 6, "categoryName": "流行", "usable": 1}]},
            ]}}
        if path.endswith("fcg_get_diss_by_tag.fcg"):
            sin = int(params.get("sin") or 0)
            ein = int(params.get("ein") or 0)
            return {"data": {"sum": 100, "list": [
                {"dissid": "qq%d" % (sin + i), "dissname": "QQ歌单%d" % (sin + i),
                 "imgurl": "http://qpic.y.qq.com/music_cover/x.jpg", "listennum": 10}
                for i in range(ein - sin + 1)]}}
        if path.endswith("client_search_cp"):
            self.assertEqual(params.get("w"), "qqonly")
            return {"data": {"song": {"list": [
                {"songmid": "qqs1", "songname": "QQ搜一", "singer": [{"name": "戊"}],
                 "albumname": "Q专", "albummid": "qam", "interval": 200}]}}}
        raise AssertionError("未预期的 QQ 老接口: " + path)

    def test_source_switch_qq(self):
        """切换数据源：分类树、分类歌单分页、搜索都必须能只取 QQ。"""
        a = self.adapter
        a._NCACHE.clear()
        with mock.patch.object(a, "QQ_ENABLED", True), \
                mock.patch.object(a, "_qq_legacy_json", self.fake_qq_legacy):
            # QQ 分类树给官方 categoryId，前端原样传回 type
            status, _, body = self.get("/getPlaylistCategory?src=qq")
            self.assertEqual(status, 200)
            cats = json.loads(body)[0]["category"]
            self.assertEqual(cats[0]["name"], "语种")
            self.assertEqual(cats[0]["sub"][0], {"name": "国语", "id": "165"})

            # 第一页
            status, _, body = self.get(
                "/netease/playlist/category?src=qq&type=165&limit=3&offset=0")
            page1 = json.loads(body)
            self.assertEqual([r["name"] for r in page1],
                             ["QQ歌单0", "QQ歌单1", "QQ歌单2"])
            self.assertTrue(all(r["id"].isdigit() for r in page1))
            # 第二页必须换一批，而不是重复第一页
            status, _, body = self.get(
                "/netease/playlist/category?src=qq&type=165&limit=3&offset=3")
            page2 = json.loads(body)
            self.assertEqual([r["name"] for r in page2],
                             ["QQ歌单3", "QQ歌单4", "QQ歌单5"])

            # 推荐歌单切到 QQ 时只回 QQ 的歌单；现在是随机分类/偏移，不再固定第一页
            status, _, body = self.get("/netease/playlist/recommend?src=qq&limit=2")
            rows = json.loads(body)
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(r["name"].startswith("QQ歌单") for r in rows))
            self.assertTrue(all(r["id"].isdigit() for r in rows))

            # 搜索切到 QQ
            status, _, body = self.get("/netease/search/song?keywords=qqonly&src=qq")
            found = json.loads(body)
            self.assertEqual(found[0]["name"], "QQ搜一")
            self.assertEqual(found[0]["artist"], "戊")
            self.assertTrue(found[0]["id"].isdigit())

    def test_source_switch_sections(self):
        """精选栏切到 QQ 时不要混进网易/波点的榜单。"""
        a = self.adapter
        a._CHART_SRC.clear()
        with mock.patch.object(a, "QQ_ENABLED", True), \
                mock.patch.object(a, "qq_request", self.fake_qq):
            status, _, body = self.get("/netease/home/sections?src=qq&limit=2&size=4")
            self.assertEqual(status, 200)
            secs = json.loads(body)
            self.assertTrue(secs)
            self.assertEqual(secs[0]["name"], "QQ热歌榜")
            self.assertEqual(secs[0]["tracks"][0]["name"], "QQ第一首")

    def test_source_switch_musicdl(self):
        """咪咕/B站/街声/千千只做曲目搜索：各自走自己的客户端，没有榜单/分类。"""
        a = self.adapter
        a._NCACHE.clear()
        calls = []

        def fake_src_search(src, kw, limit=30):
            calls.append((src, kw, limit))
            return [FakeSongInfo(song_name="单源搜一", singers="甲",
                                 download_url="https://example.com/a.mp3")]

        with mock.patch.object(a, "source_search_songs", fake_src_search):
            for src in ("migu", "bilibili", "streetvoice", "qianqian"):
                status, _, body = self.get(
                    "/netease/search/song?keywords=abc&limit=3&src=" + src)
                self.assertEqual(status, 200)
                rows = json.loads(body)
                self.assertEqual(rows[0]["name"], "单源搜一")
                self.assertTrue(rows[0]["id"].isdigit())
        self.assertEqual([c[0] for c in calls],
                         ["migu", "bilibili", "streetvoice", "qianqian"])
        self.assertEqual(calls[0][1], "abc")

        self.assertEqual(a.pick_src("migu"), "migu")
        self.assertEqual(a.pick_src("kugou"), "all")
        # 没有榜单/歌单/分类就不要硬凑：一律回空，别拿网易或自建歌单冒充
        a._CHART_SRC.pop("migu", None)
        self.assertEqual(a.home_sections(limit=2, size=4, src="migu"), [])
        for path in ("/netease/playlist/recommend?src=migu&limit=2",
                     "/netease/playlist/category?src=migu&type=x&limit=2",
                     "/getPlaylistCategory?src=migu"):
            status, _, body = self.get(path)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), [], path)

    def test_netease_category_paging(self):
        """offset 必须真的传给上游，否则「加载更多」永远拿第一页。"""
        a = self.adapter
        a._NCACHE.clear()

        def fake_list(path, data=None, params=None, timeout=None):
            self.assertTrue(path.endswith("/playlist/list"))
            off = int((params or {}).get("offset") or 0)
            return {"playlists": [
                {"id": 5000 + off + i, "name": "第%d张" % (off + i),
                 "coverImgUrl": "", "trackCount": 5, "playCount": 1} for i in range(2)]}

        with mock.patch.object(a, "NETEASE_ENABLED", True), \
                mock.patch.object(a, "netease_json", fake_list):
            status, _, body = self.get(
                "/netease/playlist/category?type=%E5%8D%8E%E8%AF%AD&limit=2&offset=0")
            self.assertEqual([r["id"] for r in json.loads(body)], ["5000", "5001"])
            status, _, body = self.get(
                "/netease/playlist/category?type=%E5%8D%8E%E8%AF%AD&limit=2&offset=2")
            self.assertEqual([r["id"] for r in json.loads(body)], ["5002", "5003"])

    def test_audio_url_forced_https(self):
        """网易 outer 重定向到 http 的 CDN 地址会 403，必须升级成 https。"""
        a = self.adapter
        self.assertEqual(a._force_https("http://m701.music.126.net/a/b.mp3"),
                         "https://m701.music.126.net/a/b.mp3")
        self.assertEqual(a._force_https("http://example.com/a.mp3"),
                         "http://example.com/a.mp3")
        self.assertEqual(a.resolve_audio_url(""),
                         "")
        # 波点/酷我的直链同样是 http 403、https 206
        self.assertEqual(a._force_https("http://car-er.kuwo.cn/a/b.flac"),
                         "https://car-er.kuwo.cn/a/b.flac")

    def fake_bodian(self, path, params=None, timeout=None):
        params = params or {}
        if path == "/api/service/home/bang":
            return [{"moduleId": 5, "bangList": [
                {"id": 16, "name": "热歌榜", "pic": "http://bodianimgcdn.kuwo.cn/img/bang.jpg",
                 "musics": [
                     {"id": 1, "name": "波点第一首", "artist": "戊", "album": "波专辑",
                      "duration": 200,
                      "albumPic": "http://img4.kuwo.cn/star/albumcover/800/a.jpg"},
                     {"id": 2, "name": "波点第二首", "artist": "己",
                      "albumPic": "http://img4.kuwo.cn/star/albumcover/800/b.jpg"},
                 ]},
            ]}]
        if path == "/api/service/home/module":
            self.assertEqual(int(params.get("moduleId")), 2)
            return {"songList": [{
                "id": 888, "name": "波点真歌单", "pic": "http://qpic.y.qq.com/music_cover/c.jpg",
                "playNum": 4321, "sourceType": 13, "musicCount": 2,
            }]}
        if path.startswith("/api/service/playlist/info/"):
            self.assertTrue(path.endswith("/888"))
            return {"id": 888, "name": "波点真歌单", "pic": "http://qpic.y.qq.com/music_cover/c.jpg",
                    "description": "真歌单描述", "musicCount": 2, "playNum": 4321}
        if path.startswith("/api/service/playlist/") and path.endswith("/musicList"):
            self.assertEqual(str(params.get("source")), "13")
            return {"total": 2, "list": [
                {"id": 11, "name": "波歌一", "artist": "庚",
                 "albumPic": "https://img4.kuwo.cn/a.jpg"},
                {"id": 12, "name": "波歌二", "artist": "辛",
                 "albumPic": "https://img4.kuwo.cn/b.jpg"},
            ]}
        if path == "/api/search/music/list":
            return {"resultList": [
                {"id": 21, "name": "波点搜索一", "artist": "壬",
                 "albumPic": "https://img4.kuwo.cn/s.jpg"},
                {"id": 21, "name": "波点搜索一", "artist": "壬",
                 "albumPic": "https://img4.kuwo.cn/s.jpg"},
            ]}
        raise AssertionError("未预期的波点接口: " + path)

    def test_bodian_multi_source(self):
        """波点（酷我体系）：榜单、真歌单、搜索都能发现，直链要 https。"""
        a = self.adapter
        a._NCACHE.clear()
        a._CHART_SEC.update({"at": 0, "data": None})
        # 精选栏缓存是模块级共享的，测试结束必须清掉，否则会影响后续用例
        self.addCleanup(a._NCACHE.clear)
        self.addCleanup(a._CHART_SEC.update, {"at": 0, "data": None})
        with mock.patch.object(a, "BODIAN_ENABLED", True), \
                mock.patch.object(a, "NETEASE_ENABLED", False), \
                mock.patch.object(a, "QQ_ENABLED", False), \
                mock.patch.object(a, "search_many", lambda *args, **kwargs: []), \
                mock.patch.object(a, "bd_json", self.fake_bodian):
            status, _, body = self.get("/netease/home/sections?limit=1&size=5")
            self.assertEqual(status, 200)
            sec = json.loads(body)[0]
            self.assertEqual(sec["name"], "波点多榜精选")
            self.assertEqual([t["name"] for t in sec["tracks"]], ["波点第一首", "波点第二首"])
            self.assertTrue(sec["id"].isdigit())
            self.assertIn("/cover?url=", sec["cover"])

            # 精选栏的哈希 id 必须能点进详情，否则卡片点开是空列表
            status, _, body = self.get("/meting?server=netease&type=playlist&id=" + sec["id"])
            self.assertEqual(json.loads(body)["name"], "波点多榜精选")

            status, _, body = self.get("/netease/playlist/recommend?limit=5")
            rows = json.loads(body)
            pl = next(r for r in rows if r["name"] == "波点真歌单")
            self.assertTrue(pl["id"].isdigit())
            self.assertEqual(pl["playCount"], 4321)
            self.assertIn("/cover?url=", pl["coverImgUrl"])

            status, _, body = self.get("/meting?server=netease&type=playlist&id=" + pl["id"])
            self.assertEqual(status, 200)
            detail = json.loads(body)
            self.assertEqual(detail["name"], "波点真歌单")
            self.assertEqual([t["name"] for t in detail["tracks"]], ["波歌一", "波歌二"])
            self.assertTrue(detail["tracks"][0]["id"].isdigit())

            # 网易搜不到时用波点补齐，同名同歌手只留一条
            status, _, body = self.get("/netease/search/song?keywords=" + urllib.parse.quote("波点"))
            self.assertEqual(status, 200)
            self.assertEqual([r["name"] for r in json.loads(body)], ["波点搜索一"])

    def fake_multi_sources(self):
        """三个假音源：A 两首（其中一首同名）、B 一首重复 + 一首独有、C 一首无关。"""

        def src_client(source, rows, delay=0.0):
            class SrcMusicClient:
                def search(inner, keyword, num_threadings=1, request_overrides=None, rule=None):
                    time.sleep(delay)
                    return [FakeSongInfo(source=source, identifier=i, song_name=name, singers=artist)
                            for i, name, artist in rows]
            return SrcMusicClient()

        names = ["SrcA", "SrcB", "SrcC"]
        clients = {
            "SrcA": src_client("SrcA", [("a1", "晴天", "周杰伦"), ("a2", "晴天remix", "周杰伦")], 0.05),
            "SrcB": src_client("SrcB", [("b1", "晴天", "周杰伦"), ("b2", "晴天", "别人")], 0.02),
            "SrcC": src_client("SrcC", [("c1", "晴天", "某人"), ("c2", "扎西德勒", "无关歌手")], 0.01),
        }
        return types.SimpleNamespace(
            music_sources=names, music_clients=clients,
            requests_overrides={s: {} for s in names},
            clients_threadings={s: 1 for s in names},
            search_rules={s: {} for s in names},
        )

    def test_multi_source_search_merge(self):
        """搜索必须合并多源：不是第一个返回的源赢，也不能不限量地让一个源占满。"""
        a = self.adapter
        multi = self.fake_multi_sources()
        names = list(multi.music_sources)
        with mock.patch.object(a, "music_client", lambda: multi):
            rows = a.search_many("晴天", 6, sources=names)
        self.assertEqual(len(rows), 5)
        self.assertEqual({s.source for s in rows}, {"SrcA", "SrcB", "SrcC"})
        keys = [(a._norm_title(s.song_name), a._norm_title(s.singers)) for s in rows]
        self.assertEqual(len(keys), len(set(keys)), "同一首周杰伦只能出现一次")

        # 路由层：网易/波点关闭时，结果来自所有可用音源，且与关键词无关的补充结果被丢掉
        with mock.patch.object(a, "music_client", lambda: multi), \
                mock.patch.object(a, "SOURCES", names), \
                mock.patch.object(a, "NETEASE_ENABLED", False), \
                mock.patch.object(a, "BODIAN_ENABLED", False):
            status, _, body = self.get("/netease/search/song?keywords=" + urllib.parse.quote("晴天") + "&limit=6")
        self.assertEqual(status, 200)
        titles = [r["name"] for r in json.loads(body)]
        self.assertEqual(len(titles), 4)
        self.assertIn("晴天remix", titles)
        self.assertNotIn("扎西德勒", titles)
        self.assertTrue(all(r["id"].isdigit() for r in json.loads(body)))

    def test_virtual_shelf_cover(self):
        # 虚拟歌单没有真实封面，必须由 adapter 画一张 SVG；否则音乐页是一屏黑块。
        status, headers, body = self.get("/cover?text=" + urllib.parse.quote("华语热歌"))
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/svg+xml")
        self.assertIn(b"<svg", body)

        if not self.adapter.VIRTUAL_ENABLED:
            self.skipTest("虚拟歌单已关闭")
        status, _, body = self.get("/netease/playlist/recommend?limit=30")
        self.assertEqual(status, 200)
        shelf = next(p for p in json.loads(body) if p["name"] == "华语热歌")
        self.assertIn("/cover?text=", shelf["coverImgUrl"])
        self.assertNotIn("url=", shelf["coverImgUrl"])

    def test_url_redirect_stream_range(self):
        sid = self.sid()
        status, headers, _ = self.get("/meting?server=netease&type=url&id=" + sid)
        self.assertEqual(status, 302)
        self.assertIn("/stream?id=" + sid, headers["Location"])
        self.assertTrue(headers["Location"].startswith("http"))

        status, headers, body = self.get("/stream?id=" + sid, method="HEAD")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Accept-Ranges"], "bytes")
        self.assertEqual(headers["Content-Length"], "10")

        status, headers, body = self.get("/stream?id=" + sid, headers={"Range": "bytes=0-3"})
        self.assertEqual(status, 206)
        self.assertEqual(headers["Content-Range"], "bytes 0-3/10")
        self.assertEqual(body, b"0123")

    def test_lyric_both_contracts(self):
        sid = self.sid()
        status, _, body = self.get("/lyric?id=" + sid)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["lrc"]["lyric"], "[00:00.00]测试歌词")

        status, _, body = self.get("/meting?server=netease&type=lrc&id=" + sid)
        self.assertEqual(status, 200)
        self.assertEqual(body.decode("utf-8"), "[00:00.00]测试歌词")

    def test_audio_mime_sniff(self):
        """各源落盘扩展名不可靠（千千的 FLAC 存成 .mp3），流响应要按文件头给 MIME。"""
        a = self.adapter
        f = Path(self.tmp.name) / "fake.mp3"
        f.write_bytes(b"fLaC" + b"\0" * 8)
        self.assertEqual(a.sniff_mime(f), "audio/flac")
        f.write_bytes(b"OggS" + b"\0" * 8)
        self.assertEqual(a.sniff_mime(f), "audio/ogg")
        f.write_bytes(b"ID3\x03\x00" + b"\0" * 6)
        self.assertEqual(a.sniff_mime(f), "audio/mpeg")
        self.assertIsNone(a.sniff_mime(Path(self.tmp.name) / "missing.mp3"))

    def test_numeric_id_and_range(self):
        sid = self.adapter.numeric_id("playlist|abc")
        self.assertTrue(sid.isdigit())
        self.assertEqual(self.adapter.parse_range("bytes=0-4", 10), (0, 4))
        self.assertEqual(self.adapter.parse_range("bytes=-3", 10), (7, 9))
        self.assertIsNone(self.adapter.parse_range(None, 10))
        with self.assertRaises(ValueError):
            self.adapter.parse_range("bytes=10-20", 10)


if __name__ == "__main__":
    unittest.main()
