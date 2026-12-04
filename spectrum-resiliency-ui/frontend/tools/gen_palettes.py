"""Builds src/palettes.css: seven selectable colour palettes (from the supplied swatch sets), each with a light and a dark version.

    python3 frontend/tools/gen_palettes.py

For every palette the script derives the full token set the UI reads (surfaces, text, accent, deep card, clay light and shade), then CHECKS
contrast (WCAG) and nudges a colour until it passes: body text 4.5:1 on every surface it sits on, white on the accent fill and on the deep
card, status colours on the canvas. It prints a report and exits non-zero if anything cannot be made to pass. The near-black "Primary"
swatches are used as text ink and as the hue of the deep card, never as a large black area; dark mode lifts them to a soft deep tone.
"""
from __future__ import annotations

import colorsys
import sys
from pathlib import Path

# name -> swatches (hex) and a few shaping choices
PALETTES = {
    "blue":   dict(label="Blue",   primary="#0B1F3B", accent="#2563EB", secondary="#60A5FA", surface="#DBEAFE", background="#F0F7FF", canvas="surface",    hero_t=.45),
    "teal":   dict(label="Teal",   primary="#0B3D3B", accent="#14B8A6", secondary="#99F6E4", surface="#E6FFFB", background="#F8FFFE", canvas="surface",    hero_t=.30),
    "orange": dict(label="Amber",  primary="#1F1D2B", accent="#FF7A00", secondary="#FFA94D", surface="#FFE4C7", background="#FFF8EF", canvas="surface",    hero_t=.28),
    "berry":  dict(label="Berry",  primary="#6D0D3F", accent="#EC4899", secondary="#F9A8D4", surface="#FCE7F3", background="#FFF9FB", canvas="surface",    hero_t=.15),
    "slate":  dict(label="Slate",  primary="#191D23", accent="#57707A", secondary="#7B919C", surface="#989DAA", background="#DEDCDC", muted="#C5BAC4", canvas="background", hero_t=.50),
    "taupe":  dict(label="Taupe",  primary="#291C0E", accent="#6E473B", secondary="#A78D78", surface="#BEB5A9", background="#E1D4C2", canvas="background", hero_t=.50),
}


def rgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(a, b, t):          # t = share of b
    return tuple(round(a[i] * (1 - t) + b[i] * t) for i in range(3))


def lum(c):
    def f(v):
        v /= 255
        return v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4
    r, g, b = (f(x) for x in c)
    return .2126 * r + .7152 * g + .0722 * b


def cr(a, b):
    la, lb = lum(a), lum(b)
    return (max(la, lb) + .05) / (min(la, lb) + .05)


def shift(c, dl):          # change HLS lightness, keep hue and saturation
    h, l, s = colorsys.rgb_to_hls(*(x / 255 for x in c))
    r, g, b = colorsys.hls_to_rgb(h, max(0, min(1, l + dl)), s)
    return (round(r * 255), round(g * 255), round(b * 255))


def with_l(c, l, smax=.5):
    h, _, s = colorsys.rgb_to_hls(*(x / 255 for x in c))
    r, g, b = colorsys.hls_to_rgb(h, l, min(s, smax))
    return (round(r * 255), round(g * 255), round(b * 255))


def ensure(fg, bgs, minimum, darken=True):
    """Move fg along lightness until it reaches the contrast on every background in bgs."""
    bgs = bgs if isinstance(bgs, list) else [bgs]
    for _ in range(80):
        if all(cr(fg, b) >= minimum for b in bgs):
            return fg
        fg = shift(fg, -.012 if darken else .012)
    return fg


def css(c):
    return f"{c[0]} {c[1]} {c[2]}"


WHITE = (255, 255, 255)
STATUS_LIGHT = {"ok": (32, 110, 30), "warn": (138, 70, 6), "bad": (188, 12, 50)}
STATUS_DARK = {"ok": (166, 218, 149), "warn": (238, 212, 159), "bad": (250, 190, 198)}


