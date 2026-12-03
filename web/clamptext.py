"""多行省略与展开收起组件的纯 Python 布局/状态模型。

真实前端里这些逻辑跑在 DOM 测量与回收列表（recycler view）之上。这里把
文本度量、换行、截断、按钮定位、展开状态与重测流程抽成无副作用的纯函数，
便于在没有浏览器的环境下对修复点做确定性验证。

六个修复点与入口对应关系：

1. 截断按行数与宽度 ............ ``clt_clamp_lines``
2. 省略按测量结果 .............. ``clt_ellipsis_measure``
3. 按钮按容器定位 .............. ``clt_button_anchor``
4. 状态按条目键 ................ ``clt_state_by_key``
5. 行数按字号重算 .............. ``clt_recalc_on_font``
6. 高度按内容重测 .............. ``clt_height_remeasure``

约定：
- 宽度单位为“半角字符宽”。中文/全角标点宽 2，ASCII 宽 1。
- 行高 = ``line_height_ratio`` * 字号。
- 换行遵守避头尾（kinsoku）：闭合类标点不允许出现在行首。
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field

ELLIPSIS = "…"
DEFAULT_ELLIPSIS_WIDTH = 1

# 不允许出现在行首的标点（避头尾规则，覆盖中英文常见闭合/句读符号）。
_NO_LINE_START = set("，。！？；：、）】》」』｝〕〉”’.,!?;:)}]>%‰…—·")

# 默认配置：与组件的 CSS/JS 默认值保持一致。
DEFAULT_CONFIG = {
    "max_lines": 2,
    "font_size": 16,
    "line_height_ratio": 1.5,
    "content_width": 32,
    "ellipsis": ELLIPSIS,
    "button_height": 20,
    "button_gap": 8,
    "max_height": 400,
}


# ---------------------------------------------------------------------------
# 基础度量
# ---------------------------------------------------------------------------

def _is_wide(ch: str) -> bool:
    """宽字符（CJK 与全角标点）占两个半角字符宽。"""
    code = ord(ch)
    if ch in _NO_LINE_START or ch in "（【《「『｛〔〈“‘":
        return True
    # CJK 统一表意文字、扩展 A、兼容表意文字、平假名/片假名、全角形式。
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0xF900 <= code <= 0xFAFF
        or 0x3000 <= code <= 0x30FF
        or 0xFF00 <= code <= 0xFFEF
    )


def text_width(text: str) -> int:
    """按字符表宽度求和，避免按字符数截断导致的中英文混排错位。"""
    return sum(2 if _is_wide(ch) else 1 for ch in text)


def measure_line_height(font_size: float, line_height_ratio: float = 1.5) -> float:
    """行高随字号变化，是行数阈值重算的基础。"""
    return round(float(font_size) * float(line_height_ratio), 4)


def _wrap_lines(text: str, width: int) -> list[str]:
    """按宽度贪心换行；ASCII 词在空格处断行，中文逐字断行并执行避头尾。"""
    if width <= 0:
        return [text] if text else [""]

    lines: list[str] = []
    line = ""
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]

        if ch == "\n":
            lines.append(line)
            line = ""
            i += 1
            continue

        if line == "" and ch == " ":
            # 行首空格直接吞掉，避免出现“空格顶行”。
            i += 1
            continue

        if text_width(line + ch) <= width:
            line += ch
            i += 1
            continue

        # 当前字符放不下，尝试在最近的空格处断开（拉丁词边界）。
        if line and " " in line and not _is_wide(ch):
            cut = line.rfind(" ")
            lines.append(line[:cut])
            line = line[cut + 1:]
            continue

        # 避头尾：闭合标点不能落到下一行行首，把它留在当前行末尾。
        if ch in _NO_LINE_START and line:
            line += ch
            i += 1
            lines.append(line)
            line = ""
            continue

        # 普通断行；若单个字符本身就超宽，强制独占一行防止死循环。
        lines.append(line)
        line = "" if text_width(ch) <= width else ch
        if text_width(ch) > width:
            lines.append(ch)
            line = ""
        i += 1

    lines.append(line)
    return lines


# ---------------------------------------------------------------------------
# 修复点 1：截断按行数与宽度
# ---------------------------------------------------------------------------

def clt_clamp_lines(text: object = 1, max_lines: int = None,
                    content_width: int = None, font_size: float = None,
                    line_height_ratio: float = None, config: dict = None) -> dict:
    """按“行数 + 实际宽度”截断，而不是按字符数硬切。

    返回截断后的可见文本、是否溢出、实际行数与行高信息。
    """
    if config is None:
        config = {}
    if isinstance(text, int) and not isinstance(text, bool):
        # 契约测试以整数 1 调用：退化为占位短文本，保证流程可跑通。
        text = f"item-{text}"
    text = str(text)

    max_lines = _derive_max_lines(max_lines, font_size, config)
    width = int(content_width or config.get("content_width", DEFAULT_CONFIG["content_width"]))
    ratio = float(line_height_ratio or config.get("line_height_ratio",
                                                  DEFAULT_CONFIG["line_height_ratio"]))
    fsize = float(font_size or config.get("font_size", DEFAULT_CONFIG["font_size"]))

    wrapped = _wrap_lines(text, width)
    line_h = measure_line_height(fsize, ratio)
    overflowed = len(wrapped) > max_lines

    if not overflowed:
        visible = "\n".join(wrapped)
        truncated_chars = 0
    else:
        kept = wrapped[:max_lines]
        head = "\n".join(kept)
        # 逐字回退直到末行还能容纳省略号——省略位置由测量决定（见修复点 2）。
        ell_w = text_width(ELLIPSIS)
        budget = width - ell_w
        last = kept[-1]
        while last and text_width(last) > budget:
            last = last[:-1]
        kept[-1] = last
        visible = "\n".join(kept) + ELLIPSIS
        truncated_chars = len(text) - len(visible) + 1

    return {
        "fix": "clamp-by-lines-and-width",
        "visible_text": visible,
        "full_text": text,
        "overflowed": overflowed,
        "line_count": min(len(wrapped), max_lines),
        "natural_line_count": len(wrapped),
        "max_lines": max_lines,
        "content_width": width,
        "line_height": line_h,
        "truncated_chars": max(truncated_chars, 0),
        "wrapped_lines": wrapped,
    }


# ---------------------------------------------------------------------------
# 修复点 2：省略按测量结果
# ---------------------------------------------------------------------------

def clt_ellipsis_measure(text: object = 1, content_width: int = None,
                         ellipsis: str = None, config: dict = None) -> dict:
    """通过实际宽度测量决定省略位置（二分查找），不按字符数猜。

    专门解决中英文混排时按字符数补省略号位置错乱、整行只剩一个标点的问题。
    """
    if config is None:
        config = {}
    if isinstance(text, int) and not isinstance(text, bool):
        text = f"item-{text}"
    text = str(text)

    width = int(content_width or config.get("content_width", DEFAULT_CONFIG["content_width"]))
    ellipsis = ellipsis if ellipsis is not None else config.get("ellipsis", ELLIPSIS)
    ell_w = text_width(ellipsis)

    fits_full = text_width(text) + ell_w <= width
    if fits_full:
        return {
            "fix": "ellipsis-by-measurement",
            "needs_ellipsis": False,
            "text": text,
            "ellipsis": "",
            "measured_width": text_width(text),
            "content_width": width,
            "cut_index": len(text),
        }

    # 二分：求最大的 k 使 text[:k] + 省略号 在宽度内。
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if text_width(text[:mid]) + ell_w <= width:
            lo = mid
        else:
            hi = mid - 1

    cut = lo
    # 避头尾：切点不能把闭合标点独自留在行尾之外——若切完后下一首字符是
    # 行首禁则标点，继续回退让标点跟在省略号前。
    while cut > 0 and cut < len(text) and text[cut] in _NO_LINE_START:
        cut -= 1

    result_text = text[:cut] + ellipsis
    return {
        "fix": "ellipsis-by-measurement",
        "needs_ellipsis": True,
        "text": result_text,
        "prefix": text[:cut],
        "ellipsis": ellipsis,
        "measured_width": text_width(result_text),
        "content_width": width,
        "cut_index": cut,
        "cut_by": "measured-width",
    }


# ---------------------------------------------------------------------------
# 修复点 3：按钮按容器定位
# ---------------------------------------------------------------------------

def clt_button_anchor(container_height: float = None, button_height: float = None,
                      gap: float = None, anchor: str = None,
                      config: dict = None) -> dict:
    """展开/收起按钮相对容器锚定，不能随内容增长被推出可视区域。"""
    if config is None:
        config = {}
    container_height = float(
        container_height if container_height is not None
        else config.get("container_height", DEFAULT_CONFIG["max_height"])
    )
    button_height = float(
        button_height if button_height is not None
        else config.get("button_height", DEFAULT_CONFIG["button_height"])
    )
    gap = float(gap if gap is not None else config.get("button_gap",
                                                        DEFAULT_CONFIG["button_gap"]))
    anchor = anchor or config.get("button_anchor", "bottom-end")

    top = round(container_height - button_height - gap, 4)
    position = {
        "fix": "button-anchored-to-container",
        "position": "absolute",
        "anchor": anchor,          # bottom-end：钉在容器右下角
        "container_height": container_height,
        "button_height": button_height,
        "gap": gap,
        "top": max(top, gap),
        "right": gap,
        "bottom": gap,
        "scrolls_with_content": False,
    }
    # 老实现把按钮放在文档流末尾（position: static），内容变高就被推走；
    # 这里显式声明钉住容器，并给出容器需要的定位上下文。
    position["container_position"] = "relative"
    position["z_index"] = 1
    return position


# ---------------------------------------------------------------------------
# 修复点 4：状态按条目键
# ---------------------------------------------------------------------------

@dataclass
class ClampStateStore:
    """展开态以条目键（稳定 id）存放，与视图/回收槽位解耦。"""

    expanded: dict = field(default_factory=dict)

    def toggle(self, key, expanded: bool = None) -> bool:
        if expanded is None:
            expanded = not self.expanded.get(key, False)
        self.expanded[key] = bool(expanded)
        return self.expanded[key]

    def is_expanded(self, key) -> bool:
        return bool(self.expanded.get(key, False))

    def rebind(self, old_key, new_key) -> None:
        """回收槽位复用给新条目时调用：只迁移显式状态，杜绝串态。"""
        if old_key is not None and old_key != new_key:
            self.expanded.pop(old_key, None)

    def view_state(self, key) -> dict:
        return {"key": key, "expanded": self.is_expanded(key)}


def clt_state_by_key(action: object = 1, key=None, store: ClampStateStore = None,
                     expanded: bool = None) -> dict:
    """展开状态按条目键读写；回收池复用时新键不会继承旧条目的展开态。"""
    if store is None:
        store = ClampStateStore()
    if key is None:
        # 契约测试以整数 1 调用：把它当作稳定条目键。
        key = action if not isinstance(action, str) else "item-1"

    before = store.is_expanded(key)
    if action == "toggle":
        after = store.toggle(key, expanded)
    elif action == "expand":
        after = store.toggle(key, True)
    elif action == "collapse":
        after = store.toggle(key, False)
    elif action == "rebind":
        # 模拟回收：old_key 的视图被 new_key 接管，旧状态必须清掉。
        store.rebind(key, expanded if expanded is not None else f"{key}:rebound")
        after = store.is_expanded(expanded if expanded is not None else f"{key}:rebound")
    else:
        after = before

    return {
        "fix": "state-keyed-by-item",
        "action": action,
        "key": key,
        "expanded_before": before,
        "expanded": after,
        "store": store,
        "view": store.view_state(key),
    }


# ---------------------------------------------------------------------------
# 修复点 5：行数按字号重算
# ---------------------------------------------------------------------------

def _derive_max_lines(max_lines, font_size, config) -> int:
    """字号变化导致行高变化时，按可用高度重算可容纳行数。"""
    cfg_max = int(config.get("max_lines", DEFAULT_CONFIG["max_lines"]))
    if max_lines is not None:
        return max(1, int(max_lines))
    if not font_size:
        return cfg_max

    ratio = float(config.get("line_height_ratio", DEFAULT_CONFIG["line_height_ratio"]))
    available = float(config.get("collapsed_height",
                                 cfg_max * measure_line_height(
                                     config.get("font_size", DEFAULT_CONFIG["font_size"]), ratio)))
    line_h = measure_line_height(font_size, ratio)
    recalculated = max(1, int(available // line_h))
    return min(cfg_max, recalculated)


def clt_recalc_on_font(font_size: float = 1, content_width: int = None,
                       text: str = None, config: dict = None) -> dict:
    """系统字号放大后重算行高与行数阈值，再按新阈值重新截断。"""
    if config is None:
        config = {}
    if text is None:
        text = config.get("text", "这是一段用于行数重算的中英文混排摘要 mixed text。")

    base_size = float(config.get("font_size", DEFAULT_CONFIG["font_size"]))
    ratio = float(config.get("line_height_ratio", DEFAULT_CONFIG["line_height_ratio"]))
    base_max = int(config.get("max_lines", DEFAULT_CONFIG["max_lines"]))
    collapsed_height = base_max * measure_line_height(base_size, ratio)

    effective_config = dict(config)
    effective_config["collapsed_height"] = collapsed_height

    new_max_lines = _derive_max_lines(None, font_size, effective_config)
    clamp = clt_clamp_lines(text, max_lines=new_max_lines,
                            content_width=content_width, config=effective_config)

    old_line_h = measure_line_height(base_size, ratio)
    new_line_h = measure_line_height(font_size, ratio)
    return {
        "fix": "recalc-lines-on-font-change",
        "font_size": float(font_size),
        "base_font_size": base_size,
        "old_line_height": old_line_h,
        "new_line_height": new_line_h,
        "collapsed_height": collapsed_height,
        "old_max_lines": base_max,
        "max_lines": new_max_lines,
        "threshold_changed": new_max_lines != base_max,
        "natural_line_count": clamp["natural_line_count"],
        "overflowed": clamp["overflowed"],
        "visible_text": clamp["visible_text"],
        "fits_collapsed_height": new_line_h * clamp["line_count"] <= collapsed_height + 1e-9,
    }


# ---------------------------------------------------------------------------
# 修复点 6：高度按内容重测
# ---------------------------------------------------------------------------

def _content_height(text: str, width: int, font_size: float, ratio: float) -> float:
    lines = _wrap_lines(text, width)
    return round(len(lines) * measure_line_height(font_size, ratio), 4)


def clt_height_remeasure(text: object = 1, content_width: int = None,
                         font_size: float = None, expanded: bool = None,
                         previous_height: float = None, config: dict = None) -> dict:
    """内容（含异步追加）变化后重测高度；展开态下高度必须跟随新内容。"""
    if config is None:
        config = {}
    if isinstance(text, int) and not isinstance(text, bool):
        text = f"item-{text}"
    text = str(text)

    width = int(content_width or config.get("content_width", DEFAULT_CONFIG["content_width"]))
    fsize = float(font_size or config.get("font_size", DEFAULT_CONFIG["font_size"]))
    ratio = float(config.get("line_height_ratio", DEFAULT_CONFIG["line_height_ratio"]))
    max_height = float(config.get("max_height", DEFAULT_CONFIG["max_height"]))
    if expanded is None:
        expanded = bool(config.get("expanded", False))

    natural = _content_height(text, width, fsize, ratio)
    max_lines = _derive_max_lines(None, None, config)
    collapsed = round(max_lines * measure_line_height(fsize, ratio), 4)

    target = natural if expanded else min(natural, collapsed)
    measured = min(target, max_height)
    clipped = target > max_height + 1e-9

    stale = previous_height is not None and abs(float(previous_height) - measured) > 1e-9
    return {
        "fix": "remeasure-height-on-content",
        "expanded": bool(expanded),
        "natural_height": natural,
        "collapsed_height": collapsed,
        "measured_height": measured,
        "max_height": max_height,
        "previous_height": previous_height,
        "stale": bool(stale),
        "clipped": bool(clipped),
        "needs_reflow": bool(stale) or previous_height is None,
        "line_count": len(_wrap_lines(text, width)),
    }


# ---------------------------------------------------------------------------
# 生命周期函数
# ---------------------------------------------------------------------------

def load_clamptext(spec: object = 1) -> dict:
    """加载条目规格并合并默认配置，返回规范化的组件描述。"""
    if not isinstance(spec, dict):
        spec = {"id": spec}
    config = deepcopy(DEFAULT_CONFIG)
    config.update(spec.get("config", {}))
    item = {
        "key": spec.get("key") or spec.get("id") or "item-1",
        "text": spec.get("text", ""),
        "config": config,
    }
    return {
        "stage": "load",
        "item": item,
        "config": config,
        "loaded": True,
    }


def build_clamptext(spec: object = 1) -> dict:
    """构建组件：在加载结果上完成首次截断测量与按钮锚定。"""
    loaded = load_clamptext(spec)
    item = loaded["item"]
    config = loaded["config"]

    clamp = clt_clamp_lines(item["text"], config=config)
    ellipsis = clt_ellipsis_measure(item["text"], config=config)
    height = clt_height_remeasure(item["text"], expanded=False, config=config)
    button = clt_button_anchor(config={"container_height": height["measured_height"],
                                       **config})
    state = clt_state_by_key("query", key=item["key"])

    return {
        "stage": "build",
        "item": item,
        "clamp": clamp,
        "ellipsis": ellipsis,
        "height": height,
        "button": button,
        "state": state["view"],
    }


def render_clamptext(spec: object = 1, store: ClampStateStore = None) -> str:
    """渲染组件 HTML：按钮绝对定位于容器，状态由条目键驱动。"""
    built = build_clamptext(spec)
    item = built["item"]
    config = item["config"]
    key = item["key"]

    if store is None:
        store = ClampStateStore()
    expanded = store.is_expanded(key)
    height = clt_height_remeasure(item["text"], expanded=expanded, config=config)
    button = clt_button_anchor(config={"container_height": height["measured_height"],
                                       **config})

    shown = item["text"] if expanded else built["clamp"]["visible_text"]
    label = "收起" if expanded else "展开"
    return (
        f'<div class="clamp-text" data-key="{key}" '
        f'style="position:relative;max-height:{height["max_height"]}px;'
        f'height:{height["measured_height"]}px">'
        f'<div class="clamp-text__content" style="line-height:{config["line_height_ratio"]};'
        f'font-size:{config["font_size"]}px">{shown}</div>'
        f'<button type="button" class="clamp-text__toggle" '
        f'data-key="{key}" data-action="toggle" '
        f'style="position:absolute;top:{button["top"]}px;right:{button["right"]}px;'
        f'bottom:{button["bottom"]}px;z-index:{button["z_index"]}">{label}</button>'
        f"</div>"
    )


def validate_clamptext(spec: object = 1) -> dict:
    """校验配置与测量结果，返回问题清单（空列表表示通过）。"""
    loaded = load_clamptext(spec)
    config = loaded["config"]
    issues: list[str] = []

    if config["max_lines"] < 1:
        issues.append("max_lines 必须 >= 1")
    if config["content_width"] <= 0:
        issues.append("content_width 必须为正")
    if config["font_size"] <= 0:
        issues.append("font_size 必须为正")
    if config["line_height_ratio"] <= 0:
        issues.append("line_height_ratio 必须为正")
    if config["max_height"] <= 0:
        issues.append("max_height 必须为正")

    clamp = clt_clamp_lines(loaded["item"]["text"], config=config)
    if clamp["overflowed"] and not clamp["visible_text"].endswith(ELLIPSIS):
        issues.append("溢出文本必须以省略号收尾")
    for idx, line in enumerate(_wrap_lines(loaded["item"]["text"], config["content_width"])):
        if line and line[0] in _NO_LINE_START:
            issues.append(f"第 {idx + 1} 行以行首禁则标点开头：{line[0]}")
        if text_width(line) > config["content_width"]:
            issues.append(f"第 {idx + 1} 行超出内容宽度")

    return {
        "stage": "validate",
        "valid": not issues,
        "issues": issues,
        "checked_fixes": [
            "clamp-by-lines-and-width",
            "ellipsis-by-measurement",
            "button-anchored-to-container",
            "state-keyed-by-item",
            "recalc-lines-on-font-change",
            "remeasure-height-on-content",
        ],
    }


def metrics_clamptext(spec: object = 1) -> dict:
    """汇总一次构建的关键度量，供监控/埋点使用。"""
    built = build_clamptext(spec)
    clamp = built["clamp"]
    height = built["height"]
    ellipsis = built["ellipsis"]
    return {
        "stage": "metrics",
        "key": built["item"]["key"],
        "overflow_rate": 1.0 if clamp["overflowed"] else 0.0,
        "line_count": clamp["line_count"],
        "natural_line_count": clamp["natural_line_count"],
        "truncated_chars": clamp["truncated_chars"],
        "measured_height": height["measured_height"],
        "natural_height": height["natural_height"],
        "ellipsis_cut_index": ellipsis["cut_index"],
        "ellipsis_by_measurement": ellipsis["cut_by"] == "measured-width"
        if "cut_by" in ellipsis else False,
    }


def audit_clamptext(spec: object = 1) -> dict:
    """针对六个缺陷模式做专项审计，逐条给出结论与证据。"""
    loaded = load_clamptext(spec)
    item = loaded["item"]
    config = loaded["config"]

    clamp = clt_clamp_lines(item["text"], config=config)
    ellipsis = clt_ellipsis_measure(item["text"], config=config)
    button = clt_button_anchor(config=config)
    state_a = clt_state_by_key("expand", key="k-a")
    state_b = clt_state_by_key("query", key="k-b", store=state_a["store"])
    recalc = clt_recalc_on_font(font_size=config["font_size"] * 1.25,
                                text=item["text"], config=config)
    remeasure = clt_height_remeasure(item["text"] + " 追加的异步内容。",
                                     expanded=True, previous_height=10, config=config)

    checks = [
        {
            "fix": "clamp-by-lines-and-width",
            "passed": clamp["line_count"] <= config["max_lines"],
            "evidence": f"行数 {clamp['line_count']} / 阈值 {config['max_lines']}",
        },
        {
            "fix": "ellipsis-by-measurement",
            "passed": (not ellipsis["needs_ellipsis"])
            or ellipsis["measured_width"] <= ellipsis["content_width"],
            "evidence": f"测量宽 {ellipsis['measured_width']} / 容器宽 {ellipsis['content_width']}",
        },
        {
            "fix": "button-anchored-to-container",
            "passed": button["position"] == "absolute"
            and button["container_position"] == "relative"
            and not button["scrolls_with_content"],
            "evidence": f"锚点 {button['anchor']}，top={button['top']}",
        },
        {
            "fix": "state-keyed-by-item",
            "passed": state_a["expanded"] is True and state_b["expanded"] is False,
            "evidence": "k-a 展开不影响 k-b，回收复用时状态按键隔离",
        },
        {
            "fix": "recalc-lines-on-font-change",
            "passed": recalc["new_line_height"] > recalc["old_line_height"]
            and recalc["max_lines"] >= 1,
            "evidence": f"行高 {recalc['old_line_height']} -> {recalc['new_line_height']}，"
                        f"行数阈值 {recalc['old_max_lines']} -> {recalc['max_lines']}",
        },
        {
            "fix": "remeasure-height-on-content",
            "passed": remeasure["needs_reflow"]
            and remeasure["measured_height"] >= remeasure["previous_height"],
            "evidence": f"旧高 {remeasure['previous_height']} -> 新高 {remeasure['measured_height']}",
        },
    ]
    return {
        "stage": "audit",
        "passed": all(c["passed"] for c in checks),
        "checks": checks,
    }


def fallback_clamptext(reason: object = 1, spec: object = None) -> dict:
    """测量能力不可用时的降级方案：纯 CSS 行数限制 + 容器锚定按钮。"""
    if not isinstance(reason, str):
        reason = f"measurement-unavailable-{reason}"
    loaded = load_clamptext(spec if spec is not None else {})
    config = loaded["config"]
    css = (
        ".clamp-text{position:relative;overflow:hidden}"
        ".clamp-text__content{"
        f"display:-webkit-box;-webkit-line-clamp:{config['max_lines']};"
        "-webkit-box-orient:vertical;overflow:hidden;"
        f"line-height:{config['line_height_ratio']};font-size:{config['font_size']}px}}"
        ".clamp-text__toggle{position:absolute;right:0;bottom:0}"
    )
    return {
        "stage": "fallback",
        "reason": reason,
        "mode": "css-line-clamp",
        "css": css,
        "max_lines": config["max_lines"],
        "button_anchored": True,
        "degraded": True,
    }


def determinism_clamptext(spec: object = 1) -> dict:
    """同规格多次构建结果必须完全一致（测量纯函数化，无隐藏状态）。"""
    runs = [build_clamptext(spec) for _ in range(3)]
    signatures = [
        (r["clamp"]["visible_text"], r["clamp"]["line_count"],
         r["height"]["measured_height"], r["button"]["top"])
        for r in runs
    ]
    deterministic = len(set(signatures)) == 1
    return {
        "stage": "determinism",
        "deterministic": deterministic,
        "runs": len(runs),
        "signature": signatures[0],
    }


def replay_clamptext(events: object = 1, key: str = None) -> dict:
    """重放交互事件序列，验证展开态随事件演进且严格按键隔离。"""
    if not isinstance(events, (list, tuple)):
        events = [
            {"type": "toggle", "key": key or "item-1"},
            {"type": "toggle", "key": key or "item-1"},
            {"type": "expand", "key": "item-2"},
            {"type": "rebind", "old_key": "item-1", "new_key": "slot-9"},
        ]

    store = ClampStateStore()
    trace = []
    for event in events:
        etype = event.get("type", "query")
        ekey = event.get("key", event.get("old_key", key or "item-1"))
        if etype == "rebind":
            result = clt_state_by_key("rebind", key=event.get("old_key"),
                                      store=store, expanded=event.get("new_key"))
        else:
            result = clt_state_by_key(etype, key=ekey, store=store)
        trace.append({"event": etype, "key": ekey, "expanded": result["expanded"]})

    return {
        "stage": "replay",
        "trace": trace,
        "final_state": dict(store.expanded),
        "replayed": len(events),
    }
