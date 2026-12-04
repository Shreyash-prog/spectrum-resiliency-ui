"""Chart colour palettes for the interactive HTML export.

Each palette gives, for BOTH the light and the dark theme: a categorical list (series, legend, markers), a sequential ramp (heat maps,
table heat) and a diverging ramp, plus status colours (pills, KPI deltas). The rules every palette must keep (tests/test_html_export.py):

  * categorical colours reach 3:1 against the chart surface (light #FFFFFF, dark #1C1C1E) - the WCAG 1.4.11 minimum for graphics
  * neighbouring categories differ by a CIELAB distance of at least MIN_DELTA_E (palettes with `patterns` also draw hatch and marker cues)
  * no violet, purple or magenta hue anywhere (hue 255-335 degrees with any real saturation)
  * the sequential ramp gets steadily darker (light) or lighter (dark), so more always reads as more
  * the status colours carry white text at 4.5:1

The default, "spectrum", is the app's colour contract: blue = current/correct, orange = defect, grey = baseline.
"""
from __future__ import annotations

import colorsys
from typing import Any, Dict, List, Tuple

SURFACE = {"light": "#FFFFFF", "dark": "#1C1C1E"}
MIN_CONTRAST = 3.0
MIN_DELTA_E = 22.0
VIOLET_HUES = (255.0, 335.0)


def _rgb(h: str) -> Tuple[float, float, float]:
    h = h.lstrip("#")
    return int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255


def luminance(h: str) -> float:
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in _rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def lab(h: str) -> Tuple[float, float, float]:
    r, g, b = _rgb(h)
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = lin(r), lin(g), lin(b)
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883
    def f(t: float) -> float:
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def delta_e(a: str, b: str) -> float:
    (l1, a1, b1), (l2, a2, b2) = lab(a), lab(b)
    return ((l1 - l2) ** 2 + (a1 - a2) ** 2 + (b1 - b2) ** 2) ** 0.5


def hue_sat(h: str) -> Tuple[float, float]:
    r, g, b = _rgb(h)
    hh, s, v = colorsys.rgb_to_hsv(r, g, b)
    return hh * 360, s


def is_violet(h: str) -> bool:
    hue, sat = hue_sat(h)
    return sat > 0.10 and VIOLET_HUES[0] <= hue <= VIOLET_HUES[1]


