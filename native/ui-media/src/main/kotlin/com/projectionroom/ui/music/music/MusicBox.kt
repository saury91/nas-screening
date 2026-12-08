package com.projectionroom.ui.music

import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.Player
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import com.projectionroom.shared.catalog.Lrc
import com.projectionroom.shared.catalog.LrcLine
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** 一首歌：接口只给 id，播放地址是点击时才取的（带时效，不能预取） */
data class MusicTrack(
    val id: String,
    val title: String,
    val artist: String,
    val cover: String = "",
    val album: String = "",
)

enum class RepeatMode { All, One, Shuffle }

/**
 * 全局音乐播放器。
 *
 * 之前是「点一首歌 → 弹一个全屏播放页 → 页面里 new 一个 ExoPlayer」，
 * 退出页面播放器就 release，歌立刻断。而且没法做「底部播放条」这种常驻入口。
 *
 * 现在改成进程内单例：播放器、队列、进度都挂在这里，
 * 歌单页、迷你条、全屏页读的是同一份状态 —— 关掉全屏页歌还在放。
 *
 * 不做前台服务/通知栏：这版只保证 App 在前台时正常，退到后台被系统回收属于预期。
 */
object MusicBox {

    /** 接口挑 UA，和 MusicApi 一致；不带头某些 CDN 会 403 */
    private const val UA =
        "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) " +
            "Chrome/120.0 Mobile Safari/537.36"

    /** 连续失败上限：挡住 CDN 403 时的无限跳歌 */
    private const val MAX_FAIL_STREAK = 5

    var queue: List<MusicTrack> by mutableStateOf(emptyList())
        private set
    var index: Int by mutableStateOf(0)
        private set
    var playing: Boolean by mutableStateOf(false)
        private set
    var loading: Boolean by mutableStateOf(false)
        private set
    var position: Long by mutableStateOf(0L)
        private set
    var duration: Long by mutableStateOf(0L)
        private set
    var repeat: RepeatMode by mutableStateOf(RepeatMode.All)
        private set
    var error: String? by mutableStateOf(null)
        private set

    /** 歌单里正在播/刚播过的那首，用来在列表里打高亮 */
    var playingId: String by mutableStateOf("")
        private set

    /** 当前这首的歌词（没版权/没歌词就是空表） */
    var lyric: List<LrcLine> by mutableStateOf(emptyList())
        private set

    /** 当前唱到第几行；-1 = 还没开始 */
    var lyricAt: Int by mutableStateOf(-1)
        private set

    /**
     * 当前这首是否已收藏。
     *
     * 放在 MusicBox 而不是各页面自己查偏好：通知栏和全屏页要读同一份，
     * 在通知栏点了收藏，回到页面必须已经变了 —— 各查各的做不到。
     */
    var fav: Boolean by mutableStateOf(false)
        private set

    val current: MusicTrack? get() = queue.getOrNull(index)
    val hasQueue: Boolean get() = queue.isNotEmpty()

    private var exo: ExoPlayer? = null
    private var resolve: (suspend (String) -> String)? = null
    private var resolveLyric: (suspend (String) -> List<LrcLine>)? = null
    /** 判「是不是完整曲目」；没注入就走 `{ true }`，等价于不判 */
    private var resolveFullTrack: (suspend (String) -> Boolean)? = null
    private var lyricJob: Job? = null
    private var loadJob: Job? = null
    private var ticker: Job? = null
    /** 连续失败计数：整张歌单都没音源时不能无限自动「下一首」 */
    private var failStreak = 0
    /**
     * 切歌代次。
     *
     * 取播放地址是一次几秒的网络往返（302 解跳转 + 探长度），用户连点几首时
     * 前一次的 job 会被 cancel —— 但 cancel 掐不断已经发出去的阻塞请求，它返回后
     * 仍会继续往下跑。每次 [loadCurrent] 领一个号，加载链路每一步都核对：
     * 号不是最新的就直接作废，绝不能把「用户已经切走了」当成「这首没有音源」
     * 去自动跳下一首 —— 那样连点几次就会串成一串乱跳。
     */
    private var loadSeq = 0
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    /** 没装 resolver 之前的最后一次请求，装上后补播 */
    private var pending: Triple<Context, List<MusicTrack>, Int>? = null