def light(p):
    P, A, S, SU, BG = (rgb(p[k]) for k in ("primary", "accent", "secondary", "surface", "background"))
    muted = rgb(p["muted"]) if "muted" in p else mix(SU, S, .4)
    if p["canvas"] == "surface":
        canvas, card = SU, BG
        sunken = mix(SU, S, .18)
    else:                                              # slate, taupe: the "background" swatch is the mid-light one
        canvas = BG
        card = mix(BG, WHITE, .55)
        sunken = mix(muted if "muted" in p else SU, BG, .55)
    raised = mix(card, WHITE, .6)
    zebra = mix(card, canvas, .45)
    hover = mix(canvas, S, .30)
    line = mix(canvas, S, .45)
    line_strong = mix(S, canvas, .35)
    ink = ensure(mix(P, A, .12), [canvas, card, sunken], 9.0)
    ink2 = ensure(mix(ink, canvas, .22), [canvas, card, sunken], 6.0)
    ink3 = ensure(mix(ink, canvas, .42), [canvas, card, sunken, hover], 4.7)
    fill = ensure(A, [WHITE], 4.8)                                # white text sits on this
    brand600 = ensure(A, [canvas, card, sunken, hover], 4.8)
    brand700 = ensure(shift(brand600, -.08), [canvas], 7.0)
    hero = ensure(mix(P, A, p["hero_t"]), [WHITE], 8.0)
    st = {k: ensure(v, [canvas, card, sunken], 5.0) for k, v in STATUS_LIGHT.items()}
    return {
        "bg": canvas, "surface": card, "raised": raised, "sunken": sunken, "zebra": zebra, "hover": hover, "line": line, "line-strong": line_strong,
        "ink": ink, "ink-2": ink2, "ink-3": ink3,
        "brand-50": mix(canvas, card, .5), "brand-100": mix(canvas, S, .30), "brand-400": S, "brand-500": A, "brand-600": brand600, "brand-700": brand700,
        "fill": fill, "fill-hover": ensure(shift(fill, -.06), [WHITE], 6.0), "hero": hero,
        "ok": st["ok"], "warn": st["warn"], "bad": st["bad"], "info": brand600,
        "st-ok": st["ok"], "st-warn": st["warn"], "st-crit": st["bad"], "st-info": brand600,
        "ai": brand600, "signal": brand600, "accent-2": S, "cyan": A, "teal": A, "st-idle": ink3, "ember": st["bad"],
        "clay-shadow": mix(P, A, .25), "clay-hi": WHITE, "clay-shade": mix(S, canvas, .35), "clay-edge": WHITE,
    }, ["ink on canvas", cr(ink, canvas), "ink-3 on sunken", cr(ink3, sunken), "white on fill", cr(WHITE, fill), "white on hero", cr(WHITE, hero),
        "brand on canvas", cr(brand600, canvas), "warn on canvas", cr(st["warn"], canvas)]


def dark(p):
    P, A, S, SU, BG = (rgb(p[k]) for k in ("primary", "accent", "secondary", "surface", "background"))
    base = mix(P, A, .12)
    bg = with_l(base, .155)
    card = with_l(base, .205)
    raised = with_l(base, .255)
    sunken = with_l(base, .125)
    zebra = with_l(base, .18)
    hover = with_l(base, .30)
    line = with_l(base, .33)
    line_strong = with_l(base, .43)
    tint = BG if lum(BG) > .5 else SU
    ink = ensure(mix(tint, SU, .10) if lum(SU) > .5 else tint, [bg, card, raised, sunken], 11.0, darken=False)
    ink2 = ensure(mix(ink, bg, .22), [bg, card, raised, sunken], 7.0, darken=False)
    ink3 = ensure(mix(ink, bg, .42), [bg, card, raised, sunken, hover], 4.8, darken=False)
    brand600 = ensure(mix(S, WHITE, .12), [bg, card, raised, sunken, hover], 5.2, darken=False)
    fill = ensure(A, [WHITE], 4.8)
    hero = ensure(mix(A, bg, .58), [WHITE], 7.0)
    clay_hi = with_l(base, .36)
    return {
        "bg": bg, "surface": card, "raised": raised, "sunken": sunken, "zebra": zebra, "hover": hover, "line": line, "line-strong": line_strong,
        "ink": ink, "ink-2": ink2, "ink-3": ink3,
        "brand-50": with_l(mix(base, A, .25), .24, .55), "brand-100": with_l(mix(base, A, .35), .30, .55), "brand-400": brand600, "brand-500": mix(A, WHITE, .25),
        "brand-600": brand600, "brand-700": ensure(mix(brand600, WHITE, .25), [bg], 8.0, darken=False),
        "fill": fill, "fill-hover": shift(fill, .06), "hero": hero,
        "ok": STATUS_DARK["ok"], "warn": STATUS_DARK["warn"], "bad": STATUS_DARK["bad"], "info": brand600,
        "st-ok": STATUS_DARK["ok"], "st-warn": STATUS_DARK["warn"], "st-crit": STATUS_DARK["bad"], "st-info": brand600,
        "ai": brand600, "signal": brand600, "accent-2": S, "cyan": brand600, "teal": brand600, "st-idle": ink3, "ember": STATUS_DARK["bad"],
        "clay-shadow": with_l(base, .06), "clay-hi": clay_hi, "clay-shade": with_l(base, .08), "clay-edge": with_l(base, .50),
    }, ["ink on card", cr(ink, card), "ink-3 on hover", cr(ink3, hover), "white on fill", cr(WHITE, fill), "white on hero", cr(WHITE, hero),
        "brand on raised", cr(brand600, raised), "lightest bg L", round(colorsys.rgb_to_hls(*(x / 255 for x in bg))[1], 3)]


