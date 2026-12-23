"""Step 8 — render the 1080x1920 vertical MP4.

Per segment:
  * a CC photo fills the frame (cover-crop) with a slow Ken Burns zoom
  * an RGBA overlay adds a dark scrim + running headline + coloured kicker chip
    + the caption (or the fact-check rows) + a source footer
  * the segment's narration wav sets the clip length

Then the clips are concatenated and the BGM bed is mixed under.
Falls back to a dark gradient card when a segment has no image.
No moviepy: Pillow + system ffmpeg only.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path
from typing import Any

from PIL import (
    Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps,
)

from .config import CONFIG_DIR, Settings, settings
from . import music
from .logging_setup import get_logger
from .textutil import clean_text
from .tts import Narration, synthesize_segments

log = get_logger("video")


def _style() -> dict:
    """Central design system (config/video_style.json). Cached; falls back to {}
    so a missing / broken file never breaks a render — callers use .get(...)."""
    if not hasattr(_style, "_c"):
        try:
            _style._c = json.loads((CONFIG_DIR / "video_style.json").read_text("utf-8"))
        except Exception as exc:  # pragma: no cover
            log.warning("video_style.json not loaded (%s) — using built-in defaults", exc)
            _style._c = {}
    return _style._c

# One neutral accent for every card — NO party colours (see NEUTRALITY.md).
# Same news-caption yellow as the thumbnail / persistent title.
_ACCENT = (245, 202, 66)
ROLE_ACCENT = {k: _ACCENT for k in
              ("hook", "summary", "what", "reaction", "factcheck", "outro")}
FG = (245, 246, 248)
SUBTLE = (200, 208, 220)
BG_TOP = (17, 24, 39)
BG_BOTTOM = (2, 6, 23)
# fact-check pill colours = a neutral legend (사실 / 주장 / 해석 / 확인),
# muted so nothing reads as an alarm or a party colour.
TONE_COL = {
    "ok": (46, 160, 90), "claim": (206, 158, 40),
    "warn": (120, 130, 148), "info": (74, 120, 176),
}


class FFmpegMissing(RuntimeError):
    pass


@dataclass
class RenderResult:
    video_path: Path
    duration_s: float
    n_segments: int
    timeline: Any = None            # timeline.Timeline — sync source of truth


def _ffmpeg(cfg: Settings) -> str:
    exe = cfg.ffmpeg_path or "ffmpeg"
    if shutil.which(exe) or Path(exe).exists():
        return exe
    raise FFmpegMissing(
        "ffmpeg not found. Set FFMPEG_PATH in .env or install it "
        "(winget install --id Gyan.FFmpeg -e)."
    )


def _run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"ffmpeg failed ({proc.returncode}):\n{' '.join(map(str, cmd))}\n{proc.stderr[-1600:]}"
        )


def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size=size)
    except Exception:
        return ImageFont.load_default()


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    out: list[str] = []
    for para in (text or "").split("\n"):
        words = para.split(" ")
        cur = ""
        for word in words:
            trial = (cur + " " + word).strip()
            if not cur or draw.textlength(trial, font=font) <= max_w:
                if not cur and draw.textlength(trial, font=font) > max_w:
                    acc = ""
                    for ch in word:
                        if draw.textlength(acc + ch, font=font) <= max_w:
                            acc += ch
                        else:
                            out.append(acc)
                            acc = ch
                    cur = acc
                else:
                    cur = trial
            else:
                out.append(cur)
                cur = word
        out.append(cur)
    return [ln for ln in out if ln != ""] or [""]


def _gradient_bg(w: int, h: int) -> Image.Image:
    top = Image.new("RGB", (w, h), BG_TOP)
    bot = Image.new("RGB", (w, h), BG_BOTTOM)
    mask = Image.new("L", (w, h))
    px = mask.load()
    for y in range(h):
        v = int(255 * (y / max(1, h - 1)))
        for x in range(w):
            px[x, y] = v
    return Image.composite(bot, top, mask)


def _round_rect(draw: ImageDraw.ImageDraw, box, radius, fill) -> None:
    draw.rounded_rectangle(box, radius=radius, fill=fill)


def _smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def _scrim(w: int, h: int) -> Image.Image:
    """Smooth, monotonic dark gradient: clear across the top third, easing to a
    near-opaque band over the bottom ~35% where the caption sits. Built as a
    1px-wide alpha ramp then stretched, so it is fast and free of banding."""
    col = Image.new("L", (1, h), 0)
    for y in range(h):
        f = y / (h - 1)
        if f < 0.28:
            a = int(90 * _smoothstep(f / 0.28))          # faint top wash
        elif f < 0.62:
            a = int(90 + 60 * _smoothstep((f - 0.28) / 0.34))
        else:
            a = int(150 + 95 * _smoothstep((f - 0.62) / 0.30))
        col.putpixel((0, y), a)
    alpha = col.resize((w, h))
    layer = Image.new("RGBA", (w, h), (6, 9, 18, 255))
    layer.putalpha(alpha)
    return layer


TITLE_YELLOW = (255, 226, 61)
STROKE_DARK = (8, 10, 16)


def _text_stroke(draw, xy, text, font, fill, stroke_w, stroke_fill, anchor=None):
    draw.text(xy, text, font=font, fill=fill, stroke_width=stroke_w,
              stroke_fill=stroke_fill, anchor=anchor)


# the "impact" bits of a caption — a figure or a decisive word — are drawn
# bigger + in red so the eye lands on them (high-view shorts caption style).
# NEVER a party / person name — that would read as partisan colour-coding.
IMPACT_RED = (243, 61, 61)
_IMPACT_TOKEN = re.compile(
    r"^[\"'“‘(\[]?"
    r"(?:\d[\d,.]*\s?%|\d[\d,.]*\s?(?:퍼센트|명|석|표|위|건|년|개월|억원|억|조원|조|만명|배|호|차)"
    r"|과반|절반|첫|최초|사상처음|최대|최다|만장일치|전원|무산|부결|가결|통과|불발|철회|급증|급감|역대)"
    r"[\"'”’)\]]?[,.!?]?$"
)


def _draw_caption_line(draw, cx: int, baseline: int, line: str,
                       f_body, f_hot, stroke_w: int) -> None:
    """One centred caption line; number / decisive-word tokens in bigger red."""
    toks = [t for t in line.split(" ") if t]
    if not toks:
        return
    sp = draw.textlength(" ", font=f_body)
    fonts = [f_hot if _IMPACT_TOKEN.match(t) else f_body for t in toks]
    widths = [draw.textlength(t, font=f) for t, f in zip(toks, fonts)]
    x = cx - (sum(widths) + sp * (len(toks) - 1)) / 2
    for t, f, tw in zip(toks, fonts, widths):
        hot = f is f_hot
        _text_stroke(draw, (x, baseline), t, f,
                     (*IMPACT_RED, 255) if hot else (*FG, 255),
                     stroke_w, (*STROKE_DARK, 245), anchor="ls")
        x += tw + sp


def _overlay_png(
    seg: dict[str, Any], idx: int, total: int, script: dict[str, Any], out_png: Path, cfg: Settings
) -> None:
    w, h = cfg.video_width, cfg.video_height
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    img.alpha_composite(_scrim(w, h))
    draw = ImageDraw.Draw(img)

    role = seg.get("role", "what")
    accent = ROLE_ACCENT.get(role, ROLE_ACCENT["what"])
    margin = int(w * 0.06)
    max_w = w - 2 * margin

    f_foot = _font(cfg.font_path, 30)
    f_rtag = _font(cfg.font_label or cfg.font_bold_path, 36)
    f_row = _font(cfg.font_body or cfg.font_path, 44)

    st = _style()
    st_title = st.get("title", {})
    st_top = st.get("topbar", {})
    st_prog = st.get("progress", {})

    # ---- progress indicator along the very top ----------------------------
    gap = int(st_prog.get("gap", 7))
    py, ph = int(st_prog.get("y", 14)), int(st_prog.get("height", 6))
    on_c = tuple(st_prog.get("on_rgba", (*accent, 255)))
    off_c = tuple(st_prog.get("off_rgba", (255, 255, 255, 70)))
    tick_w = max(6.0, (w - 2 * margin - (total - 1) * gap) / max(1, total))
    for i in range(total):
        x0 = margin + i * (tick_w + gap)
        _round_rect(draw, [x0, py, x0 + tick_w, py + ph], 3, on_c if i <= idx else off_c)

    hook_phase = role in st_title.get("hook_phase_roles", ["hook"])
    ty = int(h * st.get("title_safe_top_pct", 0.16)) + 40

    if hook_phase:
        # ---- 0-3s: the HOOK title, big, on a plate. Only here — not every frame.
        title_lines = [t for t in (script.get("title") or [script.get("headline", "")])[:2] if t]
        tsize = int(st_title.get("size", 88))
        f_t = _font(cfg.font_title or cfg.font_bold_path, tsize)
        while f_t.size > int(st_title.get("min_size", 54)) and any(
                draw.textlength(t, font=f_t) > max_w for t in title_lines):
            f_t = _font(cfg.font_title or cfg.font_bold_path, f_t.size - 4)
        line_h = int(f_t.size * st_title.get("line_height", 1.16))
        tblock = line_h * len(title_lines)
        _round_rect(draw, [0, ty - 26, w, ty + tblock + 22], 0,
                    tuple(st_title.get("plate_rgba", (6, 8, 14, 224))))
        yy = ty
        for t in title_lines:
            _text_stroke(draw, (margin, yy), t, f_t,
                         (*tuple(st_title.get("color", TITLE_YELLOW))[:3], 255), 4, (*STROKE_DARK, 255))
            yy += line_h
    else:
        # ---- after the hook: a compact numbered SECTION label, top-left.
        num = seg.get("num")
        section = st_top.get("section_names", {}).get(role, "") or seg.get("kicker", "")
        label = (f"{int(num):02d}  {section}".strip() if num else section).strip()
        if label:
            fc = _font(cfg.font_label or cfg.font_bold_path, int(st_top.get("size", 40)))
            ly = ty
            cw = draw.textlength(label, font=fc)
            _round_rect(draw, [margin - 12, ly - 8, margin + cw + 22, ly + fc.size + 14], 10,
                        tuple(st_top.get("chip_rgba", (*accent, 235))))
            draw.text((margin + 5, ly + 2), label, font=fc,
                      fill=tuple(st_top.get("chip_ink", (12, 14, 20, 255))))

    # ---- 3) BODY / CAPTION ------------------------------------------------
    # the 사실/주장/전망 table is now the CLOSING recap only (`table_scene`,
    # set by scene.plan() on the last factcheck piece) — every other
    # factcheck scene shows the normal flowing FULL-SCRIPT SUBTITLE below,
    # same as every other role, so the caption never goes silent while the
    # narration keeps talking.
    if role == "factcheck" and seg.get("rows") and seg.get("table_scene"):
        rows = seg["rows"][:4]
        y = int(h * 0.42)
        for r in rows:
            tcol = TONE_COL.get(r.get("tone", "info"), TONE_COL["info"])
            _round_rect(draw, [margin, y, margin + 100, y + 54], 12, (*tcol, 255))
            draw.text((margin + 16, y + 7), r.get("tag", ""), font=f_rtag, fill=(10, 12, 20, 255))
            tx = margin + 122
            wrapped = _wrap(draw, r.get("text", ""), f_row, max_w - 122)[:2]
            for k, ln in enumerate(wrapped):
                _text_stroke(draw, (tx, y + 2 + k * 52), ln, f_row, (*FG, 255), 3, (*STROKE_DARK, 220))
            y += 70 + 52 * len(wrapped)
    else:
        # FULL-SCRIPT SUBTITLE, framed by the LAYOUT ENGINE (one of six layouts
        # by scene_type; the text is drawn the same in all of them).
        from .layout import render_caption
        render_caption(draw, seg, cfg, w, h, accent)

    # ---- 4) FOOTER ------------------------------------------------------
    srcs = [s["name"] for s in script.get("sources", [])[:3]]
    src_txt = ", ".join(srcs) + (" 외" if len(script.get("sources", [])) > 3 else "")
    fy = h - 130
    draw.line([(margin, fy - 16), (w - margin, fy - 16)], fill=(255, 255, 255, 45), width=2)
    draw.text((margin, fy), f"출처: {src_txt}", font=f_foot, fill=(*SUBTLE, 235))
    note = {
        "what": "· 단일 출처 — 확인 필요" if not seg.get("multi_source", True) else "",
        "reaction": "· 보도 인용", "factcheck": "· 해석·전망은 사실과 구분",
        "hook": "· 자동 생성 · 사실확인 필수",
    }.get(role, "")
    if note:
        draw.text((margin, fy + 36), note, font=f_foot,
                  fill=(248, 113, 113, 240) if "확인" in note else (*SUBTLE, 210))

    img.save(out_png, "PNG")


# ========================================================================== #
# OPENING THUMBNAIL  — the designed first frame (what YouTube grabs as the
# Shorts poster). Broadcast-neutral palette on purpose: charcoal + off-white +
# the same news-caption yellow as the card titles. NO party colours — heavy red
# reads as 국민의힘/우파, strong blue as 민주당. Frame type changes wording, not hue.
# ========================================================================== #
INK = (14, 16, 20)          # near-black ground
PANEL = (26, 29, 35)        # charcoal panel / wedge
GOLD = (245, 202, 66)       # the "이슈" yellow (same family as TITLE_YELLOW)
LINE = (206, 172, 92)       # muted gold hairline accents
PAPER = (245, 246, 249)
# words that get the highlight box / a beat of emphasis in the headline
_HOT = ("논란", "충격", "발칵", "결국", "왜", "파문", "의혹", "사퇴", "거부",
        "경악", "초유", "정면", "폭탄", "위기", "터졌", "직격", "반발",
        "구속", "해임", "전격", "속보", "단독", "무슨")
_BADGE = {
    "scandal": "이슈", "clash": "쟁점", "personnel": "인사", "vote": "표결",
    "poll": "여론", "remark": "발언", "generic": "이슈",
}


def _fit_font(draw, text, path, start, max_w, min_size=54, step=4):
    f = _font(path, start)
    while f.size > min_size and draw.textlength(text, font=f) > max_w:
        f = _font(path, f.size - step)
    return f


def _duotone(img: Image.Image, dark, light) -> Image.Image:
    g = ImageOps.grayscale(img)
    g = ImageEnhance.Contrast(g).enhance(1.15)
    return ImageOps.colorize(g, black=dark, white=light, mid=(
        (dark[0] + light[0]) // 2, (dark[1] + light[1]) // 2, (dark[2] + light[2]) // 2))


def _grain(w: int, h: int, amount: int = 16) -> Image.Image:
    small = Image.effect_noise((w // 3, h // 3), 100).resize((w, h))
    a = small.point(lambda v: abs(v - 128) * amount // 128).convert("L")
    layer = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    layer.putalpha(a)
    return layer


def _vignette(w: int, h: int, strength: int = 150) -> Image.Image:
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    d.ellipse([-w * 0.28, -h * 0.16, w * 1.28, h * 1.16], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(min(w, h) // 5))
    layer = Image.new("RGBA", (w, h), (0, 0, 0, strength))
    layer.putalpha(ImageOps.invert(mask).point(lambda v: v * strength // 255))
    return layer


def _feathered_portrait(path: str, box_w: int, box_h: int) -> Image.Image | None:
    """Portrait scaled to fill box; the TOP and LEFT edges fade out so the face
    melts into the backing panel / headline instead of showing a hard rectangle.
    Right and bottom stay crisp (they bleed off-frame or sit on the panel)."""
    try:
        im = Image.open(path).convert("RGB")
    except Exception:
        return None
    scale = max(box_w / im.width, box_h / im.height) * 1.02
    im = im.resize((int(im.width * scale), int(im.height * scale)), Image.LANCZOS)
    left = (im.width - box_w) // 2
    top = int((im.height - box_h) * 0.16)          # bias toward the head
    im = im.crop((left, max(0, top), left + box_w, max(0, top) + box_h))
    im = ImageEnhance.Contrast(im).enhance(1.12)
    im = ImageEnhance.Color(im).enhance(1.06)

    mask = Image.new("L", (box_w, box_h), 255)
    grad = Image.linear_gradient("L")                       # 0 at top -> 255 bottom
    top_fade = grad.resize((box_w, int(box_h * 0.30)))
    mask.paste(top_fade, (0, 0))
    left_fade = grad.rotate(90, expand=True).resize((int(box_w * 0.16), box_h))
    lf = Image.new("L", (box_w, box_h), 255)
    lf.paste(left_fade, (0, 0))
    mask = ImageChops.darker(mask, lf)
    mask = mask.filter(ImageFilter.GaussianBlur(box_w // 14))
    out = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    out.paste(im, (0, 0), mask)
    return out


def _wedge(w: int, h: int, col, alpha: int = 235) -> Image.Image:
    """A hard diagonal charcoal block anchored bottom-left — the 'graphic' base
    the headline sits on. A thin gold hairline reads as a broadcast lower-third."""
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.polygon([(0, int(h * 0.40)), (int(w * 0.92), int(h * 0.64)),
               (w, h), (0, h)], fill=(*col, alpha))
    d.line([(0, int(h * 0.40)), (int(w * 0.92), int(h * 0.64))],
           fill=(*LINE, 170), width=5)
    return layer


def _thumb_lines(lines: list[str]) -> list[str]:
    """3-5 big words is what reads on a phone thumbnail. Keeps the subject line's leading
    words and the question line's TRAILING words (the curiosity lives at the end)."""
    lines = [ln for ln in lines if ln]
    if not lines:
        return []

    def _head(text: str, max_words: int, max_chars: int) -> str:
        out: list[str] = []
        for w in text.split():
            if len(out) >= max_words or len(" ".join(out + [w])) > max_chars:
                break
            out.append(w)
        return " ".join(out) or text[:max_chars]

    def _tail(text: str, max_words: int, max_chars: int) -> str:
        out: list[str] = []
        for w in reversed(text.split()):
            if len(out) >= max_words or len(" ".join([w] + out)) > max_chars:
                break
            out.insert(0, w)
        return " ".join(out) or text[-max_chars:]

    first = _head(lines[0], 3, 12)
    if len(lines) == 1:
        return [first]
    return [first, _tail(lines[-1], 3, 10)]