    /**
     * 由壳注入「取播放地址 / 取歌词 / 判断是否完整曲目」的能力
     * （要问外部接口，不能写死在 UI 层）。
     *
     * [isFullTrack] 缺省视为完整：只有在线音源才需要判片段，
     * 本地曲库（Subsonic/ID3）不该为此多一次网络往返。
     */
    fun install(
        resolve: suspend (String) -> String,
        lyric: suspend (String) -> List<LrcLine> = { emptyList() },
        isFullTrack: suspend (String) -> Boolean = { true },
    ) {
        this.resolve = resolve
        this.resolveLyric = lyric
        this.resolveFullTrack = isFullTrack
        pending?.let { (ctx, q, i) ->
            pending = null
            playAll(ctx, q, i)
        }
    }

    private fun player(ctx: Context): ExoPlayer {
        exo?.let { return it }
        // 监听器跟着单例活到进程结束，闭包一旦抓住 Activity 就再也放不掉，
        // 所以这里只留 application
        val app = ctx.applicationContext
        val p = ExoPlayer.Builder(app).build()
        // 熄屏/锁屏后 WiFi 会被省电策略掐掉：声明要网络，播放才不会在后台断流
        p.setWakeMode(C.WAKE_MODE_NETWORK)
        // 让系统按音乐处理：来电/别的 App 播放时自动压低或暂停
        p.setAudioAttributes(
            AudioAttributes.Builder()
                .setUsage(C.USAGE_MEDIA)
                .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
                .build(),
            true,
        )
        p.addListener(object : Player.Listener {
            override fun onIsPlayingChanged(isPlaying: Boolean) {
                playing = isPlaying
            }

            override fun onPlaybackStateChanged(state: Int) {
                when (state) {
                    Player.STATE_READY -> {
                        loading = false
                        duration = p.duration.coerceAtLeast(0L)
                        // 真正放出来才算「这首有音源」：清零放在 setMediaSource 之前的话，
                        // CDN 403 会把计数一次次抹掉，变成无限跳歌
                        failStreak = 0
                        // 会话 id 要等播放器真正建好才有，这里绑定并套用当前预设。
                        // 每次都调：看完视频后 eq 已经绑到视频的会话上了，回音乐得抢回来
                        AudioFx.init(app)
                        AudioFx.attach(p.audioSessionId)
                    }
                    Player.STATE_BUFFERING -> loading = true
                    Player.STATE_ENDED -> {
                        // 睡眠定时设的是「听完这首」：到末尾就停，不自动接下一首
                        if (SleepTimer.onTrackEnded()) {
                            playing = false
                        } else if (repeat != RepeatMode.One) {
                            // 单曲循环交给 ExoPlayer 自己；其余走「下一首」
                            next(auto = true)
                        }
                    }
                }
            }

            override fun onPlayerError(e: androidx.media3.common.PlaybackException) {
                loading = false
                // 版权/下架的曲子在接口里就是个空地址：跳下一首，别停在这儿
                skipOrStop("这首放不了，已跳过")
            }
        })
        exo = p
        // 睡眠定时的预淡出：定时器只给 0..1 的系数，落到哪一路由这里决定。
        // 注册在播放器创建时，所以全屏页关掉、只在后台放时也照样收音量。
        SleepTimer.setFadeSink(this) { k -> runCatching { p.volume = k } }
        startTicker()
        return p
    }

    private fun startTicker() {
        if (ticker != null) return
        ticker = scope.launch {
            while (true) {
                exo?.let {
                    // 暂停时也要读一次：暂停状态下拖进度条，歌词同样得跟到那一句。
                    // 值没变时 mutableStateOf 不会触发重组，所以不算白跑
                    val pos = it.currentPosition
                    if (pos != position) position = pos
                    if (it.duration > 0 && it.duration != duration) duration = it.duration
                    val at = Lrc.indexAt(lyric, pos)
                    if (at != lyricAt) lyricAt = at
                }
                // 250ms：歌词换行要跟得上，1 秒的粒度会把间隔短的句子直接跳过去
                delay(250)
            }
        }
    }

    /** 整张歌单开播 */
    fun playAll(ctx: Context, tracks: List<MusicTrack>, start: Int, shuffle: Boolean = false) {
        if (tracks.isEmpty()) return
        appContext = ctx.applicationContext
        val resolver = resolve ?: run {
            pending = Triple(ctx, tracks, start)
            return
        }
        queue = tracks
        index = start.coerceIn(0, tracks.size - 1)
        repeat = if (shuffle) RepeatMode.Shuffle else RepeatMode.All
        // 从歌单重新开播必须把上一轮的单曲循环改回来：只改状态不落到 ExoPlayer 上，
        // 它内部会一直是 REPEAT_MODE_ONE，STATE_ENDED 永不触发
        applyRepeat()
        loadCurrent(ctx, resolver)
    }

