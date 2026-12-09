package com.projectionroom.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.widget.RemoteViews
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.RectF
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.support.v4.media.MediaMetadataCompat
import android.support.v4.media.session.MediaSessionCompat
import android.support.v4.media.session.PlaybackStateCompat
import androidx.core.app.NotificationCompat
import com.projectionroom.ui.music.MusicBox
import com.projectionroom.app.data.R

/**
 * 音乐的后台服务：前台通知 + 媒体会话。
 *
 * **通知用系统的 MediaStyle**，不再自己画 RemoteViews。
 *
 * 早先的版本走自定义视图，理由是"系统媒体卡布局固定，封面和循环/收藏放不进去"。
 * 代价是真机上的结果：Android 12+ 会把自定义通知压成很矮的一条，
 * 我们自己那排按钮被裁掉，系统也不认为这是媒体通知 ——
 * 通知栏看不到上一首/播放/下一首，快速设置的媒体轮播和锁屏控制也没有。
 *
 * 所以现在交给系统画：封面（大图）、歌名、歌手 + 三个按钮（上一首 / 播放暂停 / 下一首），
 * 并且绑定 [session] 的 token —— 这是通知栏媒体卡、QS 轮播、锁屏控制共用的入口。
 * 循环与收藏留在 App 内：它们不是"播放控制"，塞进这排反而把三个主按钮挤没了。
 */
class MusicService : Service() {

