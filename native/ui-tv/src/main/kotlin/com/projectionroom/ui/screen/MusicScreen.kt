package com.projectionroom.ui.screen

import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.launch

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.layout
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.projectionroom.shared.catalog.NasApi
import com.projectionroom.ui.component.SkeletonBlock
import com.projectionroom.ui.component.tvFocusRing
import com.projectionroom.ui.component.tvFocusBloom
import com.projectionroom.ui.component.TabIcons
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.ui.draw.scale
import com.projectionroom.ui.theme.ProomColor
import com.projectionroom.ui.theme.TvRatio
import com.projectionroom.ui.theme.TvIcon
import com.projectionroom.ui.theme.TvSpace
import com.projectionroom.ui.theme.ProomShape
import com.projectionroom.ui.theme.ProomSp
import com.projectionroom.ui.theme.ProomType
import com.projectionroom.ui.theme.ProomMotion
import com.projectionroom.ui.theme.TvLayout
import com.projectionroom.ui.theme.textBlockHeight
import com.projectionroom.ui.music.MusicSources
import kotlin.time.Duration.Companion.minutes
import com.projectionroom.ui.component.RemoteImage

/**
 * 音乐：推荐歌单 + 分类歌单。
 *
 * 结构和网页端对齐：上面是编辑挑的 14 张（横滑），下面是分类 ——
 * 一级「主题 / 语种 / 风格 / 场景 / 情感」，二级是该组下的具体分类。
 *
 * 之前把分类拍平成一行 chip，层级全丢了：用户在「华语」和「主题」之间
 * 其实隔着一层，平铺之后既看不出有哪些大类，也没法按大类找。
 */