    /** 在已排好的队列里跳某一首 */
    fun playAt(ctx: Context, i: Int) {
        if (i !in queue.indices) return
        index = i
        resolve?.let { loadCurrent(ctx, it) }
    }

    private fun loadCurrent(ctx: Context, resolver: suspend (String) -> String) {
        val t = current ?: return
        // 新歌的进度必须从零开始：留着上一首的 duration，加载期屏上就是一个
        // 看着能拖、实际拖不动的旧进度条
        position = 0
        duration = 0
        lyricAt = -1
        // 先领号再 cancel：被取消的那个 job 回来时一看号变了，就知道该闭嘴
        val seq = ++loadSeq
        loadLyric(t)
        loadJob?.cancel()
        error = null
        loading = true
        playingId = t.id
        fav = savedSomewhere(ctx, t)
        // 开播就算一条播放记录（「我的 - 播放记录」里的音乐页签靠它）
        MusicLib.touch(ctx, t)
        val p = player(ctx)
        // 旧歌在这里就掐掉。新地址要现取（302 解跳转再探长度，一两秒很常见），
        // 这期间要是让旧歌继续响着，用户看到的是「点了没反应，还是原来那首」，
        // 接着就会连点好几首。清干净之后屏上是「新歌名 + 正在加载」，符合预期。
        if (p.mediaItemCount > 0) {
            p.stop()
            p.clearMediaItems()
        }
        loadJob = scope.launch {
            val url = fetchOrNull { resolver(t.id) }.orEmpty()
            if (seq != loadSeq) return@launch
            if (url.isBlank()) {
                // 没有版权/下架：直接跳下一首（整个队列都没地址时兜底停下）
                skipOrStop("「${t.title}」没有可用音源，已跳过")
                return@launch
            }
            // 上游对无版权曲目只给 30 秒片段（约 480KB）：放下去就是「播一半突然断」，
            // 不如和「没有音源」同样处理 —— 跳下一首，把原因说清楚。
            // 判断本身失败时放行：宁可放过一首片段，也不要卡住整张歌单。
            val full = fetchOrNull { resolveFullTrack?.invoke(url) ?: true } ?: true
            if (seq != loadSeq) return@launch
            if (!full) {
                skipOrStop("「${t.title}」只有试听片段，已跳过")
                return@launch
            }
            val factory = DefaultHttpDataSource.Factory()
                .setAllowCrossProtocolRedirects(true)
                .setDefaultRequestProperties(mapOf("User-Agent" to UA))
            p.setMediaSource(
                DefaultMediaSourceFactory(factory).createMediaSource(
                    MediaItem.Builder().setUri(url).build()
                )
            )
            // prepare 之前再核一次：上一首可能是单曲循环，模式不对这首放完就停住不动
            applyRepeat()
            p.prepare()
            p.playWhenReady = true
        }
    }

    /**
     * 包住一次可能失败的网络取数：失败给 null，**但取消要原样抛出去**。
     *
     * 原写法是 `runCatching { ... }.getOrDefault("")`。协程被 cancel 时
     * CancellationException 也会被 runCatching 吞掉，返回一个「正常的空值」，
     * 于是「用户已经切走了」被下游当成「这首没有音源」，直接自动跳下一首。
     * 连点几首歌，就会看到高亮和歌名自己一趟趟往下窜。
     */
    private suspend fun <T> fetchOrNull(block: suspend () -> T): T? =
        try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (_: Throwable) {
            null
        }

    /**
     * 拉歌词：异步、失败就算了。
     *
     * 这里必须核对「拿回来时还是不是这首」—— 用户连点两次下一首时，
     * 上一首的歌词可能后到，直接赋值就会串台。
     */
    private fun loadLyric(t: MusicTrack) {
        lyric = emptyList()
        lyricAt = -1
        lyricJob?.cancel()
        val fetch = resolveLyric ?: return
        lyricJob = scope.launch {
            val lines = fetchOrNull { fetch(t.id) }.orEmpty()
            if (current?.id == t.id) {
                lyric = lines
                // 歌词是异步到的：到货时按当前进度定位，别停在第一句
                lyricAt = Lrc.indexAt(lines, position)
            }
        }
    }