    companion object {
        const val ACTION_TOGGLE = "com.projectionroom.action.TOGGLE"
        const val ACTION_NEXT = "com.projectionroom.action.NEXT"
        const val ACTION_PREV = "com.projectionroom.action.PREV"
        const val ACTION_REPEAT = "com.projectionroom.action.REPEAT"
        const val ACTION_FAV = "com.projectionroom.action.FAV"
        const val ACTION_STOP = "com.projectionroom.action.STOP"

        /** 点通知进全屏播放页；MainActivity 读这个 extra 决定落地页 */
        const val EXTRA_OPEN_PLAYER = "open_music_player"

        private const val CHANNEL = "proom_music"
        private const val NOTIF_ID = 0x4D01

        /** 封面解码的目标边长：通知栏大图最大也就几百 px，再大纯属浪费内存 */
        private const val TARGET_COVER_PX = 512

        /** 封面 CDN 会挑 UA，和 MusicBox 保持一致 */
        private const val UA =
            "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) " +
                "Chrome/120.0 Mobile Safari/537.36"

        fun start(ctx: Context) {
            runCatching {
                val i = Intent(ctx, MusicService::class.java)
                // 8.0 之后 startService 在后台会被直接拒；startForegroundService
                // 至少给我们 5 秒把 startForeground 调起来（onStartCommand 里第一件事就是它）
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    ctx.startForegroundService(i)
                } else {
                    ctx.startService(i)
                }
            }
        }
    }

    private var session: MediaSessionCompat? = null
    private val handler = Handler(Looper.getMainLooper())
    private var foreground = false
    /** 上一次同步给通知的状态，没变就不重复 build（每秒重发一次很费电） */
    private var lastKey = ""

    /** 当前这首的封面（已切圆角），通知模板里直接用 */
    private var cover: Bitmap? = null
    /** 封面正在为哪首歌下载 —— 用它丢弃「切歌后上一首的封面才到」的迟到结果 */
    private var coverFor = ""
    /** 封面还没到时的兜底大图（深底 + 金色音符），保证卡片不会空着一块 */
    private var fallbackLarge: Bitmap? = null
    /** 正在为哪首歌下载封面：同一首只许下一条，见 [coverFor] */
    private var coverLoading = ""

    private val tick = object : Runnable {
        override fun run() {
            sync()
            handler.postDelayed(this, 1_000)
        }
    }

    override fun onCreate() {
        super.onCreate()
        createChannel()
        session = MediaSessionCompat(this, "ProomMusic").apply {
            setCallback(object : MediaSessionCompat.Callback() {
                override fun onPlay() {
                    if (!MusicBox.playing) MusicBox.toggle()
                }

                override fun onPause() {
                    if (MusicBox.playing) MusicBox.toggle()
                }

                override fun onSkipToNext() = MusicBox.next()
                override fun onSkipToPrevious() = MusicBox.prev()
                override fun onSeekTo(pos: Long) = MusicBox.seek(pos)
                override fun onStop() = stopPlayback()
                override fun onCustomAction(action: String?, extras: android.os.Bundle?) {
                    when (action) {
                        ACTION_REPEAT -> MusicBox.cycleRepeat()
                        ACTION_FAV -> MusicBox.toggleFav()
                    }
                }
            })
            isActive = true
        }
        handler.post(tick)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_TOGGLE -> MusicBox.toggle()
            ACTION_NEXT -> MusicBox.next()
            ACTION_PREV -> MusicBox.prev()
            ACTION_REPEAT -> MusicBox.cycleRepeat()
            ACTION_FAV -> MusicBox.toggleFav()
            ACTION_STOP -> {
                stopPlayback()
                return START_NOT_STICKY
            }
        }
        // 起来就先挂一个前台通知（Android 8+ 后台播放必须是前台服务），
        // 没有歌在放的时候它会在 sync 里被收掉
        if (!foreground) {
            runCatching { startForeground(NOTIF_ID, build(playing = false)) }
            foreground = true
        }
        sync()
        return START_STICKY
    }

    /**
     * 结束播放并收掉服务（通知栏「停止」和 MediaSession 的 onStop 共用）。
     *
     * Android 13+ 用户划掉媒体通知时系统只发 onStop：服务随即被销毁，而 ExoPlayer
     * 还挂在 [MusicBox] 上继续出声，通知/锁屏/耳机键这些控制入口却全没了。
     * 所以这里必须先停播清状态再 stopSelf。
     * [MusicBox.stop] 只改播放状态、不会回调到本类的 onStop，没有递归风险。
     */
    private fun stopPlayback() {
        MusicBox.stop()
        stopSelf()
    }

    private fun sync() {
        val track = MusicBox.current
        val playing = MusicBox.playing
        if (track == null) {
            if (foreground) {
                stopForeground(STOP_FOREGROUND_REMOVE)
                foreground = false
            }
            lastKey = ""
            // 队列被清空（全屏页点了「结束播放」）时会走到这里。
            //
            // 光撤通知不够：会话本身还留着上一次的 PLAYING —— 锁屏、蓝牙耳机、
            // 车机的媒体面板会一直显示「正在播放」，按播放键还会发指令过来，
            // 而这时候一台歌都没有。所以状态要显式落到 STOPPED。
            runCatching {
                session?.setPlaybackState(
                    PlaybackStateCompat.Builder()
                        .setActions(PlaybackStateCompat.ACTION_PLAY)
                        .setState(PlaybackStateCompat.STATE_STOPPED, 0, 1f)
                        .build()
                )
                session?.setMetadata(MediaMetadataCompat.Builder().build())
            }
            return
        }
        coverFor(track)

        // 会话仍然同步给系统：锁屏、蓝牙耳机、车机的按键都靠它
        session?.setMetadata(
            MediaMetadataCompat.Builder()
                .putString(MediaMetadataCompat.METADATA_KEY_TITLE, track.title)
                .putString(MediaMetadataCompat.METADATA_KEY_ARTIST, track.artist)
                .putLong(MediaMetadataCompat.METADATA_KEY_DURATION, MusicBox.duration)
                .apply { cover?.let { putBitmap(MediaMetadataCompat.METADATA_KEY_ALBUM_ART, it) } }
                .build()
        )
        session?.setPlaybackState(
            PlaybackStateCompat.Builder()
                .setActions(
                    PlaybackStateCompat.ACTION_PLAY or
                        PlaybackStateCompat.ACTION_PAUSE or
                        PlaybackStateCompat.ACTION_PLAY_PAUSE or
                        PlaybackStateCompat.ACTION_SKIP_TO_NEXT or
                        PlaybackStateCompat.ACTION_SKIP_TO_PREVIOUS or
                        PlaybackStateCompat.ACTION_SEEK_TO or
                        PlaybackStateCompat.ACTION_STOP
                )
                .setState(
                    if (playing) PlaybackStateCompat.STATE_PLAYING else PlaybackStateCompat.STATE_PAUSED,
                    MusicBox.position,
                    1f,
                    android.os.SystemClock.elapsedRealtime(),
                )
                .setBufferedPosition(
                    if (MusicBox.duration > 0) MusicBox.duration else MusicBox.position
                )
                .build()
        )

        // 进度每秒变一次，所以 key 里带上进度分档（1% 一档），
        // 歌词、循环模式、收藏状态变了也要重画
        val pct = if (MusicBox.duration > 0) {
            (MusicBox.position * 100 / MusicBox.duration).toInt().coerceIn(0, 100)
        } else 0
        val key = "${track.id}|$playing|${MusicBox.repeat}|${MusicBox.fav}|" +
            "${MusicBox.lyricAt}|$pct|${if (cover != null) 1 else 0}"
        if (key == lastKey) return
        lastKey = key

        val n = build(playing)
        if (foreground) {
            runCatching {
                (getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager)
                    .notify(NOTIF_ID, n)
            }
        } else {
            runCatching { startForeground(NOTIF_ID, n) }
            foreground = true
        }
    }

    private fun build(playing: Boolean): Notification {
        val track = MusicBox.current
        // 点整张卡片进全屏播放页。
        // 电视端和手机端的壳现在是两个独立 Activity，data 层不能写死某一个类，
        // 所以走「本 App 的启动页」再带标记——两端 MainActivity 都认这个 extra。
        val open = packageManager.getLaunchIntentForPackage(packageName)?.let { launch ->
            PendingIntent.getActivity(
                this, 0,
                launch.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
                    .putExtra(EXTRA_OPEN_PLAYER, true),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
        }
        fun pi(action: String): PendingIntent = PendingIntent.getService(
            this, action.hashCode(),
            Intent(this, MusicService::class.java).setAction(action),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

        val repeatIcon = when (MusicBox.repeat) {
            com.projectionroom.ui.music.RepeatMode.One -> R.drawable.ic_n_repeat_one
            com.projectionroom.ui.music.RepeatMode.Shuffle -> R.drawable.ic_n_shuffle
            else -> R.drawable.ic_n_repeat
        }

        return NotificationCompat.Builder(this, CHANNEL)
            // 状态栏那颗：与 App 图标同一个字形（矢量，系统按 alpha 上色）
            .setSmallIcon(R.drawable.ic_launcher_mono)
            .setColor(0xFFFFCF7A.toInt())
            // 封面 + 歌名 + 当前歌词（没歌词时退回歌手）
            .setContentTitle(track?.title ?: "放映室")
            .setContentText(subtitle())
            .setLargeIcon(cover ?: fallbackIcon())
            // 不声明 CATEGORY_TRANSPORT：声明后系统会用自带的播放三角替换小图标
            .addAction(NotificationCompat.Action(repeatIcon, "播放模式", pi(ACTION_REPEAT)))
            .addAction(NotificationCompat.Action(R.drawable.ic_n_prev, "上一首", pi(ACTION_PREV)))
            .addAction(
                NotificationCompat.Action(
                    if (playing) R.drawable.ic_n_pause else R.drawable.ic_n_play,
                    if (playing) "暂停" else "播放",
                    pi(ACTION_TOGGLE),
                )
            )
            .addAction(NotificationCompat.Action(R.drawable.ic_n_next, "下一首", pi(ACTION_NEXT)))
            .addAction(
                NotificationCompat.Action(
                    if (MusicBox.fav) R.drawable.ic_n_heart_on else R.drawable.ic_n_heart,
                    "收藏",
                    pi(ACTION_FAV),
                )
            )
            .setStyle(
                androidx.media.app.NotificationCompat.MediaStyle()
                    .setMediaSession(session?.sessionToken)
                    // 收起态显示中间三个（上一首 / 播放暂停 / 下一首）
                    .setShowActionsInCompactView(1, 2, 3)
            )
            // 进度条：系统会画在文案下方、按钮上方
            .setProgress(
                1000,
                if (MusicBox.duration > 0) {
                    ((MusicBox.position * 1000) / MusicBox.duration).toInt().coerceIn(0, 1000)
                } else 0,
                false,
            )
            .setContentIntent(open ?: pi(ACTION_TOGGLE))
            .setOngoing(playing)
            .setOnlyAlertOnce(true)
            .setShowWhen(false)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .build()
    }

    /**
     * 兜底大图：深色圆角底 + 金色音符（与 App 图标同一个字形）。
     * 只在封面下载完成前用，尺寸给 256 够系统各种展示位。
     */
    private fun fallbackIcon(): Bitmap {
        fallbackLarge?.let { return it }
        val size = 256
        val bmp = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888)
        val c = Canvas(bmp)
        val bg = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xFF1B1D24.toInt() }
        c.drawRoundRect(RectF(0f, 0f, size.toFloat(), size.toFloat()), 24f, 24f, bg)
        runCatching {
            androidx.core.content.ContextCompat.getDrawable(this, R.drawable.ic_n_music)?.apply {
                setTint(0xFFFFCF7A.toInt())
                setBounds(size / 4, size / 4, size * 3 / 4, size * 3 / 4)
                draw(c)
            }
        }
        fallbackLarge = bmp
        return bmp
    }

    /** 第二行：有歌词就显示当前这句，没有才退回歌手名 */
    private fun subtitle(): String {
        val t = MusicBox.current ?: return ""
        val at = MusicBox.lyricAt
        val line = MusicBox.lyric.getOrNull(at)?.text?.trim().orEmpty()
        return when {
            MusicBox.loading -> "正在加载…"
            MusicBox.error != null -> MusicBox.error ?: ""
            line.isNotBlank() -> line
            else -> t.artist
        }
    }

    /**
     * 拉封面并圆角化。
     *
     * 系统媒体卡的大图只吃 Bitmap（不能给 URL），
     * 所以这里自己下、自己裁 —— 不用 Coil 是因为它的 API 在 app 模块
     * 拿 imageLoader 要绕一圈，为一张 54dp 的图不值当。
     *
     * **同一首要严格只拉一次**：本方法每秒被 [sync] 调一遍，拉到之后回调里
     * 又会 `lastKey=""` 再同步一次 —— 一旦没有"已有/在途"判断，就是
     * 「下完 → 触发同步 → 再下」的自激循环。实测每台设备每秒把一张
     * 2000×2000 的封面下载两遍（量尺寸 + 解码各一条连接），NAS 上行被顶到
     * 36MB/s，两端 UI 全卡在这上面。
     */
    private fun coverFor(track: com.projectionroom.ui.music.MusicTrack) {
        // 换歌先作废旧封面：留着上一首的图，通知栏会把新歌认成上一首
        if (coverFor != track.id) {
            coverFor = track.id
            cover = null
            coverLoading = ""
        }
        // 已拿到、正下着、或这首根本没封面：都直接返回
        if (cover != null || coverLoading == track.id || track.cover.isBlank()) return
        val id = track.id
        val url = track.cover
        coverLoading = id
        Thread {
            val bmp = runCatching {
                // 先只读尺寸再按 2 的幂采样：整图解码再复制一张同尺寸 ARGB_8888，
                // 一张 4000×4000 的封面就是 128MB，通知栏只要 512 级别的图
                val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                openCover(url).inputStream.use { BitmapFactory.decodeStream(it, null, bounds) }
                if (bounds.outWidth <= 0 || bounds.outHeight <= 0) {
                    null
                } else {
                    var sample = 1
                    while (bounds.outWidth / (sample * 2) >= TARGET_COVER_PX &&
                        bounds.outHeight / (sample * 2) >= TARGET_COVER_PX
                    ) {
                        sample *= 2
                    }
                    val opts = BitmapFactory.Options().apply { inSampleSize = sample }
                    openCover(url).inputStream.use { BitmapFactory.decodeStream(it, null, opts) }
                }
            }.getOrNull()
            val rounded = bmp?.let {
                runCatching { round(it, 8f * resources.displayMetrics.density) }.getOrDefault(it)
            }
            handler.post {
                // 期间可能已经切歌：只认还在等的那一首
                if (coverFor != id) return@post
                coverLoading = ""
                if (rounded == null) return@post   // 失败就等下次换歌再试，别原地重试
                cover = rounded
                lastKey = ""
                sync()
            }
        }.start()
    }

    /** 封面请求：CDN 挑 UA，两遍解码（先尺寸后采样）各要一条连接 */
    private fun openCover(url: String): java.net.HttpURLConnection =
        (java.net.URL(url).openConnection() as java.net.HttpURLConnection).apply {
            connectTimeout = 8_000
            readTimeout = 8_000
            setRequestProperty("User-Agent", UA)
        }

    private fun round(src: Bitmap, radius: Float): Bitmap {
        val size = minOf(src.width, src.height)
        val out = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888)
        val c = Canvas(out)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        c.drawRoundRect(RectF(0f, 0f, size.toFloat(), size.toFloat()), radius, radius, paint)
        paint.xfermode = PorterDuffXfermode(PorterDuff.Mode.SRC_IN)
        val x = (size - src.width) / 2f
        val y = (size - src.height) / 2f
        c.drawBitmap(src, x, y, paint)
        return out
    }

    private fun createChannel() {
        if (Build.VERSION.SDK_INT < 26) return
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        // 用 IMPORTANCE_MIN：
        //  · 状态栏不出现那颗常驻通知图标（AOSP 实测有效；vivo 仍会画自己的"正在播放"角标）
        //  · 下拉通知栏里的媒体卡还在，锁屏/耳机控制不受影响
        // 改重要性必须删掉旧渠道重建，否则沿用用户已有的设置
        runCatching { nm.deleteNotificationChannel(CHANNEL) }
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL, "音乐播放", NotificationManager.IMPORTANCE_MIN).apply {
                description = "播放控制"
                setShowBadge(false)
            }
        )
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        handler.removeCallbacks(tick)
        session?.release()
        session = null
        super.onDestroy()
    }
}
