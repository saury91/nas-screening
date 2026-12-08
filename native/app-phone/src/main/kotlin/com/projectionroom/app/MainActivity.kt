package com.projectionroom.app

import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.lifecycle.lifecycleScope
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.compose.animation.togetherWith
import androidx.compose.ui.unit.IntOffset
import androidx.compose.foundation.background
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBars
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.unit.dp
import com.projectionroom.shared.catalog.ConfigBundle
import com.projectionroom.shared.catalog.NasApi
import com.projectionroom.shared.model.Episode
import com.projectionroom.shared.model.Line
import com.projectionroom.shared.model.Vod
import com.projectionroom.shared.net.CachingHttp
import com.projectionroom.shared.net.OkHttpHttp
import com.projectionroom.ui.screen.BrowseScreen
import com.projectionroom.ui.screen.ConnectScreen
import com.projectionroom.ui.screen.LiveScreen
import com.projectionroom.ui.screen.MusicScreen
import com.projectionroom.ui.screen.PlaylistScreen
import com.projectionroom.ui.screen.DetailScreen
import com.projectionroom.ui.screen.PlayerScreen
import com.projectionroom.ui.screen.PhoneFilm
import com.projectionroom.ui.screen.AppUpdate
import com.projectionroom.ui.screen.MineChannel
import com.projectionroom.ui.screen.MineScreen
import com.projectionroom.ui.screen.PairScreen
import com.projectionroom.ui.screen.PairState
import com.projectionroom.ui.screen.MineTrack
import com.projectionroom.ui.screen.MineShelf
import com.projectionroom.ui.screen.AddToPlaylistSheet
import com.projectionroom.ui.screen.ScanPairScreen
import com.projectionroom.ui.screen.SettingsScreen
import com.projectionroom.ui.screen.SettingsState
import com.projectionroom.ui.screen.PhoneShell
import com.projectionroom.ui.screen.SearchScreen
import com.projectionroom.ui.theme.ProomColor
import com.projectionroom.app.FeedCache
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.flow.onEmpty
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import com.projectionroom.ui.theme.ProomRoot
import com.projectionroom.ui.theme.ProomType

/**
 * 原生壳的第一版导航：首页 → 详情 → 播放。
 *
 * 只有三个状态，先用最简单的 sealed class 顶着 —— 等页面多到五六屏、
 * 需要返回栈和深链接时再换 Navigation，不值得为三屏引入一整套依赖。
 */
private sealed interface Screen {
    data object Home : Screen
    data class Search(val from: Screen = Home) : Screen
    data class Browse(val slug: String, val from: Screen = Home) : Screen
    /**
     * 在线歌单详情。
     *
     * 名字/封面/曲目数是「收藏这个歌单」时要存下来的凭据：
     * 只存 id 的话，收藏完在「我的歌单」里就是一张没名字的空卡。
     */
    data class Playlist(
        val id: String,
        val name: String = "",
        val cover: String = "",
        val count: Int = 0,
        val from: Screen = Home,
    ) : Screen
    /** 本地歌单：`liked` 是默认收藏歌单，其余 id 是自建歌单 */
    data class ShelfPlaylist(val id: String, val from: Screen = Home) : Screen
    data class Detail(val vod: Vod, val from: Screen = Home) : Screen
    data class Play(
        val vod: Vod,
        val lineIndex: Int,
        val epIndex: Int,
        val from: Screen,
        /** 直播专用：每一台的备用源，空表示这是点播 */
        val liveUrls: List<List<String>> = emptyList(),
        /** 联调用：进去就展开投屏面板（`-e screen cast`，仅 debuggable 包） */
        val openCast: Boolean = false,
    ) : Screen
    /** 全屏音乐播放器：内容全部来自 MusicBox，这里只记「从哪来」 */
    data class MusicPlayer(val from: Screen = Home) : Screen
    /** 换 NAS 地址：App 里唯一能改的设置 */
    data class Connect(val from: Screen = Home) : Screen
    /** 收藏 + 播放记录（电视端从顶栏人形图标进） */
    data class Mine(val from: Screen = Home) : Screen
    /** 设置：NAS / 同步 / 存储 / 版本 */
    data class Settings(val from: Screen = Home) : Screen
    /** 电视端：显示配对二维码，等手机把配置推过来 */
    data class Pair(val from: Screen = Home) : Screen
    /**
     * 手机端：扫电视上的二维码。
     *
     * [castPlay] 非空表示这次不是「导入配置」，而是「从播放页扫码投屏」——
     * 扫到地址后回到 [CastRemote] 遥控器页，顺手把这一集推给电视。
     */
    data class ScanPair(val from: Screen = Home, val castPlay: Play? = null) : Screen

    /**
     * 投屏遥控器页。
     *
     * 独立一屏而不是播放器里的浮层：投上去以后本地播放器整个销毁（声音只从电视出），
     * 页面再留着进度手势、亮度、锁定就没有意义了。
     *
     * 只带「哪个设备」和「播到第几集」，进度/倍速/音量全部由电视回报 ——
     * 手机记一份必然和电视对不上。
     */
    data class CastRemote(
        val vod: Vod,
        val lineIndex: Int,
        val epIndex: Int,
        val live: Boolean,
        val liveUrls: List<List<String>>,
        /** NAS 名录里的电视；为空说明走的是局域网 DLNA */
        val nasId: String = "",
        val nasName: String = "",
        /** DLNA 设备描述地址与名字，nasId 为空时有效 */
        val dlnaLocation: String = "",
        val dlnaName: String = "",
        /** 自定义协议（PROOM-CAST/1）基址：`http://ip:port`，非空即走局域网直连 */
        val lanBase: String = "",
        val lanName: String = "",
        /**
         * 进页面就把当前这一集推给电视。
         *
         * 扫码进来时页面上一次都没发过 play（没经过播放页的 doCastLan），
         * 不补这一下，电视会停在首页、遥控器却显示「正在播放」。
         */
        val autoPlay: Boolean = false,
        val from: Screen = Home,
    ) : Screen
}

private data class LivePlay(
    /** 一台一集：给播放器做「上一台 / 下一台」 */
    val vod: Vod,
    /** 每一台的备用源（下标 = 台号），第一条挂了自动换下一条 */
    val urls: List<List<String>>,
    /** 起始台号 */
    val index: Int,
)

/**
 * 直播的「片子」模型：一条线路，每个台就是一集。
 *
 * 这样不用给播放器另造一套数据结构 —— 它的「上一集/下一集」天然就是
 * 「上一台/下一台」，右侧抽屉的「频道」tab 也就是整张频道表。
 * 索引必须和频道表一一对应（不过滤），否则点了第 5 个台却播第 4 个。
 */
private fun livePlay(chs: List<NasApi.LiveChannel>, index: Int): LivePlay = LivePlay(
    vod = Vod(
        name = "电视直播",
        lines = listOf(
            Line(
                site = "直播",
                episodes = chs.map { Episode(it.name, it.urls.firstOrNull().orEmpty()) },
            )
        ),
    ),
    urls = chs.map { it.urls },
    index = index,
)

/** 页面层级：决定转场方向（变大=前进） */
private fun depth(s: Screen): Int = when (s) {
    is Screen.Home -> 0
    is Screen.Browse, is Screen.Search, is Screen.Playlist, is Screen.ShelfPlaylist,
    is Screen.Connect, is Screen.Mine -> 1
    is Screen.Settings, is Screen.Pair, is Screen.ScanPair -> 2
    is Screen.Detail -> 2
    is Screen.Play, is Screen.MusicPlayer, is Screen.CastRemote -> 3
}

/** 没配置 NAS 时的占位地址：本地片源用不到它，只是为了构造对象不崩 */
private const val OFFLINE_BASE = "http://127.0.0.1:1"


class MainActivity : ComponentActivity() {