@Composable
fun MusicScreen(
    /** 分类，流式：先磁盘缓存，再源站。[src] 是数据源（all / netease / qq / bodian） */
    loadCats: (src: String) -> Flow<List<NasApi.MusicCatGroup>>,
    /** 歌单（cat 为空 = 推荐），流式：先磁盘缓存，再源站 */
    loadPlaylists: (src: String, cat: String) -> Flow<List<NasApi.Playlist>>,
    onOpenPlaylist: (NasApi.Playlist) -> Unit,
    /** 分类歌单翻页：offset 用屏上已有条数 */
    loadMorePlaylists: suspend (src: String, cat: String, offset: Int, limit: Int) -> List<NasApi.Playlist> =
        { _, _, _, _ -> emptyList() },
    /** 搜歌（和歌单同一个聚合接口） */
    searchTracks: suspend (kw: String, src: String) -> List<NasApi.Track> = { _, _ -> emptyList() },
    /** 点搜索结果：把整份结果当队列交给播放器 */
    onPlayTracks: (List<NasApi.Track>, Int) -> Unit = { _, _ -> },
    /** 返回。音乐现在是一级 tab，电视上不再需要返回入口；保留给其它调用方 */
    onBack: (() -> Unit)? = null,
    /** 打开设置页。没配音乐接口时，空态要给一个直接能按的出口 */
    onOpenSettings: (() -> Unit)? = null,
    topInset: androidx.compose.ui.unit.Dp = 0.dp,
    /** 一级导航（tab 条）。非空时顶栏由它接管，页面自己不再画返回 */
    nav: com.projectionroom.ui.component.TvRootNav? = null,
) {
    val pageSize = 24
    val scope = rememberCoroutineScope()
    // 数据源：只有前四家有歌单/分类
    var src by remember { mutableStateOf(MusicSources.discovery.first().id) }
    // 数据源选择条是否展开。和手机端同一套组织方式：平时只有一颗小标签，
    // 按 OK 才铺开四个选项 —— 原来平铺四颗大胶囊，一进页就先声夺人地占掉一整行
    var srcOpen by remember { mutableStateOf(false) }
    var cats by remember { mutableStateOf(MusicCache.cats(src)) }
    // 推荐区
    var rec by remember { mutableStateOf(MusicCache.lists(recKey(src)).orEmpty()) }
    // 两路数据是否已经拉完（缓存命中也算）。没有这两位就分不清
    // 「还在拉」和「拉回空」，没配音乐接口时会一直停在骨架屏上。
    var catsLoaded by remember { mutableStateOf(MusicCache.cats(src).isNotEmpty()) }
    var recLoaded by remember { mutableStateOf(MusicCache.lists(recKey(src)) != null) }
    // 分类区：一级下标 + 组内二级下标。默认落在「语种 · 华语」（最大众的一档）
    val initGi = remember(cats) {
        cats.indexOfFirst { it.name == "语种" }.takeIf { it >= 0 } ?: 0
    }
    var gi by remember(cats) { mutableIntStateOf(initGi) }
    var si by remember(cats) {
        mutableIntStateOf(
            cats.getOrNull(initGi)?.subs?.indexOfFirst { it.name == "华语" }?.takeIf { it >= 0 } ?: 0
        )
    }
    var cards by remember { mutableStateOf<List<NasApi.Playlist>>(emptyList()) }
    var listLoading by remember { mutableStateOf(false) }
    var listErr by remember { mutableStateOf<String?>(null) }
    // 翻页：切源/切分类都要从头算
    var moreBusy by remember { mutableStateOf(false) }
    var moreEnd by remember { mutableStateOf(false) }
    var moreErr by remember { mutableStateOf<String?>(null) }
    // 列表代数：换源 / 换分类都会清空 cards，但已经发出去的 loadMore
    // 回来时仍会 append —— 代数对不上就丢掉，否则两个源的歌单会混成一排
    var listSeq by remember { mutableIntStateOf(0) }

    // 搜索：顶栏最右那颗放大镜进来（页面通过 nav.withSearch 接管它）。
    // 交互和直播页一致 —— 整条顶栏让给输入框，内容区换成结果列表。
    var searching by remember { mutableStateOf(false) }
    // 搜歌的数据源：八家都能选（后四家只有曲目搜索）
    var searchSrc by remember { mutableStateOf(MusicSources.search.first().id) }
    var query by remember { mutableStateOf("") }
    var hits by remember { mutableStateOf<List<NasApi.Track>>(emptyList()) }
    var hitLoading by remember { mutableStateOf(false) }
    var hitErr by remember { mutableStateOf<String?>(null) }
    var hitSearched by remember { mutableStateOf(false) }
    // 输入框「向下」把焦点交给第一条结果：否则遥控器打完字出不来
    val firstHitFr = remember { androidx.compose.ui.focus.FocusRequester() }
    // 搜索请求代数：只有最新一发能写 hits / hitSearched。
    // 打字时上一发被取消，取消回来的空列表以前会被当成功，闪一下「没有找到」
    var hitSeq by remember { mutableIntStateOf(0) }

    // 防抖 400ms：曲库查询打在 NAS 上，逐字发会把结果刷成幻灯片。
    // 换源也要立刻重搜，否则屏上还是上一个源的结果
    LaunchedEffect(query, searchSrc) {
        val kw = query.trim()
        val seq = ++hitSeq
        if (kw.isEmpty()) {
            hits = emptyList()
            hitSearched = false
            hitErr = null
            hitLoading = false
            return@LaunchedEffect
        }
        delay(400)
        hitLoading = true
        hitErr = null
        try {
            val res = searchTracks(kw, searchSrc)
            if (seq == hitSeq) hits = res
        } catch (e: kotlinx.coroutines.CancellationException) {
            // 取消不是「没搜到」：原样抛，别写 hitErr / hitSearched
            throw e
        } catch (e: Throwable) {
            if (seq == hitSeq) hitErr = e.message ?: "网络错误"
        }
        if (seq == hitSeq) {
            hitLoading = false
            hitSearched = true
        }
    }

    val group = cats.getOrNull(gi)
    val subs = group?.subs.orEmpty()
    val sub = subs.getOrNull(si)

    LaunchedEffect(src) {
        if (cats.isNotEmpty()) {
            catsLoaded = true
            return@LaunchedEffect
        }
        runCatching { loadCats(src).collect { cats = MusicCache.putCats(src, it) } }
        catsLoaded = true
    }
    LaunchedEffect(src) {
        if (rec.isNotEmpty()) {
            recLoaded = true
            return@LaunchedEffect
        }
        runCatching { loadPlaylists(src, "").collect { rec = MusicCache.putLists(recKey(src), it) } }
        recLoaded = true
    }
    // 二级分类变化才重新拉。命中缓存立刻出内容，不闪骨架
    LaunchedEffect(src, sub?.id) {
        val id = sub?.id ?: return@LaunchedEffect
        val key = listKey(src, id)
        listSeq += 1
        moreBusy = false
        moreEnd = false
        moreErr = null
        listErr = null
        MusicCache.lists(key)?.let {
            cards = it
            listLoading = false
            return@LaunchedEffect
        }
        listLoading = true
        cards = emptyList()
        runCatching {
            loadPlaylists(src, id).collect { p ->
                // 第一发通常是磁盘缓存：立刻撤骨架，后面源站到了再替换
                cards = MusicCache.putLists(key, p)
                listLoading = false
            }
        }.onFailure { listErr = it.message }
        listLoading = false
    }

    /** 换源：分类树、推荐、卡片全都不作数，等新源的数据回来 */
    fun switchSrc(id: String) {
        srcOpen = false
        if (id == src) return
        src = id
        listSeq += 1
        cats = emptyList()
        catsLoaded = false
        rec = emptyList()
        recLoaded = false
        cards = emptyList()
        listLoading = true
        listErr = null
        moreBusy = false
        moreEnd = false
        moreErr = null
    }

    /** 翻页：offset 用屏上已有条数 */
    fun loadMore() {
        if (moreBusy || moreEnd) return
        val id = sub?.id ?: return
        val base = cards.size
        if (base == 0) return
        // 记下发请求时的列表身份：回来时代数或源/分类变了，这批就不能再拼进去
        val seq = listSeq
        val srcAt = src
        moreBusy = true
        moreErr = null
        scope.launch {
            runCatching { loadMorePlaylists(srcAt, id, base, pageSize) }
                .onSuccess { got ->
                    // 这里要读「现在」的选中分类（state 读的是最新值），
                    // 不能用外面捕获的 sub —— 那是发请求时那一帧的旧对象
                    val curSub = cats.getOrNull(gi)?.subs?.getOrNull(si)?.id
                    if (seq != listSeq || src != srcAt || curSub != id) return@onSuccess
                    val seen = cards.mapTo(HashSet()) { it.id }
                    val add = got.filter { it.id !in seen }
                    if (add.isEmpty()) moreEnd = true
                    else cards = MusicCache.putLists(listKey(srcAt, id), cards + add)
                }
                .onFailure {
                    if (seq != listSeq) return@onFailure
                    moreErr = it.message ?: "网络错误"
                }
            if (seq == listSeq) moreBusy = false
        }
    }


    BoxWithConstraints(Modifier.fillMaxSize().background(ProomColor.bg)) {
        // 和影视页同一档：手机 3 列（每张约 111dp）、横距 10dp。
        // 之前 2 列每张 170dp，一屏只看到 4 个歌单，信息密度太低
        val cols = (maxWidth / 150.dp).toInt().coerceIn(4, 8)
        // 卡片宽度从列数反算：写死 152dp 时 6 列会溢出 48dp，最右边那张永远被切一半
        // 可用宽度要扣掉左右两个安全区，否则最后一列会顶出屏幕（之前就是这么被切的）
        val recGap = 12.dp
        val recW = (maxWidth - TvLayout.insetX * 2 - recGap * (cols - 1)) / cols

        Column(Modifier.fillMaxSize()) {
        when {
            // 搜索态：整条顶栏让给输入框（和直播页同一套）
            searching -> Row(
                Modifier
                    .fillMaxWidth()
                    .padding(top = topInset)
                    .height(com.projectionroom.ui.component.TvPageHeaderSpec.height)
                    .padding(horizontal = com.projectionroom.ui.component.TvPageHeaderSpec.inset),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                com.projectionroom.ui.component.TvSearchField(
                    query = query,
                    onQuery = { query = it },
                    onClose = {
                        searching = false
                        query = ""
                    },
                    placeholder = "搜歌曲或歌手",
                    modifier = Modifier.weight(1f),
                    onDown = {
                        val ok = hits.isNotEmpty()
                        if (ok) firstHitFr.requestFocus()
                        ok
                    },
                )
            }
            // 一级 tab：顶栏就是全局 tab 条，只留导航。
            // 右侧不再挂「14 个推荐 · 5 类」这类统计，也不另开搜索入口 ——
            // 最右那颗放大镜由本页接管，点了就是搜歌。
            nav != null -> com.projectionroom.ui.component.TvRootHeader(
                nav = nav.withSearch { searching = true },
                topInset = topInset,
            )
            else -> com.projectionroom.ui.component.TvPageHeader(
                onBack = onBack,
                title = "音乐",
                topInset = topInset,
                trailing = { MusicCounts(recCount = rec.size, catCount = cats.size) },
            )
        }

        if (searching) {
            // 搜歌也有数据源：八家都能选，后四家只在这里出现。
            // 遥控器上下：这一行 → 结果列表
            SubChips(MusicSources.search.map { it.label }, MusicSources.search.indexOfFirst { it.id == searchSrc }.coerceAtLeast(0)) { i ->
                val id = MusicSources.search[i].id
                if (id != searchSrc) {
                    searchSrc = id
                    // 换源后旧结果不能留着，否则看着像切源没生效
                    hits = emptyList()
                    hitSearched = false
                    hitErr = null
                }
            }
            HitList(
                query = query,
                hits = hits,
                loading = hitLoading,
                err = hitErr,
                searched = hitSearched,
                firstFocus = firstHitFr,
                onPlay = { i -> onPlayTracks(hits, i) },
            )
            return@Column
        }

        LazyVerticalGrid(
            columns = GridCells.Fixed(cols),
            modifier = Modifier.fillMaxWidth().weight(1f),
            contentPadding = PaddingValues(
                start = com.projectionroom.ui.component.TvPageHeaderSpec.inset,
                end = com.projectionroom.ui.component.TvPageHeaderSpec.inset,
                // 顶栏是布局元素不是浮层：网格紧贴导航时，首屏的区块标题像贴在
                // 导航底边上，滚动后还会留半截卡片悬在文字下面。留 12dp 呼吸。
                top = 12.dp,
                bottom = TvSpace.s32,
            ),
            horizontalArrangement = Arrangement.spacedBy(recGap),
            verticalArrangement = Arrangement.spacedBy(TvSpace.s16),
        ) {

            // 两路都拉完还是空 = 没配音乐接口，给一句话，别让灰块一直转
            val emptyAll = recLoaded && catsLoaded && rec.isEmpty() && cats.isEmpty()
            if (emptyAll) {
                item(span = { GridItemSpan(maxLineSpan) }) { EmptyMusic(onOpenSettings) }
            } else {
                // ── 推荐歌单 ──
                // 数据源不单独占一行：并进「推荐歌单」这条标题行的末尾，
                // 平时只有一颗小标签，按 OK 就地展开四个选项（不换行、不把内容顶下去）
                if (rec.isNotEmpty() || !recLoaded) {
                    item(span = { GridItemSpan(maxLineSpan) }) {
                        Row(
                            Modifier.fillMaxWidth().padding(bottom = TvSpace.s8),
                            verticalAlignment = Alignment.Bottom,
                        ) {
                            Text("推荐歌单", style = ProomType.title, color = ProomColor.text)
                            Spacer(Modifier.width(TvSpace.s8))
                            Text(
                                "编辑挑的，点开就是整张歌单",
                                style = ProomType.label,
                                color = ProomColor.muted,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier
                                    .padding(bottom = TvSpace.s4)
                                    .weight(1f, fill = false),
                            )
                            Spacer(Modifier.width(TvSpace.s16))
                            SrcSwitch(
                                current = src,
                                open = srcOpen,
                                onToggle = { srcOpen = !srcOpen },
                                onPick = { id ->
                                    srcOpen = false
                                    switchSrc(id)
                                },
                            )
                        }
                    }
                }
                if (rec.isNotEmpty()) {
                    item(span = { GridItemSpan(maxLineSpan) }) {
                        // 横滑要通栏：网格给了 20dp 内边距，这里抵消掉
                        LazyRow(
                            contentPadding = PaddingValues(horizontal = TvLayout.insetX),
                            horizontalArrangement = Arrangement.spacedBy(recGap),
                            modifier = Modifier.bleed(TvLayout.insetX),
                        ) {
                            items(rec) { p -> RecCard(p, recW) { onOpenPlaylist(p) } }
                        }
                    }
                } else if (!recLoaded) {
                    item(span = { GridItemSpan(maxLineSpan) }) { RecSkeleton(recW) }
                }

                // ── 分类歌单 ──
                item(span = { GridItemSpan(maxLineSpan) }) {
                    SectionHead(
                        "分类歌单",
                        cats.joinToString(" · ") { it.name }
                            .ifBlank { "主题 · 语种 · 风格 · 场景 · 情感" },
                        top = TvSpace.s20,
                    )
                }

                if (cats.isNotEmpty()) {
                    item(span = { GridItemSpan(maxLineSpan) }) {
                        GroupTabs(cats.map { it.name }, gi) { i ->
                            gi = i
                            si = 0
                        }
                    }
                    item(span = { GridItemSpan(maxLineSpan) }) {
                        SubChips(subs.map { it.name }, si) { i -> si = i }
                    }
                }

                when {
                    listErr != null -> item(span = { GridItemSpan(maxLineSpan) }) {
                        ListHint("这个分类读取失败", listErr.orEmpty())
                    }

                    listLoading && cards.isEmpty() -> items(count = 6) { PlSkeleton() }

                    cards.isEmpty() && subs.isNotEmpty() -> item(span = { GridItemSpan(maxLineSpan) }) {
                        ListHint("这个分类暂时没有歌单", "换一个分类看看")
                    }

                    else -> items(cards) { p -> PlCard(p) { onOpenPlaylist(p) } }
                }

                // ── 翻页 ──
                // 没有「还有没有下一页」的字段：取回空就是到底了
                if (cards.isNotEmpty()) {
                    item(span = { GridItemSpan(maxLineSpan) }) {
                        MoreBar(
                            busy = moreBusy,
                            end = moreEnd,
                            err = moreErr,
                            onMore = ::loadMore,
                        )
                    }
                }
            }
        }
        }
    }
}