def _thumbnail_png(script: dict[str, Any], bg_path: str | None, portrait_path: str | None,
                   out_png: Path, cfg: Settings) -> None:
    w, h = cfg.video_width, cfg.video_height
    frame = script.get("frame", "generic")

    # 1) base image: the scene photo as a moody neutral B&W + vignette + grain
    if bg_path and Path(bg_path).exists():
        try:
            src = Image.open(bg_path).convert("RGB")
        except Exception:
            src = _gradient_bg(w, h)
    else:
        src = _gradient_bg(w, h)
    scale = max(w / src.width, h / src.height) * 1.05
    src = src.resize((int(src.width * scale), int(src.height * scale)), Image.LANCZOS)
    src = src.crop(((src.width - w) // 2, (src.height - h) // 2,
                    (src.width - w) // 2 + w, (src.height - h) // 2 + h))
    base = _duotone(src, dark=(16, 17, 20), light=(228, 230, 234))
    base = ImageEnhance.Brightness(base).enhance(0.78).convert("RGBA")
    base.alpha_composite(_vignette(w, h, 175))

    d = ImageDraw.Draw(base)
    d.rectangle([0, 0, w, 10], fill=(*LINE, 255))

    face = _feathered_portrait(portrait_path, int(w * 0.72), int(h * 0.60)) if portrait_path else None
    if face is not None:
        # 2a) diagonal charcoal wedge + an angled panel the face sits on
        base.alpha_composite(_wedge(w, h, PANEL, 238))
        d = ImageDraw.Draw(base)
        pw, ph = face.size
        px, py = w - pw + int(w * 0.02), h - ph
        d.polygon([(px - int(w * 0.05), py + int(ph * 0.16)),
                   (w, py - int(ph * 0.04)), (w, h), (px - int(w * 0.13), h)],
                  fill=(*INK, 255))
        d.line([(px - int(w * 0.05), py + int(ph * 0.16)),
                (w, py - int(ph * 0.04))], fill=(*LINE, 210), width=6)
        base.alpha_composite(face, (px, py))
    else:
        # 2b) no portrait: a clean charcoal lower band (no dead diagonal). The
        #     headline drops onto the seam so the band isn't an empty void.
        band_y = int(h * 0.60)
        d.rectangle([0, band_y, w, h], fill=(*PANEL, 238))
        d.line([(0, band_y), (w, band_y)], fill=(*LINE, 170), width=5)

    base.alpha_composite(_grain(w, h, 13))
    d = ImageDraw.Draw(base)
    margin = int(w * 0.055)

    # 4) angular top badge  —  ▐ 정치 이슈  (charcoal chip, gold tab, no '·')
    badge = f"정치 {_BADGE.get(frame, '이슈')}"
    fb = _font(cfg.font_label or cfg.font_bold_path, 46)
    bw = d.textlength(badge, font=fb)
    by = int(h * 0.125)
    d.polygon([(margin, by), (margin + bw + 54, by),
               (margin + bw + 34, by + 66), (margin, by + 66)], fill=(*INK, 240))
    d.rectangle([margin, by, margin + 10, by + 66], fill=(*GOLD, 255))
    d.text((margin + 26, by + 9), badge, font=fb, fill=(*PAPER, 255))

    # 5) THE HEADLINE — big stacked BlackHanSans. Line 1 gold; the punch line
    #    sits in a solid gold box with near-black text (news-caption look).
    lines = _thumb_lines([clean_text(x) for x in (script.get("title") or []) if clean_text(x)][:3])
    if not lines:
        lines = [clean_text(script.get("topic") or script.get("headline", ""))[:14]]
    max_tw = int(w * 0.86)
    title_path = cfg.font_title or cfg.font_bold_path
    fonts = [_fit_font(d, ln, title_path, 138, max_tw, min_size=66) for ln in lines]
    lh = [int(f.size * 1.22) for f in fonts]
    ty = int(h * 0.185) if portrait_path else int(h * 0.44)

    box_i = next((i for i, ln in enumerate(lines) if any(k in ln for k in _HOT)),
                 len(lines) - 1)
    y = ty
    for i, (ln, f) in enumerate(zip(lines, fonts)):
        tw = d.textlength(ln, font=f)
        if i == box_i and len(lines) > 1:
            pad = 20
            d.rounded_rectangle([margin - 6, y - 6, margin + tw + pad * 2, y + f.size + 20],
                                12, fill=(*GOLD, 255))
            d.text((margin + pad, y), ln, font=f, fill=(*INK, 255))
        else:
            fill = (*GOLD, 255) if i == 0 else (*PAPER, 255)
            _text_stroke(d, (margin, y), ln, f, fill, 9, (*INK, 255))
        y += lh[i] + (14 if i < len(lines) - 1 else 0)

    # 6) thin bottom rail  —  restrained, kept clear of the ~4% the push-in crops
    ry = h - 150
    d.line([(margin, ry), (w - margin, ry)], fill=(255, 255, 255, 65), width=3)
    d.rectangle([margin, ry - 3, margin + 120, ry + 3], fill=(*GOLD, 255))
    # (no tagline here any more — small dense text is unreadable on a phone thumbnail)

    base.convert("RGB").save(out_png, "JPEG", quality=92)


def _thumb_clip(ffmpeg: str, thumb_jpg: Path, out_mp4: Path, cfg: Settings,
                seconds: float) -> None:
    """A short, almost-still hold on the thumbnail with a very slow push-in.
    Starts at zoom 1.0 so the very first frame (the Shorts poster) shows the
    whole composition uncropped."""
    w, h, fps = cfg.video_width, cfg.video_height, cfg.video_fps
    z = f"(1.0+0.045*min(t/{seconds:.2f}\\,1))"
    vf = (f"[0:v]scale={w}:{h},"
          f"crop=w='iw/{z}':h='ih/{z}':x='(iw-iw/{z})/2':y='(ih-ih/{z})/2',"
          f"scale={w}:{h},setsar=1,fps={fps}[v]")
    _run([
        ffmpeg, "-y", "-loglevel", "error", "-loop", "1", "-i", str(thumb_jpg),
        "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
        "-filter_complex", vf, "-map", "[v]", "-map", "1:a",
        "-t", f"{seconds:.3f}", "-r", str(fps),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
        "-c:a", "aac", "-b:a", "160k", str(out_mp4),
    ])


_FRAME_TINT = {
    "personnel": (37, 99, 235), "clash": (220, 38, 38), "scandal": (139, 92, 246),
    "vote": (22, 163, 74), "poll": (14, 165, 233), "remark": (202, 138, 4),
    "generic": (71, 85, 105),
}


def _draw_icon(dr: ImageDraw.ImageDraw, kind: str, cx: int, cy: int, s: int, col) -> None:
    """A big, faint, flat glyph that says what kind of story this is."""
    lw = max(10, s // 12)
    if kind == "clash":                                   # two speech bubbles facing off
        dr.rounded_rectangle([cx - s, cy - s, cx - s // 6, cy - s // 6], s // 6, outline=col, width=lw)
        dr.polygon([(cx - s + s // 4, cy - s // 6), (cx - s + s // 2, cy - s // 6), (cx - s + s // 4, cy + s // 8)], fill=col)
        dr.rounded_rectangle([cx + s // 6, cy + s // 6, cx + s, cy + s], s // 6, outline=col, width=lw)
        dr.polygon([(cx + s - s // 4, cy + s // 6), (cx + s - s // 2, cy + s // 6), (cx + s - s // 4, cy - s // 8)], fill=col)
    elif kind == "scandal":                               # magnifying glass
        r = int(s * 0.7)
        dr.ellipse([cx - r, cy - r, cx + r, cy + r], outline=col, width=lw)
        dr.line([(cx + int(r * 0.7), cy + int(r * 0.7)), (cx + int(r * 1.5), cy + int(r * 1.5))], fill=col, width=lw + 6)
    elif kind == "vote":                                  # ballot box + check
        dr.rectangle([cx - s, cy - s // 2, cx + s, cy + s], outline=col, width=lw)
        dr.line([(cx - s // 2, cy - s // 2), (cx + s // 2, cy - s // 2)], fill=col, width=lw)
        dr.line([(cx - s // 2, cy + s // 5), (cx - s // 8, cy + s // 2), (cx + s // 2, cy - s // 6)], fill=col, width=lw + 4, joint="curve")
    elif kind == "poll":                                  # ascending bars
        for k in range(4):
            bx = cx - s + k * (s // 2)
            dr.rectangle([bx, cy + s - (k + 1) * (s // 2), bx + s // 3, cy + s], fill=col)
    elif kind == "remark":                                # megaphone
        dr.polygon([(cx - s, cy - s // 3), (cx + s // 4, cy - s), (cx + s // 4, cy + s), (cx - s, cy + s // 3)], outline=col, width=lw)
        dr.arc([cx + s // 6, cy - s, cx + s, cy + s], -60, 60, fill=col, width=lw)
    elif kind == "personnel":                             # office chair
        dr.rounded_rectangle([cx - s // 2, cy - s, cx + s // 2, cy], s // 8, outline=col, width=lw)
        dr.rectangle([cx - s * 3 // 4, cy, cx + s * 3 // 4, cy + s // 5], fill=col)
        dr.line([(cx, cy + s // 5), (cx, cy + s * 3 // 4)], fill=col, width=lw)
        dr.line([(cx - s // 2, cy + s), (cx + s // 2, cy + s)], fill=col, width=lw)
    else:                                                 # National Assembly dome
        dr.arc([cx - s, cy - s // 2, cx + s, cy + s * 3 // 2], 180, 360, fill=col, width=lw)
        for k in range(5):
            px = cx - s + k * (s // 2)
            dr.line([(px, cy + s // 2), (px, cy + s * 3 // 2)], fill=col, width=lw)
        dr.line([(cx - s - 30, cy + s * 3 // 2), (cx + s + 30, cy + s * 3 // 2)], fill=col, width=lw)


def _stylized_backdrop(frame_kind: str, idx: int, w: int, h: int, tmp: Path) -> Path:
    """A clean drawn backdrop with a big faint iconographic glyph. No people,
    always on-topic, never wrong. Frame-tinted; wash + glyph position rotate."""
    p = tmp / f"bd_{frame_kind}_{idx}.jpg"
    if p.exists():
        return p
    tint = _FRAME_TINT.get(frame_kind, _FRAME_TINT["generic"])
    v = idx % 4
    left = v in (0, 3)
    hi = v in (0, 1)
    img = Image.new("RGB", (w, h), (9, 12, 22))
    wash = Image.new("RGB", (w, h), tuple(int(c * (0.20 + 0.06 * (v % 2))) + 7 for c in tint))
    m = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(m)
    y0, y1 = (int(h * 0.16), int(h * 0.5)) if hi else (int(h * 0.5), int(h * 0.16))
    if left:
        md.polygon([(0, h), (w, h), (w, y0), (0, y1)], fill=135)
    else:
        md.polygon([(0, h), (w, h), (w, y1), (0, y0)], fill=135)
    img = Image.composite(wash, img, m)
    dr = ImageDraw.Draw(img, "RGBA")
    cx = int(w * (0.28 if left else 0.72))
    cy = int(h * (0.24 + 0.10 * v))
    _draw_icon(dr, frame_kind, cx, cy, int(w * 0.30), (*tint, 44))
    for gx in range(6):
        for gy in range(6):
            px = (int(w * 0.64) if left else int(w * 0.04)) + gx * 72
            py = int(h * 0.06) + gy * 62
            dr.ellipse([px - 4, py - 4, px + 4, py + 4], fill=(*tint, 18))
    img.save(p, "JPEG", quality=90)
    return p


def _segment_bg(image_path: str | None, frame_kind: str, idx: int,
                w: int, h: int, tmp: Path) -> tuple[Path, bool]:
    """Return (path to an RGB jpg sized to the frame, is_real_photo)."""
    if image_path and Path(image_path).exists():
        try:
            im = Image.open(image_path).convert("RGB")
            scale = max(w / im.width, h / im.height) * 1.06
            im = im.resize((int(im.width * scale), int(im.height * scale)), Image.LANCZOS)
            left, top = (im.width - w) // 2, (im.height - h) // 2
            im = im.crop((left, top, left + w, top + h))
            out = tmp / (Path(image_path).stem + f"_cov{idx}.jpg")
            im.save(out, "JPEG", quality=90)
            return out, True
        except Exception as exc:
            log.debug("cover failed for %s: %s", image_path, exc)
    return _stylized_backdrop(frame_kind, idx, w, h, tmp), False


PER_PHOTO_MAX = 3          # cards one portrait may fill in a single video (while other media exists)


def _assign_images(
    segments: list[dict], images: list[dict], topic: str = ""
) -> list[str | None]:
    """Person-centric photo per card. Priority for each card:
      1) a PORTRAIT of someone actually named on that card's own text (so
         이재명's face never sits beneath a "김용범" label);
      2) else, on the setup/closing cards (hook / summary / factcheck / outro),
         the story's SUBJECT face — but only when the subject is a picturable
         person (topic matches a collected portrait); it may recur, capped so
         it isn't every frame;
      3) else a location shot;
      4) else a drawn backdrop.
    Locations are filler, not the default (user: 사진은 되도록 인물 중심).
    A related person's portrait that matches no card is left unused, never
    guessed onto a card."""
    portraits = [(im["path"], (im.get("query") or "").strip())
                 for im in images if im.get("path") and im.get("kind") == "portrait"]
    # context media for the non-person cards. INTERLEAVE b-roll video + still
    # photos so consecutive context scenes don't all land on video (the
    # repetition detector was flagging "broll x4" runs).
    videos = [im["path"] for im in images if im.get("path") and im.get("kind") == "video"]
    photos = [im["path"] for im in images if im.get("path") and im.get("kind") == "photo"]
    context: list[str] = []
    for a, b in zip_longest(videos, photos):
        if a:
            context.append(a)
        if b:
            context.append(b)
    if not portraits and not context:
        return [None] * len(segments)

    # subject face = the portrait collect_images tagged as the story's subject
    # (is_lead). If nothing is tagged, there is NO subject face — a related
    # person's portrait only ever appears on a card that names them (pass 1),
    # never as the poster face. This is what stops "한동훈's face on a 김승원
    # story" when 김승원 has no Wikipedia bio.
    lead_path = next((im["path"] for im in images
                      if im.get("kind") == "portrait" and im.get("is_lead")
                      and im.get("path")), None)
    # fallback for older callers that don't set is_lead: match topic by name
    if lead_path is None:
        _topic = (topic or "").strip()
        lead_path = next((p for p, who in portraits
                          if who and _topic and len(_topic) <= 4
                          and (who == _topic or who in _topic or _topic in who)), None)

    # every photo of the SAME person as the poster face: the setup cards show him from different angles
    # instead of holding one still (user, 2026-10-06). Poster face first, so the video still opens on it.
    lead_query = next((str(im.get("query") or "") for im in images
                       if im.get("kind") == "portrait" and im.get("path") == lead_path), "")
    lead_paths = [lead_path] if lead_path else []
    lead_paths += [p for p, who in portraits
                   if lead_query and who == lead_query and p not in lead_paths]

    used: set[str] = set()             # media already placed once
    fi = 0

    def _take_photo(i: int) -> str | None:
        if not context:
            return None
        for k in range(len(context)):
            cur = context[(i + k) % len(context)]
            if cur not in used:
                used.add(cur)
                return cur
        return context[i % len(context)]

    def _named_portrait(seg: dict) -> str | None:
        # this card's OWN text — the subject on cards that don't name anyone is
        # handled separately (lead_path on the setup cards) so the subject
        # portrait isn't silently eaten by the first card here.
        hay = f"{seg.get('caption', '')} {seg.get('narration', '')} {seg.get('kicker', '')}"
        if seg.get("hook_kind") == "quote" and seg.get("hook_speaker"):
            # a quote card is about WHO SAID IT. The words may name somebody else ('김승원 후보자는 ...'), and
            # that person's face under another person's quote reads as his statement.
            hay = str(seg["hook_speaker"])
        for path, who in portraits:
            if who and who in hay and path not in used:
                used.add(path)
                return path
        return None

    setup_roles = ("hook", "summary", "factcheck", "outro")

    # pass 1 — a face ONLY where that person is actually named on the card (no
    # misattribution). A related person's portrait that matches no card is left
    # unused rather than guessed onto a card.
    picks: list[str | None] = [_named_portrait(seg) for seg in segments]

    # pass 2 — the story's SUBJECT face on every setup/closing card (only when
    # the subject is a picturable person); the content cards (what / reaction)
    # take a context clip/photo so the video isn't the same still end to end.
    # No context media at all → subject face everywhere it can go. Nothing →
    # drawn backdrop.
    # a PERSON/QUOTE scene should show a face; a CONTEXT/ISSUE scene should show
    # context media, not a portrait held over from the setup pass.
    _face_types = {"PERSON", "QUOTE", "HOOK", "FACT", "CONCLUSION"}
    # The face stays the video's most frequent image (user: 사진은 되도록 인물 중심) but it does not carry
    # the whole thing: those role/scene-type tests match nearly every card, so the subject's portrait was
    # landing on 11 cards out of 12 and the video was one still photo end to end (user, 2026-10-06). Half the
    # cards at most while there is other media to show; with nothing else collected, a face still beats a
    # drawn backdrop.
    # …and ONE photo never carries more than PER_PHOTO_MAX cards: with a single collected photo of him (a person
    # the wiki has one picture of, or the only good one left) a 19-card video showed the same group photo on 10
    # of them (published 2026-12-01). The other cards take the story's context media — filler, but not a still
    # held ten times. Three, not two: the face stays the video's most frequent image (a 6-card story on one
    # person still shows him on half of them). Floor of 2 so a lone photo can still open and close a video.
    lead_cap = max(2, min(round(len(segments) * 0.5), PER_PHOTO_MAX * max(1, len(lead_paths))))
    lead_set = set(lead_paths)
    lead_used = sum(1 for p in picks if p and p in lead_set)
    li = 0
    for i, seg in enumerate(segments):
        if picks[i] is not None:
            continue
        role = seg.get("role")
        stype = str(seg.get("scene_type") or "")
        pic = None
        want_face = (role in setup_roles) or (stype in _face_types)
        if seg.get("hook_kind") == "quote" and seg.get("hook_speaker"):
            # the speaker's own portrait was not available (a party, or nobody collected): the story's subject
            # must not stand in for him. A neutral picture, or the drawn backdrop, is honest; a wrong face is not.
            picks[i] = _take_photo(fi) if context else None
            fi += 1
            continue
        if lead_paths and (want_face or not context) and (lead_used < lead_cap or not context):
            pic = lead_paths[li % len(lead_paths)]
            li += 1
            lead_used += 1
        if pic is None:
            pic = _take_photo(fi); fi += 1
        picks[i] = pic
    return picks


def _kb_expr(zoom: str, w: int, duration: float, idx: int, is_photo: bool) -> tuple[float, str, str, str]:
    """(over-scale, per-frame zoom expr `pz`, crop-x expr `px`, crop-y frac).
    The Scene Duration Controller picks `zoom` per scene so no two adjacent
    scenes move the same way."""
    prog = f"(0.5-0.5*cos(PI*min(t/{max(duration, 0.1):.2f}\\,1)))"     # 0->1 eased
    if zoom == "in":
        return 1.14, f"(1.0+0.10*{prog})", f"(iw-{w})/2", "0.42"
    if zoom == "out":
        return 1.16, f"(1.14-0.12*{prog})", f"(iw-{w})/2", "0.42"
    if zoom == "pan_right":
        return 1.12, "1.05", f"(iw-{w})*{prog}", "0.5"
    if zoom == "pan_left":
        return 1.12, "1.05", f"(iw-{w})*(1-{prog})", "0.5"
    # "punch" (default): quick +5% at the cut, gone ~0.5s, gentle pan by parity
    px = f"(iw-{w})*{prog}" if idx % 2 == 0 else f"(iw-{w})*(1-{prog})"
    return (1.18 if is_photo else 1.12), "(1+0.05*exp(-t*6))", px, ("0.5" if idx % 2 == 0 else "0.32")


def _hold_tail(duration: float) -> str:
    """Freeze the last frame so a still-image clip's VIDEO stream always reaches its planned length.
    Defensive only: CI builds intermittently produced a joined file ~30% of the clips' combined length
    (planned 92s -> 27s) and the exact cause is NOT yet identified — a short picture stream was the first
    suspect but could not be reproduced. The length guard in `_assemble` and the per-clip diagnostics are
    what protect and, next time, explain."""
    return f"tpad=stop_mode=clone:stop_duration={duration + 0.5:.2f}"


# how long before a clip ends its caption comes off, so a cross-dissolve never shows two at once
_CAPTION_LEAD_OUT = 0.26


def _caption_window(duration: float) -> str:
    """`enable` expression that drops the caption just before the clip ends.

    The clips are joined with a cross-dissolve, and both sides carry a full-frame caption: during the overlap
    BOTH captions printed on top of each other and neither was readable (live audit, 2026-09-30). Ending the
    outgoing caption a frame or two before the join leaves exactly one caption on screen at any moment."""
    return f"lte(t,{max(0.0, duration - _CAPTION_LEAD_OUT):.3f})" if duration > 1.2 else "1"


def _segment_clip(
    ffmpeg: str, base_img: Path, is_photo: bool, overlay: Path,
    nar: Narration, duration: float, out_mp4: Path, cfg: Settings, idx: int,
    zoom: str = "punch",
) -> None:
    w, h, fps = cfg.video_width, cfg.video_height, cfg.video_fps

    if cfg.ken_burns:
        # Cheap Ken-Burns: over-scale, then crop-pan/zoom baked into a per-frame
        # `scale` (eval=frame) — zoompan is far too slow. The move (in / out /
        # pan / punch) comes from the Scene Duration Controller.
        over, pz, px, yb = _kb_expr(zoom, w, duration, idx, is_photo)
        sw, sh = int(w * over), int(h * over)
        vbg = (f"[0:v]scale=w='{sw}*{pz}':h='{sh}*{pz}':eval=frame,"
               f"crop={w}:{h}:x='{px}':y='(ih-{h})*{yb}',"
               f"setsar=1,fps={fps},{_hold_tail(duration)}[bg]")
    else:
        vbg = f"[0:v]scale={w}:{h},setsar=1,fps={fps},{_hold_tail(duration)}[bg]"

    cmd = [
        ffmpeg, "-y", "-loglevel", "error",
        "-loop", "1", "-i", str(base_img),
        "-loop", "1", "-i", str(overlay),
    ]
    if nar.wav_path:
        cmd += ["-i", str(nar.wav_path)]
        # pad the narration with trailing silence so the audio always fills the
        # clip even when it is held longer for subtitle read-time
        afilt = "[2:a]aresample=48000,apad[a]"
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
        afilt = "[2:a]apad[a]"
    filt = f"{vbg};[bg][1:v]overlay=0:0:format=auto:enable='{_caption_window(duration)}'[v];{afilt}"
    cmd += [
        "-filter_complex", filt, "-map", "[v]", "-map", "[a]",
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
        "-t", f"{duration:.3f}", "-r", str(fps),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
        str(out_mp4),
    ]
    _run(cmd)


def _segment_video_clip(
    ffmpeg: str, broll: Path, overlay: Path, nar: Narration,
    duration: float, out_mp4: Path, cfg: Settings, idx: int, zoom: str = "punch"
) -> None:
    """One card backed by a b-roll VIDEO clip (context cards only). The source
    is scaled to cover 1080x1920, cropped with a slow pan, its own audio
    dropped; the caption PNG is overlaid and the narration is the only audio.
    The clip is looped if shorter than the card."""
    w, h, fps = cfg.video_width, cfg.video_height, cfg.video_fps
    over = 1.10
    sw, sh = int(w * over), int(h * over)
    prog = f"(0.5-0.5*cos(PI*min(t/{max(duration,0.1):.2f}\\,1)))"
    if zoom == "pan_left":
        px = f"(iw-{w})*(1-{prog})"
    elif zoom in ("in", "out", "pan_right"):
        px = f"(iw-{w})*{prog}"
    else:
        px = f"(iw-{w})*{prog}" if idx % 2 == 0 else f"(iw-{w})*(1-{prog})"
    vbg = (f"[0:v]scale={sw}:{sh}:force_original_aspect_ratio=increase,"
           f"crop={w}:{h}:x='{px}':y='(ih-{h})/2',"
           f"tpad=stop_mode=clone:stop_duration={duration + 0.5:.2f},"
           f"setsar=1,fps={fps}[bg]")

    # cover the (possibly read-time-extended) scene: loop the source (an explicit
    # count when we can measure it, else -1), then FREEZE the last frame with
    # tpad so the clip always fills `duration` even if the loop under-runs.
    src = probe_duration(broll, cfg) or 0.0
    loops = int(duration / max(src, 0.2)) + 1 if src > 0.2 else -1
    cmd = [
        ffmpeg, "-y", "-loglevel", "error",
        "-stream_loop", str(loops), "-i", str(broll),
        "-loop", "1", "-i", str(overlay),
    ]
    if nar.wav_path:
        cmd += ["-i", str(nar.wav_path)]
        afilt = "[2:a]aresample=48000,apad[a]"
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
        afilt = "[2:a]apad[a]"
    filt = f"{vbg};[bg][1:v]overlay=0:0:format=auto:enable='{_caption_window(duration)}'[v];{afilt}"
    cmd += [
        "-filter_complex", filt, "-map", "[v]", "-map", "[a]",
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
        "-t", f"{duration:.3f}", "-r", str(fps),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
        str(out_mp4),
    ]
    _run(cmd)


def _concat(ffmpeg: str, clips: list[Path], out_mp4: Path, fps: int) -> None:
    lst = out_mp4.parent / "concat.txt"
    lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in clips), encoding="utf-8")
    _run([
        ffmpeg, "-y", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", str(lst),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(fps),
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out_mp4),
    ])


# seconds of cross-fade per transition kind (the Scene Duration Controller
# tags each boundary): a hard beat-change is nearly a cut, a role change breathes.
_XF = {"cut": 0.03, "dissolve": 0.12, "fade": 0.24}


def _assemble(ffmpeg: str, clips: list[Path], durs: list[float],
              out_mp4: Path, cfg: Settings, transitions: list[str] | None = None) -> float:
    """Join the per-scene clips. With video_xfade on, cross-dissolve video +
    cross-fade audio between every scene; the per-boundary duration comes from
    `transitions` (cut / dissolve / fade). Returns the seconds removed by the
    overlaps so the caller keeps BGM timing in sync. Concat fallback on error."""
    fps = cfg.video_fps
    n = len(clips)
    if not getattr(cfg, "video_xfade", True) or n < 2:
        _concat(ffmpeg, clips, out_mp4, fps)
        return 0.0

    transitions = transitions or ["dissolve"] * (n - 1)

    def _t(k: int) -> float:
        want = _XF.get(transitions[k - 1] if k - 1 < len(transitions) else "dissolve", 0.14)
        return max(0.03, min(want, durs[k - 1] * 0.45, durs[k] * 0.45))

    ins: list[str] = []
    for c in clips:
        ins += ["-i", str(c)]
    vparts, aparts = [], []
    vprev, aprev = "[0:v]", "[0:a]"
    acc = durs[0]
    removed = 0.0
    for k in range(1, n):
        t = _t(k)
        removed += t
        vout, aout = f"[v{k}]", f"[a{k}]"
        off = acc - t
        vparts.append(f"{vprev}[{k}:v]xfade=transition=fade:duration={t:.3f}:offset={off:.3f}{vout}")
        aparts.append(f"{aprev}[{k}:a]acrossfade=d={t:.3f}:c1=tri:c2=tri{aout}")
        vprev, aprev = vout, aout
        acc += durs[k] - t
    filt = ";".join(vparts + aparts)
    cmd = [
        ffmpeg, "-y", "-loglevel", "error", *ins,
        "-filter_complex", filt, "-map", vprev, "-map", aprev,
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(fps),
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out_mp4),
    ]
    try:
        _run(cmd)
        # the SHORTER stream, not the container: an xfade whose video ran out early still reports the full
        # length at container level (see playable_duration)
        got = playable_duration(out_mp4, cfg)
        expected = acc
        if got > 0 and abs(got - expected) > max(1.5, 0.08 * expected):
            # The join must be as long as the clips it joins (minus the overlaps). If not, scenes were
            # cut — never ship that: join the whole clips instead.
            log.warning("xfade assemble produced %.1fs, expected %.1fs (%d clips, clip lengths %s) — plain concat",
                        got, expected, n, [round(d, 1) for d in durs[:6]])
            _concat(ffmpeg, clips, out_mp4, fps)
            return 0.0
        return removed
    except Exception as exc:
        log.warning("xfade assemble failed (%s); plain concat", exc)
        _concat(ffmpeg, clips, out_mp4, fps)
        return 0.0


def render_video(script: dict[str, Any], out_path: Path, cfg: Settings | None = None) -> RenderResult:
    cfg = cfg or settings
    ffmpeg = _ffmpeg(cfg)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    segments = script["segments"]
    total = len(segments)

    workdir = Path(tempfile.mkdtemp(prefix="pshorts_"))
    try:
        narrations = synthesize_segments(
            [s["narration"] for s in segments], workdir / "audio", cfg)
        seg_images = _assign_images(segments, script.get("images", []), script.get("topic", ""))
        video_set = {im["path"] for im in script.get("images", [])
                     if im.get("kind") == "video" and im.get("path")}

        frame_kind = script.get("frame", "generic")
        clip_paths: list[Path] = []
        clip_durs: list[float] = []
        total_dur = 0.0
        thumb_s = 0.0

        # ---- designed opening frame (the Shorts poster) --------------------
        # A quote opener starts speaking at t=0: the poster is 1.3s of SILENCE (measured on a real render: the
        # first audio arrives at 1.67s), which is most of the window a viewer gives a Short before swiping. The
        # cover for YouTube is a separate image now (thumbnail.py -> thumbnails.set), so nothing needs the
        # poster as a first frame.
        _quote_opener = bool(segments) and segments[0].get("hook_kind") == "quote"
        if getattr(cfg, "thumb_enabled", True) and not _quote_opener:
            imgs = script.get("images", [])
            portrait = next((im["path"] for im in imgs
                             if im.get("kind") == "portrait" and im.get("path")
                             and Path(im["path"]).exists()), None)
            scene = next((im["path"] for im in imgs
                          if im.get("kind") == "photo" and im.get("path")
                          and Path(im["path"]).exists()), None) or portrait
            thumb_jpg = workdir / "thumb.jpg"
            try:
                _thumbnail_png(script, scene, portrait, thumb_jpg, cfg)
                hold = float(getattr(cfg, "thumb_hold_seconds", 1.7))
                tclip = workdir / "clip_thumb.mp4"
                _thumb_clip(ffmpeg, thumb_jpg, tclip, cfg, hold)
                clip_paths.append(tclip)
                clip_durs.append(hold)
                total_dur += hold
                thumb_s = hold
            except Exception as exc:  # never let the poster break a render
                log.warning("thumbnail frame skipped: %s", exc)

        # ---- TIMELINE ENGINE — the single source of scene / audio / subtitle
        #      sync. Every clip length + transition + absolute start/end. ----
        from . import timeline as _tl
        tl = _tl.build(segments, narrations, cfg, thumb_s=thumb_s)

        n_broll = 0
        for i, seg in enumerate(segments):
            overlay = workdir / f"ov_{i:02d}.png"
            _overlay_png(seg, i, total, script, overlay, cfg)

            sc = seg.get("scene", {}) or {}
            zoom = sc.get("zoom", "punch")

            media = seg_images[i]
            # a continuation sub-scene of the same sentence keeps the same image
            # (only the camera move changes) — no jarring picture swap mid-thought
            if sc.get("hold_media") and i > 0 and seg_images[i - 1]:
                media = seg_images[i - 1]
            is_broll = bool(media) and media in video_set and Path(media).exists()

            nar = narrations[i]
            duration = tl.scenes[i].clip_s          # from the TIMELINE ENGINE
            total_dur += duration

            # a b-roll clip that can't cleanly cover this (read-time-extended)
            # scene -> render it as a still instead. Looping/freezing a short
            # source inside the filtergraph desynced the whole video.
            if is_broll:
                _src = probe_duration(Path(media), cfg)
                if _src <= 0.2 or _src + 1.0 < duration:
                    is_broll = False
                    log.debug("b-roll %d too short (%.1fs < %.1fs) — using still", i, _src, duration)

            clip = workdir / f"clip_{i:02d}.mp4"
            if is_broll:
                try:
                    _segment_video_clip(ffmpeg, Path(media), overlay, nar, duration, clip, cfg, i, zoom)
                    n_broll += 1
                except Exception as exc:            # fall back to a still backdrop
                    log.warning("b-roll clip %d failed (%s); using still", i, exc)
                    is_broll = False
            if not is_broll:
                still_src = media if media not in video_set else None
                if media in video_set and Path(media).exists():
                    # grab a frame from the b-roll so the fallback still is at
                    # least on-topic footage, not a blank backdrop
                    fr = workdir / f"brollframe_{i:02d}.jpg"
                    try:
                        _run([ffmpeg, "-y", "-loglevel", "error", "-i", str(media),
                              "-frames:v", "1", "-q:v", "3", str(fr)])
                        if fr.exists() and fr.stat().st_size > 2048:
                            still_src = str(fr)
                    except Exception:
                        pass
                base, is_photo = _segment_bg(still_src, frame_kind, i,
                                             cfg.video_width, cfg.video_height, workdir)
                _segment_clip(ffmpeg, base, is_photo, overlay, nar, duration, clip, cfg, i, zoom)
            clip_paths.append(clip)
            clip_durs.append(duration)
            # record what this scene actually used, for the repetition checks
            _kind = "broll" if is_broll else ("backdrop" if not media else next(
                (im.get("kind", "photo") for im in script.get("images", [])
                 if im.get("path") == media), "photo"))
            tl.scenes[i].zoom = zoom
            tl.scenes[i].media = _kind
            try:
                from .layout import layout_id
                tl.scenes[i].layout = "table" if seg.get("table_scene") \
                    else f"LAYOUT_{layout_id(seg.get('scene_type', ''))}"
            except Exception:
                pass

        # MEASURE each rendered clip (ffprobe) and retime the timeline to what
        # ffmpeg actually produced — the timeline must match the file, not a
        # prediction (a short b-roll loop etc. would otherwise desync it).
        thumb_n = len(clip_paths) - len(segments)
        measured = [probe_duration(p, cfg) for p in clip_paths]
        for k, (p, m) in enumerate(zip(clip_paths, measured)):
            planned = clip_durs[k]
            if m and planned and abs(m - planned) > max(0.4, 0.15 * planned):
                log.warning("clip %d: planned %.2fs but rendered %.2fs (streams: %s)", k, planned, m,
                            _stream_durations(p, cfg))
        clip_durs = [m if m and m > 0.2 else clip_durs[k] for k, m in enumerate(measured)]
        tl = _tl.retime(tl, clip_durs[thumb_n:]) if thumb_n >= 0 else tl

        # per-boundary transition kinds from the timeline. A leading "dissolve"
        # covers the poster -> scene 0.
        seg_tx = tl.transitions
        transitions = (["dissolve"] + seg_tx) if len(clip_paths) == len(segments) + 1 else seg_tx

        narration_mp4 = workdir / "narration.mp4"
        _assemble(ffmpeg, clip_paths, clip_durs, narration_mp4, cfg, transitions)
        total_dur = tl.total_s                 # timeline already nets the xfade overlaps

        # reconcile with the ASSEMBLED file — if xfade/ffmpeg landed elsewhere,
        # scale the timeline to it so meta["timeline"] never lies about sync.
        asm = playable_duration(narration_mp4, cfg)
        if asm > 1.0 and tl.total_s > 1.0 and abs(asm - tl.total_s) > 0.8:
            log.warning("assembled %.1fs != timeline %.1fs — rescaling timeline", asm, tl.total_s)
            k = asm / tl.total_s
            for s in tl.scenes:
                s.start = round(s.start * k, 3); s.end = round(s.end * k, 3)
                s.clip_s = round(s.clip_s * k, 3)
            tl.total_s = round(asm, 3)
            total_dur = tl.total_s

        n_imgs = sum(1 for p in seg_images if p)
        media_desc = f"{n_imgs} imgs" + (f", {n_broll} b-roll" if n_broll else "")
        bed, bed_credit = music.pick(cfg, int(script.get("cluster_id") or 0))
        if _bgm_usable(cfg, bed):
            _mix_bgm(ffmpeg, narration_mp4, bed, total_dur, out_path, cfg)
            script["bgm_credit"] = bed_credit            # the description credits the track actually used
            log.info("video rendered %s (%.1fs, %d segs, %s, +bgm %s)",
                     out_path.name, total_dur, total, media_desc, bed.name)
        else:
            shutil.move(str(narration_mp4), str(out_path))
            log.info("video rendered %s (%.1fs, %d segs, %s)",
                     out_path.name, total_dur, total, media_desc)

        # Last word on the length belongs to the FILE, both streams of it: whatever happened upstream, the
        # timeline and the reported duration must describe what a viewer will actually see.
        real = playable_duration(out_path, cfg)
        if real > 1.0 and abs(real - total_dur) > 0.8:
            log.warning("rendered file plays %.1fs but the timeline says %.1fs (%s) — trusting the file",
                        real, total_dur, _stream_durations(out_path, cfg))
            k = real / total_dur if total_dur > 0 else 1.0
            for s in tl.scenes:
                s.start = round(s.start * k, 3); s.end = round(s.end * k, 3)
                s.clip_s = round(s.clip_s * k, 3)
            tl.total_s = round(real, 3)
            total_dur = real

        return RenderResult(out_path, round(total_dur, 2), total, tl)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _bgm_usable(cfg: Settings, bed: Path | None = None) -> bool:
    if not cfg.bgm_enabled:
        return False
    bed = bed or Path(cfg.bgm_path or "")
    if not bed.name or not bed.exists():
        log.warning("BGM_ENABLED but the track was not found: %s", bed or cfg.bgm_path)
        return False
    return True


def _mix_bgm(ffmpeg: str, video_in: Path, bgm: Path, duration: float, out_path: Path, cfg: Settings) -> None:
    fade = max(0.0, float(cfg.bgm_fade_seconds))
    fade_start = max(0.0, duration - fade)
    bed = (
        f"[1:a]volume={cfg.bgm_volume_db}dB,afade=t=in:st=0:d={min(fade, 1.5):.2f},"
        f"afade=t=out:st={fade_start:.2f}:d={fade:.2f}[bed]"
    )
    if cfg.bgm_duck:
        filt = (f"{bed};[bed][0:a]sidechaincompress=threshold=0.02:ratio=12:attack=8:release=350[ducked];"
                f"[0:a][ducked]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")
    else:
        filt = f"{bed};[0:a][bed]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]"
    base = [ffmpeg, "-y", "-loglevel", "error",
            "-i", str(video_in), "-stream_loop", "-1", "-i", str(bgm),
            "-filter_complex", filt, "-map", "0:v", "-map", "[a]",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart"]
    _run([*base, "-shortest", str(out_path)])

    # `-shortest` ends the file with its shortest stream, so a narration file whose video is short (the 2026-09-23
    # incident: video 33.5s, audio 59.9s) came out cut to a third of the story. Mixing music must never shorten
    # the video: if it did, mix again without `-shortest` and keep every frame that went in.
    before, after = playable_duration(video_in, cfg), playable_duration(out_path, cfg)
    if before > 1.0 and after > 0 and before - after > 0.5:
        log.warning("bgm mix shortened the video %.1fs -> %.1fs (%s) — mixing again without -shortest",
                    before, after, _stream_durations(video_in, cfg))
        _run([*base, str(out_path)])


def _ffprobe_bin(cfg: Settings) -> str | None:
    cand = [(cfg.ffmpeg_path or "ffmpeg").replace("ffmpeg", "ffprobe"),
            shutil.which("ffprobe") or "",
            str(Path(shutil.which(cfg.ffmpeg_path or "ffmpeg") or "").parent / "ffprobe")]
    for c in cand:
        if c and (shutil.which(c) or Path(c).exists()):
            return c
    return None


def _stream_durations(path: Path, cfg: Settings | None = None) -> str:
    """'video=1.5s audio=5.2s' — the two streams of one clip, for the logs."""
    exe = _ffprobe_bin(cfg or settings)
    if not exe:
        return "n/a"
    try:
        out = subprocess.run([exe, "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json", str(path)],
                             capture_output=True, text=True, timeout=25)
        return " ".join(f"{s.get('codec_type')}={float(s.get('duration', 0)):.1f}s"
                        for s in json.loads(out.stdout).get("streams", []))
    except Exception:
        return "n/a"


def stream_seconds(path: Path, cfg: Settings | None = None) -> dict[str, float]:
    """{'video': 33.5, 'audio': 59.9} — the length of each stream; a stream that cannot be read is missing."""
    exe = _ffprobe_bin(cfg or settings)
    out: dict[str, float] = {}
    if not exe:
        return out
    try:
        r = subprocess.run([exe, "-v", "error", "-show_entries", "stream=codec_type,duration",
                            "-of", "json", str(path)], capture_output=True, text=True, timeout=25)
        for s in json.loads(r.stdout).get("streams", []):
            try:
                out[str(s.get("codec_type"))] = float(s.get("duration"))
            except (TypeError, ValueError):
                continue
    except Exception:
        return {}
    return out


def playable_duration(path: Path, cfg: Settings | None = None) -> float:
    """How long the file actually PLAYS: the SHORTER of its two streams.

    Not the container's duration. A join whose video ran out early (reproduced locally, 2026-09-23) reads
    video=33.5s audio=59.9s, and the container reports 59.9s — so every length guard passed, the music mix's
    `-shortest` then cut the file to 33.5s, and half the video was gone with nothing flagged."""
    st = stream_seconds(path, cfg)
    have = [v for v in (st.get("video", 0.0), st.get("audio", 0.0)) if v > 0]
    return min(have) if have else probe_duration(path, cfg)


def probe_duration(path: Path, cfg: Settings | None = None) -> float:
    cfg = cfg or settings
    exe = _ffprobe_bin(cfg)
    if not exe:
        return 0.0
    try:
        out = subprocess.run(
            [exe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=25,
        )
        return float(json.loads(out.stdout)["format"]["duration"])
    except Exception:
        return 0.0