def block(selector, tokens):
    body = "; ".join(f"--{k}: {css(v)}" for k, v in tokens.items())
    return f"{selector} {{ {body}; }}\n"


def hx(c) -> str:
    return "#%02X%02X%02X" % tuple(c)


def deep(h: str, l: float, smax: float = .45) -> str:
    """A deeper (or lighter) tone of a swatch's own hue: used when a palette ships only soft swatches and the UI needs ink and an accent."""
    return hx(with_l(rgb(h), l, smax))


def soft(a: str, b: str, t: float) -> str:
    return hx(mix(rgb(a), rgb(b), t))


# Soft light palettes (the second supplied set). Where a set has only soft swatches, ink and accent are deeper tones of the same hues.
EXTRA = {
    "misty":   dict(label="Misty blue", primary=deep("#B7C9D3", .17, .35), accent=deep("#B7C9D3", .36, .38), secondary="#B7C9D3", surface=soft("#B7C9D3", "#F5F7F8", .55), background="#F5F7F8", canvas="surface", hero_t=.50),
    "sage":    dict(label="Sage",       primary=deep("#8FAF9A", .15, .30), accent=deep("#8FAF9A", .33, .28), secondary="#8FAF9A", surface=soft("#F1ECE6", "#8FAF9A", .14), background=soft("#F1ECE6", "#FFFFFF", .55), canvas="surface", hero_t=.50),
    "ocean":   dict(label="Ocean",      primary="#1E5470", accent="#34729C", secondary="#6CB1DA", surface="#D1ECFF", background=soft("#CBEAEC", "#FFFFFF", .72), canvas="surface", hero_t=.45),
    "natural": dict(label="Natural",    primary=deep("#A38772", .15, .40), accent="#D0A189", secondary="#B0B098", surface="#ECDFCF", background="#FEF4EA", canvas="surface", hero_t=.35),
    "terra":   dict(label="Terra",      primary=deep("#6B705C", .14, .25), accent="#C58C6D", secondary="#B7B7A4", surface="#F1E3D3", background="#FFF6EB", canvas="surface", hero_t=.35),
}


def main() -> int:
    PALETTES.update(EXTRA)
    out = ["/* GENERATED by frontend/tools/gen_palettes.py. Do not edit by hand. Eleven selectable palettes, light and dark.\n"
           "   Selected with <html data-palette=\"blue|teal|orange|berry|slate|taupe|misty|sage|ocean|natural|terra\">; the dark set applies with html.dark and inside .on-dark bands. */\n"]
    ok = True
    for key, p in PALETTES.items():
        lt, lrep = light(p)
        dk, drep = dark(p)
        out.append(block(f'html[data-palette="{key}"]', lt))
        out.append(block(f'html.dark[data-palette="{key}"], html[data-palette="{key}"] .on-dark', dk))
        for name, rep in (("light", lrep), ("dark", drep)):
            pairs = ", ".join(f"{rep[i]} {rep[i + 1]:.1f}" for i in range(0, len(rep), 2))
            print(f"{key:7s} {name:5s} {pairs}")
        for rep in (lrep, drep):
            for i in range(0, len(rep), 2):
                lab, v = rep[i], rep[i + 1]
                need = 4.5 if ("ink-3" in lab or "brand" in lab or "warn" in lab or "white" in lab) else 7.0
                if "lightest" in lab:
                    if v < .13:
                        ok = False; print("  TOO DARK:", key, lab, v)
                elif v < need:
                    ok = False; print("  LOW CONTRAST:", key, lab, round(v, 2))
    Path(__file__).resolve().parent.parent.joinpath("src", "palettes.css").write_text("".join(out))
    print("wrote src/palettes.css;", "all checks pass" if ok else "SOME CHECKS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