/* ───────────────────── 顶栏与标题 ───────────────────── */

/** 顶栏右侧的计数，标题本身由 TvPageHeader 画 */
@Composable
private fun MusicCounts(recCount: Int, catCount: Int) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        val sub = buildString {
            if (recCount > 0) append("${recCount} 个推荐")
            if (catCount > 0) {
                if (isNotEmpty()) append(" · ")
                append("$catCount 类")
            }
        }
        if (sub.isNotBlank()) {
            Text(
                sub,
                style = ProomType.meta,
                color = ProomColor.muted,
                maxLines = 1,
            )
        }
    }
}

@Composable
private fun SectionHead(title: String, sub: String, top: Dp = 0.dp) {
    Row(
        Modifier.fillMaxWidth().padding(top = top, bottom = TvSpace.s8),
        verticalAlignment = Alignment.Bottom,
    ) {
        Text(title, style = ProomType.title, color = ProomColor.text)
        Spacer(Modifier.width(8.dp))
        Text(
            sub,
            style = ProomType.label,
            color = ProomColor.muted,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(bottom = TvSpace.s4),
        )
    }
}

/* ───────────────── 一级 tab / 二级 chip ───────────────── */

@Composable
private fun GroupTabs(names: List<String>, current: Int, onSelect: (Int) -> Unit) {
    LazyRow(
        modifier = Modifier.bleed(TvLayout.insetX).height(TvLayout.minTouch),
        contentPadding = PaddingValues(horizontal = TvLayout.insetX),
        horizontalArrangement = Arrangement.spacedBy(TvSpace.s4),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        itemsIndexed(names) { i, name ->
            val on = i == current
            var focused by remember { mutableStateOf(false) }
            Column(
                Modifier
                    .onFocusChanged { focused = it.isFocused }
                    // 底下那条金线只表示「选中」，焦点得另有说法：
                    // 否则光标停在这一行时，五个 tab 看起来和没焦点完全一样。
                    // 这里原来手写了一根 2dp 白边框 —— 粗细、间隙都和 App 其他地方的白环
                    // 不一样（别处是环 + 2dp 深缝），统一交给 tvFocusRing
                    .tvFocusRing(
                        RoundedCornerShape(ProomShape.sm),
                        ringWidth = 2.dp,
                        zoom = 1f,
                        inset = true,
                    )
                    .clickable { onSelect(i) }
                    .clip(RoundedCornerShape(ProomShape.sm))
                    .background(if (focused) ProomColor.surface2 else Color.Transparent)
                    // 只有文字那么高的话，遥控器聚焦时看不出这一格的范围
                    .height(TvLayout.minTouch)
                    .padding(horizontal = TvSpace.s12),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center,
            ) {
                Text(
                    name,
                    color = if (on) ProomColor.text else ProomColor.muted,
                    style = ProomType.meta,
                    fontWeight = if (on) FontWeight.SemiBold else FontWeight.Normal,
                    maxLines = 1,
                )
                Spacer(Modifier.height(TvSpace.s8))
                Box(
                    Modifier
                        .height(2.dp)
                        .width(if (on) TvSpace.s20 else 0.dp)
                        .clip(RoundedCornerShape(ProomShape.xs))
                        .background(ProomColor.accent)
                )
            }
        }
    }
}