    /** 一首放不了就跳下一首；连续失败到上限就停，别无限空转 */
    private fun skipOrStop(msg: String) {
        failStreak += 1
        // 阈值不能用 queue.size：队列上千首时等于永远不触发。封顶 5 次，
        // 队首那几首恰好都没版权也能及时收手
        val limit = minOf(queue.size.coerceAtLeast(1), MAX_FAIL_STREAK)
        if (failStreak >= limit) {
            // 队列可能很长，说「整个歌单」会误导；把触发次数和下一步说清楚
            error = "连续 $limit 首都没放出来：没有可用音源，或网络不通；点播放可重试"
            loading = false
            exo?.pause()
            // 队列留着：用户按播放键还能再试一次（toggle 会重走一遍取地址）
            return
        }
        error = msg
        next(auto = true)
    }

    fun toggle() {
        val p = exo ?: return
        if (p.isPlaying) {
            p.pause()
        } else {
            // 整单都失败之后播放器里是空的（mediaItemCount == 0），此时 play() 是个哑键：
            // 队列还在，就清掉错误重新取一次地址
            if (p.mediaItemCount == 0 && queue.isNotEmpty()) {
                val ctx = appContext ?: return
                val resolver = resolve ?: return
                error = null
                loadCurrent(ctx, resolver)
                return
            }
            // 刚看完视频时均衡器还挂在视频的音频会话上，这里抢回来
            appContext?.let { AudioFx.init(it) }
            AudioFx.attach(p.audioSessionId)
            p.play()
        }
    }

    fun next(auto: Boolean = false) {
        if (queue.isEmpty()) return
        val ctx = appContext ?: return
        val resolver = resolve ?: return
        index = when (repeat) {
            // 随机：换一首和当前不同的
            RepeatMode.Shuffle -> if (queue.size == 1) index else {
                var n = index
                while (n == index) n = (queue.indices).random()
                n
            }
            else -> (index + 1) % queue.size
        }
        loadCurrent(ctx, resolver)
    }

    fun prev() {
        if (queue.isEmpty()) return
        val ctx = appContext ?: return
        val resolver = resolve ?: return
        // 播了 5 秒以上按「重头放」，和主流播放器一致
        if (position > 5_000L) {
            seek(0)
            return
        }
        index = (index - 1 + queue.size) % queue.size
        loadCurrent(ctx, resolver)
    }

    fun seek(ms: Long) {
        val p = exo ?: return
        // 空 timeline 上 seekTo 会抛 IllegalSeekPositionException：加载失败、刚 stop 完
        // 都会短暂是这种状态，而进度条这时仍然在屏上
        if (p.mediaItemCount == 0) return
        val to = ms.coerceAtLeast(0L)
        p.seekTo(to)
        position = to
        // 拖动后立刻重算当前句；等 ticker 的话暂停状态下会停在上一次的位置
        val at = Lrc.indexAt(lyric, to)
        if (at != lyricAt) lyricAt = at
    }

    /**
     * 睡眠定时到点：先把声音收掉再暂停。
     *
     * 深夜戴耳机时「啪」一下静音比什么都提神，所以走 3 秒线性淡出；
     * 淡完把音量还原，下次播放不会只剩半格声。
     */
    fun fadeOutAndPause(ms: Long = 3_000) {
        val p = exo ?: return
        scope.launch {
            val steps = 30
            val gap = (ms / steps).coerceAtLeast(40L)
            // 从「当前音量」开始降：预淡出已经收掉大半时，
            // 再从 1.0 起跳会先炸一下再变小
            val from = runCatching { p.volume }.getOrDefault(1f)
            for (i in steps downTo 0) {
                runCatching { p.volume = from * i / steps }
                delay(gap)
            }
            p.pause()
            playing = false
            runCatching { p.volume = 1f }
        }
    }

    /**
     * 把 [repeat] 落到 ExoPlayer 上。
     *
     * 只有单曲循环交给播放器自己；「全部/随机」在队列里是一首一个 mediaItem，
     * 接下一首由 [next] 负责，所以 ExoPlayer 侧必须是 OFF —— 否则单曲循环
     * 留下的 REPEAT_MODE_ONE 会让它一直重放当前这首，STATE_ENDED 永不触发。
     * 凡是改 [repeat] 的地方都要跟着调一次。
     */
    private fun applyRepeat() {
        exo?.repeatMode =
            if (repeat == RepeatMode.One) Player.REPEAT_MODE_ONE else Player.REPEAT_MODE_OFF
    }

    fun cycleRepeat() {
        repeat = when (repeat) {
            RepeatMode.All -> RepeatMode.One
            RepeatMode.One -> RepeatMode.Shuffle
            RepeatMode.Shuffle -> RepeatMode.All
        }
        applyRepeat()
    }