# ----------------------------------------------------------------------------------------------------------------------- palettes
# cat: 12 colours in fixed order. seq: 7 steps, low -> high. div: 7 steps, negative -> neutral -> positive. status: good / warn / bad / info.
PALETTES: List[Dict[str, Any]] = [
    {"id": "spectrum", "name": "Spectrum blue and orange", "note": "The app default: blue is current or correct, orange is a defect, grey is the baseline.", "patterns": False,
     "light": {"cat": ["#0076BC", "#D9620A", "#6B7686", "#1E8E53", "#0E8C9B", "#B07A00", "#8A5A2B", "#C23B3B", "#3F5A8A", "#5A8F00", "#B5543A", "#2F7F86"],
               "seq": ["#EAF3FA", "#C2DDF2", "#8FC0E6", "#5AA2D8", "#0076BC", "#005A9C", "#032A50"],
               "div": ["#B34A06", "#E08A4A", "#F3C9A5", "#F1F1F1", "#B6D6EE", "#4F9AD0", "#0A5C97"]},
     "dark": {"cat": ["#4DA8EA", "#FF9F40", "#A3ACB9", "#46C27C", "#3CC4D4", "#E6B22E", "#C79A6B", "#FF6B6B", "#7F9CD0", "#9BCB3C", "#F08A6A", "#5FC0C8"],
              "seq": ["#16324D", "#1B4B73", "#21669C", "#2F86C6", "#5AA7E3", "#9CCBF0", "#DCEEFB"],
              "div": ["#FF9F40", "#D9894B", "#8B6445", "#3A3A3C", "#3E6A8C", "#4DA8EA", "#A6D4F5"]},
     "status": {"good": "#1B7F4F", "warn": "#9A5200", "bad": "#C0302F", "info": "#2C5896"}},
    {"id": "colorblind", "name": "Colour-blind safe", "note": "Okabe-Ito style hues, darkened so each reaches 3:1; distinguishable with the common kinds of colour blindness.", "patterns": False,
     "light": {"cat": ["#0072B2", "#C65400", "#00826B", "#8C7A00", "#4A9BD1", "#5A6770", "#B2382E", "#2B5F8A", "#B87800", "#006E5C", "#7A5A2E", "#3D7F9E"],
               "seq": ["#EDF4F9", "#C7DDEC", "#98C2DD", "#5FA0C9", "#0072B2", "#065A8D", "#0B3A5E"],
               "div": ["#B34700", "#DB8B4E", "#F2CFAE", "#F1F1F1", "#B5D5EA", "#4F9CCB", "#0A6199"]},
     "dark": {"cat": ["#56B4E9", "#FF9E4A", "#2BC9A1", "#E8D23A", "#7FC3EE", "#B9C2CB", "#FF7A6E", "#6FA6D6", "#F2B03A", "#5FD6BA", "#C9A46A", "#82BBD6"],
              "seq": ["#14344A", "#194F73", "#1F6C9C", "#3190CB", "#5BB0E8", "#9AD0F2", "#DBEEFB"],
              "div": ["#FF9E4A", "#D98A50", "#8C6548", "#3A3A3C", "#3F6C8E", "#56B4E9", "#A8D8F5"]},
     "status": {"good": "#00796B", "warn": "#8F5200", "bad": "#B8312A", "info": "#1F5E92"}},
    {"id": "tealamber", "name": "Teal and amber", "note": "Cool teal against warm amber; calm for long reports.", "patterns": False,
     "light": {"cat": ["#0B7F86", "#B8700A", "#5E6E78", "#2F8F5B", "#2E6F9E", "#A8541C", "#6B8E23", "#B83A3A", "#3F7F7A", "#8A6A12", "#4C6A8A", "#9C4A3C"],
               "seq": ["#E6F4F4", "#BEE3E3", "#8DCACC", "#56AEB3", "#0B7F86", "#07626A", "#0A3F47"],
               "div": ["#A8540A", "#D99A4C", "#F1D3A6", "#F1F1F1", "#B5DCDD", "#4FA9AE", "#0B6E75"]},
     "dark": {"cat": ["#3DC1C9", "#F0A83A", "#A9B7C0", "#52C98A", "#6FA8D8", "#E8864A", "#A6CC52", "#FF7A7A", "#6FC9C0", "#D9B24A", "#8FAED0", "#E08F7C"],
              "seq": ["#12383B", "#175458", "#1D7177", "#2A9199", "#52B9C0", "#97D8DC", "#DAF1F2"],
              "div": ["#F0A83A", "#C98F45", "#86663F", "#3A3A3C", "#3D6E72", "#3DC1C9", "#A2E0E4"]},
     "status": {"good": "#1F7A4D", "warn": "#9A5A00", "bad": "#C0302F", "info": "#1F6A8A"}},
    {"id": "ocean", "name": "Ocean", "note": "Blues and sea greens with a coral accent.", "patterns": False,
     "light": {"cat": ["#12629B", "#D4583C", "#2A8C8C", "#5B7A99", "#1E7A52", "#B07E1A", "#3B8FC4", "#7A6A58", "#B23A48", "#4F8A9E", "#8A9A3A", "#2F4F7A"],
               "seq": ["#E8F1F8", "#C4DBEC", "#97BEDB", "#5F9CC7", "#12629B", "#0C4C7A", "#08304F"],
               "div": ["#B8452B", "#E08B72", "#F3CDBF", "#F1F1F1", "#B9D6E8", "#55A0CC", "#0E5E96"]},
     "dark": {"cat": ["#52AEEA", "#FF8467", "#4FCACA", "#9DB8D2", "#4CC58B", "#E8B64A", "#80C0EE", "#C7B39A", "#FF6F82", "#7FC4D6", "#C2D060", "#7FA2D6"],
              "seq": ["#142F47", "#1A4A70", "#216799", "#3489C6", "#5FADE6", "#9FCFF3", "#DCEEFB"],
              "div": ["#FF8467", "#D9765C", "#8D5E4F", "#3A3A3C", "#3F6A8C", "#52AEEA", "#A6D4F5"]},
     "status": {"good": "#1B7F52", "warn": "#9A5800", "bad": "#BE3040", "info": "#245E94"}},
    {"id": "forest", "name": "Forest", "note": "Greens and earth tones with a clay accent.", "patterns": False,
     "light": {"cat": ["#2E7D4F", "#C25B2A", "#6B7A5E", "#8A6A1E", "#2F6F8A", "#A33D3D", "#5E8C2F", "#7A5A3A", "#3E8E86", "#B98A1E", "#52688A", "#8C4A2E"],
               "seq": ["#EAF3EC", "#C5E0CB", "#96C7A3", "#5FA874", "#2E7D4F", "#1F5E3A", "#133C25"],
               "div": ["#B04F1F", "#DB8E62", "#F2CFB8", "#F1F1F1", "#BADBC4", "#58AB75", "#206B40"]},
     "dark": {"cat": ["#5CCB88", "#F08A52", "#A8B79A", "#E0B04A", "#6FB2D0", "#FF7A7A", "#9CD05A", "#C9A47E", "#5FCFC4", "#E8C25A", "#8FA6CE", "#E09A7A"],
              "seq": ["#14301F", "#1B4A2E", "#236843", "#2F8C5A", "#58B27F", "#9BD3B1", "#DBF1E3"],
              "div": ["#F08A52", "#C97A52", "#86624A", "#3A3A3C", "#3E7050", "#5CCB88", "#A5E0BE"]},
     "status": {"good": "#25744A", "warn": "#9A5A00", "bad": "#B8362B", "info": "#28648A"}},
    {"id": "sunset", "name": "Sunset (warm)", "note": "Reds, oranges and golds with a deep blue for contrast. No purples.", "patterns": False,
     "light": {"cat": ["#C2412D", "#C27A00", "#1F5F8B", "#8C5A2B", "#B8302F", "#6B7686", "#2E8B6E", "#A8631E", "#3E7FAE", "#7A3E2E", "#9A7C00", "#4F6F8A"],
               "seq": ["#FDF1E3", "#F8D9B3", "#F1B77F", "#E48D4B", "#C2542B", "#8E3A1C", "#5A230F"],
               "div": ["#A8321F", "#DB7F63", "#F2CBBE", "#F1F1F1", "#B7D2E8", "#4F8FC0", "#1B5A89"]},
     "dark": {"cat": ["#FF7A62", "#F2B33A", "#5FA8DC", "#D2A074", "#FF6B6B", "#A9B3BF", "#4FCBA3", "#E8964A", "#7FB6E2", "#C9826A", "#E0C45A", "#8FAAC8"],
              "seq": ["#3B1F14", "#5E2E1A", "#86421F", "#B35A2A", "#E0824A", "#F5B488", "#FCE3CF"],
              "div": ["#FF7A62", "#CF7060", "#8A5A50", "#3A3A3C", "#3E6A8C", "#5FA8DC", "#A8D4F2"]},
     "status": {"good": "#1E7A52", "warn": "#9A5200", "bad": "#B8302A", "info": "#235F90"}},
    {"id": "slaterust", "name": "Slate and rust", "note": "Neutral slate with rust and steel accents; quiet and formal.", "patterns": False,
     "light": {"cat": ["#43607C", "#B5532A", "#7A8794", "#2F7F6A", "#9A6A1E", "#2E5F8A", "#A33D3D", "#5E7A4A", "#6B5B4A", "#3E8A9A", "#8A8A2E", "#5A6A7A"],
               "seq": ["#EDF0F3", "#CDD5DD", "#A4B2C0", "#7589A0", "#43607C", "#2F465E", "#1D2D3F"],
               "div": ["#A64A22", "#D98E68", "#F0CFBA", "#F1F1F1", "#C3CFDB", "#7490AB", "#3D5B78"]},
     "dark": {"cat": ["#8FB0D0", "#F0925F", "#A9B4BF", "#52C4A8", "#E0B25A", "#6FA8DC", "#FF7A7A", "#9CC27F", "#C9AE92", "#6FC4D4", "#CDCD52", "#9FB0C2"],
              "seq": ["#202B37", "#2E4054", "#41596F", "#5C7B97", "#86A5C0", "#B8CEE0", "#E4EDF5"],
              "div": ["#F0925F", "#C97E55", "#86614A", "#3A3A3C", "#47607A", "#8FB0D0", "#BCD2E6"]},
     "status": {"good": "#2A7A5E", "warn": "#955300", "bad": "#B33A2C", "info": "#2F5B84"}},
    {"id": "contrast", "name": "High contrast", "note": "Strong, saturated colours at 4.5:1 or better; best for projectors and low vision.", "patterns": False,
     "light": {"cat": ["#0050A0", "#B84000", "#006B3C", "#5C5C5C", "#8A5A00", "#B00020", "#006A7A", "#3A4F9A", "#7A3E00", "#2E6B00", "#004F5F", "#8C2F00"],
               "seq": ["#E6EEF7", "#B8CFE8", "#7FA8D4", "#3F7DBB", "#0050A0", "#003B78", "#00244A"],
               "div": ["#9C3500", "#D9772F", "#F2C79F", "#F1F1F1", "#B1CDE8", "#3F7DBB", "#003F85"]},
     "dark": {"cat": ["#5AB0FF", "#FFA04D", "#4DDB94", "#CFCFCF", "#FFCC4D", "#FF7A8C", "#4DD3E6", "#8FA6FF", "#E8A870", "#9CE05A", "#6FD0E0", "#FF9A70"],
              "seq": ["#102A44", "#143F6A", "#1A5894", "#2477C4", "#4C9CEB", "#9CCBFA", "#E3F1FF"],
              "div": ["#FFA04D", "#D98B52", "#8E6444", "#3A3A3C", "#3A6890", "#5AB0FF", "#B0D8FF"]},
     "status": {"good": "#006B3C", "warn": "#8A4B00", "bad": "#B00020", "info": "#0050A0"}},
    {"id": "greyscale", "name": "Greyscale for print", "note": "Greys only, with hatch patterns and different marker shapes so nothing depends on colour. Used when printing.", "patterns": True,
     "light": {"cat": ["#2A333D", "#858E98", "#444E58", "#7A838D", "#2F3A45", "#838C96", "#505A64", "#767F89", "#38424C", "#7F8892", "#4A545E", "#707983"],
               "seq": ["#F2F3F5", "#D9DCE0", "#B9BEC5", "#8F96A0", "#646C77", "#444B55", "#272D35"],
               "div": ["#3B424B", "#80878F", "#C3C7CC", "#F1F1F1", "#C3C7CC", "#80878F", "#3B424B"]},
     "dark": {"cat": ["#E4E8EC", "#7E8791", "#C0C6CC", "#737C86", "#A6ADB5", "#6E7781", "#D2D7DC", "#7A838D", "#B2B8BF", "#79828C", "#CBD0D6", "#9199A3"],
              "seq": ["#2B3036", "#3C434B", "#535B65", "#737C87", "#9AA2AC", "#C5CAD1", "#EBEEF1"],
              "div": ["#E4E8EC", "#A6ADB5", "#6A737D", "#3A3A3C", "#6A737D", "#A6ADB5", "#E4E8EC"]},
     "status": {"good": "#3F4A55", "warn": "#59626C", "bad": "#272D35", "info": "#4B5560"}},
]