/**
 * 数据源选择。
 *
 * 不单独占一行：挂在「推荐歌单」这条标题行的末尾，平时只有一颗 40dp 的小标签，
 * 按 OK 就地把它换成四个选项 —— 行高不变，下面的封面不会跟着往下跳。
 * 焦点必须自己接：展开时送到当前那一项，选完还回标签；否则元素一换焦点就丢了，
 * 遥控器会莫名其妙跳回顶部的导航条。
 */
@Composable
private fun SrcSwitch(
    current: String,
    open: Boolean,
    onToggle: () -> Unit,
    onPick: (String) -> Unit,
) {
    val tagFr = remember { FocusRequester() }
    val optFr = remember { FocusRequester() }
    // 只有「展开 → 收起」这一下才把焦点抢回标签；
    // 进页面时 open 也是 false，那时的抢焦点会把导航条上的焦点拽走
    var wasOpen by remember { mutableStateOf(false) }
    LaunchedEffect(open) {
        if (open) {
            runCatching { optFr.requestFocus() }
            wasOpen = true
        } else if (wasOpen) {
            runCatching { tagFr.requestFocus() }
        }
    }

    val shape = RoundedCornerShape(ProomShape.sm)
    if (!open) {
        Row(
            Modifier
                .height(40.dp)
                .focusRequester(tagFr)
                // 原来手写的「数据源 全部 ▾」独占一行，收进标题行后靠这颗标签指认当前源
                .tvFocusRing(shape, ringWidth = 2.dp, zoom = 1f, inset = true)
                .clip(shape)
                .background(ProomColor.surface)
                .clickable(onClick = onToggle)
                .padding(horizontal = TvSpace.s16),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                MusicSources.label(current),
                style = ProomType.meta,
                fontWeight = FontWeight.SemiBold,
                color = ProomColor.text,
                maxLines = 1,
                softWrap = false,
            )
            Spacer(Modifier.width(TvSpace.s8))
            // 10×6 的小三角，只用作「可以按开」的暗示
            Canvas(Modifier.size(width = 10.dp, height = 6.dp)) {
                val p = Path().apply {
                    moveTo(0f, 0f)
                    lineTo(size.width, 0f)
                    lineTo(size.width / 2f, size.height)
                    close()
                }
                drawPath(p, ProomColor.muted)
            }
        }
        return
    }

    val sel = MusicSources.discovery.indexOfFirst { it.id == current }.coerceAtLeast(0)
    Row(
        horizontalArrangement = Arrangement.spacedBy(TvSpace.s8),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        MusicSources.discovery.forEachIndexed { i, s ->
            val on = i == sel
            Box(
                Modifier
                    .height(40.dp)
                    .then(if (on) Modifier.focusRequester(optFr) else Modifier)
                    .tvFocusRing(shape, ringWidth = 2.dp, zoom = 1f, inset = true)
                    .clip(shape)
                    .background(if (on) ProomColor.accentSoft else ProomColor.surface)
                    .then(
                        if (on) Modifier.border(1.dp, ProomColor.accent.copy(alpha = 0.55f), shape)
                        else Modifier
                    )
                    .clickable { onPick(s.id) }
                    .padding(horizontal = TvSpace.s16),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    s.label,
                    style = ProomType.label,
                    fontWeight = if (on) FontWeight.SemiBold else FontWeight.Medium,
                    color = if (on) ProomColor.accent else ProomColor.dim,
                    maxLines = 1,
                    softWrap = false,
                )
            }
        }
    }
}

