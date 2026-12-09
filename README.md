# 放映室 · Private Screening

**中文** · [English](README.en.md)

版本 **0.15.0** · Web / Android 手机 / Android TV 三端同源

> **空壳播放器。** 程序不含片源、频道、音乐接口与预置配置；仓库内没有媒体文件，也没有内容地址。
> 内容源由使用者自行提供，首次启动界面为空属预期。

## 目录

[1. 项目定位](#1-项目定位) · [2. 功能](#2-功能) · [3. 三端](#3-三端) · [4. 架构](#4-架构) ·
[5. 截图](#5-截图) · [6. 部署](#6-部署) · [7. 首次使用](#7-首次使用) · [8. 运行参数](#8-运行参数) ·
[9. 项目结构](#9-项目结构) · [10. 开发与测试](#10-开发与测试) · [11. 许可与声明](#11-许可与声明)

---

## 1. 项目定位

| 项 | 说明 |
|---|---|
| 是什么 | 影视 / 直播 / 音乐的统一播放前端，附配置分发与自升级后端 |
| 不是什么 | 不采集、不存储、不分发作品，不提供资源订阅 |
| 内容来源 | 使用者自备的采集站接口、直播列表、音乐服务 |
| 预置配置 | 无，零内置连接信息 |
| 账户 | 无登录、无 PIN |
| 运行方式 | 零构建，`python3 app.py` 即可，无需 pip / Node / 打包 |
| 离线 | App：本地主库，NAS 关机后可搜索、浏览与播放；Web：靠 service worker 保住界面壳，内容仍需 NAS 在线 |
| 性质 | 个人自用，附带开源 |

---

## 2. 功能

### 2.1 影视

| 能力 | 说明 |
|---|---|
| 聚合搜索 | 并发查询全部片源，同名影片合并，列出全部线路 |
| 多线路播放 | 线路标注画质（4K / 1080P / 720P / HD），失败自动切换 |
| 剧集连载 | 按集排列；换线路保留进度；播完自动接续 |
| 片库浏览 | 电影 / 剧集 / 动漫 / 综艺 / 纪录片分栏，可按年份、地区、单源筛选 |
| 片源管理 | TVBox 配置地址批量导入、优先级排序、单源测试与启停（Web） |
| 下载 | 接入自建 qBittorrent；磁力结果带做种数，一键提交（Web） |

### 2.2 电视直播

| 能力 | 说明 |
|---|---|
| 导入与分组 | M3U / TXT 导入，自动分组，同名频道合并多线路 |
| 探活 | 一键检测；失效频道标记保留 |
| 每日汇总 | 每日抓取候选源，合并去重并探活，仅保留可播放频道 |
| 维护 | 分组查看、手动刷新、批量探活（Web） |

### 2.3 音乐

| 能力 | 说明 |
|---|---|
| 曲库 | 本地目录 ID3 / FLAC、Subsonic 兼容服务（Navidrome / Airsonic / Gonic）、在线歌单 |
| 发现 | 推荐与分类歌单、专辑墙、歌手、在线搜索 |
| 播放 | 队列、循环模式、滚动歌词、播放模式记忆 |
| 音效 | Web 为 10 段均衡器与 8 组预设；电视预设按设备频段适配 |
| 三端形态 | 手机为黑胶唱片与逐行歌词；电视为左唱片右歌词，方向键切歌 |

### 2.4 播放器

| 能力 | 说明 |
|---|---|
| 手势与遥控 | 单击暂停 / 播放，双击全屏；电视使用方向键、OK、BACK |
| 断点续播 | 进度按秒记录，下次从断点继续 |
| 缓冲态 | 模糊海报 + 跳动波点 + 实时速率 |
| 画中画 | 小窗播放时可继续浏览、搜索、换片 |
| 字幕 | App：内嵌字幕轨切换，支持本地 SRT / VTT / ASS / TTML，按「片名 + 集」记忆，四档字号；Web：外挂 SRT / VTT / ASS，同一集再进来自动恢复，四档字号 |
| 音轨 | App：多音轨手动切换 |
| 跳过片头片尾 | 按剧记录区间（默认片头 90 秒、片尾关闭，侧栏可改档位）；片头显示跳过按钮，片尾提示下一集与倒计时；只存本机 |

### 2.5 投屏

手机发起，电视原位播放并向手机回报状态，不镜像画面。通道按可用性自动选择：

| 通道 | 接入方式 | 能力 |
|---|---|---|
| NAS 中转 | 两端连接同一台 NAS | 全功能：倍速、音量、进度回读；支持跨网段 |
| 局域网直投 | 同网段自动发现 | 全功能；不经 NAS |
| DLNA | 电视作为标准 DLNA 渲染器 | 播放 / 暂停 / 拖动 / 停止；不回读进度 |

局域网发现被拦截时可扫码配对（电视显示二维码与配对码）或手动输入地址。

### 2.6 管理

| 能力 | 说明 |
|---|---|
| 配置备份 | 导出完整配置或仅片源；导入前预览、写前备份、可回滚 |
| 配置分享 | 片源、直播源、音乐与界面偏好打包为单个 JSON |
| 配置分发 | NAS 下发配置包；App 启动时后台更新，内容未变不重绘 |
| 下载任务 | 暂停 / 继续 / 删除，状态自动刷新 |
| 自检 | 后端连通性、片源可用性、版本信息 |
| 内网自升级 | 启动时检查新版本，校验后拉起系统安装器 |

---

## 3. 三端

| | PC 浏览器 | 手机 App | 电视 App |
|---|---|---|---|
| 包名 | —（浏览器访问） | `com.projectionroom.app` | `com.projectionroom.tv` |
| 定位 | 管理台 + 消费端 | 随身消费端 | 大屏消费端 |
| 输入 | 键鼠 | 触摸 | 遥控器 |
| 浏览 / 搜索 / 播放 | ✅ | ✅ | ✅ |
| 收藏 / 播放记录 | ✅ | ✅ | ✅ |
| 音乐 | ✅ 完整 | ✅ 完整 | ✅ 完整（含音效预设） |
| 投屏 | 接收端控制 | ✅ 发射端 | 接收端 |
| 配置 | ✅ 全部入口 | 订阅源 + 导入导出 | 订阅源 + 导入导出 |
| 下载 / 定时备份 | ✅ 下载 + 每日自动快照 | ❌ | ❌ |

手机为四个 tab（影视 / 直播 / 音乐 / 我的）；电视仅用 BACK 返回，页面不设可聚焦返回键，初始焦点落在首个可操作项。

---

## 4. 架构

Web 运行于 NAS，App 运行于设备；两者共享协议与配置，不共享运行时。

### 4.1 分层

```
PC 浏览器                手机 App                     电视 App
static/app/             ui-phone + app-phone         ui-tv + app-tv
零构建原生 ESM                │                            │
     │                   ┌────┴────────────────────────────┴────┐
     │                   │ ui-media  播放器 / 音乐 / 直播（共用） │
     │                   │ data      存储 / 同步 / 配对 / DLNA   │
     │                   │ core      纯 Kotlin：协议 / 合并 / 归一│
     │                   └─────────────────────────────────────┘
server/（Python 标准库，无框架、无 pip）
```

| 层 | 位置 | 职责 |
|---|---|---|
| 协议 | `native/core` | MacCMS 解析、跨源合并、片名归一、画质分档、投屏报文 |
| 平台 | `native/data` | 存储、配置包、NAS 闸门、收藏同步、局域网发现、DLNA |
| 视觉底座 | `native/ui-kit` | 主题、图标、骨架、背景 |
| 共用页面 | `native/ui-media` | 播放器、音乐库、直播库 |
| 端页面 | `ui-phone` / `ui-tv` | 手势交互 / 10-foot 焦点环 |
| Web | `static/app` + `server/` | 与 App 相同的 `/api/*` 语义 |

依赖方向单向：端页面 → 共用页面 → 视觉底座 → 平台层 → 协议层。

### 4.2 NAS 职责

| 职责 | 端点 |
|---|---|
| 同步 | `/api/fav` `/api/history` `/api/library` |
| 投射 | `/api/cast/*` |
| 更新 | `/api/app/latest` `/api/app/download` |
| 配置 | `/api/config/bundle` |

其余为资源加载（首页、片库、搜索、详情、线路、播放、封面、音乐），由客户端直连源站。
Web 端 HLS 经 `/api/proxy` 同源转发以绕过跨域限制。

### 4.3 本地数据

| 数据 | 主库 | 同步 |
|---|---|---|
| 片源 / 直播 / 音乐配置 | NAS | 比对版本号后重写 |
| 收藏 | 本地 | 写本地，后台推送 |
| 播放记录 | 本地 | 写本地，后台推送 |
| 首页推荐 | 本地聚合 | 快照 15 分钟后重算 |
| 投屏进度 | 电视 | 实时回报手机 |

配置与缓存均存本地，NAS 离线时首页、搜索与播放不受影响。

### 4.4 发现与配对

```
手机首次启动 ──► UDP 广播 PROOM_DISCOVER 至 8897 ──► NAS discovery_loop 返回 PROOM_OFFER
手机 ⇄ 电视 ──► 同网段 UDP 应答（局域网直投，不经 NAS）
                └─ 被拦截时：电视显示二维码与配对码，手机扫码直连
```

配对结果写入本地设置，后续不再依赖 NAS 在线。

---

## 5. 截图

截图仅展示界面结构与配置、配对流程，不含内容源数据与第三方作品信息。

配置备份与分享（导入前预览，写前自动备份）：

![配置备份](docs/screenshot-backup.png)

电视扫码配对（局域网自动发现被拦截时的直连方式）：

<p>
<img src="docs/screenshot-app-tv-pair.png" width="560" alt="电视扫码配对">
</p>

---

## 6. 部署

### 6.1 直接运行

```bash
git clone https://github.com/saury91/nas-screening.git
cd nas-screening
python3 app.py
```

打开 `http://127.0.0.1:8899`。首次启动自动建库，首页与五个分类的后台预热约需半分钟。

### 6.2 Docker

```bash
docker build -t projection-room .

docker run -d --name projection-room --restart unless-stopped --network host \
  -e DB_PATH=/data/media.db \
  -v /你的数据目录:/data \
  projection-room
```

接入 qBittorrent 与本地音乐目录：

```bash
docker run -d --name projection-room --restart unless-stopped --network host \
  -e DB_PATH=/data/media.db \
  -e QBT_URL=http://127.0.0.1:8080 \
  -e QBT_USER=<用户名> \
  -e QBT_PASS=<密码> \
  -e MUSIC_DIR=/music \
  -v /你的数据目录:/data \
  -v /你的音乐目录:/music:ro \
  projection-room
```

### 6.3 客户端构建

```bash
cd native
./gradlew :app-tv:assembleDebug      # 电视：native/app-tv/build/outputs/apk/debug/
./gradlew :app-phone:assembleDebug   # 手机：native/app-phone/build/outputs/apk/debug/
adb install -r <apk 路径>
```

JDK 17、compileSdk 35。APK 使用仓库内固定密钥签名（`native/keystore/proom.jks`，密码 `proom-release`），任意构建产物可相互覆盖升级；该密钥为公开信息，不提供安全强度。需要独立签名时使用 `PROOM_KEYSTORE`、`PROOM_KEYSTORE_PASS` 替换。

TV 首次安装需允许「安装未知应用」。

---

## 7. 首次使用

> 8899 默认无鉴权，仅适用于内网，不应直接暴露到公网。需要外网访问时，请在前置反向代理上添加鉴权。

安装包不含任何内容源，首次打开显示「还没有片源」属预期。配置顺序：

1. **导入片源**：控制台 → 片源管理，粘贴 TVBox 配置地址批量导入。
2. **导入直播**：控制台 → 直播源，填写候选源地址，之后每日自动抓取、合并、探活。
3. **接入音乐**（可选）：本地目录或 Navidrome / Airsonic / Gonic；在线歌单与搜索可接入自备的 Meting 风格接口，或按 §8.1 启动 musicdl adapter。

导入自备数据有三种方式：

| 方式 | 做法 | 适用场景 |
|---|---|---|
| 配置包 | 控制台 → 配置备份 → 导入 JSON | 从另一台机器迁移 |
| 手动填写 | 片源管理逐条添加，或粘贴 TVBox 配置地址 | 少量添加 |
| seed 文件 | 将导出的 `seed.json` 放到 `data/seed.json` 后启动 | 一次导入整套 |

```bash
# 从当前库导出
python3 tools/export-seed.py                 # → data/seed.json

# 启动时导入
DB_PATH=/data/media.db SEED_FILE=/data/seed.json python3 app.py
```

---

## 8. 运行参数

| 变量 | 默认值 | 说明 |
|---|---|---|
| `PORT` | `8899` | 监听端口 |
| `DB_PATH` | `./data/media.db` | 数据文件位置，容器内建议指向挂载卷 |
| `SEED_FILE` | `./data/seed.json` | 启动时导入的数据文件；不存在则空启动 |
| `LIVE_SEEDS` | 空 | 直播候选源，逗号分隔，用于每日汇总 |
| `CMS_SEEDS` | 空 | 片源「资源目录」地址，逗号分隔，用于自动发现 |
| `MUSIC_ONLINE` | `0` | 为 `1` 时启用在线搜歌 |
| `ONLINE_SEARCH_URL` | 空 | 在线搜歌接口，空即关闭 |
| `ONLINE_PLAY_URL` | 空 | 播放地址转换接口，空则不返回在线播放地址 |
| `ONLINE_COVER_BASE` | 空 | 在线封面图前缀 |
| `ONLINE_REFERER` | 空 | 上述接口要求的 Referer |
| `MUSICBOX_API` | 空 | 在线歌单 / 播放接口，空即关闭在线音乐 |
| `MUSICBOX_REFERER` | 空 | 在线歌单接口要求的 Referer |
| `LYRIC_API` | 空 | 歌词接口，随配置包下发给 App |
| `LYRIC_REFERER` | 空 | 歌词接口要求的 Referer |
| `MAGNET_SITE` | 空 | 磁力搜索站地址，空即关闭磁力搜索 |
| `MUSIC_DIR` | 空 | 本地音乐目录，也可在设置页填写 |
| `QBT_URL` | `http://127.0.0.1:8080` | qBittorrent 地址 |
| `QBT_USER` / `QBT_PASS` | 空 | 仅通过环境变量传入，无默认凭据 |
| `BACKUP_DAILY` | `1` | 每日数据库快照，为 `0` 关闭 |
| `BACKUP_DIR` | `./data/backups` | 快照目录 |
| `BACKUP_KEEP` | `7` | 保留最近几份快照 |
| `PROXY_ALLOW_PRIVATE` | 空 | HLS 代理默认拒绝私网地址；确有内网源时设为 `1` 放开 |

以上变量也可写入仓库根目录的 `.env`，`app.py` 启动时自动读取（不覆盖已存在的环境变量）。

### 8.1 可选：musicdl 在线音源适配层（个人自用）

`musicdl` 是 CharlesPikachu 的 Python 下载/解析库，不是 HTTP 服务。仓库提供 `musicdl-adapter/`，把它包成当前项目已经支持的 Meting 风格接口；Web、手机、TV 三端共用，APK 不需要内置任何音源代码。

```bash
python3 -m venv musicdl-adapter/.venv
source musicdl-adapter/.venv/bin/activate
pip install -r musicdl-adapter/requirements.txt
python3 musicdl-adapter/app.py
```

默认只监听 `127.0.0.1:8078`。手机/TV 也要用时改成 `MUSICDL_ADAPTER_HOST=0.0.0.0`；adapter 自身无鉴权，只放内网，需要公网时请在反代上加鉴权。若前面有反代，设置 `MUSICDL_PUBLIC_BASE=https://你的域名`，否则封面与播放地址会反代错。

歌单目录放在 `~/.config/nas-screening/musicdl-playlists.json`，例如：

```json
[
  {"name": "我的网易歌单", "url": "https://music.163.com/playlist?id=123456", "category": "我的歌单"}
]
```

然后在 NAS 启动时指向 adapter（或写入设置页导出的 `seed.json.music`，二者都会进入配置包）：

```bash
MUSICBOX_API=http://<adapter 地址>:8078 \
LYRIC_API=http://<adapter 地址>:8078/lyric \
python3 app.py
```

`music.api` 随 `/api/config/bundle` 下发给手机/TV，改完地址后 App 下次同步配置即生效。Web 的 `/api/music/*` 也走同一个 adapter。

注意：Web 的音频流代理硬拒绝 `127.0.0.1`，即使设了 `PROXY_ALLOW_PRIVATE=1` 也不行。adapter 和 Web 跑在同一台机器时，`MUSICBOX_API` 要填本机局域网地址（如 `http://192.168.0.48:8078`），adapter 用 `MUSICDL_ADAPTER_HOST=0.0.0.0` 监听，主服务加 `PROXY_ALLOW_PRIVATE=1`。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `MUSICDL_ADAPTER_HOST` | `127.0.0.1` | 监听地址；手机/TV 访问时设 `0.0.0.0` |
| `MUSICDL_ADAPTER_PORT` | `8078` | 监听端口 |
| `MUSICDL_PUBLIC_BASE` | 空 | 反代后的对外前缀，影响封面/播放地址生成 |
| `MUSICDL_SOURCES` | `MiguMusicClient,BilibiliMusicClient,StreetVoiceMusicClient,BuguyyMusicClient,GequkeMusicClient,GequhaiMusicClient,SgogoMusicClient,XMFWAVMusicClient,YinyuedaoMusicClient,QianqianMusicClient,JamendoMusicClient,LeedodoMusicClient` | 启用的 musicdl 音源，逗号分隔；搜索时并行合并，不是取第一个返回的 |
| `MUSICDL_SEARCH_SKIP` | `NeteaseMusicClient,QQMusicClient,FangpiMusicClient` | 不参与多源合并搜索的客户端；网易/QQ 由原生接口负责，Fangpi 单次要 17 秒。设空则全部参与 |
| `MUSICDL_SEARCH_SIZE` | `12` | 每个音源每次搜索取几条 |
| `MUSICDL_SEARCH_TIMEOUT` | `12` | 一次搜索的总超时（秒），需小于 Web 后端 15 秒上限 |
| `MUSICDL_EXTRA_TIMEOUT` | `4` | 网易/波点出结果后，再等其余 musicdl 音源多久（秒） |
| `MUSICDL_PLAYLIST_TIMEOUT` | `60` | 歌单解析超时（秒） |
| `MUSICDL_DOWNLOAD_TIMEOUT` | `180` | 首次播放前下载超时（秒） |
| `MUSICDL_STREAM_REDIRECT` | `1` | 有公开直链就 302 给客户端，同时后台缓存整曲；设 `0` 一律自己转发 |
| `MUSICDL_STREAM_PROBE_TIMEOUT` | `1.5` | 直链探测时限（秒），超时即判「这首放不了」 |
| `MUSICDL_STREAM_WAIT` | `1.5` | 冷缓存时同步等整曲下载多久（秒），超时就 404 跳下一首，下载留在后台 |
| `MUSICDL_WARM_MAX` | `2` | 后台整曲预热/下载的并发上限，调大会把适配器 CPU 打满 |
| `MUSICDL_VIRTUAL_PLAYLISTS` | `1` | 网易歌单接口不可用时，用内置关键词实时搜索生成兜底歌单；设 `0` 关闭 |
| `MUSICDL_NETEASE_PLAYLISTS` | `1` | 歌单发现走网易公开接口（推荐歌单/分类/榜单/曲目），设 `0` 退回关键词搜索 |
| `MUSICDL_NETEASE_API` | `https://music.163.com` | 网易公开接口地址，反代或镜像时改这里 |
| `MUSICDL_NETEASE_TIMEOUT` | `10` | 网易接口单次请求超时（秒） |
| `MUSICDL_SECTION_SIZE` | `30` | 「为你精选」每栏显示多少首 |
| `MUSICDL_QQ_CHARTS` | `1` | 精选栏与推荐歌单接入 QQ 音乐公开接口；设 `0` 只用网易 |
| `MUSICDL_QQ_API` | `https://u.y.qq.com/cgi-bin/musicu.fcg` | QQ 榜单与歌单详情接口地址 |
| `MUSICDL_QQ_LEGACY` | `https://c.y.qq.com` | QQ 分类歌单列表接口地址 |
| `MUSICDL_BODIAN` | `1` | 精选栏、推荐歌单、搜索接入波点音乐（酷我曲库）公开接口；设 `0` 只用网易和 QQ |
| `MUSICDL_BODIAN_API` | `https://bd-api.kuwo.cn` | 波点公开接口地址 |
| `MUSICDL_BODIAN_TIMEOUT` | `10` | 波点接口单次请求超时（秒） |
| `MUSICDL_CACHE_DIR` | `~/.local/share/nas-screening/musicdl-adapter` | SQLite 注册表、音频与封面缓存；不要提交 |
| `MUSICDL_PLAYLISTS` | `~/.config/nas-screening/musicdl-playlists.json` | 自建歌单目录 |
| `MUSICDL_CLIENT_CFG` | `{}` | 传给 musicdl 各客户端的 JSON 配置，如 cookies、`search_size_per_source` |
| `MUSICDL_ALLOW_PRIVATE_COVER` | 空 | 封面代理默认拒绝内网地址；确有内网封面时设为 `1` |

首次播放某首歌时，adapter 会先把整曲下载到 `MUSICDL_CACHE_DIR/audio/` 再响应，后续播放与拖动进度都走本地文件（支持 HTTP Range）；如下载失败会退回直连上游音频地址。

**音源状态**：`musicdl` 2.14.2 注册了 57 个客户端，2026-12 用关键词「晴天」逐个实测（单源 22 秒硬超时、每个独立子进程）的结果如下；上游接口随时会变，这张表只是默认值的事实依据，不是承诺：

| 状态 | 客户端 |
|---|---|
| 默认启用（能出结果，且带可播放直链） | Migu、Bilibili、StreetVoice、Buguyy、Gequke、Gequhai、Sgogo、XMFWAV、Yinyuedao、Qianqian、Jamendo、Leedodo |
| 能出结果，但默认不用 | Fangpi（17 秒）、QQ（15.5 秒，且匿名 `purl` 为空，只做发现）、Apple（不带 `media-user-token` 只回 30 秒试听片段）；Bodian 由原生接口接管，见下文 |
| 实测 0 结果 | Audius、CCMixter、Deezer、FMA、FiveSing、GDStudio、HTQYY、ITunes、JBSou、JioSaavn、Joox、Kugou、Kuwo、LRTS、Lizhi、MGMP3、MOOV、MP3Juice、MyFreeMP3、Netease、OpenGameArt、Qobuz、Soda、SoundCloud、Spotify、Suno、TuneHub、TwoT58、WikimediaCommons、XiaoBai、Yinyueku |
| 初始化需要 `quark_parser_config`（夸克网盘 cookie） | FiveSong、Heishan、KKWS、Xiageba |
| 需要登录 cookie | TIDAL |
| 请求超时 / 无法访问 | Gequbao、Mitu、Qingting、Ximalaya、YouTube |

网易在 musicdl 侧显示 0 结果并不是接口坏了：它的网易客户端会为每条结果重试几十个第三方镜像，经常十几秒都不返回。本项目改成直读网易公开 JSON 接口（搜索、歌单、歌词、直链），所以默认不启用这个客户端。Buguyy / Gequke / Gequhai / Sgogo / Yinyuedao 不带 `quark_parser_config` 时只能下载 mp3，搜索和播放不受影响；要下无损再用 `MUSICDL_CLIENT_CFG` 传夸克网盘 cookie。想加别的客户端：把名字写进 `MUSICDL_SOURCES`（可用值见 `musicdl.modules.MusicClientBuilder.REGISTERED_MODULES`），需要 cookie 的同样用 `MUSICDL_CLIENT_CFG` 传入。

**搜索**：一次搜索同时打多个平台，而不是「哪个源先返回就用哪个」。配额是网易 60%（公开搜索，秒回）、波点最多 80%、剩下 20% 由咪咕 / B 站 / StreetVoice / Buguyy / Gequke / Gequhai / Sgogo / XMFWAV / Yinyuedao / 千千 / Jamendo / Leedodo 并行补齐；每个音源最多贡献几条，避免手最快的源把结果占满。补充结果先排「精确同名 > 歌名包含关键词 > 其它」，再按「歌名 + 第一歌手」跨平台去重（同一首周杰伦不会因为三个源都返回就出现三次），并且只保留和关键词沾边的结果，避免「泰勒」被补出「扎西德勒」。网易/波点约 1 秒出结果，其余音源最多再等 `MUSICDL_EXTRA_TIMEOUT`（默认 4 秒），到点返回已经收到的部分；整段搜索仍受 `MUSICDL_SEARCH_TIMEOUT`（默认 12 秒，Web 后端上限 15 秒）约束。默认不参与搜索的源见 `MUSICDL_SEARCH_SKIP`。

**歌单来源**：`musicdl` 没有公开的歌单发现接口（只能按 URL 解析歌单），所以歌单发现不走它，直接读网易、QQ、波点的公开接口（均无登录、明文 JSON）：

- 网易：`/api/personalized/playlist` 取推荐歌单、`/api/playlist/list?cat=` 取分类歌单、`/api/v6/playlist/detail` 取榜单/歌单、`/api/v3/song/detail` 批量补曲目。
- QQ：`musicToplist.ToplistInfoServer.GetDetail` 取榜单、`fcg_get_diss_by_tag.fcg` 取分类热门歌单、`music.srfDissInfo.DissInfo.CgiGetDiss` 一次取回整个歌单（实测 66 首）。QQ 歌单封面是 `http://qpic.y.qq.com`，和网易 CDN 一样必须升级成 https 才能取到。
- 波点（酷我旗下）：`/api/service/home/bang` 取 20 个榜单、`/api/service/home/module?moduleId=2` 取「宝藏歌单库」、`/api/service/playlist/{id}/musicList` 翻页取曲目（实测单张 201 首）、`/api/search/music/list` 搜索。这组接口要带 `kuwotest` 签名（`md5(seed + path)`）和 `devid`/`qimei36` 头，签名算法见 `_bd_sign()`。

推荐歌单在三个平台之间交替合并，所以首页一眼就能看出不是单源；三个平台都有真封面、真曲目数和真实播放量，点进去是完整的几十到几百首（例如网易热歌榜 200 首、QQ 歌单 66 首、波点歌单 201 首），而不是关键词搜出来的 12 首。

**切换数据源**：「推荐歌单」「为你精选」「分类歌单」三处各有一行 chip（全部 / 网易 / QQ / 波点），点一下只拉该平台的数据。搜索结果那一行多四家：咪咕、B站、街声、千千——它们只有曲目搜索，没有歌单/榜单/分类，所以不出现在另外三块（避免切过去看到空栏目）。adapter 对应 `?src=` 参数，`all` 或省略就是原来的多源交替/合并：`/netease/playlist/recommend?src=`、`/netease/home/sections?src=`、`/netease/playlist/category?src=`、`/netease/search/song?src=`；`/getPlaylistCategory?src=` 返回该平台自己的分类树（网易是中文分类名，QQ 是官方 `categoryId`）。咪咕/B站/街声/千千走 musicdl 对应客户端做单源搜索，结果缓存 10 分钟。

酷狗、酷我直连、汽水这几家虽然 musicdl 里注册了客户端，但实测搜索 0 条（酷狗要 40 多秒仍为空），所以没有放进 chip；酷我曲库实际是通过「波点」用的。Apple 没有 `media-user-token` 只回 30 秒试听，Spotify/TIDAL/Deezer 一类需要账号密钥，都不在默认音源里。

**精选栏**：「为你精选」默认 4 栏，在三个平台之间交替：网易热歌榜、QQ热歌榜、波点多榜精选、网易飙升榜，每栏默认 30 首（`MUSICDL_SECTION_SIZE`）。波点的榜单详情页只回每榜 5 首预览，所以「波点多榜精选」是按热歌/飙升/华语/新歌等榜的顺序合并去重凑够 30 首，不是单一榜单。Web 端把这 4 栏放进一个区域、用横向 tab 切换，只渲染当前那一栏，不把几栏长列表上下堆叠。adapter 启动时后台预热这 4 栏，结果缓存 30 分钟；某栏上游超时导致栏数不足时只缓存 90 秒就重试。某个平台整体不可用时会自动跳过它的栏目，不影响其它平台。选了单一数据源时，网易/QQ 各给 4 张自己的榜单（热歌、飙升、新歌、原创/流行指数），波点给一张合并榜。

**播放**：网易真歌单曲目直接抓 `song/media/outer/url` 直链。该接口会 302 到 `http://m701.music.126.net/...`，实测这个明文地址直接 403，**同一路径换成 https 就正常返回 audio/mpeg**，所以 adapter 统一把 CDN 地址升级成 https。波点曲目同样能直接播：播放时向 `mobi.kuwo.cn/mobi.s` 换一个带签名的直链，默认要 320k mp3、拿不到再退 128k，返回的 `http://car-*.kuwo.cn/...` 也是 http 403 / https 206，所以 `_force_https` 对 `*.kuwo.cn` 一并生效。QQ 匿名接口返回的 `purl` 全为空（拿不到音频），因此 QQ 只做「发现」：播放 QQ 曲目时用「歌名 + 歌手」去网易搜同曲（标题必须完全命中），拿不到再回退咪咕同名曲。歌词按需从网易 `/api/song/lyric` 或波点 m 站 `songinfoandlrc` 取。

网易会员曲的 outer 接口会 302 到 `http://music.163.com/404` 并回一个网页，探测、转发、整曲下载都只会读回 HTML —— 整张歌单会因此「一首也放不出来」。这类曲目按「歌名 + 歌手」去波点搜同曲（一次 0.3–1 秒，标题与歌手都要对上），拿到直链就 302 给播放器，后台同时把整曲落到本地。探测时限 `MUSICDL_STREAM_PROBE_TIMEOUT`（1.2 秒）与同步等待 `MUSICDL_STREAM_WAIT`（0.6 秒）就是「这首放不了」的判定上限：探不通立刻 404，播放器直接跳下一首，不再原地等十几秒。适配器并发 backlog 也从 5 提到 128 —— 一屏几十首同时取址时，超出 backlog 的连接会被内核丢掉再 SYN 重传，客户端侧就是莫名其妙的 4 秒、8 秒。

`MUSICDL_VIRTUAL_PLAYLISTS` 保留为兜底：网易接口整体不可用时，才回退到按内置关键词（华语热歌、摇滚现场、粤语经典等 20 多个）实时搜索生成「虚拟歌单」，封面由 adapter 现场画一张渐变图，保证音乐页不会整屏空白。伴奏、DJ 改版这类关键词噪音会在展示前过滤掉。

**分类**：分类树跟着数据源走。网易给中文分类名（语种/风格/场景/情感），QQ 给官方分类树（热门/语种/流派/主题/心情/场景，子类 id 是 `categoryId`，来自 `fcg_get_diss_tag_conf.fcg`），波点只有一个「宝藏歌单」库。点某个子分类返回该类下的真歌单（带封面、曲目数、播放量）。分类歌单支持分页：adapter 的 `/netease/playlist/category` 接受 `offset`（网易用 `/api/playlist/list` 原生 offset，QQ 用 `sin/ein`），Web 端每页 24 张、底部「加载更多」。搜索按上面的多源配额合并：网易、波点，再补齐其余 musicdl 音源；在 Web 端把搜索数据源切成单一平台时，只查那一家，不做配额合并。

`musicdl-adapter/` 不是 NAS 主服务的一部分，不随 Docker 镜像发布，也不打进 APK。它依赖 `musicdl` 的 `PolyForm Noncommercial License 1.0.0`：**仅限个人/非商业自用，不得商业使用或随产品再分发**。上游版权与可用性由使用者自行判断。

---

## 9. 项目结构

```
nas-screening/
├── app.py                      后端入口（Python 标准库，无框架；含 APK 版本检查与分发）
├── server/                     后端模块
│   ├── api.py                  HTTP 路由：页面 / 静态 / /api/*、CORS、gzip、Range
│   ├── cache.py                两级缓存（内存 + SQLite），按前缀失效
│   ├── db.py                   存储层（SQLite，线程内连接）
│   ├── net.py / text.py        出网与文本清洗
│   ├── providers/              片源：TVBox / CMS 配置解析、探活、磁力
│   └── services/               catalog 聚合 · live 直播 · music 本地与在线 ·
│                               cast 投屏 · proxy 代理 · backup 快照 · config_io 导入导出
├── static/
│   ├── index.html              单页入口（原生 ESM，无构建）
│   ├── sw.js                   service worker：界面壳离线可用
│   ├── app/core/               api / router / cache / offline / focus / skip …
│   ├── app/components/         player / hero / nav / ui / musicplayer
│   └── app/pages/              home / browse / search / detail / live / music / settings
├── native/                     Android（Kotlin Multiplatform）
│   ├── core/                   协议 / 合并 / 归一 / 播放规则（纯 Kotlin）
│   ├── data/                   存储 / 同步 / 配对 / DLNA
│   ├── ui-kit/  ui-media/      视觉底座与共用页面
│   ├── app-phone/  app-tv/     手机端与电视端
├── docs/                       架构 / 规范 / 审核记录
├── musicdl-adapter/            可选：musicdl 在线音源适配器（独立运行，不随镜像发布）
├── tools/                      发布与导入辅助脚本
└── tests/                      Python 单测
```

---

## 10. 开发与测试

```bash
python3 -m unittest discover -s tests            # Python
cd native && ./gradlew :core:testDebugUnitTest   # Kotlin（协议层覆盖最全）

./scripts/publish-apk.sh                         # 编译并写入 APK 版本信息
```

`publish-apk.sh` 将 APK 与 `{versionCode, versionName, size, sha256, notes}` 写入 `data/apps/`；App 校验大小与 sha256 后才进入安装器。

推送 `v*` 标签时，GitHub Actions 自动跑两端测试并编译三套产物。

---

## 11. 许可与声明

代码以 [MIT 许可证](LICENSE) 发布，按原样提供，不附带任何明示或默示担保。

本项目不提供、不存储、不分发任何影视或音乐内容。作品著作权归各自权利人所有；接入哪些源、播放什么、从何处播放，由使用者自行决定并自行承担全部责任。项目不推荐、不背书、不维护任何第三方源，不对其合法性、可用性与内容作任何判断或保证。

使用本项目造成的任何直接或间接损失，作者不承担责任；下载、部署或使用即视为接受本声明。文中出现的第三方名称、商标归各自所有者，仅用于说明兼容性。