DEFAULT = "spectrum"


def by_id(pid: str) -> Dict[str, Any]:
    for p in PALETTES:
        if p["id"] == pid:
            return p
    return PALETTES[0]


def check(p: Dict[str, Any]) -> List[str]:
    """Every rule broken by one palette, as readable sentences (empty = fine). The test file fails on any."""
    bad: List[str] = []
    for theme in ("light", "dark"):
        t, bg = p[theme], SURFACE[theme]
        cat = t["cat"]
        if len(cat) < 10:
            bad.append(f"{p['id']}/{theme}: only {len(cat)} categorical colours")
        for i, c in enumerate(cat):
            if contrast(c, bg) < MIN_CONTRAST:
                bad.append(f"{p['id']}/{theme}: cat[{i}] {c} is {contrast(c, bg):.2f}:1 on {bg}")
        for i in range(len(cat) - 1):
            floor = 12.0 if p.get("patterns") else MIN_DELTA_E       # greyscale also has hatch and marker cues
            if delta_e(cat[i], cat[i + 1]) < floor:
                bad.append(f"{p['id']}/{theme}: cat[{i}] {cat[i]} and cat[{i + 1}] {cat[i + 1]} differ by only {delta_e(cat[i], cat[i + 1]):.1f}")
        for ramp in ("cat", "seq", "div"):
            for c in t[ramp]:
                if is_violet(c):
                    bad.append(f"{p['id']}/{theme}: {ramp} colour {c} is violet or purple")
        seq = [lab(c)[0] for c in t["seq"]]
        mono = all(seq[i] > seq[i + 1] for i in range(len(seq) - 1)) if theme == "light" else all(seq[i] < seq[i + 1] for i in range(len(seq) - 1))
        if not mono or abs(seq[0] - seq[-1]) < 45:
            bad.append(f"{p['id']}/{theme}: the sequential ramp is not steady enough ({[round(x) for x in seq]})")
    for k, c in p["status"].items():
        if contrast(c, "#FFFFFF") < 4.5:
            bad.append(f"{p['id']}: status {k} {c} carries white text at only {contrast(c, '#FFFFFF'):.2f}:1")
        if is_violet(c):
            bad.append(f"{p['id']}: status {k} {c} is violet")
    return bad