@Composable
private fun SubChips(names: List<String>, current: Int, onSelect: (Int) -> Unit) {
    LazyRow(
        modifier = Modifier.bleed(TvLayout.insetX).height(TvLayout.minTouch),
        contentPadding = PaddingValues(horizontal = TvLayout.insetX),
        horizontalArrangement = Arrangement.spacedBy(TvSpace.s8),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        itemsIndexed(names) { i, name ->
            val on = i == current
            // chip 统一 10dp 圆角（规范 §6.1）
            val shape = RoundedCornerShape(ProomShape.sm)
            Box(
                Modifier
                    .height(TvLayout.minTouch)
                    // 原来是手写的「2dp 白边」，没有光晕、也不跟着全站口径；
                    // 统一走 tvFocusRing，才有那圈蓬松的柔光
                    .tvFocusRing(shape, ringWidth = 2.dp, zoom = 1f, inset = true)
                    .clip(shape)
                    .background(if (on) ProomColor.accentSoft else ProomColor.surface)
                    // 选中 = 半透明金边（状态），和聚焦白环互不干扰
                    .then(
                        if (on) Modifier.border(1.dp, ProomColor.accent.copy(alpha = 0.55f), shape)
                        else Modifier
                    )
                    .clickable { onSelect(i) }
                    .padding(horizontal = TvSpace.s16),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    name,
                    style = ProomType.label,
                    fontWeight = if (on) FontWeight.SemiBold else FontWeight.Medium,
                    color = if (on) ProomColor.accent else ProomColor.dim,
                    maxLines = 1,
                    softWrap = false,
                )
            }
        }
    }
}

