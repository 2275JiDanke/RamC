"""settings_search.py - 设置页模糊搜索的纯逻辑索引与匹配（beta0.0.12 / AP-174）。

不依赖 Qt：界面层把设置页的卡片/设置行收集成 `SettingsSearchEntry`，
交给 `SettingsSearchIndex.search()` 排序返回。匹配支持：
- 全半角、大小写、空白标点归一化与常用繁简字折叠；
- 精确、前缀、子串、词元全部包含、子序列、编辑距离（错字/邻位颠倒）与
  字符覆盖率（中文乱序）；
- 四语言同义/口语/拼音缩写别名扩展（延迟、托盘、主题、清理、守护、扫描等）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Sequence, Tuple

# 常用繁简对照（只收设置页高频字，避免引入额外依赖）
_TRAD_TO_SIMP = str.maketrans(
    {
        "設": "设",
        "啓": "启",
        "啟": "启",
        "動": "动",
        "節": "节",
        "點": "点",
        "擊": "击",
        "語": "语",
        "顏": "颜",
        "觀": "观",
        "視": "视",
        "監": "监",
        "規": "规",
        "則": "则",
        "掃": "扫",
        "頻": "频",
        "檢": "检",
        "備": "备",
        "診": "诊",
        "斷": "断",
        "護": "护",
        "遲": "迟",
        "開": "开",
        "機": "机",
        "體": "体",
        "盤": "盘",
        "介": "介",
        "面": "面",
        "畫": "画",
        "優": "优",
        "選": "选",
        "項": "项",
        "單": "单",
        "關": "关",
        "閉": "闭",
        "顯": "显",
        "示": "示",
        "記": "记",
        "錄": "录",
        "歷": "历",
        "這": "这",
        "個": "个",
        "為": "为",
        "與": "与",
        "於": "于",
        "從": "从",
        "對": "对",
        "將": "将",
        "無": "无",
        "線": "线",
        "網": "网",
        "頁": "页",
        "區": "区",
        "轉": "转",
        "換": "换",
        "復": "复",
        "還": "还",
        "風": "风",
        "訊": "讯",
        "號": "号",
        "時": "时",
        "間": "间",
        "長": "长",
        "總": "总",
        "數": "数",
        "據": "据",
        "庫": "库",
        "檔": "档",
        "案": "案",
        "組": "组",
        "織": "织",
        "權": "权",
        "限": "限",
        "執": "执",
        "行": "行",
        "應": "应",
        "用": "用",
        "預": "预",
        "值": "值",
        "狀": "状",
        "態": "态",
        "錯": "错",
        "誤": "误",
        "結": "结",
        "果": "果",
        "報": "报",
        "告": "告",
        "警": "警",
        "製": "制",
        "描": "描",
        "廳": "厅",
        "戲": "戏",
        "壓": "压",
        "縮": "缩",
        "幫": "帮",
        "助": "助",
        "說": "说",
        "明": "明",
        "稱": "称",
        "裡": "里",
        "後": "后",
        "臺": "台",
        "灣": "湾",
    }
)

# 同义/口语/英文/日文/拼音缩写组：命中任意成员时把整组作为替代表达式扩展
_SYNONYM_GROUPS: Tuple[Tuple[str, ...], ...] = (
    (
        "延迟",
        "延时",
        "延迟监控",
        "开机延迟",
        "开机后延迟",
        "延迟开始监控",
        "delay",
        "boot delay",
        "startup delay",
        "start delay",
        "latency",
        "起動遅延",
        "遅延",
        "yanchi",
    ),
    (
        "托盘",
        "通知区域",
        "托盘驻留",
        "tray",
        "system tray",
        "notification area",
        "トレイ",
        "通知領域",
        "tuopan",
    ),
    ("字体", "字型", "字形", "font", "fonts", "フォント", "ziti"),
    ("等宽字体", "等宽", "monospace", "mono font", "等幅フォント", "dengkuan"),
    (
        "主题",
        "配色",
        "外观",
        "皮肤",
        "theme",
        "appearance",
        "color scheme",
        "accent",
        "テーマ",
        "外観",
        "配色",
        "zhuti",
        "waiguan",
    ),
    (
        "清理",
        "回收",
        "释放",
        "清理策略",
        "清理层级",
        "clean",
        "cleanup",
        "clear",
        "clean up",
        "クリーン",
        "掃除",
        "清掃",
        "qingli",
    ),
    (
        "守护",
        "游戏模式",
        "性能守护",
        "全局压制",
        "guard",
        "game mode",
        "guard mode",
        "global squeeze",
        "ガード",
        "圧縮",
        "しゅご",
    ),
    (
        "扫描",
        "扫描频率",
        "扫描周期",
        "扫描性能",
        "scan",
        "scanning",
        "scan interval",
        "スキャン",
        "saomiao",
    ),
    (
        "更新",
        "升级",
        "软件更新",
        "检查更新",
        "update",
        "upgrade",
        "アップデート",
        "更新プログラム",
        "gengxin",
    ),
    (
        "备份",
        "还原",
        "配置备份",
        "backup",
        "restore",
        "バックアップ",
        "復元",
        "備份",
        "beifen",
    ),
    (
        "诊断",
        "诊断包",
        "diagnostic",
        "diagnostics",
        "diag",
        "診断",
        "診断パック",
        "zhenduan",
    ),
    (
        "语言",
        "語言",
        "语言切换",
        "language",
        "locale",
        "lang",
        "言語",
        "日本語",
        "english",
        "yuyan",
    ),
    (
        "规则",
        "規則",
        "应用规则",
        "规则包",
        "rule",
        "rules",
        "ルール",
        "guize",
    ),
    (
        "监控",
        "監控",
        "告警",
        "monitor",
        "monitoring",
        "alert",
        "alarm",
        "監視",
        "アラート",
        "jiankong",
    ),
    (
        "自启",
        "开机自启",
        "开机启动",
        "startup",
        "autostart",
        "auto start",
        "run at startup",
        "自動起動",
        "スタートアップ",
        "ziqi",
    ),
    ("通知", "notification", "notify", "通知中心", "お知らせ", "tongzhi"),
    ("高对比", "对比度", "high contrast", "contrast", "accessibility", "ハイコントラスト"),
    ("动效", "动画", "motion", "animation", "reduce motion", "モーション", "アニメーション"),
    ("字号", "缩放", "字体大小", "font scale", "font size", "zoom", "scale", "文字サイズ"),
    ("密度", "界面密度", "density", "compact", "comfortable", "コンパクト"),
    ("内存", "memory", "ram", "内存告警", "内存阈值", "メモリ", "neicun"),
    ("场景", "场景避让", "scene", "scenario", "游戏时段", "工作时段", "シーン"),
    ("定时清理", "计划任务", "定时", "schedule", "scheduled cleanup", "スケジュール"),
    ("省内存", "低配模式", "省电", "eco", "low spec", "low memory", "battery", "エコ"),
    ("企业策略", "策略", "policy", "enterprise", "managed", "ポリシー"),
    ("缓存", "cache", "缓存清理", "キャッシュ"),
    ("日志", "记录", "log", "logs", "履歴"),
    ("关于", "信任", "关于与信任", "about", "trust", "trust center", "バージョン"),
    ("在线更新", "online update", "check update", "オンライン更新"),
    ("启动项", "startup items", "起動項目"),
)

# UI 无结果/单字提示中推荐的分类关键词（源中文）
CATEGORY_KEYWORDS: Tuple[str, ...] = (
    "清理",
    "监控",
    "外观",
    "语言",
    "规则",
    "更新",
    "备份",
    "诊断",
)

# 结果分数权重
_EXACT = 1.0
_PREFIX = 0.92
_SUBSTRING = 0.82
_TOKENS = 0.75
_SUBSEQUENCE = 0.55
_COVERAGE = 0.5
_FUZZY_BASE = 0.44

_FIELD_WEIGHTS = {
    "title": 1.0,
    "card": 0.96,
    "subtab": 0.93,
    "section": 0.9,
    "desc": 0.93,
    "value": 0.9,
    "alias": 0.88,
}


@dataclass(frozen=True)
class SettingsSearchEntry:
    """一条可搜索设置项（纯数据，不持有 Qt 控件）。"""

    id: str
    section: str
    card: str
    row: str
    description: str = ""
    subtab: str = ""
    aliases: Tuple[str, ...] = ()
    values: Tuple[str, ...] = ()
    mode: str = "always"  # simple / advanced / always
    policy_key: str = ""

    def breadcrumb_parts(self) -> Tuple[str, ...]:
        parts: List[str] = []
        for part in ("设置", self.section, self.subtab, self.card, self.row):
            text = str(part or "").strip()
            if text and (not parts or parts[-1] != text):
                parts.append(text)
        return tuple(parts)


@dataclass(frozen=True)
class SettingsSearchHit:
    entry: SettingsSearchEntry
    score: float


# 查询长度上限：粘贴超长文本时不再让逐条编辑距离 / 子序列匹配长时间占用 GUI 线程
MAX_QUERY_CHARS = 128


def _bounded_query(query: object) -> str:
    return str(query or "").strip()[:MAX_QUERY_CHARS]


def normalize_text(text: object) -> str:
    """全半角、大小写、繁简、空白与标点归一化；保留英文单词间空格。"""
    raw = str(text or "").translate(_TRAD_TO_SIMP)
    out: List[str] = []
    for ch in raw:
        code = ord(ch)
        if code == 0x3000:
            out.append(" ")
        elif 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        else:
            out.append(ch)
    folded = "".join(out).lower()
    cleaned: List[str] = []
    for ch in folded:
        if ch.isalnum() or "\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff":
            cleaned.append(ch)
        else:
            cleaned.append(" ")
    return " ".join("".join(cleaned).split())


def _compact(normalized: str) -> str:
    return normalized.replace(" ", "")


def _is_subsequence(needle: str, haystack: str) -> bool:
    it = iter(haystack)
    return all(ch in it for ch in needle)


def damerau_levenshtein(a: str, b: str, *, max_distance: int = 1) -> int:
    """受限 Damerau-Levenshtein 距离（允许 1 次编辑或相邻字符颠倒即可）。"""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > max_distance:
        return max_distance + 1
    if la == 0:
        return lb
    if lb == 0:
        return la
    prev2: List[int] | None = None
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        row_min = cur[0]
        for j in range(1, lb + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            value = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if (
                prev2 is not None
                and i > 1
                and j > 1
                and a[i - 1] == b[j - 2]
                and a[i - 2] == b[j - 1]
            ):
                value = min(value, prev2[j - 2] + 1)
            cur[j] = value
            row_min = min(row_min, value)
        if row_min > max_distance:
            return max_distance + 1
        prev2, prev = prev, cur
    return prev[lb]


def _expand_query(query_norm: str) -> Tuple[Tuple[str, str], ...]:
    """返回查询及其同义表达式的 (归一化, 紧凑) 列表。"""
    variants: List[str] = []
    seen = set()
    base = query_norm
    q_compact = _compact(base)

    def add(text: str) -> None:
        norm = normalize_text(text)
        if norm and norm not in seen:
            seen.add(norm)
            variants.append(norm)

    add(base)
    tokens = [token for token in base.split() if token]
    normalized_groups = [
        tuple(normalize_text(member) for member in group) for group in _SYNONYM_GROUPS
    ]
    groups_to_expand: List[Tuple[str, ...]] = []
    for group in normalized_groups:
        hit = False
        for member in group:
            mc = _compact(member)
            if not mc:
                continue
            if mc == q_compact:
                hit = True
                break
            if len(mc) >= 3 and len(q_compact) >= 3 and (mc in q_compact or q_compact in mc):
                hit = True
                break
            if len(mc) >= 3 and len(q_compact) >= 3 and damerau_levenshtein(mc, q_compact) <= 1:
                hit = True
                break
        if hit:
            groups_to_expand.append(group)
    for token in tokens:
        tc = _compact(token)
        for group in normalized_groups:
            if any(_compact(member) == tc for member in group) and group not in groups_to_expand:
                groups_to_expand.append(group)

    for group in groups_to_expand:
        for member in group:
            add(member)
        # 多词查询：把组内替换进每个词元，覆盖“开机 延迟”这类输入
        if len(tokens) > 1:
            for token in tokens:
                tc = _compact(token)
                if not any(_compact(member) == tc for member in group):
                    continue
                for member in group:
                    replaced = [member if t == token else t for t in tokens]
                    add(" ".join(replaced))
    return tuple((variant, _compact(variant)) for variant in variants)


def _score_text(
    q_norm: str,
    q_compact: str,
    term_norm: str,
    term_compact: str,
    *,
    allow_fuzzy: bool,
) -> float:
    if not q_compact or not term_compact:
        return 0.0
    if q_compact == term_compact:
        return _EXACT
    if term_compact.startswith(q_compact):
        return _PREFIX
    if q_compact in term_compact:
        return _SUBSTRING
    q_tokens = [token for token in q_norm.split() if token]
    if len(q_tokens) > 1 and all(token in term_norm for token in q_tokens):
        return _TOKENS
    # 中文乱序：字符都命中按覆盖率给分，但永远低于连续子串
    q_chars = set(q_compact)
    if len(q_chars) >= 2 and all(ch in term_compact for ch in q_chars):
        return _COVERAGE
    if allow_fuzzy:
        if len(q_compact) >= 3 and _is_subsequence(q_compact, term_compact):
            return _SUBSEQUENCE
        # 编辑距离：整词比较；也允许对较长目标的首段近似
        candidates = [term_compact]
        if len(term_compact) > len(q_compact) + 1:
            candidates.append(term_compact[: len(q_compact)])
        for candidate in candidates:
            distance = damerau_levenshtein(q_compact, candidate)
            if distance <= 1 and candidate:
                similarity = 1.0 - distance / max(len(q_compact), len(candidate))
                return _FUZZY_BASE + 0.18 * similarity
    return 0.0


@dataclass(frozen=True)
class _PreparedEntry:
    entry: SettingsSearchEntry
    fields: Tuple[Tuple[str, str, float, str], ...]  # (normalized, compact, weight, kind)


class SettingsSearchIndex:
    """本地内存搜索索引：构建一次，多次查询按分数排序返回。"""

    def __init__(self, entries: Iterable[SettingsSearchEntry] = ()) -> None:
        self._entries: List[SettingsSearchEntry] = []
        self._prepared: List[_PreparedEntry] = []
        self._cache: Dict[str, List[SettingsSearchHit]] = {}
        self.set_entries(entries)

    @property
    def entries(self) -> Tuple[SettingsSearchEntry, ...]:
        return tuple(self._entries)

    def set_entries(self, entries: Iterable[SettingsSearchEntry]) -> None:
        self._entries = []
        self._prepared = []
        self._cache.clear()
        seen_ids: set[str] = set()
        for entry in entries:
            if not entry.id or not entry.row or entry.id in seen_ids:
                continue
            seen_ids.add(entry.id)
            self._entries.append(entry)
            self._prepared.append(self._prepare(entry))

    @staticmethod
    def _prepare(entry: SettingsSearchEntry) -> _PreparedEntry:
        raw_fields: List[Tuple[str, str]] = [
            (entry.row, "title"),
            (entry.card, "card"),
            (entry.subtab, "subtab"),
            (entry.section, "section"),
            (entry.description, "desc"),
        ]
        for value in entry.values:
            raw_fields.append((value, "value"))
        for alias in entry.aliases:
            raw_fields.append((alias, "alias"))
        fields: List[Tuple[str, str, float, str]] = []
        seen: set[str] = set()
        for text, kind in raw_fields:
            norm = normalize_text(text)
            if not norm:
                continue
            compact = _compact(norm)
            if not compact or compact in seen:
                continue
            seen.add(compact)
            fields.append((norm, compact, _FIELD_WEIGHTS[kind], kind))
        return _PreparedEntry(entry=entry, fields=tuple(fields))

    def search(self, query: str, *, limit: int = 20) -> List[SettingsSearchHit]:
        q_norm = normalize_text(_bounded_query(query))
        q_compact = _compact(q_norm)
        if len(q_compact) < 2:
            return []
        cache_key = f"{q_norm}\x00{limit}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            return list(cached)
        variants = _expand_query(q_norm)
        allow_fuzzy = len(q_compact) >= 3
        scored: List[SettingsSearchHit] = []
        for prepared in self._prepared:
            best = 0.0
            for variant_idx, (q_var, qc_var) in enumerate(variants):
                entry_best = 0.0
                # 同义扩展词只用于匹配设置行/卡片/值，避免「theme → 外观」命中整个分区
                skip_category = variant_idx > 0
                for term_norm, term_compact, weight, kind in prepared.fields:
                    if skip_category and kind in ("section", "subtab"):
                        continue
                    score = _score_text(
                        q_var,
                        qc_var,
                        term_norm,
                        term_compact,
                        allow_fuzzy=allow_fuzzy and len(qc_var) >= 3,
                    )
                    if score:
                        score *= weight
                        if score > entry_best:
                            entry_best = score
                            if entry_best >= 0.95:
                                break
                if entry_best > best:
                    best = entry_best
                    if best >= 0.95:
                        break
            if best >= 0.45:
                scored.append(SettingsSearchHit(prepared.entry, round(best, 4)))
        scored.sort(key=lambda hit: (-hit.score, len(hit.entry.row), hit.entry.row))
        result = scored[: max(0, int(limit))]
        if len(self._cache) > 64:
            self._cache.clear()
        self._cache[cache_key] = result
        return list(result)

    def top_categories(self, query: str) -> List[str]:
        """单字/无结果时给用户的分类入口（按查询命中情况排序）。"""
        q_norm = normalize_text(_bounded_query(query))
        q_compact = _compact(q_norm)
        categories = list(CATEGORY_KEYWORDS)
        if not q_compact:
            return categories
        matched = [
            cat
            for cat in categories
            if q_compact in normalize_text(cat) or normalize_text(cat) in q_compact
        ]
        return matched + [cat for cat in categories if cat not in matched]


def query_variants(query: str) -> Tuple[str, ...]:
    """返回查询归一化后的同义表达（界面高亮与匹配提示共用）。"""
    return tuple(
        variant for variant, _compact in _expand_query(normalize_text(_bounded_query(query)))
    )


# 便捷函数：无状态场景（脚本/测试）可直接用
def search_settings(
    entries: Sequence[SettingsSearchEntry], query: str, *, limit: int = 20
) -> List[SettingsSearchHit]:
    return SettingsSearchIndex(entries).search(query, limit=limit)
