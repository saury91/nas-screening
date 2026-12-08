package com.projectionroom.ui.music

import com.projectionroom.shared.catalog.MusicApi

/**
 * 在线音乐的数据源。
 *
 * 和网页端同一套口径：前四家有歌单/榜单/分类，后四家（咪咕/B站/街声/千千）
 * 在自己的上游只有曲目搜索，所以只出现在搜索区的 chip 里 —— 否则切过去
 * 会看到空的推荐/分类，看起来像坏了。
 */
data class MusicSrc(val id: String, val label: String)

object MusicSources {
    val discovery: List<MusicSrc> = listOf(
        MusicSrc(MusicApi.SRC_ALL, "全部"),
        MusicSrc("netease", "网易"),
        MusicSrc("qq", "QQ"),
        MusicSrc("bodian", "波点"),
    )

    val search: List<MusicSrc> = discovery + listOf(
        MusicSrc("migu", "咪咕"),
        MusicSrc("bilibili", "B站"),
        MusicSrc("streetvoice", "街声"),
        MusicSrc("qianqian", "千千"),
    )

    fun label(id: String): String =
        search.firstOrNull { it.id == id }?.label ?: "全部"

    /** 单源缓存键里用的前缀：空/MISSING 也统一成 all，避免出现两套 key */
    fun keyOf(id: String): String =
        id.takeIf { it.isNotBlank() } ?: MusicApi.SRC_ALL
}