/* ───────────────────── 卡片 ───────────────────── */

/**
 * 两行标题的占位高度。
 *
 * 电视字阶的 cardTitle 是 17sp/23dp 行高。写死 40dp 时第二行被裁掉半截；
 * 后来改成 23×2=46dp 仍然只出一行 —— includeFontPadding 还要再吃 2dp，
 * 于是 Compose 提前一行打省略号。统一走 textBlockHeight。
 */
@Composable
private fun cardTitleHeight(): Dp = textBlockHeight(ProomType.cardTitle, 2)

/** 推荐卡：横滑用，封面大一些 */
@Composable
private fun RecCard(p: NasApi.Playlist, width: Dp, onClick: () -> Unit) {
    // 横滑卡原来完全没有焦点态：遥控器走到哪张封面都看不出，只能靠右边标题
    // 被滚动的方向猜。和 PlCard / PosterCard 一样：放大 + 金边
    var focused by remember { mutableStateOf(false) }
    val shape = RoundedCornerShape(ProomShape.md)
    val scale by animateFloatAsState(
        if (focused) ProomMotion.focusScaleTv else 1f,
        tween(ProomMotion.short),
        label = "rec-card",
    )
    Column(
        Modifier
            .width(width)
            .scale(scale)
            .onFocusChanged { focused = it.isFocused }
            .clickable(onClick = onClick),
    ) {
        Box(
            // 封面卡没有自身边框，焦点走白环
            Modifier.tvFocusBloom(shape, bloom = if (focused) 1f else 0f, ringWidth = 2.dp)
        ) {
            CoverBox(p, width)
        }
        Text(
            p.name,
            style = ProomType.cardTitle,
            color = ProomColor.text,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = TvSpace.s8).height(cardTitleHeight()),
        )
        Text(
            metaOf(p),
            style = ProomType.label,
            color = ProomColor.muted,
            maxLines = 1,
        )
    }
}

/** 分类卡：网格用 */
@Composable
private fun PlCard(p: NasApi.Playlist, onClick: () -> Unit) {
    var focused by remember { mutableStateOf(false) }
    val shape = RoundedCornerShape(ProomShape.md)
    Column(
        Modifier
            .fillMaxWidth()
            .onFocusChanged { focused = it.isFocused }
            .clickable(onClick = onClick),
    ) {
        Box(
            // 封面卡没有自身边框，焦点走白环
            Modifier.tvFocusBloom(shape, bloom = if (focused) 1f else 0f, ringWidth = 2.dp)
        ) {
            CoverBox(p, null)
        }
        Text(
            p.name,
            style = ProomType.cardTitle,
            color = ProomColor.text,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = TvSpace.s8).height(cardTitleHeight()),
        )
        Text(
            metaOf(p),
            style = ProomType.label,
            color = ProomColor.muted,
            maxLines = 1,
        )
    }
}

/** 封面：方图 + 底部渐变（播放量压在图上，和片库卡片一个写法） */
@Composable
private fun CoverBox(p: NasApi.Playlist, width: Dp?) {
    val shape = RoundedCornerShape(ProomShape.md)
    val base = if (width != null) Modifier.width(width) else Modifier.fillMaxWidth()
    Box(base.aspectRatio(TvRatio.square).clip(shape).background(ProomColor.card)) {
        if (p.cover.isNotBlank()) {
            RemoteImage(
                model = p.cover,
                contentDescription = null,
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize(),
            )
        } else {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Icon(
                    imageVector = TabIcons.Music,
                    contentDescription = null,
                    tint = ProomColor.lineStrong,
                    modifier = Modifier.size(TvIcon.display),
                )
            }
        }
        Box(
            Modifier
                .matchParentSize()
                .background(
                    Brush.verticalGradient(
                        0.62f to Color.Transparent,
                        1f to Color.Black.copy(alpha = 0.62f),
                    )
                )
        )
        // 角标只放「多少首」：播放量在封面下面那行 meta 里已经有了，
        // 同一个数字在一张卡上出现两次是干扰。
        // 0 首不画：QQ 的分类接口不回曲目数，画出来就是满屏「0 首」
        if (p.count > 0) {
            Text(
                "${p.count} 首",
                color = Color.White.copy(alpha = 0.92f),
                style = ProomType.label,
                fontWeight = FontWeight.Medium,
                // 放右上角：歌单封面几乎都是模板图、文字压在中间偏下，
                // 角标放左下会直接糊在人家的标题上
                modifier = Modifier
                    .align(Alignment.TopEnd)
                    .padding(TvSpace.s8)
                    .clip(RoundedCornerShape(ProomShape.xs))
                    .background(Color.Black.copy(alpha = 0.32f))
                    .padding(horizontal = TvSpace.s8, vertical = TvSpace.s4),
            )
        }
    }
}

/* ───────────────────── 骨架 / 提示 ───────────────────── */

/**
 * 没配音乐接口时的空态：说清楚是「没配」而不是「坏了」。
 *
 * 光说「去设置里填地址」是不够的：电视上用户得自己按回首页、再摸到「我的 → 设置」，
 * 一半人到这里就退出去了。空态必须自带出口，所以这里直接给一颗「去设置」。
 */