    /**
     * 这首歌是否已经有归属：在默认收藏歌单里，或在任意一个自建歌单里。
     *
     * 心形只有一颗，含义必须和曲目行里那颗一致 —— 那边点亮看的是「在任意歌单」，
     * 这边要是只看默认歌单，同一首歌在列表里和播放页就会一金一白。
     */
    private fun savedSomewhere(ctx: Context, t: MusicTrack): Boolean {
        if (MusicLib.isFav(ctx, t.id, t.title, t.artist)) return true
        return MusicShelf.playlistsWith(ctx, t).isNotEmpty()
    }

    /**
     * 收藏 / 取消收藏当前这首（电视端和通知栏走这里，没有歌单清单可选）。
     *
     * 亮着的时候再点就是取消，得真取消干净：只把「我喜欢的音乐」里那份删掉、
     * 留着自建歌单里那份的话，心不会灭，用户看到的是一次「点了没反应」。
     * 没亮的时候点才收进默认歌单。
     */
    fun toggleFav() {
        val t = current ?: return
        val ctx = appContext ?: return
        if (savedSomewhere(ctx, t)) {
            MusicShelf.playlistsWith(ctx, t).forEach { MusicShelf.removeTrack(ctx, it.id, t) }
            if (MusicLib.isFav(ctx, t.id, t.title, t.artist)) MusicLib.toggle(ctx, t)
        } else {
            MusicLib.toggle(ctx, t)
        }
        fav = savedSomewhere(ctx, t)
    }

    /**
     * 重新读一遍当前这首的收藏状态。
     *
     * 收藏不一定从这个页面点：曲目行的心形、「收藏到歌单」弹层都能改，
     * 改完不刷新的话播放页的心形还是旧状态。
     */
    fun resyncFav() {
        val t = current ?: return
        val ctx = appContext ?: return
        fav = savedSomewhere(ctx, t)
    }

    fun stop() {
        // 号一改，在途的那次取地址回来也无权再动播放器：否则关了播放条，
        // 几百毫秒后它自己又把刚取到的音源推上去，「关掉又自己响」
        loadSeq++
        loadJob?.cancel()
        exo?.pause()
        exo?.clearMediaItems()
        playing = false
        loading = false
        position = 0
        duration = 0
        queue = emptyList()
        playingId = ""
        fav = false
    }

    /**
     * 让路：视频/直播要开声了，音乐必须闭麦。
     *
     * 只 pause 不 stop —— 队列留着，用户从播放器退出来还能按播放键接着听。
     * 两条音轨同时出声（一个放电影对白、一个放歌）是这类 App 最典型的翻车点。
     */
    fun pause() {
        exo?.pause()
        playing = false
    }

    /**
     * 真正退出 App 时调用：停播 + **释放** ExoPlayer。
     *
     * 不能只调 [stop]：那只是 pause + 清队列，ExoPlayer 实例和它持有的
     * 音频输出还挂在进程里。进程被系统缓存后它仍然会出声 ——
     * 用户看到的就是「App 都关了歌还在放」。
     */
    fun shutdown() {
        ticker?.cancel()
        ticker = null
        loadSeq++
        loadJob?.cancel()
        lyricJob?.cancel()
        // 先摘掉睡眠定时的淡出回调：它抓住的是下面要 release 的 player，
        // 不摘的话下一次 start() 会往一个已释放的播放器上写音量
        SleepTimer.setFadeSink(this, null)
        AudioFx.release()
        exo?.let {
            // stop 之后再 release：release 是异步的，正在缓冲的流要先掐断，
            // 否则会有一声残响
            it.stop()
            it.release()
        }
        exo = null
        playing = false
        loading = false
        position = 0
        duration = 0
        queue = emptyList()
        index = 0
        playingId = ""
        lyric = emptyList()
        lyricAt = -1
        fav = false
        error = null
        failStreak = 0
    }

    private var appContext: Context? = null

    /**
     * 给 MediaSession 用：通知栏要拿同一个 player 实例。
     *
     * 没有播放过任何歌时也会创建一个空播放器，这是 MediaSession 的要求
     * （session 必须绑定 player 才能响应播放键）。
     */
    fun ensurePlayer(ctx: Context): Player {
        appContext = ctx.applicationContext
        return player(ctx)
    }

    /** 全屏页/迷你条点击前都要先确保播放器在（ExoPlayer 要 Context） */
    fun bind(ctx: Context) {
        appContext = ctx.applicationContext
        player(ctx)
    }
}