    /**
     * 联调用：广播直接触发投屏（仅 debuggable 包）。
     *
     * 横屏播放器里 adb 的点击坐标常对不上，端到端验证协议链路需要一条
     * 不依赖 UI 的入口：
     *   adb shell am broadcast -a com.projectionroom.app.DEBUG_CAST \
     *     --es host 10.0.2.2:49600 --es url http://a/b.m3u8 -p com.projectionroom.app
     */
    private fun registerCastDebugHook() {
        val debuggable = (applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0
        if (!debuggable) return
        val filter = android.content.IntentFilter("com.projectionroom.app.DEBUG_CAST")
        registerReceiver(object : android.content.BroadcastReceiver() {
            override fun onReceive(ctx: android.content.Context, intent: android.content.Intent) {
                val host = intent.getStringExtra("host")
                val pick = intent.getStringExtra("device")
                val url = intent.getStringExtra("url") ?: "http://example.com/demo.m3u8"
                kotlinx.coroutines.MainScope().launch {
                    val client = com.projectionroom.shared.cast.DlnaClient()
                    // 没有 host 就走真实 SSDP 发现（验证两台设备在同一网段）
                    val d = if (host != null) {
                        client.describe("http://$host/description.xml")
                    } else {
                        val list = client.discover()
                        android.util.Log.i(
                            "CASTDBG",
                            "scan -> " + list.joinToString { "${it.name}|${it.model}|${it.controlUrl}" },
                        )
                        list.firstOrNull { pick == null || it.name.contains(pick) }
                    }
                    android.util.Log.i("CASTDBG", "target -> $d")
                    if (d != null) {
                        val r = client.cast(d, url, "投屏联调")
                        android.util.Log.i("CASTDBG", "cast ok=${r.isSuccess} err=${r.exceptionOrNull()}")
                        android.util.Log.i("CASTDBG", "state=${client.state(d)}")
                    }
                }
            }
        }, filter, android.content.Context.RECEIVER_EXPORTED)

        // NAS 桥接的对照入口：走 CastHub（NAS 名录）而不是局域网 SSDP。
        //   adb shell am broadcast -a com.projectionroom.app.DEBUG_CAST_NAS \
        //     --es url http://10.0.2.2:8765/sample.mp4 -p com.projectionroom.app
        val nasFilter = android.content.IntentFilter("com.projectionroom.app.DEBUG_CAST_NAS")
        registerReceiver(object : android.content.BroadcastReceiver() {
            override fun onReceive(ctx: android.content.Context, intent: android.content.Intent) {
                val url = intent.getStringExtra("url") ?: return
                val pick = intent.getStringExtra("device")
                kotlinx.coroutines.MainScope().launch {
                    val client = com.projectionroom.shared.cast.CastHub.client
                    if (client == null) {
                        android.util.Log.i("CASTDBG", "nas 未初始化（还没有 NAS 地址）")
                        return@launch
                    }
                    val self = com.projectionroom.shared.cast.CastHub.selfId
                    val list = client.targets(self)
                    android.util.Log.i(
                        "CASTDBG",
                        "nas scan -> " + list.joinToString { "${it.id}|${it.name}|${it.kind}|${it.state?.playing}" },
                    )
                    val t = list.firstOrNull {
                        it.isTv && !com.projectionroom.shared.cast.CastHub.isMine(it) &&
                            (pick == null || it.name.contains(pick))
                    }
                    if (t == null) {
                        android.util.Log.i("CASTDBG", "nas 没有可用电视")
                        return@launch
                    }
                    val ok = client.send(
                        t.id,
                        self,
                        com.projectionroom.shared.cast.CastApi.Command(
                            kind = "play",
                            url = url,
                            title = "NAS 投屏联调",
                        ),
                    )
                    android.util.Log.i("CASTDBG", "nas play target=${t.name} ok=$ok")
                    delay(2500)
                    val st = client.targets(self).firstOrNull { it.id == t.id }?.state
                    android.util.Log.i("CASTDBG", "nas state -> $st")
                }
            }
        }, nasFilter, android.content.Context.RECEIVER_EXPORTED)
    }



    companion object {
        /** 落地页指令：`am start -n com.projectionroom.app/.MainActivity -e screen pair` */
        const val EXTRA_SCREEN = "screen"
    }


    override fun onCreate(savedInstanceState: Bundle?) {
        // 联调入口：`am start … -e nas http://10.0.2.2:8899` 直接指定 NAS。
        // 模拟器里访问宿主机就是 10.0.2.2，不用先走扫码配对
        intent?.getStringExtra("nas")?.takeIf { it.isNotBlank() }?.let {
            com.projectionroom.app.NasStore.save(this, it)
        }

        registerCastDebugHook()

        super.onCreate(savedInstanceState)
        // 内置配置：装完就有片源，不必先连 NAS（只在本地还没有配置时生效）
        ConfigStore.seedFromAssets(this)
        // Debug 包开 StrictMode：主线程一碰磁盘/网络就在 logcat 里留一条
        // "StrictMode policy violation"，不用等 ANR 才发现。
        val debuggable = (applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0
        if (debuggable) {
            android.os.StrictMode.setThreadPolicy(
                android.os.StrictMode.ThreadPolicy.Builder()
                    .detectDiskReads()
                    .detectDiskWrites()
                    .detectNetwork()
                    .penaltyLog()
                    .build()
            )
        }
        // 音乐通知栏：起一个 MediaSessionService，播放时自动转前台并出通知。
        // 在 onCreate 里启动属于「前台场景」，不会触发后台服务限制。
        runCatching { startService(android.content.Intent(this, MusicService::class.java)) }
        // 通知权限不在冷启动要：用户还没看到任何内容，先弹一个系统框没道理。
        // 改到真正开始播放时用自己的卡片说明再申请（见 play 页里的 NotifPermissionDialog）

        // 预热所有 SharedPreferences：首次 getString 会在主线程解析整个 XML。
        // 放后台线程做，连目录 stat 都不占主线程（StrictMode 里这几次都是 warmUp 自己）。
        Thread {
            NasStore.warmUp(this)
            SearchStore.warmUp(this)
            com.projectionroom.ui.music.MusicLib.warmUp(this)
            com.projectionroom.ui.music.MusicShelf.warmUp(this)
            com.projectionroom.ui.live.LiveLib.warmUp(this)
            // 播放器的断点续播表：条目按「每集 URL」记，可能几百条，
            // 第一次进播放器才加载会卡一下，这里先让它在后台解析完
            getSharedPreferences("proom_progress", MODE_PRIVATE)
        }.start()
        // 调试用：adb ... --ez forcePhone true 可在电视上预览手机布局
        // 系统栏高度：onCreate 里 rootWindowInsets 可能还是 null，先按资源兜底，
        // 拿到真实 insets 后再校正（不然直接解引用会崩在启动）
        fun statusBarPx(): Int {
            val id = resources.getIdentifier("status_bar_height", "dimen", "android")
            return if (id > 0) resources.getDimensionPixelSize(id) else 0
        }
        val sysInsets = window.decorView.rootWindowInsets?.let {
            androidx.core.view.WindowInsetsCompat.toWindowInsetsCompat(it, window.decorView)
                .getInsets(androidx.core.view.WindowInsetsCompat.Type.systemBars())
        }
        val d = resources.displayMetrics.density
        // 只当兜底：onCreate 阶段 rootWindowInsets 往往还没准备好（拿到 0），
        // 真实值在 setContent 里用 Compose 的 insets 实时取（导航栏切换会变）。
        val fallbackTop = ((sysInsets?.top ?: statusBarPx()) / d).dp
        val fallbackBottom = ((sysInsets?.bottom ?: 0) / d).dp

        // 关键：让 Compose 的内容**画到系统栏后面**。
        // 只把 statusBarColor 设成透明是不够的 —— DecorView 默认仍会把内容限制在
        // 状态栏下方，那一圈露出来的是 window 背景，就成了「一条黑边」。
        // 关掉 decorFits 之后，各页面用传入的 topInset 自己避让内容。
        androidx.core.view.WindowCompat.setDecorFitsSystemWindows(window, false)
        androidx.core.view.WindowCompat.getInsetsController(window, window.decorView)
            .isAppearanceLightStatusBars = false
        window.statusBarColor = android.graphics.Color.TRANSPARENT
        window.navigationBarColor = 0xFF07080B.toInt()
        // 手势条底下不再自动加一层半透明兜底，否则底部 tabbar 上会多一条灰带
        if (android.os.Build.VERSION.SDK_INT >= 29) {
            window.isNavigationBarContrastEnforced = false
        }

        // 手机跟随系统（竖屏为主，播放器再单独转）

        // 通知栏点歌名进来：直接把落地页设成全屏播放器
        readRoute(intent)

        val versionName = runCatching {
            packageManager.getPackageInfo(packageName, 0).versionName
        }.getOrNull()

        // 启动耗时打点：am start -W 在慢设备/模拟器上受系统调度影响太大，
        // 这里直接量「onCreate 到第一帧」的 App 侧开销
        val bootT0 = android.os.SystemClock.uptimeMillis()
        setContent {
            // 系统栏高度必须**实时**取：小米等 ROM 开着「三键导航」时底栏比手势条高一截，
            // 且用户能在运行中切换。onCreate 里 rootWindowInsets 还是 0，只取一次的话
            // 底部 tab 就会被系统返回键/导航栏压住 —— 这里改成 Compose insets，随配置变化。
            val insetsDensity = androidx.compose.ui.platform.LocalDensity.current
            val navBottomPx = WindowInsets.navigationBars.getBottom(insetsDensity)
            val statusTopPx = WindowInsets.statusBars.getTop(insetsDensity)
            val barBottom = if (navBottomPx > 0) (navBottomPx / insetsDensity.density).dp else fallbackBottom
            val barTop = if (statusTopPx > 0) (statusTopPx / insetsDensity.density).dp else fallbackTop
            if (debuggable) {
                androidx.compose.runtime.LaunchedEffect(Unit) {
                    android.view.Choreographer.getInstance().postFrameCallback {
                        android.util.Log.i(
                            "PROOM_BOOT",
                            "首帧 ${android.os.SystemClock.uptimeMillis() - bootT0}ms",
                        )
                    }
                }
            }
            ProomRoot(isTv = false) {
                val scopeTop = rememberCoroutineScope()
                // NAS 地址存本地；第一次启动先在局域网里找，找不到才让用户手填
                var baseUrl by remember { mutableStateOf(NasStore.url(this@MainActivity)) }
                // 用户跳过过连接：不再用输入地址页拦启动，地址入口只在设置里
                var skipped by remember { mutableStateOf(NasStore.skipped(this@MainActivity)) }
                var searching by remember { mutableStateOf(baseUrl == null) }
                var findErr by remember { mutableStateOf<String?>(null) }

                LaunchedEffect(Unit) {
                    if (baseUrl != null) return@LaunchedEffect
                    searching = true
                    val found = withContext(Dispatchers.IO) { Discovery.find() }
                    searching = false
                    if (found != null) {
                        NasStore.save(this@MainActivity, found)
                        baseUrl = found
                    } else {
                        findErr = "没有在局域网里找到放映室，确认 NAS 开机后可以手动填地址"
                    }
                }

                if (baseUrl == null && !skipped) {
                    ConnectScreen(
                        searching = searching,
                        hint = findErr,
                        onRetry = {
                            scopeTop.launch {
                                searching = true
                                findErr = null
                                val found = withContext(Dispatchers.IO) { Discovery.find() }
                                searching = false
                                if (found != null) {
                                    NasStore.save(this@MainActivity, found)
                                    baseUrl = found
                                } else {
                                    findErr = "还是没找到，检查手机和 NAS 是否在同一网段"
                                }
                            }
                        },
                        onSkip = {
                            NasStore.setSkipped(this@MainActivity, true)
                            skipped = true
                        },
                        onConnect = { raw ->
                            val url = NasStore.normalize(raw)
                            if (url == null) {
                                findErr = "地址格式不对，示例：192.0.2.10:8899"
                            } else {
                                NasStore.save(this@MainActivity, url)
                                NasStore.setSkipped(this@MainActivity, false)
                                baseUrl = url
                            }
                        },
                    )
                    return@ProomRoot
                }

                // 超时给 30 秒：一次搜索要问 60+ 个源，实测 13~15 秒，10 秒会直接 timeout
                val api = remember(baseUrl) {
                    // 缓存优先：同一个接口第二次进来先用本地，后台再更新
                    val http = CachingHttp(
                        delegate = OkHttpHttp(timeoutSeconds = 30),
                        cache = FileCache(java.io.File(cacheDir, "api")),
                        scope = scopeTop,
                        // 缓存文件最大 1.2MB，读它必须是 IO 线程：
                        // 之前在 LaunchedEffect 里同步读，主线程一次卡 5 秒直接被判 ANR
                        io = Dispatchers.IO,
                    )
                    NasApi(http, baseUrl = baseUrl ?: OFFLINE_BASE)
                }
                /**
                 * 「真实」的 NAS 客户端：**不走磁盘缓存**。
                 *
                 * 配置包和收藏同步要的是「NAS 现在到底是什么」，而不是「上次看到什么」。
                 * 走 [CachingHttp] 时缓存命中就直接返回，10 分钟内根本不问网络 ——
                 * 表现就是：NAS 上改了配置（换音乐接口、改片源），手机怎么点都还是旧的那份。
                 */
                val rawApi = remember(baseUrl) {
                    NasApi(OkHttpHttp(timeoutSeconds = 12), baseUrl = baseUrl ?: OFFLINE_BASE)
                }
                // 投屏走 NAS 桥接：这样手机在 4G 下也能投到家里的电视。
                // 读超时给 35 秒 —— 电视端是长轮询（服务端挂 8 秒），
                // 用 rawApi 那个 12 秒的会被自己掐断。
                LaunchedEffect(baseUrl) {
                    // remember 的委托属性没法直接 smart cast，先落到局部变量
                    val base = baseUrl ?: return@LaunchedEffect
                    if (base.isBlank()) return@LaunchedEffect
                    com.projectionroom.shared.cast.CastHub.install(
                        http = OkHttpHttp(timeoutSeconds = 35),
                        baseUrl = base,
                        selfId = DeviceId.get(this@MainActivity),
                    )
                }
                // ── 本地配置包 ──
                // 片源清单、直播表、版本号都在这里。启动时先读本地（开机就能用），
                // 再在后台向 NAS 要新的；版本没变就不重写。
                // 初始为空、在 IO 线程读：这份 JSON 有两百多 KB，
                // 同步读+解析会把主线程顶住（ANR trace 里就是这条路径）
                var bundle by remember { mutableStateOf<ConfigBundle?>(null) }
                // 设置页的「立即同步配置」靠它重跑（LaunchedEffect 的 key 变了才会重新执行）
                var configTick by remember { androidx.compose.runtime.mutableIntStateOf(0) }
                // 本次启动是什么时候拿到配置的，设置页显示用
                var bundleAt by remember { mutableStateOf(0L) }
                LaunchedEffect(api, configTick) {
                    if (bundle == null) {
                        bundle = withContext(Dispatchers.IO) {
                            ConfigStore.read(this@MainActivity)
                        }
                        bundleAt = System.currentTimeMillis()
                    }
                    // NAS 可能永远不会再开机：拉不到就拉倒，本地配置照用
                    val fresh = NasGate.tryCall(timeoutMs = 8_000) {
                        runCatching { rawApi.bundle() }.getOrNull()
                    }
                    // 比对整包内容，而不是只比 version。
                    // 版本号只覆盖「NAS 那边内容变了」；还有一种情况是「App 这边解析器升级了」——
                    // 比如新版本才开始读 music 段，而本地那份是旧解析器存的、同一个 version。
                    // 只比 version 就永远补不上这个字段（真机实测踩过）。ConfigBundle 是 data class，
                    // 88KB 的结构比较是这个调用里最便宜的一步。
                    if (fresh != null && fresh.sources.isNotEmpty() && fresh != bundle) {
                        withContext(Dispatchers.IO) { ConfigStore.save(this@MainActivity, fresh) }
                        bundle = fresh
                        bundleAt = System.currentTimeMillis()
                    }
                }

                // 本地聚合用的网络：不走 NAS，直连采集站。
                // 超时给 12 秒：一次搜 60+ 个源，8 秒常在最后几个源上截断。
                val sourceHttp = remember { OkHttpHttp(timeoutSeconds = 12) }

                // 歌单详情单独一条连接、超时给 30 秒。
                // 它是最慢的接口：上游缓存没命中时现去上游逐首解析，
                // 千首大歌单实测 8~12 秒，压在 12 秒线上就会「刚好被自己掐断」。
                // 页面这边有 4.5 秒的「接口有点慢」提示 + 重试/返回，不会被拖到没法退出。
                val musicDetailHttp = remember { OkHttpHttp(timeoutSeconds = 30) }

                // NAS 之外的附加配置（TVBox 订阅 / 别人分享的配置包）：
                // 有它就不需要 NAS —— 这是「一份配置发给朋友」能成立的关键
                var extra by remember { mutableStateOf(ExtraConfig()) }
                LaunchedEffect(Unit) {
                    extra = withContext(Dispatchers.IO) { ExtraStore.load(this@MainActivity) }
                }
                // NAS 下发的源 + 订阅解析出的源：搜索/浏览/首页都用这一份
                val allSources = remember(bundle, extra) {
                    ((bundle?.sources ?: emptyList()) + extra.sources).distinctBy { it.api }
                }

                /**
                 * 搜索：**先本地**（直连所有源，并发合并），本地一条都没搜到才问 NAS。
                 *
                 * 这样 NAS 关机时搜索照常能用；NAS 在线时也基本用不到它。
                 */
                val doSearch: (String) -> kotlinx.coroutines.flow.Flow<List<com.projectionroom.shared.model.Vod>> =
                    remember(allSources) {
                        { kw ->
                            val srcs = allSources
                            // 一个源都没回应时别把异常咽成空列表 —— 搜索页要据此
                            // 说「片源没响应」，否则用户会以为自己片名打错了。
                            // 搜索只走本地直连 —— 它属于「资源加载」，不该依赖 NAS。
                            // NAS 只承担同步 / 投射 / 更新 / 配置四件事。
                            if (srcs.isEmpty()) {
                                kotlinx.coroutines.flow.emptyFlow()
                            } else {
                                // 必须切到 Default：解析 JSON、合并去重都是 CPU 活，
                                // 留在 Main 上会把主线程压住（实测详情页能压出 ANR）
                                com.projectionroom.shared.catalog.Catalog(
                                    sourceHttp,
                                    (bundle?.badPicHosts.orEmpty() + com.projectionroom.ui.component.BadPicHosts.all()),
                                )
                                    // 流式：每个源回来就发一版，先到的先上屏。
                                    // 等齐再返回的话，最慢那个源会把首屏拖到 12 秒。
                                    .searchStream(kw, srcs, deadlineMs = 12_000)
                                    .flowOn(kotlinx.coroutines.Dispatchers.Default)
                            }
                        }
                    }

                /** 详情：先本地（同名合并出线路），拿不到再问 NAS */
                val doDetail: suspend (String, String) -> com.projectionroom.shared.model.Vod? =
                    remember(allSources) {
                        { name, year ->
                            val srcs = allSources
                            val local = if (srcs.isNotEmpty()) {
                                runCatching {
                                    kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) {
                                        // 详情不用问遍所有源：挑前 30 个足够「同名合并」，
                                        // 71 个全查只会让点开详情的那一下更卡
                                        com.projectionroom.shared.catalog.Catalog(
                                            sourceHttp,
                                            (bundle?.badPicHosts.orEmpty() + com.projectionroom.ui.component.BadPicHosts.all()),
                                        )
                                            .detail(name, year, srcs.take(30), deadlineMs = 8_000)
                                    }
                                }.getOrNull()
                            } else null
                            // 详情是资源加载，不问 NAS
                            local
                        }
                    }

                /**
                 * 详情（流式）：每个源一回来就发一版，线路一条条冒出来。
                 * 本地一个源都没命中才退回 NAS（NAS 只有一版）。
                 */
                val doDetailStream: (String, String) -> kotlinx.coroutines.flow.Flow<Vod> =
                    remember(allSources) {
                        { name, year ->
                            val srcs = allSources
                            val local: kotlinx.coroutines.flow.Flow<Vod> =
                                if (srcs.isEmpty()) {
                                    kotlinx.coroutines.flow.emptyFlow()
                                } else {
                                    com.projectionroom.shared.catalog.Catalog(
                                            sourceHttp,
                                            (bundle?.badPicHosts.orEmpty() + com.projectionroom.ui.component.BadPicHosts.all()),
                                        )
                                        .detailStream(name, year, srcs.take(30), deadlineMs = 8_000)
                                        .flowOn(kotlinx.coroutines.Dispatchers.Default)
                                }
                            local
                        }
                    }

                // ── 音乐（上游聚合接口，App 直连）──
                // 接口公开、无签名，只有聚合域名校验 Referer；CDN 本身不校验，
                // 所以取到 CDN 地址后播放器可以直接播，NAS 完全不参与。
                // 聚合接口地址由配置包给出（NAS 改环境变量重发配置就换域名），
                // 仓库里不留默认地址 —— 没下发就整块关闭，一个请求都不发。
                val musicApi = remember(bundle?.music?.api, bundle?.music?.referer,
                                        bundle?.music?.lyricApi) {
                    val cfg = bundle?.music
                    com.projectionroom.shared.catalog.MusicApi(
                        http = sourceHttp,
                        base = cfg?.api?.takeIf { it.isNotBlank() }
                            ?: com.projectionroom.shared.catalog.MusicApi.DEFAULT_BASE,
                        referer = cfg?.referer?.takeIf { it.isNotBlank() }
                            ?: com.projectionroom.shared.catalog.MusicApi.REFERER,
                        lyricBase = cfg?.lyricApi.orEmpty(),
                        lyricReferer = cfg?.lyricReferer.orEmpty(),
                        detailHttp = musicDetailHttp,
                    )
                }
                // 分类歌单每页 24 张（和网页端同一个值，翻页按钮按这个 offset 往后接）
                val musicPage = 24
                val doMusicCats: (String) -> Flow<List<NasApi.MusicCatGroup>> = { src ->
                    flow {
                        val ser = ListSerializer(NasApi.MusicCatGroup.serializer())
                        // 分类树按数据源各存一份：网易是中文分类名，QQ 是官方 categoryId
                        val key = "music:cats:" + com.projectionroom.ui.music.MusicSources.keyOf(src)
                        val ctx = this@MainActivity
                        val cached = withContext(Dispatchers.IO) { FeedCache.read(ctx, key, ser) }
                        if (cached != null) emit(cached.value)
                        if (cached != null && !FeedCache.isForced() &&
                            FeedCache.isFresh(cached.at, FeedCache.FRESH_MS)
                        ) {
                            return@flow
                        }
                        val fresh = runCatching { musicApi.categories(src) }.getOrDefault(emptyList())
                        if (fresh.isNotEmpty()) {
                            emit(fresh)
                            withContext(Dispatchers.IO) {
                                FeedCache.write(ctx, key, System.currentTimeMillis(), fresh, ser)
                            }
                        }
                    }
                }
                val doMusicLists: (String, String) -> Flow<List<NasApi.Playlist>> = { src, cat ->
                    flow {
                        val ser = ListSerializer(NasApi.Playlist.serializer())
                        // src 必须进 key：否则切到 QQ 会先闪一下网易那份缓存
                        val key = "music:list:" + com.projectionroom.ui.music.MusicSources.keyOf(src) +
                            ":" + cat.ifBlank { "rec" }
                        val ctx = this@MainActivity
                        val cached = withContext(Dispatchers.IO) { FeedCache.read(ctx, key, ser) }
                        if (cached != null) emit(cached.value)
                        if (cached != null && !FeedCache.isForced() &&
                            FeedCache.isFresh(cached.at, FeedCache.FRESH_MS)
                        ) {
                            return@flow
                        }
                        // 空分类 = 首屏「推荐」：直接给推荐歌单，别拿空字符串去查
                        val local = runCatching {
                            if (cat.isBlank()) musicApi.recommend(14, src)
                            else musicApi.categoryPlaylists(cat, musicPage, 0, src)
                        }.getOrDefault(emptyList())
                        val fresh = local
                        if (fresh.isNotEmpty()) {
                            emit(fresh)
                            withContext(Dispatchers.IO) {
                                FeedCache.write(ctx, key, System.currentTimeMillis(), fresh, ser)
                            }
                        }
                    }
                }
                // 分类歌单「加载更多」：offset 由页面按已有条数给，不缓存（翻页内容只在当次有效）
                val doMusicMore: suspend (String, String, Int, Int) -> List<NasApi.Playlist> =
                    { src, cat, offset, limit ->
                        musicApi.categoryPlaylists(cat, limit, offset, src)
                    }
                // 不吞异常：超时 / HTTP 5xx / 域名解析失败都要原样交给歌单页，
                // 页面据此显示具体原因（以前一律压成空详情，全显示「取不到曲目」，
                // 明明是自己网络断了却像是歌单没了）
                val doMusicPlaylist: suspend (String) -> NasApi.PlaylistDetail = { id ->
                    musicApi.playlist(id)
                }
                val doTrackUrl: suspend (String) -> String = { id ->
                    // 失败给空串（当作没音源），但取消必须原样抛出去：
                    // 这里吞掉 CancellationException 的话，播放器会把「用户已经
                    // 切到下一首」误判成「这首没地址」，于是自动再跳一首 ——
                    // 连点几首歌就会串成一串乱跳
                    try {
                        musicApi.trackUrl(id)
                    } catch (e: kotlinx.coroutines.CancellationException) {
                        throw e
                    } catch (_: Throwable) {
                        ""
                    }
                }

                // 音乐播放器是进程内单例：把「取播放地址」的能力注入一次，
                // 之后切歌/续播都由它自己拉地址（地址带时效，不能预取）。
                // key 用 musicApi：配置包晚到会换掉实例，注入的 lambda 必须跟着换，
                // 否则播放器一直用「配置到达前」那个内置地址。
                LaunchedEffect(musicApi) {
                    com.projectionroom.ui.music.MusicBox.install(
                        resolve = { id -> doTrackUrl(id) },
                        lyric = { id -> runCatching { musicApi.lyric(id) }.getOrDefault(emptyList()) },
                        // 无版权曲目只给 30 秒片段，播到一半就断。这里判长度后跳过，
                        // 判断失败时一律放行（见 MusicApi.isFullTrack 的注释）。
                        // 取消同样要抛：这一趟回来时用户可能已经切走了
                        isFullTrack = { url ->
                            try {
                                musicApi.isFullTrack(url)
                            } catch (e: kotlinx.coroutines.CancellationException) {
                                throw e
                            } catch (_: Throwable) {
                                true
                            }
                        },
                    )
                }

                // 有歌在放就确保前台服务活着。
                // onCreate 里只 startService 一次，那一次要是被系统挡掉（冷启动竞态），
                // 整场播放都没有通知栏控制 —— 真机踩过，界面上还看不出异常。
                LaunchedEffect(com.projectionroom.ui.music.MusicBox.current?.id) {
                    if (com.projectionroom.ui.music.MusicBox.current != null) {
                        MusicService.start(this@MainActivity)
                    }
                }

                /** 直播：配置包里就带着整张频道表，NAS 不在也能列 */
                val doLive: () -> Flow<NasApi.LiveFeed> = remember(bundle, extra) {
                    {
                        flow {
                            val ser = ListSerializer(NasApi.LiveFeed.serializer())
                            val key = "live"
                            val ctx = this@MainActivity
                            val cached = withContext(Dispatchers.IO) { FeedCache.read(ctx, key, ser) }
                            cached?.value?.firstOrNull()?.let { emit(it) }
                            if (cached != null && !FeedCache.isForced() &&
                                FeedCache.isFresh(cached.at, FeedCache.FRESH_MS)
                            ) {
                                return@flow
                            }
                            val base = runCatching {
                                // 频道表属于「配置」：配置包里有就直接用，
                                // 只有配置里没有时才向 NAS 要一次（这是允许的配置类请求）
                                bundle?.live?.takeIf { it.channels.isNotEmpty() } ?: api.live()
                            }.getOrNull() ?: return@flow
                            // 订阅来的频道并进来（同名台合并线路，不重复列两次）
                            val feed = mergeLive(base, extra.live)
                            emit(feed)
                            withContext(Dispatchers.IO) {
                                FeedCache.write(
                                    ctx, key, System.currentTimeMillis(), listOf(feed), ser,
                                )
                            }
                        }
                    }
                }

                /**
                 * 片库：磁盘缓存先上屏 → 各站流式聚合（一个源回来刷一次）→ NAS 兜底。
                 * 与电视端同一套语义，只是各自持有自己的壳。
                 */
                val doBrowse: (String, Int, String, String) -> Flow<NasApi.BrowsePage> =
                    remember(allSources) {
                        { cat, pg, y, a ->
                            flow {
                                val srcs = allSources
                                // 界面传进来的是 slug（movie/series/…），配置包里 cats 的 value 是中文。
                                // 少翻这一步，本地永远匹配不到 type_id → 静默回落 NAS（NAS 一关片库就空）
                                val catName = com.projectionroom.shared.catalog.Cats.nameOf(cat)
                                val sites = srcs.count { it.typeIdsOf(catName).isNotEmpty() }
                                val key = "browse:$cat:$pg:$y:$a"
                                val ser = ListSerializer(Vod.serializer())
                                val ctx = this@MainActivity

                                fun page(items: List<Vod>, more: Boolean) = NasApi.BrowsePage(
                                    items = items,
                                    total = items.size,
                                    sites = sites,
                                    more = more,
                                )

                                val cached = withContext(Dispatchers.IO) {
                                    FeedCache.read(ctx, key, ser)
                                }
                                // 缓存里没存「还有没有下一页」：非空就先当有，
                                // 真到底了下一轮请求回来会把 more 修正成 false
                                if (cached != null) emit(page(cached.value, cached.value.isNotEmpty()))

                                if (cached != null &&
                                    FeedCache.isFresh(cached.at, FeedCache.BROWSE_FRESH_MS)
                                ) {
                                    return@flow
                                }

                                var latest = emptyList<Vod>()
                                var lastWrite = 0L
                                if (srcs.isNotEmpty()) {
                                    com.projectionroom.shared.catalog.Catalog(
                                            sourceHttp,
                                            (bundle?.badPicHosts.orEmpty() + com.projectionroom.ui.component.BadPicHosts.all()),
                                        )
                                        .browseStream(catName, pg, y, a, srcs, deadlineMs = 9_000)
                                        .flowOn(Dispatchers.Default)
                                        .collect { chunk ->
                                            val partial = chunk.items
                                            // 空快照也要发下去：换筛选后一条都没命中时，
                                            // 界面要显示「没有片子」，而不是留着上一次的结果
                                            if (partial.isNotEmpty()) latest = partial
                                            emit(page(partial, chunk.more))
                                            if (partial.isEmpty()) return@collect
                                            // 边拉边落盘：用户随时可能切走或杀进程，
                                            // 只在收尾写一次的话，那时候缓存还是空的
                                            val now = System.currentTimeMillis()
                                            if (now - lastWrite >= 1_500) {
                                                lastWrite = now
                                                withContext(Dispatchers.IO) {
                                                    FeedCache.write(ctx, key, now, partial, ser)
                                                }
                                            }
                                        }
                                    if (latest.isNotEmpty()) {
                                        withContext(Dispatchers.IO) {
                                            FeedCache.write(
                                                ctx, key, System.currentTimeMillis(), latest, ser,
                                            )
                                        }
                                    }
                                }

                            }
                        }
                    }

                // 同步也用 rawApi：收藏是「切换」语义，拿到旧快照会把
                // 「取消收藏」判成「已经一致」而跳过，NAS 上那条就永远删不掉
                val syncApi = rawApi

                var screen by remember { mutableStateOf<Screen>(Screen.Home) }
                var searchHistory by remember { mutableStateOf(SearchStore.list(this@MainActivity)) }
                // 搜索页状态放在这里而不是页面里：点进详情再返回时，页面会离开
                // composition、页面内的 remember 被丢掉，返回就成了空白搜索页
                val searchState = remember { com.projectionroom.ui.screen.SearchState() }

                // 「收藏到歌单」弹层：曲目行的心形/长按、播放页的心形共用这一个，
                // 弹层内容自己读 MusicLib / MusicShelf，这里只管开和关
                var sheetTrack by remember {
                    mutableStateOf<com.projectionroom.ui.music.MusicTrack?>(null)
                }
                // 歌单库改动代数：新建/加歌之后让「我的」页和歌单页重读一遍
                var shelfRev by remember { mutableIntStateOf(0) }
                // 直播/音乐本地库改动代数：收藏或记录删除后重读「我的」
                var mineRev by remember { mutableIntStateOf(0) }

                // 通知栏点歌名 → 落到全屏播放页。
                // 只在队列还在的时候跳：没有歌可放的话进去就是个空页面。
                LaunchedEffect(AppRoute.musicPlayerRequest) {
                    if (AppRoute.musicPlayerRequest > 0 &&
                        com.projectionroom.ui.music.MusicBox.hasQueue
                    ) {
                        screen = Screen.MusicPlayer(from = Screen.Home)
                    }
                }
                LaunchedEffect(AppRoute.pairRequest) {
                    if (AppRoute.pairRequest > 0) screen = Screen.Pair(from = Screen.Home)
                }
                LaunchedEffect(AppRoute.scanRequest) {
                    if (AppRoute.scanRequest > 0) screen = Screen.ScanPair(from = Screen.Home)
                }
                // 通知权限延到「真的要看/要听」的时候再问：这时它有用（后台播放控制条、
                // 投屏时叫醒电视），用户才知道为什么要给。弹之前先过一遍自己的卡片，
                // 系统那个框改不了样式，能改的是时机和前置说明
                var askNotif by remember { mutableStateOf(false) }
                LaunchedEffect(screen) {
                    if (screen !is Screen.Play && screen !is Screen.MusicPlayer) return@LaunchedEffect
                    if (android.os.Build.VERSION.SDK_INT < 33) return@LaunchedEffect
                    if (getSharedPreferences("proom_perm", MODE_PRIVATE)
                            .getBoolean("notif_asked", false)
                    ) {
                        return@LaunchedEffect
                    }
                    if (checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) ==
                        android.content.pm.PackageManager.PERMISSION_GRANTED
                    ) {
                        return@LaunchedEffect
                    }
                    askNotif = true
                }
                if (askNotif) {
                    NotifPermissionDialog(
                        onAllow = {
                            askNotif = false
                            // 只问一次：拒了就不再骚扰，用户想开自己去设置
                            getSharedPreferences("proom_perm", MODE_PRIVATE).edit()
                                .putBoolean("notif_asked", true).apply()
                            runCatching {
                                requestPermissions(
                                    arrayOf(android.Manifest.permission.POST_NOTIFICATIONS),
                                    9101,
                                )
                            }
                        },
                        onDismiss = {
                            askNotif = false
                            getSharedPreferences("proom_perm", MODE_PRIVATE).edit()
                                .putBoolean("notif_asked", true).apply()
                        },
                    )
                }
                // 联调：一条假片子，只有一集，地址由 intent 给（见 AppRoute.castDemoUrl）
                LaunchedEffect(AppRoute.castDemoUrl) {
                    val u = AppRoute.castDemoUrl
                    if (!u.isNullOrBlank()) {
                        screen = Screen.Play(
                            vod = Vod(
                                name = "投屏联调",
                                lines = listOf(
                                    Line(site = "测试源", episodes = listOf(Episode("正片", u)))
                                ),
                            ),
                            lineIndex = 0,
                            epIndex = 0,
                            from = Screen.Home,
                            openCast = AppRoute.castDemoOpenSheet,
                        )
                        AppRoute.castDemoUrl = null
                        AppRoute.castDemoOpenSheet = false
                    }
                }

                // 「立即播放」：首页/电视 Hero 上那颗按钮要直接进播放器。
                // 但首页卡片为了省内存把 lines 剥掉了，所以先补一次详情
                // （走 DetailCache，返回过的片子是 0ms），拿到线路再切播放页。
                var preparing by remember { mutableStateOf<Vod?>(null) }
                fun playDirect(v: Vod, from: Screen) {
                    if (preparing != null) return
                    scopeTop.launch {
                        preparing = v
                        val full = DetailCache.get(v.name, v.year)
                            ?: runCatching { doDetail(v.name, v.year) }.getOrNull()
                        preparing = null
                        if (full != null && full.lines.any { it.episodes.isNotEmpty() }) {
                            DetailCache.put(this@MainActivity, v.name, v.year, full)
                            screen = Screen.Play(full, 0, 0, from)
                        } else {
                            // 补不到线路就退回详情页，至少能手动换线路
                            screen = Screen.Detail(v, from)
                        }
                    }
                }

                // 补线路的这一两秒给个遮罩：否则点「立即播放」像是没反应
                if (preparing != null) {
                    androidx.compose.ui.window.Dialog(
                        onDismissRequest = {},
                        properties = androidx.compose.ui.window.DialogProperties(
                            usePlatformDefaultWidth = false
                        ),
                    ) {
                        Box(
                            Modifier.fillMaxSize().background(androidx.compose.ui.graphics.Color.Black.copy(alpha = 0.55f)),
                            contentAlignment = Alignment.Center,
                        ) {
                            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                                CircularProgressIndicator(color = ProomColor.accent)
                                Spacer(Modifier.height(14.dp))
                                Text(
                                    "正在打开「${preparing?.name.orEmpty()}」",
                                    style = ProomType.meta,
                                    color = ProomColor.muted,
                                )
                            }
                        }
                    }
                }

                // 首页：**本地拼**。片源地址存在本地 bundle 里，NAS 一年不开机也照样出新内容。
                // 首页是资源加载，不向 NAS 要数据（NAS 只管同步/投射/更新/配置）。
                var snapshot by remember { mutableStateOf<HomeSnapshot?>(null) }
                var loading by remember { mutableStateOf(true) }
                LaunchedEffect(bundle, extra, api) {
                    // 首屏快照也在 IO 上恢复：读文件 + 反序列化，不该占主线程
                    if (snapshot == null) {
                        snapshot = withContext(Dispatchers.IO) {
                            HomeCache.read(this@MainActivity)
                        }
                    }
                    // 冷启动这一瞬间 bundle 还在 IO 线程上解析，allSources 是空的。
                    // 等 2 秒还不来才说明确实没有本地配置（新装 / 没导过订阅），
                    // 这时首页就空着 —— 不去问 NAS。
                    if (bundle == null && extra.sources.isEmpty()) {
                        delay(2_000)
                        // 没有本地片源配置就直接空着：首页是资源加载，不问 NAS
                        loading = false
                        return@LaunchedEffect
                    }
                    val srcs = allSources
                    // 有快照就先让首屏落地，隔一会儿再打源站：
                    // 冷启动时 20 个请求和首帧渲染抢 CPU，第一屏会明显发涩
                    if (snapshot != null) delay(1_200)
                    // 缓存足够新就不重复拉：一次本地拼首页要打几十个源
                    if (srcs.isNotEmpty() && !HomeCache.isFresh(snapshot)) {
                        var got: com.projectionroom.shared.catalog.LocalHome.Feed? = null
                        runCatching {
                            // 流式：哪个分类先拉到就先画哪一排，不等五个分类都跑完
                            com.projectionroom.shared.catalog.LocalHome
                                .buildStream(sourceHttp, srcs, deadlineMs = 10_000)
                                .flowOn(Dispatchers.Default)
                                .collect { f ->
                                    if (f.isEmpty) return@collect
                                    got = f
                                    snapshot = HomeSnapshot(
                                        at = System.currentTimeMillis(),
                                        latest = f.latest,
                                        cats = f.cats,
                                    )
                                    loading = false
                                }
                        }
                        val local = got
                        if (local != null) {
                            snapshot = withContext(Dispatchers.IO) {
                                HomeCache.save(this@MainActivity, local)
                                HomeCache.read(this@MainActivity)
                            } ?: snapshot
                        }
                    }
                    loading = false
                }

                // 收藏 / 记录：本地主库，NAS 只是同步对象（见 LibraryStore / LibrarySync）
                var lib by remember { mutableStateOf(LibFile()) }
                // 本地主库读完了没有。同步必须等它：带着空库去同步，结果会把
                // 内存里这份记录覆盖成「NAS 上有什么」（没有 NAS 就是空的）——
                // 症状是刚进首页有「继续观看」，一两秒后整排消失。
                var libReady by remember { mutableStateOf(false) }
                LaunchedEffect(Unit) {
                    lib = withContext(Dispatchers.IO) { LibraryStore.load(this@MainActivity) }
                    libReady = true
                }
                val favs = lib.favorites()
                val hist = lib.history()
                // 「我的」顶栏那行「同步中…」读它。只是提示，不挡任何操作
                var syncing by remember { mutableStateOf(false) }
                // 下拉刷新靠它重跑同步（LaunchedEffect 的 key 变了才会重新执行）
                var syncTick by remember { androidx.compose.runtime.mutableIntStateOf(0) }
                LaunchedEffect(api, syncTick, libReady) {
                    if (!libReady) return@LaunchedEffect
                    // 启动先推未同步的改动，再拉 NAS 上的；离线时两边都失败，界面照旧用本地。
                    // 永久离线就不该每次启动都等它 10 秒 —— 交给熔断器。
                    syncing = true
                    val synced = NasGate.tryCall(timeoutMs = 6_000) {
                        runCatching { LibrarySync.sync(this@MainActivity, syncApi, lib) }.getOrNull()
                    }
                    if (synced != null) lib = synced
                    syncing = false
                }
                val scope = rememberCoroutineScope()

                // 系统返回键：逐屏回退，只在首页才真正退出
                BackHandler(enabled = screen != Screen.Home || sheetTrack != null) {
                    // 弹层开着时返回先关弹层
                    if (sheetTrack != null) {
                        sheetTrack = null
                        return@BackHandler
                    }
                    screen = when (val cur = screen) {
                        is Screen.Detail -> cur.from
                        is Screen.Play -> cur.from
                        // 遥控页的返回 = 退出投屏回到上一级，不是回播放页：
                        // 想接着在手机上看，页内有专门的「拿回手机看」
                        is Screen.CastRemote -> cur.from
                        is Screen.MusicPlayer -> cur.from
                        is Screen.Search -> cur.from
                        is Screen.Browse -> cur.from
                        is Screen.Playlist -> cur.from
                        is Screen.ShelfPlaylist -> cur.from
                        is Screen.Connect -> cur.from
                        is Screen.Mine -> cur.from
                        is Screen.Settings -> cur.from
                        is Screen.Pair -> cur.from
                        is Screen.ScanPair -> cur.from
                        else -> Screen.Home
                    }
                }

                // UI 要的 HomeFeed：本机记录 + 本地拼出来的推荐/货架
                val homeFeed = snapshot?.toFeed(lib.history(), lib.favorites())

                // 电视首页的滚动位置挂在这里：从详情页返回时位置不丢，焦点也接得上
                val tvHomeState = androidx.compose.foundation.lazy.rememberLazyListState()
                // 手机的 tab 同理：进详情/NAS 页再返回时，别把用户踢回第一个 tab
                var phoneTab by remember { mutableStateOf(0) }

                // Android 15+ 强制 edge-to-edge：内容会画到状态栏/手势条下面，
                // 状态栏还会吃掉那块区域的点击。除播放页（要满屏视频）外统一让开。
                // 顶部让开交给各页面自己（放外层会让正在退出的首页也一起上移，沉浸感瞬间消失）
                //
                // 首页例外：底部 tab 在 PhoneShell 里自己按 inset 垫高（背景要一直铺到屏幕底边），
                // 这里再垫一次就会多出一条空白，所以 Home 交给壳子处理。
                val insetMod = if (screen is Screen.Home) Modifier else Modifier.padding(bottom = barBottom)

                Box(Modifier.fillMaxSize().background(ProomColor.bg).then(insetMod)) {
                    // 页面切换动效：新页从右侧滑入淡入，旧页微左移淡出（硬切太突兀）
                androidx.compose.animation.AnimatedContent(
                    targetState = screen,
                    transitionSpec = {
                        // 页面栈语义：**下层页面永远不动**，只让"进来/出去的那一页"动。
                        //  前进：新页从右滑入，盖住不动的旧页
                        //  返回：旧页向右滑出，露出不动的新页（下层）
                        val fwd = depth(targetState) >= depth(initialState)
                        val ms = androidx.compose.animation.core.tween<IntOffset>(
                            300, easing = androidx.compose.animation.core.FastOutSlowInEasing,
                        )
                        if (fwd) {
                            (androidx.compose.animation.slideInHorizontally(
                                initialOffsetX = { it }, animationSpec = ms,
                            ) + androidx.compose.animation.fadeIn(
                                androidx.compose.animation.core.tween(160),
                            )).togetherWith(androidx.compose.animation.ExitTransition.None)
                        } else {
                            androidx.compose.animation.EnterTransition.None togetherWith
                                androidx.compose.animation.slideOutHorizontally(
                                    targetOffsetX = { it },
                                    animationSpec = androidx.compose.animation.core.tween(240),
                                )
                        }
                    },
                    label = "screen",
                ) { s ->
                    when (s) {
                        // 手机没有独立的「我的」页：它是 PhoneShell 里的一个 tab
                        is Screen.Mine -> Unit
                        is Screen.Home ->
                            // 手机：底部 tab 壳（搜索与「我的」都在壳里）
                            PhoneShell(
                                statusInset = barTop,
                                bottomInset = barBottom,
                                tab = phoneTab,
                                onTab = { phoneTab = it },
                                home = {
                                    PhoneFilm(
                                        loadBrowse = doBrowse,
                                        feed = homeFeed,
                                        loading = loading,
                                        statusInset = barTop,
                                        onOpen = { vod -> screen = Screen.Detail(vod = vod, from = s) },
                                        onPlay = { vod -> playDirect(vod, s) },
                                        onSearch = { screen = Screen.Search(from = s) },
                                        // 空首页那颗「去设置」：连 NAS、导配置、加订阅都在那一页
                                        onOpenSettings = { screen = Screen.Settings(from = s) },
                                        // 下拉刷新：重新在本地拼一次首页（片源都在本地，不用问 NAS）
                                        onRefresh = {
                                            scope.launch {
                                                val srcs = allSources
                                                if (srcs.isNotEmpty()) {
                                                    val local = runCatching {
                                                        com.projectionroom.shared.catalog.LocalHome
                                                            .build(sourceHttp, srcs, deadlineMs = 10_000)
                                                    }.getOrNull()
                                                    if (local != null && !local.isEmpty) {
                                                        snapshot = withContext(Dispatchers.IO) {
                                                            HomeCache.save(this@MainActivity, local)
                                                            HomeCache.read(this@MainActivity)
                                                        }
                                                    }
                                                }
                                            }
                                        },
                                    )
                                },
                                live = {
                                    LiveScreen(
                                        load = doLive,
                                        // 下拉刷新：打开强制窗口，否则 10 分钟内的磁盘快照会直接顶回来
                                        onForceRefresh = { FeedCache.force() },
                                        onPlay = { chs, idx ->
                                            // 播台就算一条「最近观看」，「我的」的直播页签靠它
                                            chs.getOrNull(idx)?.let {
                                                com.projectionroom.ui.live.LiveLib.touch(this@MainActivity, it)
                                            }
                                            val lp = livePlay(chs, idx)
                                            screen = Screen.Play(lp.vod, 0, lp.index, s, lp.urls)
                                        },
                                    )
                                },
                                music = {
                                    MusicScreen(
                                        loadCats = doMusicCats,
                                        // 下拉刷新：三路请求都要绕过磁盘缓存的新鲜期
                                        onForceRefresh = { FeedCache.force() },
                                        loadPlaylists = doMusicLists,
                                        loadMorePlaylists = doMusicMore,
                                        onOpenPlaylist = { p ->
                                            screen = Screen.Playlist(
                                                id = p.id, name = p.name,
                                                cover = p.cover, count = p.count, from = s,
                                            )
                                        },
                                        // 音乐页顶栏那颗放大镜搜的是歌，不是片：
                                        // 走和歌单同一套聚合接口（App 直连，NAS 不参与）。
                                        // 不吞异常：断网/502 要抛给页面显示「搜索失败」，
                                        // 压成空列表会被当成「没有找到」；取消同理必须原样抛
                                        searchTracks = { kw, src ->
                                            musicApi.search(kw, 40, src)
                                        },
                                        onPlayTracks = { tracks, index ->
                                            val q = tracks.map {
                                                com.projectionroom.ui.music.MusicTrack(
                                                    id = it.id, title = it.title,
                                                    artist = it.artist, cover = it.cover,
                                                )
                                            }
                                            com.projectionroom.ui.music.MusicBox
                                                .playAll(this@MainActivity, q, index, false)
                                        },
                                    )
                                },
                                mine = {
                                    MineScreen(
                                        favorites = favs,
                                        history = hist,
                                        // 直播/音乐走各自的本地库，映射成 UI 层的轻量模型
                                        channelFavs = com.projectionroom.ui.live.LiveLib
                                            .favorites(this@MainActivity)
                                            .map { MineChannel(it.name, it.group, it.urls) },
                                        channelHistory = com.projectionroom.ui.live.LiveLib
                                            .history(this@MainActivity)
                                            .map { MineChannel(it.name, it.group, it.urls) },
                                        trackFavs = com.projectionroom.ui.music.MusicLib
                                            .favorites(this@MainActivity)
                                            .map { MineTrack(it.id, it.title, it.artist, it.cover) },
                                        trackHistory = com.projectionroom.ui.music.MusicLib
                                            .history(this@MainActivity)
                                            .map { MineTrack(it.id, it.title, it.artist, it.cover) },
                                        // 我的歌单：自建的在前面，收藏来的在线歌单排后面
                                        shelf = remember(shelfRev, mineRev) {
                                            val ctx = this@MainActivity
                                            com.projectionroom.ui.music.MusicShelf.playlists(ctx)
                                                .map { MineShelf(it.id, it.name, it.cover, it.tracks.size) } +
                                                com.projectionroom.ui.music.MusicShelf.favs(ctx)
                                                    .map {
                                                        MineShelf(
                                                            id = it.id, name = it.name,
                                                            cover = it.cover, count = it.count,
                                                            online = true,
                                                        )
                                                    }
                                        },
                                        likedCount = remember(shelfRev, mineRev) {
                                            com.projectionroom.ui.music.MusicLib
                                                .favorites(this@MainActivity).size
                                        },
                                        likedCover = remember(shelfRev, mineRev) {
                                            com.projectionroom.ui.music.MusicLib
                                                .favorites(this@MainActivity)
                                                .firstOrNull()?.cover.orEmpty()
                                        },
                                        onOpenLiked = {
                                            screen = Screen.ShelfPlaylist(
                                                com.projectionroom.ui.music.MusicShelf.LIKED_ID,
                                                from = s,
                                            )
                                        },
                                        onOpenShelf = { pl ->
                                            screen = if (pl.online) {
                                                Screen.Playlist(
                                                    id = pl.id, name = pl.name,
                                                    cover = pl.cover, count = pl.count, from = s,
                                                )
                                            } else {
                                                Screen.ShelfPlaylist(pl.id, from = s)
                                            }
                                        },
                                        onCreatePlaylist = { name ->
                                            com.projectionroom.ui.music.MusicShelf
                                                .create(this@MainActivity, name)
                                            shelfRev++
                                        },
                                        loading = syncing,
                                        onOpen = { vod -> screen = Screen.Detail(vod = vod, from = s) },
                                        // 「接着看」直接进播放器：这里再绕一次详情页太啰嗦
                                        onPlay = { vod -> playDirect(vod, s) },
                                        onOpenChannel = { c ->
                                            val lp = livePlay(
                                                listOf(NasApi.LiveChannel(c.group, c.name, c.urls)), 0,
                                            )
                                            screen = Screen.Play(lp.vod, 0, 0, s, lp.urls)
                                        },
                                        onPlayChannel = { c ->
                                            val ch = NasApi.LiveChannel(c.group, c.name, c.urls)
                                            com.projectionroom.ui.live.LiveLib.touch(this@MainActivity, ch)
                                            val lp = livePlay(listOf(ch), 0)
                                            screen = Screen.Play(lp.vod, 0, 0, s, lp.urls)
                                        },
                                        onPlayTrack = { list, index ->
                                            // 整张收藏/记录交给播放器当队列，和歌单页一个行为
                                            val tracks = list.map {
                                                com.projectionroom.ui.music.MusicTrack(
                                                    id = it.id, title = it.title,
                                                    artist = it.artist, cover = it.cover,
                                                )
                                            }.filter { it.id.isNotBlank() }
                                            if (tracks.isNotEmpty()) {
                                                com.projectionroom.ui.music.MusicBox.playAll(
                                                    this@MainActivity, tracks,
                                                    index.coerceIn(0, tracks.size - 1),
                                                )
                                                screen = Screen.MusicPlayer(s)
                                            }
                                        },
                                        // 长按删除：影视先落本地库（带墓碑，防 NAS 旧数据拉回），
                                        // 再后台同步；直播/音乐本来就是本地库，删完直接重绘
                                        onRemoveVodFav = { vod ->
                                            lib = LibraryStore.removeFav(this@MainActivity, vod.name)
                                            scope.launch {
                                                runCatching {
                                                    LibrarySync.sync(this@MainActivity, syncApi, lib)
                                                }.onSuccess { lib = it }
                                            }
                                        },
                                        onRemoveVodHistory = { vod ->
                                            lib = LibraryStore.removeHistory(this@MainActivity, vod.name)
                                            scope.launch {
                                                runCatching {
                                                    LibrarySync.sync(this@MainActivity, syncApi, lib)
                                                }.onSuccess { lib = it }
                                            }
                                        },
                                        onRemoveChannelFav = { c ->
                                            com.projectionroom.ui.live.LiveLib
                                                .removeFav(this@MainActivity, c.name)
                                            mineRev++
                                        },
                                        onRemoveChannelHistory = { c ->
                                            com.projectionroom.ui.live.LiveLib
                                                .removeHistory(this@MainActivity, c.name)
                                            mineRev++
                                        },
                                        onRemoveTrackFav = { t ->
                                            com.projectionroom.ui.music.MusicLib.removeFav(
                                                this@MainActivity, t.id, t.title, t.artist,
                                            )
                                            com.projectionroom.ui.music.MusicBox.resyncFav()
                                            mineRev++
                                        },
                                        onRemoveTrackHistory = { t ->
                                            com.projectionroom.ui.music.MusicLib.removeHistory(
                                                this@MainActivity, t.id, t.title, t.artist,
                                            )
                                            mineRev++
                                        },
                                        onRefresh = { syncTick += 1 },
                                        onSettings = { screen = Screen.Settings(from = s) },
                                    )
                                },
                                // 有歌在放时，tab 栏上方常驻一条迷你播放条
                                miniPlayer = {
                                    MiniPlayerOrEmpty { screen = Screen.MusicPlayer(s) }
                                },
                            )
                        is Screen.Browse -> if (s.slug == "music") {
                            MusicScreen(
                                loadCats = doMusicCats,
                                onForceRefresh = { FeedCache.force() },
                                loadPlaylists = doMusicLists,
                                loadMorePlaylists = doMusicMore,
                                onOpenPlaylist = { p ->
                                            screen = Screen.Playlist(
                                                id = p.id, name = p.name,
                                                cover = p.cover, count = p.count, from = s,
                                            )
                                        },
                                // 同上：异常（含取消）原样抛给搜索页，别压成空列表
                                searchTracks = { kw, src ->
                                    musicApi.search(kw, 40, src)
                                },
                                onPlayTracks = { tracks, index ->
                                    val q = tracks.map {
                                        com.projectionroom.ui.music.MusicTrack(
                                            id = it.id, title = it.title,
                                            artist = it.artist, cover = it.cover,
                                        )
                                    }
                                    com.projectionroom.ui.music.MusicBox
                                        .playAll(this@MainActivity, q, index, false)
                                    // 这一页没有迷你条的位置：直接进播放器，
                                    // 否则点了歌什么都看不见（电视端也是这么跳的）
                                    screen = Screen.MusicPlayer(s)
                                },
                                onBack = { screen = s.from },
                                topInset = barTop,
                            )
                        } else if (s.slug == "live") {
                            LiveScreen(
                                load = doLive,
                                onForceRefresh = { FeedCache.force() },
                                onPlay = { chs, idx ->
                                    val lp = livePlay(chs, idx)
                                    screen = Screen.Play(lp.vod, 0, lp.index, s, lp.urls)
                                },
                                onBack = { screen = s.from },
                                topInset = barTop,
                            )
                        } else {
                            BrowseScreen(
                                slug = s.slug,
                                load = doBrowse,
                                onOpen = { vod -> screen = Screen.Detail(vod = vod, from = s) },
                                onBack = { screen = s.from },
                                topInset = barTop,
                            )
                        }

                        is Screen.Playlist -> {
                            // 曲目行的心形：先把「已收进歌单」算成一个 id 集合，别每行都扫一遍库。
                            // shelfRev 跟着弹层里的增删走；MusicBox.fav 管播放页那颗心形的改动
                            val savedKeys = remember(
                                shelfRev,
                                com.projectionroom.ui.music.MusicBox.fav,
                            ) { musicSavedKeys(this@MainActivity) }
                            var favOn by remember(s.id) {
                                mutableStateOf(
                                    com.projectionroom.ui.music.MusicShelf
                                        .isFav(this@MainActivity, s.id)
                                )
                            }
                            PlaylistScreen(
                                load = doMusicPlaylist,
                                // 落盘缓存：冷启动点进来先出上次的内容，再后台刷新。
                                // 上游那个详情接口冷请求 0.3~12 秒，不落盘就每次都重等一遍。
                                readCache = { sid ->
                                    PlaylistStore.read(this@MainActivity, sid)?.let {
                                        com.projectionroom.ui.screen.CachedPlaylist(it.at, it.detail)
                                    }
                                },
                                writeCache = { sid, detail ->
                                    PlaylistStore.save(this@MainActivity, sid, detail)
                                },
                                id = s.id,
                                topInset = barTop,
                                nowPlayingId = com.projectionroom.ui.music.MusicBox.playingId,
                                isPlaying = com.projectionroom.ui.music.MusicBox.playing,
                                // 点歌**不跳页**：只在底部弹迷你条，想全屏再点封面
                                onPlayTrack = { detail, index, shuffle ->
                                    val q = detail.tracks.map {
                                        com.projectionroom.ui.music.MusicTrack(
                                            id = it.id, title = it.title,
                                            artist = it.artist, cover = it.cover,
                                        )
                                    }
                                    com.projectionroom.ui.music.MusicBox
                                        .playAll(this@MainActivity, q, index, shuffle)
                                },
                                isTrackFav = { t -> savedKeys.contains(trackKey(t.id, t.title, t.artist)) },
                                // 心形与长按同一个动作：弹「收藏到歌单」，选一个进去
                                onAddToPlaylist = { t ->
                                    sheetTrack = com.projectionroom.ui.music.MusicTrack(
                                        id = t.id, title = t.title,
                                        artist = t.artist, cover = t.cover,
                                    )
                                },
                                fav = favOn,
                                onToggleFav = {
                                    favOn = com.projectionroom.ui.music.MusicShelf.toggleFav(
                                        this@MainActivity,
                                        id = s.id,
                                        name = s.name.ifBlank { "歌单 ${s.id}" },
                                        cover = s.cover,
                                        count = s.count,
                                    )
                                    shelfRev++
                                },
                                onBack = { screen = s.from },
                                footer = {
                                    // 底部让开已由外层 Box 统一做（padding = barBottom），
                                    // 这里再来一次 navigationBarsPadding 会多出一条空档
                                    Box(Modifier.fillMaxWidth()) {
                                        MiniPlayerOrEmpty { screen = Screen.MusicPlayer(s) }
                                    }
                                },
                            )
                        }

                        // 本地歌单（我喜欢的音乐 / 自建歌单）：曲目就在本地，
                        // 不走网络也不写缓存，改一次靠 reload 重读
                        is Screen.ShelfPlaylist -> {
                            val ctx = this@MainActivity
                            val savedKeys = remember(
                                shelfRev,
                                com.projectionroom.ui.music.MusicBox.fav,
                            ) { musicSavedKeys(ctx) }
                            PlaylistScreen(
                                load = { lid -> localPlaylistDetail(ctx, lid) },
                                local = true,
                                // 「收进歌单」弹层里增删也走这个代数，弹层关掉列表就是新的
                                reload = shelfRev,
                                id = s.id,
                                topInset = barTop,
                                nowPlayingId = com.projectionroom.ui.music.MusicBox.playingId,
                                isPlaying = com.projectionroom.ui.music.MusicBox.playing,
                                onPlayTrack = { detail, index, shuffle ->
                                    val q = detail.tracks.map {
                                        com.projectionroom.ui.music.MusicTrack(
                                            id = it.id, title = it.title,
                                            artist = it.artist, cover = it.cover,
                                        )
                                    }
                                    com.projectionroom.ui.music.MusicBox
                                        .playAll(ctx, q, index, shuffle)
                                },
                                isTrackFav = { t -> savedKeys.contains(trackKey(t.id, t.title, t.artist)) },
                                // 心形和长按都弹歌单列表；已经在这个歌单里就是「再点一次移出去」
                                onAddToPlaylist = { t ->
                                    sheetTrack = com.projectionroom.ui.music.MusicTrack(
                                        id = t.id, title = t.title,
                                        artist = t.artist, cover = t.cover,
                                    )
                                },
                                onBack = { screen = s.from },
                                footer = {
                                    Box(Modifier.fillMaxWidth()) {
                                        MiniPlayerOrEmpty { screen = Screen.MusicPlayer(s) }
                                    }
                                },
                            )
                        }

                        is Screen.Connect -> {
                            var connBusy by remember { mutableStateOf(false) }
                            var connHint by remember { mutableStateOf<String?>(null) }
                            ConnectScreen(
                                searching = connBusy,
                                hint = connHint,
                                current = baseUrl,
                                version = versionName,
                                topInset = barTop,
                                onBack = { screen = s.from },
                                onRetry = {
                                    scope.launch {
                                        connBusy = true
                                        connHint = null
                                        val found = withContext(Dispatchers.IO) { Discovery.find() }
                                        connBusy = false
                                        if (found != null) {
                                            NasStore.save(this@MainActivity, found)
                                            baseUrl = found
                                            screen = s.from
                                        } else {
                                            connHint = "没找到别的放映室，可以直接填地址"
                                        }
                                    }
                                },
                                onConnect = { raw ->
                                    val url = NasStore.normalize(raw)
                                    if (url == null) {
                                        connHint = "地址格式不对，示例：192.0.2.10:8899"
                                    } else {
                                        NasStore.save(this@MainActivity, url)
                                        baseUrl = url
                                        screen = s.from
                                    }
                                },
                            )
                        }

                        is Screen.Settings -> {
                            // 设置页的状态：配置版本/源数/缓存占用/版本号都在这里拼
                            var setMsg by remember { mutableStateOf<String?>(null) }
                            // 扫码推送之类的外部动作，结果带回来显示在底部那一行
                            LaunchedEffect(Unit) {
                                AppRoute.settingsMessage?.let {
                                    setMsg = it
                                    AppRoute.settingsMessage = null
                                }
                            }
                            var setBusy by remember { mutableStateOf(false) }
                            var update by remember { mutableStateOf<AppUpdate?>(null) }
                            var cacheSize by remember { mutableStateOf("—") }
                            LaunchedEffect(Unit) {
                                cacheSize = withContext(Dispatchers.IO) { cacheSizeText() }
                            }

                            /**
                             * 把一份配置文本落到本地。
                             *
                             * 导入 = 覆盖：对方给的包就是他此刻能用的全套，
                             * 合并只会产生两套互相打架的分类映射。
                             */
                            suspend fun importPack(text: String?): String {
                                if (text.isNullOrBlank()) return "没有读到内容"
                                val pack = ShareConfig.decode(text)
                                    ?: return "不是放映室的配置文件"
                                pack.bundle?.let { b ->
                                    withContext(Dispatchers.IO) { ConfigStore.save(this@MainActivity, b) }
                                    bundle = b
                                    bundleAt = System.currentTimeMillis()
                                }
                                pack.extra?.let { e ->
                                    extra = withContext(Dispatchers.IO) { ExtraStore.save(this@MainActivity, e) }
                                }
                                val n = (pack.bundle?.sources?.size ?: 0) + (pack.extra?.sources?.size ?: 0)
                                val c = (pack.bundle?.live?.channels?.size ?: 0) + (pack.extra?.live?.size ?: 0)
                                return "已导入 $n 个源 · $c 个台"
                            }

                            /** 订阅变了：重算并落盘（旧结果在算完前保持不变） */
                            suspend fun refreshSubs(next: ExtraConfig, okMsg: String) {
                                setBusy = true
                                extra = withContext(Dispatchers.IO) { ExtraStore.save(this@MainActivity, next) }
                                val resolved = runCatching {
                                    SubResolver.resolve(sourceHttp, next)
                                }.getOrNull()
                                if (resolved != null) {
                                    extra = withContext(Dispatchers.IO) {
                                        ExtraStore.save(this@MainActivity, resolved)
                                    }
                                    setMsg = "$okMsg · ${resolved.sources.size} 个源 / ${resolved.live.size} 个频道"
                                } else {
                                    setMsg = "订阅解析失败，检查地址是否可访问"
                                }
                                setBusy = false
                            }

                            val importPicker = androidx.activity.compose.rememberLauncherForActivityResult(
                                androidx.activity.result.contract.ActivityResultContracts.OpenDocument()
                            ) { uri ->
                                if (uri != null) scopeTop.launch {
                                    setBusy = true
                                    val text = withContext(Dispatchers.IO) {
                                        runCatching {
                                            contentResolver.openInputStream(uri)
                                                ?.bufferedReader()?.readText()
                                        }.getOrNull()
                                    }
                                    setMsg = importPack(text)
                                    setBusy = false
                                }
                            }
                            SettingsScreen(
                                topInset = barTop,
                                state = SettingsState(
                                    nasUrl = baseUrl.orEmpty(),
                                    configVersion = bundle?.version.orEmpty(),
                                    configSources = bundle?.sources?.size ?: 0,
                                    configAt = if (bundleAt > 0) {
                                        "本次已同步 · ${agoText(bundleAt)}"
                                    } else "",
                                    shareInfo = if (allSources.isNotEmpty() || extra.live.isNotEmpty()) {
                                        "${allSources.size} 个源 · ${(bundle?.live?.channels?.size ?: 0) + extra.live.size} 个台"
                                    } else "",
                                    subs = extra.subs.map {
                                        com.projectionroom.ui.screen.SubRow(
                                            url = it.url,
                                            name = it.name.ifBlank {
                                                it.url.removePrefix("https://").removePrefix("http://")
                                                    .substringBefore('/')
                                            },
                                            info = it.note,
                                            ok = it.ok,
                                        )
                                    },
                                    versionName = versionName.orEmpty(),
                                    versionCode = appVersionCode(),
                                    // 缓存体积要算目录，放 IO
                                    cacheSize = cacheSize,
                                    update = update,
                                    message = setMsg,
                                    busy = setBusy,
                                ),
                                onBack = { screen = s.from },
                                onChangeNas = { screen = Screen.Connect(from = s) },
                                onSyncConfig = {
                                    setMsg = null
                                    // 版本号变了才重写文件，没变就只提示一句
                                    val before = bundle?.version
                                    configTick += 1
                                    scopeTop.launch {
                                        setBusy = true
                                        // 给 LaunchedEffect 一点时间跑完，再从同一份状态读结果
                                        kotlinx.coroutines.delay(1_500)
                                        setBusy = false
                                        setMsg = when {
                                            bundle == null -> "还没拿到配置，检查 NAS 地址"
                                            bundle?.version != before ->
                                                "配置已更新到 ${bundle?.version}"
                                            else -> "配置已是最新（$before）"
                                        }
                                    }
                                },
                                onImportBuiltIn = {
                                    setMsg = null
                                    scopeTop.launch {
                                        setBusy = true
                                        // 读 assets + 落盘都在 IO；读完立刻回读一次，
                                        // 显示的是真正落盘的那份，而不是内存里的副本
                                        val built = withContext(Dispatchers.IO) {
                                            if (ConfigStore.importBuiltIn(this@MainActivity)) {
                                                ConfigStore.read(this@MainActivity)
                                            } else null
                                        }
                                        setBusy = false
                                        if (built == null) {
                                            setMsg = "内置配置读不出来，重装一下 APK"
                                        } else {
                                            bundle = built
                                            bundleAt = System.currentTimeMillis()
                                            setMsg = "已恢复内置配置：${built.sources.size} 个源 · " +
                                                "${built.live.channels.size} 个台"
                                        }
                                    }
                                },
                                onClearCache = {
                                    scopeTop.launch {
                                        setBusy = true
                                        val freed = withContext(Dispatchers.IO) { clearCaches() }
                                        cacheSize = withContext(Dispatchers.IO) { cacheSizeText() }
                                        setBusy = false
                                        setMsg = "已清理 $freed"
                                    }
                                },
                                onCheckUpdate = {
                                    scopeTop.launch {
                                        setBusy = true
                                        setMsg = null
                                        val raw = runCatching {
                                            sourceHttp.get("$baseUrl/api/app/latest?kind=phone")
                                        }.getOrNull()
                                        val info = raw?.let { parseAppLatest(it, appVersionCode()) }
                                        setBusy = false
                                        if (info == null) {
                                            setMsg = "NAS 上还没有发布手机端的安装包"
                                        } else {
                                            update = info
                                            setMsg = if (info.newer) {
                                                "发现新版本 v${info.versionName}"
                                            } else "已是最新版本"
                                        }
                                    }
                                },
                                onScanPair = { screen = Screen.ScanPair(from = s) },
                                onShowPair = { screen = Screen.Pair(from = s) },
                                onExport = {
                                    val text = ShareConfig.encode(bundle, extra)
                                    scopeTop.launch {
                                        val f = withContext(Dispatchers.IO) {
                                            ShareConfig.writeTemp(this@MainActivity, text)
                                        }
                                        val uri = runCatching {
                                            androidx.core.content.FileProvider.getUriForFile(
                                                this@MainActivity,
                                                "$packageName.fileprovider",
                                                f,
                                            )
                                        }.getOrNull()
                                        if (uri == null) {
                                            setMsg = "导出失败"
                                            return@launch
                                        }
                                        val send = Intent(Intent.ACTION_SEND).apply {
                                            type = "application/json"
                                            putExtra(Intent.EXTRA_STREAM, uri)
                                            putExtra(Intent.EXTRA_SUBJECT, "放映室配置")
                                            // 有些 IM 只认文本，附一句说明至少知道这是什么
                                            putExtra(
                                                Intent.EXTRA_TEXT,
                                                "放映室的配置文件，导入后不需要 NAS 也能用",
                                            )
                                            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                                        }
                                        runCatching {
                                            startActivity(Intent.createChooser(send, "分享配置"))
                                        }
                                        setMsg = "已导出 ${allSources.size} 个源"
                                    }
                                },
                                onImportFile = { importPicker.launch(arrayOf("application/json", "*/*")) },
                                onImportClipboard = {
                                    val cm = getSystemService(android.content.ClipboardManager::class.java)
                                    val t = cm?.primaryClip
                                        ?.takeIf { it.itemCount > 0 }
                                        ?.getItemAt(0)?.text?.toString()
                                    scopeTop.launch {
                                        setBusy = true
                                        setMsg = importPack(t)
                                        setBusy = false
                                    }
                                },
                                onAddSub = { url ->
                                    if (!url.startsWith("http", ignoreCase = true)) {
                                        setMsg = "地址要以 http 开头"
                                    } else if (extra.subs.any { it.url == url }) {
                                        setMsg = "这条订阅已经在列表里了"
                                    } else {
                                        scopeTop.launch {
                                            refreshSubs(
                                                extra.copy(subs = extra.subs + SubEntry(url = url)),
                                                "订阅已添加",
                                            )
                                        }
                                    }
                                },
                                onRemoveSub = { url ->
                                    scopeTop.launch {
                                        refreshSubs(
                                            extra.copy(subs = extra.subs.filterNot { it.url == url }),
                                            "订阅已删除",
                                        )
                                    }
                                },
                                onRefreshSubs = {
                                    scopeTop.launch { refreshSubs(extra, "订阅已刷新") }
                                },
                                onDownloadUpdate = {
                                    // 交给系统浏览器下载 + 安装：App 内下载要额外申请
                                    // 「安装未知来源」权限，还要处理 FileProvider，不值当
                                    runCatching {
                                        startActivity(
                                            Intent(
                                                Intent.ACTION_VIEW,
                                                android.net.Uri.parse("$baseUrl/api/app/download?kind=phone"),
                                            )
                                        )
                                    }
                                },
                            )
                        }

                        is Screen.Pair -> {
                            // 电视端开一个临时 HTTP 服务等手机推配置
                            val code = remember { Pair.newCode() }
                            val ip = remember { Pair.localIp().orEmpty() }
                            var state by remember { mutableStateOf<PairState>(PairState.Waiting) }
                            var port by remember { mutableStateOf(0) }
                            var qr by remember {
                                mutableStateOf<androidx.compose.ui.graphics.ImageBitmap?>(null)
                            }
                            val server = remember(code) {
                                PairServer(code) { payload ->
                                    val pack = ShareConfig.decode(payload)
                                        ?: throw IllegalArgumentException("不是放映室的配置文件")
                                    withContext(Dispatchers.IO) {
                                        pack.bundle?.let { ConfigStore.save(this@MainActivity, it) }
                                        pack.extra?.let { ExtraStore.save(this@MainActivity, it) }
                                    }
                                    val n = (pack.bundle?.sources?.size ?: 0) +
                                        (pack.extra?.sources?.size ?: 0)
                                    val c = (pack.bundle?.live?.channels?.size ?: 0) +
                                        (pack.extra?.live?.size ?: 0)
                                    withContext(Dispatchers.Main) {
                                        pack.bundle?.let { bundle = it }
                                        pack.extra?.let { extra = it }
                                        bundleAt = System.currentTimeMillis()
                                        state = PairState.Done("已接收 $n 个源 · $c 个台")
                                    }
                                    "已接收，电视上可以直接用了"
                                }
                            }
                            DisposableEffect(code) {
                                if (ip.isBlank()) {
                                    state = PairState.Unavailable("电视没有连上局域网")
                                } else if (server.start(scopeTop)) {
                                    port = server.port
                                    qr = runCatching {
                                        Pair.qrBitmap(PairTarget(ip, port, code).encode())
                                            ?.asImageBitmap()
                                    }.getOrNull()
                                } else {
                                    state = PairState.Unavailable("端口被占用，重试或重启电视端")
                                }
                                onDispose { server.stop() }
                            }
                            PairScreen(
                                qr = qr,
                                code = code,
                                address = if (port > 0) "$ip:$port" else ip,
                                state = state,
                                topInset = barTop,
                                onBack = { screen = s.from },
                            )
                        }

                        is Screen.ScanPair -> {
                            // 扫码只是「拿到电视地址」的手段，扫完落到哪由入口决定：
                            // 设置进来的是导入配置，播放页投屏面板进来的是投屏。
                            val castPlay = s.castPlay
                            val toRemote: (String, String) -> Unit = { base, name ->
                                val play = castPlay
                                if (play != null) {
                                    val live = play.liveUrls.isNotEmpty() ||
                                        play.vod.lines.firstOrNull()?.site == "直播"
                                    screen = Screen.CastRemote(
                                        vod = play.vod,
                                        lineIndex = play.lineIndex,
                                        epIndex = play.epIndex,
                                        live = live,
                                        liveUrls = play.liveUrls,
                                        lanBase = base,
                                        lanName = name.ifBlank { "电视" },
                                        autoPlay = true,
                                        from = play.from,
                                    )
                                }
                            }
                            // 码里只有地址，设备名要问一次 /proom/info（配对码里没名字）
                            val connectLan: (com.projectionroom.shared.cast.CastCode) -> Unit = { code ->
                                if (castPlay == null) {
                                    AppRoute.settingsMessage = "这个码只能用来投屏，请从设置里导入配置"
                                    screen = s.from
                                } else {
                                    scopeTop.launch {
                                        val info = runCatching {
                                            com.projectionroom.shared.cast.LanCastClient().info(code.base)
                                        }.getOrNull()
                                        if (info == null) {
                                            AppRoute.settingsMessage =
                                                "连不上 ${code.base.removePrefix("http://")}，确认电视没休眠、两台风同一网络"
                                            screen = castPlay
                                        } else {
                                            toRemote(code.base, code.name.ifBlank { info.name })
                                        }
                                    }
                                }
                            }
                            ScanPairScreen(
                                castMode = castPlay != null,
                                onScanned = { raw ->
                                    if (castPlay != null) {
                                        val code = com.projectionroom.shared.cast.LanCast.codeOf(raw)
                                        if (code == null) {
                                            AppRoute.settingsMessage = "这个码里没有电视地址"
                                            screen = castPlay
                                        } else {
                                            connectLan(code)
                                        }
                                    } else {
                                        val target = PairTarget.parse(raw)
                                        if (target == null) {
                                            AppRoute.settingsMessage = "这不是放映室的配对码"
                                            screen = Screen.Settings(from = s.from)
                                        } else {
                                            scopeTop.launch {
                                                val text = ShareConfig.encode(bundle, extra)
                                                val r = runCatching { PairClient.push(target, text) }
                                                    .getOrElse { it.message ?: "发送失败" }
                                                AppRoute.settingsMessage = r
                                                screen = Screen.Settings(from = s.from)
                                            }
                                        }
                                    }
                                },
                                onManualCast = { addr ->
                                    val base = com.projectionroom.shared.cast.LanCast.normalizeBase(addr)
                                    if (base == null) {
                                        AppRoute.settingsMessage = "地址格式不对，示例：192.0.2.20:49521"
                                        screen = castPlay ?: s.from
                                    } else {
                                        connectLan(com.projectionroom.shared.cast.CastCode(base))
                                    }
                                },
                            onManual = { addr, code ->
                                val host = addr.substringBefore(':').trim()
                                val p = addr.substringAfter(':', "").trim().toIntOrNull()
                                    ?: Pair.PORT
                                if (host.isBlank()) {
                                    AppRoute.settingsMessage = "地址格式不对，示例：192.0.2.20:8898"
                                    screen = Screen.Settings(from = s.from)
                                } else {
                                    scopeTop.launch {
                                        val text = ShareConfig.encode(bundle, extra)
                                        val r = runCatching {
                                            PairClient.push(PairTarget(host, p, code), text)
                                        }.getOrElse { it.message ?: "发送失败" }
                                        AppRoute.settingsMessage = r
                                        screen = Screen.Settings(from = s.from)
                                    }
                                }
                            },
                                onBack = { screen = s.from },
                            )
                        }

                        is Screen.Search -> SearchScreen(
                            search = doSearch,
                            state = searchState,
                            onOpen = { vod -> screen = Screen.Detail(vod = vod, from = s) },
                            onBack = { screen = s.from },
                            topInset = barTop,
                            history = searchHistory,
                            onHistoryCommit = { kw -> searchHistory = SearchStore.add(this@MainActivity, kw) },
                            onHistoryRemove = { kw -> searchHistory = SearchStore.remove(this@MainActivity, kw) },
                            onHistoryClear = { searchHistory = SearchStore.clear(this@MainActivity) },
                        )

                        is Screen.Detail -> {
                            // 详情页三层：先上屏 → 再补缓存 → 最后流式刷新。
                            //  1. 列表页那份 vod 本来就有片名/海报/简介，进来立刻能看；
                            //  2. 内存/磁盘里有上次的详情（含线路）就直接替换；
                            //  3. 每个源回来一版，线路一条条长出来。
                            // 封面以列表带过来的那张为准：用户点进来看到的就是它。
                            // 详情流每回来一版都会重算 vod.pic（各源不一样、有的还是空），
                            // 换 URL 时 Glide 没有占位图、也没有过渡，必然黑一帧 —— 就是"进来闪一下"。
                            val seed = remember(s.vod.name, s.vod.year) {
                                val cached = DetailCache.get(s.vod.name, s.vod.year)
                                when {
                                    cached == null -> s.vod
                                    s.vod.pic.isBlank() -> cached
                                    else -> cached.copy(pic = s.vod.pic)
                                }
                            }
                            var full by remember(s.vod.name) { mutableStateOf<Vod?>(seed) }
                            var refreshing by remember(s.vod.name) { mutableStateOf(false) }
                            var err by remember(s.vod.name) { mutableStateOf<String?>(null) }
                            var linesLoading by remember(s.vod.name) {
                                mutableStateOf(seed.lines.isEmpty())
                            }
                            var refreshTick by remember(s.vod.name) {
                                androidx.compose.runtime.mutableIntStateOf(0)
                            }

                            LaunchedEffect(s.vod.name, refreshTick) {
                                err = null
                                val force = refreshTick > 0

                                if (!force && !DetailCache.isFresh(s.vod.name, s.vod.year)) {
                                    val disk = withContext(Dispatchers.IO) {
                                        DetailCache.hydrate(this@MainActivity, s.vod.name, s.vod.year)
                                    }
                                    if (disk != null && disk.lines.isNotEmpty()) {
                                        // 磁盘里存的是上次那版封面，别覆盖屏幕上已经有的那张
                                        val keep = full?.pic.orEmpty()
                                        full = if (keep.isNotBlank()) disk.copy(pic = keep) else disk
                                        linesLoading = false
                                    }
                                }
                                if (!force && DetailCache.isFresh(s.vod.name, s.vod.year)) {
                                    linesLoading = false
                                    return@LaunchedEffect
                                }

                                linesLoading = full?.lines.isNullOrEmpty()
                                var got = false
                                runCatching {
                                    doDetailStream(s.vod.name, s.vod.year).collect { v ->
                                        got = true
                                        // 同上：封面只允许「从无到有」，不允许多次改写
                                        val keep = full?.pic.orEmpty()
                                        full = if (keep.isNotBlank()) v.copy(pic = keep) else v
                                        linesLoading = false
                                        DetailCache.put(this@MainActivity, s.vod.name, s.vod.year, v)
                                    }
                                }.onFailure { e -> if (!got) err = e.message }
                                linesLoading = false
                                refreshing = false
                            }

                            val vod = full
                            when {
                                vod == null -> com.projectionroom.ui.component.DetailSkeleton(
                                    topInset = barTop,
                                    onBack = { screen = s.from },
                                )
                                err != null && vod.lines.isEmpty() -> CenterHint(
                                    text = "读取失败：$err",
                                    topInset = barTop,
                                    onBack = { screen = s.from },
                                )
                                vod != null -> DetailScreen(
                                    vod = vod,
                                    loadingLines = linesLoading,
                                    refreshing = refreshing,
                                    onRefresh = {
                                        refreshing = true
                                        DetailCache.invalidate(s.vod.name, s.vod.year)
                                        refreshTick += 1
                                    },
                                    isFavorite = favs.any { it.name == vod.name },
                                    onToggleFavorite = {
                                        // 先落本地（立刻有反馈），再后台推给 NAS；推不上去就留着 pending
                                        lib = LibraryStore.toggleFav(this@MainActivity, vod)
                                        scope.launch {
                                            runCatching { LibrarySync.sync(this@MainActivity, syncApi, lib) }
                                                .onSuccess { lib = it }
                                        }
                                    },
                                    onPlay = { li, ei ->
                                        screen = Screen.Play(vod, li, ei, s)
                                    },
                                    onBack = { screen = s.from },
                                    topInset = barTop,
                                )
                                else -> CenterHint(
                                    text = "这部片没有可播线路",
                                    topInset = barTop,
                                    onBack = { screen = s.from },
                                )
                            }
                        }

                        is Screen.Play -> {
                            // 视频和直播共用一套播放器（直播靠 live 标志收掉进度/倍速）。
                            // 音乐已经独立成 Screen.MusicPlayer，读的是全局 MusicBox。
                            val isLive = s.liveUrls.isNotEmpty() ||
                                s.vod.lines.firstOrNull()?.site == "直播"
                            PlayerScreen(
                                vod = s.vod,
                                startLine = s.lineIndex,
                                startEp = s.epIndex,
                                // 手机上直接转横屏：16:9 竖着看上下两条大黑边
                                rotateLandscape = true,
                                live = isLive,
                                liveUrls = s.liveUrls,
                                // 电视是接收端：播放器右上角的锁/画中画/投屏都不该出现
                                // 联调：`-e screen cast` 进来就展开投屏面板
                                openCastOnEnter = s.openCast,
                                // 直连源站：ExoPlayer 自己带 Referer/UA，不需要 NAS 中转。
                                // NAS 关机也要能播 —— 这是把代理摘掉的原因。
                                resolveUrl = { it },
                                // 直播收藏：换台是在播放器内部发生的，只能按台名现查/现切
                                liveFavOf = { name ->
                                    com.projectionroom.ui.live.LiveLib
                                        .isFav(this@MainActivity, name)
                                },
                                onToggleLiveFav = { name ->
                                    val i = s.vod.lines.firstOrNull()?.episodes
                                        ?.indexOfFirst { it.name == name } ?: -1
                                    com.projectionroom.ui.live.LiveLib.toggle(
                                        this@MainActivity,
                                        NasApi.LiveChannel(
                                            name = name,
                                            urls = if (i >= 0) {
                                                s.liveUrls.getOrElse(i) { emptyList() }
                                            } else emptyList(),
                                        ),
                                    )
                                },
                                onProgress = { ep, pos, dur ->
                                    lib = LibraryStore.touchHistory(
                                        this@MainActivity, s.vod, ep, pos, dur,
                                    )
                                    scope.launch {
                                        runCatching {
                                            LibrarySync.sync(this@MainActivity, syncApi, lib)
                                        }.onSuccess { lib = it }
                                    }
                                },
                                // 投上去就把这一页换掉：PlayerScreen 一销毁，本地播放器
                                // 跟着 release，缓冲和声音都停，手机彻底变成遥控器
                                onCastStarted = { line, ep, nas, dlna, lan ->
                                    screen = Screen.CastRemote(
                                        vod = s.vod,
                                        lineIndex = line,
                                        epIndex = ep,
                                        live = isLive,
                                        liveUrls = s.liveUrls,
                                        nasId = nas?.id.orEmpty(),
                                        nasName = nas?.name.orEmpty(),
                                        dlnaLocation = dlna?.location.orEmpty(),
                                        dlnaName = dlna?.name.orEmpty(),
                                        lanBase = lan?.base.orEmpty(),
                                        lanName = lan?.name.orEmpty(),
                                        from = s.from,
                                    )
                                },
                                // 搜不到电视（路由器关了广播、双频不在一个网段）时的出路：
                                // 去扫电视上的码，扫到直接走上面的 lan 分支
                                onScanCast = {
                                    screen = Screen.ScanPair(from = s.from, castPlay = s)
                                },
                                onBack = { screen = s.from },
                            )
                        }

                        is Screen.CastRemote -> {
                            // 只传 id：设备状态由遥控页自己按 id 轮询，
                            // 传快照的话电视一重连，页面就永远显示离线
                            val dlna = if (s.dlnaLocation.isNotBlank()) {
                                com.projectionroom.shared.cast.CastDevice(
                                    name = s.dlnaName,
                                    location = s.dlnaLocation,
                                )
                            } else null

                            com.projectionroom.ui.screen.CastRemoteScreen(
                                vod = s.vod,
                                startLine = s.lineIndex,
                                startEp = s.epIndex,
                                live = s.live,
                                liveUrls = s.liveUrls,
                                nasId = s.nasId,
                                nasName = s.nasName,
                                dlnaTarget = dlna,
                                lanBase = s.lanBase,
                                lanName = s.lanName,
                                autoPlay = s.autoPlay,
                                // 退出后回上一个页面（投屏已在页内 stop 掉）
                                onExitCast = { screen = s.from },
                            )
                        }

                        is Screen.MusicPlayer -> {
                            // 收藏状态在 MusicBox 里（通知栏和这一页读同一份），
                            // 不需要壳再传进来
                            com.projectionroom.ui.screen.MusicPlayerScreen(
                                onBack = { screen = s.from },
                                // 播放页那颗心按状态分流，不能一律弹清单：
                                // 亮着的时候用户点它想的是「取消收藏」，再弹一层「收藏到歌单」
                                // 会让人以为收藏根本没生效，还得再选一次。
                                onAddToPlaylist = { t ->
                                    val ctx = this@MainActivity
                                    val liked = com.projectionroom.ui.music.MusicLib
                                        .isFav(ctx, t.id, t.title, t.artist)
                                    val lists = com.projectionroom.ui.music.MusicShelf.playlistsWith(ctx, t)
                                    val total = lists.size + if (liked) 1 else 0
                                    when {
                                        // 还没收进任何歌单：这才是「挑一个放进去」
                                        total == 0 -> sheetTrack = t
                                        // 只有一处：直接取消，不再多问一遍
                                        liked && total == 1 -> {
                                            com.projectionroom.ui.music.MusicLib.toggle(ctx, t)
                                            android.widget.Toast.makeText(
                                                ctx,
                                                "已移出「${com.projectionroom.ui.music.MusicShelf.LIKED_NAME}」",
                                                android.widget.Toast.LENGTH_SHORT,
                                            ).show()
                                            shelfRev++
                                            com.projectionroom.ui.music.MusicBox.resyncFav()
                                        }
                                        total == 1 -> {
                                            com.projectionroom.ui.music.MusicShelf.removeTrack(ctx, lists[0].id, t)
                                            android.widget.Toast.makeText(
                                                ctx,
                                                "已移出「${lists[0].name}」",
                                                android.widget.Toast.LENGTH_SHORT,
                                            ).show()
                                            shelfRev++
                                            com.projectionroom.ui.music.MusicBox.resyncFav()
                                        }
                                        // 好几个歌单里都有：删哪个得让人挑，弹层里点一下就是移出
                                        else -> sheetTrack = t
                                    }
                                },
                            )
                        }
                    }
                    }

                    // 「收藏到歌单」弹层挂在最外层：歌单页和播放页共用，
                    // 关掉之后两者都要重新读一遍收藏状态
                    sheetTrack?.let { t ->
                        AddToPlaylistSheet(
                            track = t,
                            onDismiss = { sheetTrack = null },
                            onChanged = {
                                shelfRev++
                                com.projectionroom.ui.music.MusicBox.resyncFav()
                            },
                        )
                    }
                }
            }
        }
    }

    /**
     * 真正退出（首页按 BACK / 从最近任务划掉）时把 App 收干净。
     *
     * 音乐服务是 START_STICKY —— 不主动 stop 的话，进程会一直挂在那儿等系统
     * 重启它，用户看到的就是「App 已经退出了，音乐还在后台放」。
     *
     * `isFinishing` 用来区分「主动退出」和「系统回收 / 配置变更」：
     * 后者不能收摊，否则用户转个屏音乐就没了。
     */
    override fun onDestroy() {
        if (isFinishing) {
            // 只 pause 不够：MusicBox 里的 ExoPlayer 实例还在，音频输出就还在。
            // 必须 shutdown 把它整个释放掉
            runCatching { com.projectionroom.ui.music.MusicBox.shutdown() }
            runCatching {
                stopService(
                    android.content.Intent(this, com.projectionroom.app.MusicService::class.java)
                )
            }
        }
        super.onDestroy()
    }

    /**
     * 通知栏点了「歌名 / 封面」进来的路由。
     *
     * 不能通过 Intent 直接开一个播放页 Activity：播放器是进程内单例
     * （[com.projectionroom.ui.music.MusicBox]），Activity 重建就等于把歌接过来，
     * 所以只让 MainActivity 读一个标记、把落地页切成播放页。
     */
    private fun readRoute(intent: Intent?) {
        if (intent?.getBooleanExtra(MusicService.EXTRA_OPEN_PLAYER, false) == true) {
            AppRoute.musicPlayerRequest += 1
            // 清掉标记：旋转屏幕、从后台回来时不该又跳一次播放页
            intent.removeExtra(MusicService.EXTRA_OPEN_PLAYER)
        }
        // 直接落到某一页：`am start -e screen pair` / 以后的深链接都用它
        when (intent?.getStringExtra(EXTRA_SCREEN)) {
            "pair" -> AppRoute.pairRequest += 1
            "scan" -> AppRoute.scanRequest += 1
            // 联调落点：只在 debuggable 包里认，正式包忽略
            "castdemo" -> if ((applicationInfo.flags and
                    android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0
            ) {
                AppRoute.castDemoUrl = intent.getStringExtra("url").orEmpty()
            }
            // 同上，但进去顺手把投屏面板展开：横屏播放器里 adb 点不准顶栏，
            // 没有这条路就没法验面板版式
            "cast" -> if ((applicationInfo.flags and
                    android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0
            ) {
                AppRoute.castDemoUrl = intent.getStringExtra("url").orEmpty()
                AppRoute.castDemoOpenSheet = true
            }
        }
        intent?.removeExtra(EXTRA_SCREEN)
    }

    /** 当前安装包的 versionCode（设置页和检查更新都要用） */
    private fun appVersionCode(): Long {
        val p = packageManager.getPackageInfo(packageName, 0)
        return if (android.os.Build.VERSION.SDK_INT >= 28) p.longVersionCode
        else p.versionCode.toLong()
    }

    /** 接口缓存 + 图片缓存占了多少 */
    private fun cacheBytes(): Long {
        fun dirSize(d: java.io.File): Long =
            if (!d.exists()) 0L else d.walkTopDown().filter { it.isFile }.sumOf { it.length() }
        return dirSize(java.io.File(cacheDir, "api")) +
            dirSize(java.io.File(cacheDir, "image_cache"))
    }

    private fun cacheSizeText(): String = humanSize(cacheBytes())

    /**
     * 清缓存。
     *
     * 只删 cache 目录下的两个子目录 —— 那是「可再生」的东西（接口响应、图片），
     * 删掉只是下次要重新下载。收藏、播放记录、配置包都在 filesDir，不碰。
     */
    private fun clearCaches(): String {
        val before = cacheBytes()
        runCatching { java.io.File(cacheDir, "api").deleteRecursively() }
        // 图片缓存：Glide 默认落在 image_manager_disk_cache；image_cache 是旧版 Coil 的目录，
        // 从老版本升上来的机器上可能还留着，一并清掉。删目录够用，不会崩。
        runCatching { java.io.File(cacheDir, "image_manager_disk_cache").deleteRecursively() }
        runCatching { java.io.File(cacheDir, "image_cache").deleteRecursively() }
        return humanSize((before - cacheBytes()).coerceAtLeast(0L))
    }

    /** /api/app/latest 的返回：{versionCode, versionName, size, notes, ...} */
    private fun parseAppLatest(raw: String, currentCode: Long): AppUpdate? {
        val o = runCatching {
            kotlinx.serialization.json.Json.parseToJsonElement(raw) as kotlinx.serialization.json.JsonObject
        }.getOrNull() ?: return null
        fun str(k: String): String =
            (o[k] as? kotlinx.serialization.json.JsonPrimitive)?.content.orEmpty()
        val code = str("versionCode").toLongOrNull() ?: return null
        return AppUpdate(
            versionName = str("versionName").ifBlank { "0" },
            versionCode = code,
            sizeMb = humanSize(str("size").toLongOrNull() ?: 0L),
            notes = str("notes"),
            newer = code > currentCode,
        )
    }

    private fun humanSize(bytes: Long): String = when {
        bytes >= 1024L * 1024 -> "%.1f MB".format(bytes / 1048576.0)
        bytes >= 1024L -> "%.0f KB".format(bytes / 1024.0)
        else -> "$bytes B"
    }

    /** 「刚刚 / 3 分钟前 / 2 小时前」，比一串时间戳好读 */
    private fun agoText(at: Long): String {
        val d = System.currentTimeMillis() - at
        return when {
            d < 60_000 -> "刚刚"
            d < 3_600_000 -> "${d / 60_000} 分钟前"
            d < 86_400_000 -> "${d / 3_600_000} 小时前"
            else -> "${d / 86_400_000} 天前"
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        readRoute(intent)
    }
}

/**
 * 跨「通知 → Activity」的一次性路由请求。
 *
 * 用自增计数而不是 Boolean：连点两次通知也要能再回到播放页
 * （用户可能在播放页按了返回、又点了一次通知）。
 */
internal object AppRoute {
    var musicPlayerRequest by androidx.compose.runtime.mutableIntStateOf(0)
    /** 要求直接打开配对页（二维码） */
    var pairRequest by androidx.compose.runtime.mutableIntStateOf(0)
    /** 要求直接打开扫码页 */
    var scanRequest by androidx.compose.runtime.mutableIntStateOf(0)
    /** 扫码/推送这类「不是页面自己发起」的结果，回设置页时显示一次 */
    var settingsMessage: String? = null
    /**
     * 联调专用：直接带着一个裸地址进播放页（仅 debuggable 包）。
     *
     * 投屏联调需要「播放器里正在放一个确定可播的地址」，但片库的线路
     * 取决于采集站当下的状态，时有时无。这条路由让投屏面板可以稳定复现：
     *   adb shell am start -n com.projectionroom.app/.MainActivity \
     *     -e screen castdemo -e url http://10.0.2.2:8099/test.mp4
     */
    var castDemoUrl: String? = null
    /** 上一条路由的附加动作：进播放页就展开投屏面板（`-e screen cast`） */
    var castDemoOpenSheet: Boolean = false
}

@Composable
private fun CenterHint(
    text: String,
    loading: Boolean = false,
    /** 状态栏高度：左上角的返回要让开，否则压在时钟那一行上 */
    topInset: androidx.compose.ui.unit.Dp = 0.dp,
    /**
     * 传了就在左上角画返回按钮。
     *
     * 失败 / 无线路这类页面是**死胡同**：整页一个可聚焦项都没有，再不给返回，
     * 触摸电视盒、手机投屏过来或者遥控器没 BACK 键的用户就直接出不去了
     * （硬件 BACK 键只是碰巧可用，不能当唯一出口）。
     */
    onBack: (() -> Unit)? = null,
) {
    Box(Modifier.fillMaxSize()) {
        if (onBack != null) {
            com.projectionroom.ui.component.PageBackBar(
                onBack = onBack,
                // 贴边放会被屏幕圆角/焦点环裁掉一圈，和其它页一样留出左边距
                modifier = Modifier
                    .align(Alignment.TopStart)
                    .padding(start = 12.dp, top = 8.dp),
                topInset = topInset,
            )
        }
        Column(
            Modifier.align(Alignment.Center),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            if (loading) {
                CircularProgressIndicator(color = ProomColor.accent)
                Spacer(Modifier.height(12.dp))
            }
            Text(text, style = ProomType.meta, color = ProomColor.muted)
        }
    }
}

/**
 * 迷你播放条：有歌在放才占位置。
 *
 * 没有队列时返回空内容而不是隐藏一个固定高度的容器 —— 否则歌单页底部
 * 会多出一条 56dp 的黑带，把最后几首挤出屏幕。
 */
@Composable
private fun MiniPlayerOrEmpty(onOpen: () -> Unit) {
    if (com.projectionroom.ui.music.MusicBox.hasQueue) {
        com.projectionroom.ui.music.MiniPlayerBar(onOpen = onOpen)
    }
}

/**
 * 通知权限说明框。
 *
 * 系统那个「允许放映室向您发送通知吗」只能由系统画，改不了；这里能做的是
 * 在它前面把用途说清楚，并且只在用户真的要播放时才问。
 */
@Composable
private fun NotifPermissionDialog(onAllow: () -> Unit, onDismiss: () -> Unit) {
    // 不再用 usePlatformDefaultWidth=false + fillMaxSize：横屏播放页里那样拿到的
    // 窗口高度是竖屏的，卡片会被顶到屏幕外面去。用平台默认宽度，窗口紧贴内容，遮罩照旧全屏
    androidx.compose.ui.window.Dialog(onDismissRequest = onDismiss) {
        com.projectionroom.ui.component.PermissionCard(
            title = "开个通知，播放才有控制条",
            message = "音乐在后台继续放、手机上把电视叫醒，都靠这条通知。不发广告，也不打扰。",
            icon = { tint -> com.projectionroom.ui.component.BellGlyph(tint, 26.dp) },
            primary = "开启通知",
            onPrimary = onAllow,
            secondary = "暂不开启",
            onSecondary = onDismiss,
        )
    }
}

/* ── 歌单/收藏用的小工具（壳层，不污染 UI 参数） ── */

/** 一首歌的身份：有 id 用 id，没有就退回「歌名 + 歌手」（早期收藏没有 id） */
private fun trackKey(id: String, title: String, artist: String): String =
    if (id.isNotBlank()) id else "$title|$artist"

/** 收藏库的 id 集合：曲目列表里有几百行，不能每行都去扫一遍收藏 */
private fun musicFavKeys(ctx: android.content.Context): Set<String> =
    com.projectionroom.ui.music.MusicLib.favorites(ctx)
        .map { trackKey(it.id, it.title, it.artist) }
        .toSet()

/**
 * 已被收进任意歌单的 id 集合：「我喜欢的音乐」+ 所有自建歌单。
 *
 * 曲目行的心形现在表示「这首歌已经有归属」——点它不再直接塞默认歌单，
 * 而是弹出歌单列表让人挑一个，所以点亮条件要看全部歌单。
 */
private fun musicSavedKeys(ctx: android.content.Context): Set<String> {
    val shelf = com.projectionroom.ui.music.MusicShelf
    val keys = HashSet<String>(256)
    keys += musicFavKeys(ctx)
    shelf.playlists(ctx).forEach { p ->
        p.tracks.forEach { keys += trackKey(it.id, it.title, it.artist) }
    }
    return keys
}

/**
 * 本地歌单 → 详情页要的那份结构。
 *
 * 自建歌单和「我喜欢的音乐」都套进 [NasApi.PlaylistDetail]，
 * 这样它们和在线歌单共用同一个详情页（播放、收藏、长按收歌单全都有），
 * 不用再写一套长得差不多的页面。
 */
private fun localPlaylistDetail(
    ctx: android.content.Context,
    id: String,
): NasApi.PlaylistDetail {
    val shelf = com.projectionroom.ui.music.MusicShelf
    val key = com.projectionroom.ui.music.MusicLib
    if (id == shelf.LIKED_ID) {
        val favs = key.favorites(ctx)
        return NasApi.PlaylistDetail(
            id = id,
            name = shelf.LIKED_NAME,
            cover = favs.firstOrNull()?.cover.orEmpty(),
            desc = "点过心形的歌都在这里",
            count = favs.size,
            tracks = favs.map {
                NasApi.Track(id = it.id, title = it.title, artist = it.artist, cover = it.cover)
            },
        )
    }
    val p = shelf.playlist(ctx, id)
    return NasApi.PlaylistDetail(
        id = id,
        name = p?.name ?: "歌单",
        cover = p?.cover.orEmpty(),
        desc = "自建歌单",
        count = p?.tracks?.size ?: 0,
        tracks = (p?.tracks ?: emptyList()).map {
            NasApi.Track(id = it.id, title = it.title, artist = it.artist, cover = it.cover)
        },
    )
}