@Composable
private fun EmptyMusic(onOpenSettings: (() -> Unit)?) {
    Column(
        // 空态不出现在首屏正中间（那会像加载失败），但也不该贴着顶栏：
        // 60dp 这个裸值换成 s48，和页面底部的收尾留白同一个档
        Modifier.fillMaxWidth().padding(top = TvSpace.s48, start = TvSpace.s24, end = TvSpace.s24),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            "在线音乐没配置",
            style = ProomType.title,
            color = ProomColor.text,
        )
        Text(
            "安装包不带任何音乐接口。\n在设置里填上聚合接口地址后，推荐歌单和分类才会出现。",
            color = ProomColor.dim,
            style = ProomType.meta,
            textAlign = TextAlign.Center,
            modifier = Modifier.padding(top = TvSpace.s12),
        )
        if (onOpenSettings != null) {
            com.projectionroom.ui.component.TvPillButton(
                text = "去设置",
                onClick = onOpenSettings,
                modifier = Modifier.padding(top = TvSpace.s24),
            )
        }
    }
}

@Composable
private fun RecSkeleton(width: Dp) {
    LazyRow(
        contentPadding = PaddingValues(horizontal = TvLayout.insetX),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        modifier = Modifier.fillMaxWidth().bleed(TvLayout.insetX),
    ) {
        items(count = 4) {
            Column(Modifier.width(width)) {
                SkeletonBlock(Modifier.fillMaxWidth().aspectRatio(TvRatio.square), radius = ProomShape.md)
                SkeletonBlock(Modifier.fillMaxWidth(0.9f).padding(top = TvSpace.s12), height = 12.dp)
                SkeletonBlock(Modifier.fillMaxWidth(0.5f).padding(top = TvSpace.s8), height = 8.dp)
            }
        }
    }
}

@Composable
private fun PlSkeleton() {
    Column(Modifier.fillMaxWidth()) {
        SkeletonBlock(Modifier.fillMaxWidth().aspectRatio(TvRatio.square), radius = ProomShape.md)
        SkeletonBlock(Modifier.fillMaxWidth(0.86f).padding(top = TvSpace.s12), height = 12.dp)
        SkeletonBlock(Modifier.fillMaxWidth(0.5f).padding(top = TvSpace.s8), height = 8.dp)
    }
}

@Composable
private fun ListHint(title: String, desc: String) {
    Column(
        Modifier.fillMaxWidth().padding(vertical = 40.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Box(
            Modifier.size(TvLayout.minTouch).clip(CircleShape).background(ProomColor.surface),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                imageVector = TabIcons.Music,
                contentDescription = null,
                tint = ProomColor.muted,
                modifier = Modifier.size(TvIcon.toolbar),
            )
        }
        Spacer(Modifier.height(12.dp))
        Text(title, style = ProomType.body, color = ProomColor.dim)
        if (desc.isNotBlank()) {
            Spacer(Modifier.height(TvSpace.s8))
            Text(desc, style = ProomType.label, color = ProomColor.muted, maxLines = 2)
        }
    }
}

/* ───────────────────── 翻页 ───────────────────── */

/**
 * 分类歌单底部的翻页条。
 *
 * 遥控器要有一颗能停下来的按钮：自动触底加载在电视上不受控（一路按下去
 * 会连翻好几页），给按钮还能顺便显示「没有更多了」。
 */
@Composable
private fun MoreBar(busy: Boolean, end: Boolean, err: String?, onMore: () -> Unit) {
    Box(
        Modifier.fillMaxWidth().padding(vertical = TvSpace.s16),
        contentAlignment = Alignment.Center,
    ) {
        when {
            busy -> Text("正在加载…", style = ProomType.label, color = ProomColor.muted)
            err != null -> com.projectionroom.ui.component.TvPillButton(
                text = "加载失败，点这里重试",
                onClick = onMore,
            )
            end -> Text("没有更多了", style = ProomType.label, color = ProomColor.muted)
            else -> com.projectionroom.ui.component.TvPillButton(
                text = "加载更多",
                onClick = onMore,
            )
        }
    }
}

/* ───────────────────── 工具 ───────────────────── */

/**
 * 在带左右内边距的网格里重新铺满整宽。
 *
 * 和 PhoneFilm 的 `bleedHorizontal` 一个套路：只放宽约束、不偏移，
 * 横滑条要能从屏幕边缘滑出去 —— 否则第一张卡贴着 20dp 内边距，看着像被切了。
 */
private fun Modifier.bleed(pad: Dp): Modifier = this.layout { measurable, constraints ->
    val px = pad.roundToPx()
    val w = constraints.maxWidth + px * 2
    val placeable = measurable.measure(constraints.copy(minWidth = w, maxWidth = w))
    layout(placeable.width, placeable.height) { placeable.place(0, 0) }
}

private fun metaOf(p: NasApi.Playlist): String =
    if (p.play > 0) "${fmtPlay(p.play)} 次播放" else if (p.count > 0) "${p.count} 首" else ""

private fun fmtPlay(n: Long): String = when {
    n >= 100_000_000 -> {
        val v = (n / 10_000_000L).toDouble() / 10
        if (v % 1.0 == 0.0) "${v.toInt()} 亿" else "$v 亿"
    }
    n >= 10_000 -> "${n / 10_000} 万"
    else -> "$n"
}

/* ───────────────────── 搜索结果 ───────────────────── */

