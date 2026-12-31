"""a11y_audit.py - 无障碍对比度与主题可读性审计（AP92）。

按 WCAG 2.1 对主题令牌做可机器校验的对比度检查：
  - 正文 / 次级文字 / 弱提示文字：≥ 4.5:1（AA 普通文本）；
  - 主色上的文字、语义状态色文字：≥ 4.5:1；
  - 控件边框与键盘焦点环：≥ 3.0:1（AA 非文本对比度）。

核心只接收带颜色属性的令牌对象（duck typing），不反向导入 UI 层，
便于 CLI、单测与真实窗口自检共用同一套阈值与判定。
"""

from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple

SCHEMA = "ramc/a11y-audit"
SCHEMA_VERSION = 1

# (前景, 背景, 最低对比度, 类别)
TEXT_CHECKS: Tuple[Tuple[str, str, float], ...] = (
    ("text", "bg", 4.5),
    ("text", "surface", 4.5),
    ("text", "sidebar", 4.5),
    ("text_dim", "surface", 4.5),
    ("text_dim", "bg", 4.5),
    ("text_faint", "surface", 4.5),
    ("text_faint", "bg", 4.5),
    ("text_faint", "surface_alt", 4.5),
    ("accent_text", "surface", 4.5),
    ("accent_text", "accent_soft", 4.5),
    ("on_accent", "accent", 4.5),
    ("success", "surface", 4.5),
    ("warning", "surface", 4.5),
    ("danger", "surface", 4.5),
)

NON_TEXT_CHECKS: Tuple[Tuple[str, str, float], ...] = (
    ("border_strong", "surface", 3.0),
    ("border_strong", "bg", 3.0),
    ("border_strong", "surface_alt", 3.0),
    ("focus", "surface", 3.0),
    ("focus", "bg", 3.0),
    ("focus", "surface_alt", 3.0),
)


def _contrast(first: str, second: str) -> float:
    """WCAG 相对亮度对比度；独立实现避免核心层依赖 Qt。"""

    def channel(value: int) -> float:
        raw = value / 255.0
        return raw / 12.92 if raw <= 0.04045 else ((raw + 0.055) / 1.055) ** 2.4

    def luminance(color: str) -> float:
        text = str(color or "").strip().lstrip("#")
        if len(text) == 3:
            text = "".join(ch * 2 for ch in text)
        if len(text) != 6:
            return 0.0
        try:
            r, g, b = (int(text[i : i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            return 0.0
        return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)

    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _run_checks(
    tokens: Any, definitions: Sequence[Tuple[str, str, float]], kind: str
) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    for foreground, background, required in definitions:
        fg = str(getattr(tokens, foreground, "") or "")
        bg = str(getattr(tokens, background, "") or "")
        ratio = _contrast(fg, bg)
        results.append(
            {
                "kind": kind,
                "foreground_role": foreground,
                "background_role": background,
                "foreground": fg,
                "background": bg,
                "ratio": round(ratio, 2),
                "required": required,
                "passed": ratio >= required,
            }
        )
    return results


def audit_tokens(tokens: Any) -> Dict[str, Any]:
    """审计单个主题令牌，返回含逐项比值与 failures 的字典。"""
    checks = _run_checks(tokens, TEXT_CHECKS, "text") + _run_checks(
        tokens, NON_TEXT_CHECKS, "non_text"
    )
    failures = [item for item in checks if not item["passed"]]
    return {
        "mode": str(getattr(tokens, "mode", "unknown")),
        "high_contrast": bool(getattr(tokens, "high_contrast", False)),
        "checks": checks,
        "failures": failures,
        "passed": not failures,
    }


def build_report(palette_reports: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """汇总多个主题（浅 / 深 / 高对比）的审计结果。"""
    palettes = list(palette_reports)
    total_checks = sum(len(item.get("checks", [])) for item in palettes)
    failures: List[Dict[str, Any]] = []
    for palette in palettes:
        for failure in palette.get("failures", []):
            enriched = dict(failure)
            enriched["mode"] = palette.get("mode", "unknown")
            enriched["high_contrast"] = bool(palette.get("high_contrast", False))
            failures.append(enriched)
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "summary": {
            "palettes": len(palettes),
            "checks": total_checks,
            "passed": total_checks - len(failures),
            "failures": len(failures),
        },
        "palettes": palettes,
        "failures": failures,
        "passed": not failures,
    }
