"""글자와 배경의 명암비가 읽기 기준(WCAG AA 4.5:1)을 지키는지 style.css 의 색상 값으로 확인한다."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

CSS = (Path(__file__).resolve().parents[1] / "docs" / "style.css").read_text(encoding="utf-8")
TINTS = {"green": (52, 211, 153, 0.18), "amber": (251, 191, 36, 0.20), "red": (248, 113, 113, 0.18), "blue": (79, 140, 255, 0.16)}


def theme(selector: str) -> dict[str, tuple[float, ...]]:
    block = CSS.split(selector + " {", 1)[1].split("}", 1)[0]
    return {k: tuple(int(v[i:i + 2], 16) for i in (0, 2, 4)) for k, v in re.findall(r"--([\w-]+):\s*#([0-9a-fA-F]{6})\b", block)}


def luminance(rgb) -> float:
    r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (v / 255 for v in rgb))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a, b) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def tint(name: str, base):
    *rgb, alpha = TINTS[name]
    return tuple(c * alpha + b * (1 - alpha) for c, b in zip(rgb, base))


class ContrastTest(unittest.TestCase):
    def test_both_themes(self) -> None:
        dark = theme(":root")
        for name, colors in (("밤", dark), ("낮", {**dark, **theme(':root[data-theme="light"]')})):
            pairs = [("--on-bar", colors["on-bar"], bar, colors[bar]) for bar in ("accent", "warn", "fail", "text-dim")]
            pairs.append(("흰 글자", (255, 255, 255), "primary-bg", colors["primary-bg"]))
            for surface in ("surface", "surface-2"):
                pairs += [(text, colors[text], surface, colors[surface]) for text in ("text", "text-dim", "accent", "warn", "primary")]
                pairs += [(text, colors[text], f"{t} 배지", tint(t, colors[surface]))
                          for text, t in (("accent", "green"), ("warn", "amber"), ("fail-text", "red"), ("primary-text", "blue"))]
            for text, fg, where, bg in pairs:
                with self.subTest(theme=name, text=text, on=where):
                    self.assertGreaterEqual(round(ratio(fg, bg), 2), 4.5)


if __name__ == "__main__":
    unittest.main()