/**
 * 搜曲库的直出列表，只列单曲。
 *
 * 专辑结果故意不展示：曲库的专辑 id 打不开 App 里唯一的「歌单详情」，
 * 列出来就是点了没反应的那种死结果。
 */
@Composable
private fun HitList(
    query: String,
    hits: List<NasApi.Track>,
    loading: Boolean,
    err: String?,
    searched: Boolean,
    onPlay: (Int) -> Unit,
    firstFocus: androidx.compose.ui.focus.FocusRequester? = null,
    modifier: Modifier = Modifier.fillMaxSize(),
) {
    val inset = com.projectionroom.ui.component.TvPageHeaderSpec.inset
    val listState = rememberLazyListState()

    when {
        query.isBlank() -> HintBox("搜歌名或歌手", "打下第一个字就开始找", modifier)
        loading && hits.isEmpty() -> HintBox("正在搜「${query.trim()}」", "稍等一下", modifier)
        err != null -> HintBox("搜索失败", err, modifier)
        searched && hits.isEmpty() -> HintBox("没搜到「${query.trim()}」", "换个关键词试试", modifier)
        else -> LazyColumn(
            state = listState,
            modifier = modifier,
            contentPadding = PaddingValues(start = inset, end = inset, bottom = TvSpace.s32),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            item {
                Text(
                    "${hits.size} 首单曲 · 按确定键播放",
                    style = ProomType.meta,
                    color = ProomColor.muted,
                    modifier = Modifier.padding(vertical = TvSpace.s12),
                )
            }
            itemsIndexed(hits, key = { i, t -> "$i-${t.id}" }) { i, t ->
                HitRow(
                    t = t,
                    modifier = if (i == 0 && firstFocus != null) Modifier.focusRequester(firstFocus)
                    else Modifier,
                    onClick = { onPlay(i) },
                )
            }
        }
    }
}

@Composable
private fun HintBox(title: String, sub: String, modifier: Modifier = Modifier) {
    Column(
        modifier
            .fillMaxSize()
            .padding(
                start = com.projectionroom.ui.component.TvPageHeaderSpec.inset,
                top = TvSpace.s24,
            ),
    ) {
        Text(title, style = ProomType.body, color = ProomColor.text)
        if (sub.isNotBlank()) {
            Spacer(Modifier.height(TvSpace.s8))
            Text(sub, style = ProomType.meta, color = ProomColor.muted)
        }
    }
}

/** 一行搜索结果。电视上没有 hover，焦点得自己画 —— 否则遥控器走着没反馈 */
@Composable
private fun HitRow(
    t: NasApi.Track,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    var focused by remember { mutableStateOf(false) }
    Row(
        modifier
            .fillMaxWidth()
            // 行与行贴在一起，环内收
            .tvFocusRing(
                RoundedCornerShape(ProomShape.sm),
                ringWidth = 2.dp,
                zoom = 1f,
                inset = true,
            )
            .clip(RoundedCornerShape(ProomShape.sm))
            .onFocusChanged { focused = it.isFocused }
            .clickable(onClick = onClick)
            .background(if (focused) ProomColor.surface2 else Color.Transparent)
            .padding(horizontal = TvSpace.s16, vertical = TvSpace.s12),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            t.title.ifBlank { "未知曲目" },
            style = ProomType.body,
            color = ProomColor.text,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            // 歌名占满左侧，歌手钉在行尾：原来两个都是「包内容」宽，
            // 12dp 间距在电视上根本分不开，「Something's Going On A」
            // 读起来像歌名本身带了个尾巴
            modifier = Modifier.weight(1f),
        )
        Spacer(Modifier.width(24.dp))
        Text(
            t.artist.ifBlank { "未知歌手" },
            style = ProomType.meta,
            color = ProomColor.muted,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

/** 推荐歌单在缓存里的 key。必须带源，否则切到 QQ 会先闪一下网易那份 */
private fun recKey(src: String): String = "__rec__:" + MusicSources.keyOf(src)

/** 分类歌单的 key：源 + 分类 id（不同源的类目 id 可能撞号，所以源要前缀） */
private fun listKey(src: String, cat: String): String = MusicSources.keyOf(src) + ":" + cat

/**
 * 歌单列表的进程内缓存。
 *
 * 只是省掉「切 tab 回来重新请求 + 闪骨架」的开销，5 分钟 TTL。
 */
private object MusicCache {
    private val cats = mutableMapOf<String, Pair<List<NasApi.MusicCatGroup>, kotlin.time.TimeMark>>()
    private val lists = mutableMapOf<String, Pair<List<NasApi.Playlist>, kotlin.time.TimeMark>>()

    fun cats(src: String): List<NasApi.MusicCatGroup> {
        val k = MusicSources.keyOf(src)
        return cats[k]?.takeIf { it.second.elapsedNow() < 5.minutes }?.first.orEmpty()
    }

    fun putCats(src: String, v: List<NasApi.MusicCatGroup>): List<NasApi.MusicCatGroup> {
        cats[MusicSources.keyOf(src)] = v to kotlin.time.TimeSource.Monotonic.markNow()
        return v
    }

    fun lists(key: String): List<NasApi.Playlist>? =
        lists[key]?.takeIf { it.second.elapsedNow() < 5.minutes }?.first

    fun putLists(key: String, v: List<NasApi.Playlist>): List<NasApi.Playlist> {
        lists[key] = v to kotlin.time.TimeSource.Monotonic.markNow()
        return v
    }
}
