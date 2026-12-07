# bayo3-ps5-recomp — Umbran Triple-Moon procedural PS5 artwork & 4K auto-fit cover/logo compositor.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate clean procedural PS5 title artwork (icon0.png, pic0.png, pic1.png)."""

from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

from builder import APP_TITLE, PORT_SLUG, TITLE_ID


@dataclass
class ArtworkOptions:
    """User-supplied custom cover/logo composition options (never bundled in repo/AppImage)."""

    cover_image: Path | None = None
    logo_image: Path | None = None
    fit_mode: str = "cover"          # "cover" (fill/crop) or "contain" (blurred backdrop + fit)
    cover_zoom: float = 1.0          # 1.0 .. 2.5
    cover_offset_x: float = 0.0      # -0.5 .. +0.5
    cover_offset_y: float = 0.0      # -0.5 .. +0.5
    logo_scale: float = 0.86         # 0.25 .. 1.0 (fraction of icon0 width; 0.50x on 16:9 pic0)
    logo_offset_x: float = 0.0       # -0.5 .. +0.5
    logo_offset_y: float = 0.30      # -0.5 .. +0.5 (default lower-third on icon0)


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

ARTWORK_SPECS: dict[str, tuple[int, int]] = {
    "icon0.png": (512, 512),
    "pic0.png": (1920, 1080),
    "pic1.png": (1920, 1080),
}

# Umbran Triple-Moon palette (Obsidian / Amethyst Violet / Magenta Glow / Moonlit Gold).
PALETTE_BG_TOP = (19, 8, 36, 255)        # #130824
PALETTE_BG_BOTTOM = (7, 3, 15, 255)      # #07030F
PALETTE_GOLD = (246, 216, 137, 255)      # #F6D889
PALETTE_AMBER = (196, 155, 69, 255)      # #C49B45
PALETTE_VIOLET = (157, 78, 221, 255)     # #9D4EDD
PALETTE_MAGENTA = (224, 64, 251, 255)    # #E040FB
PALETTE_EMERALD = PALETTE_VIOLET         # backwards-compat symbol alias
PALETTE_CREAM = (247, 241, 255, 255)     # #F7F1FF


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)


def _encode_png_rgba(width: int, height: int, rows: list[bytes]) -> bytes:
    """Encode *rows* (each ``width * 4`` bytes) into a valid RGBA PNG byte stream."""
    raw = b"".join(b"\x00" + row for row in rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(raw, level=6)
    return (
        PNG_SIGNATURE
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def _lerp_rgba(c0: tuple[int, int, int, int], c1: tuple[int, int, int, int], t: float) -> bytes:
    inv = 1.0 - t
    return bytes(
        (
            int(c0[0] * inv + c1[0] * t),
            int(c0[1] * inv + c1[1] * t),
            int(c0[2] * inv + c1[2] * t),
            255,
        )
    )


def _render_pure_python_banner(width: int, height: int, variant: str) -> bytes:
    """Fast scanline-based procedural PNG generator using only Python stdlib."""
    gold_px = bytes(PALETTE_GOLD)
    amber_px = bytes(PALETTE_AMBER)
    violet_px = bytes(PALETTE_VIOLET)
    card_px = bytes((24, 12, 46, 255))

    border = max(4, min(width, height) // 64)
    accent_h = max(6, height // 40)
    card_x0 = width // 8
    card_x1 = width - card_x0
    card_y0 = height // 4
    card_y1 = height - card_y0
    emblem_x0 = width // 2 - min(width, height) // 7
    emblem_x1 = width // 2 + min(width, height) // 7
    emblem_y0 = height // 2 - min(width, height) // 9
    emblem_y1 = height // 2 + min(width, height) // 9

    rows: list[bytes] = []
    for y in range(height):
        t = y / max(1, height - 1)
        bg = (
            _lerp_rgba(PALETTE_BG_BOTTOM, PALETTE_BG_TOP, t)
            if variant == "pic0.png"
            else _lerp_rgba(PALETTE_BG_TOP, PALETTE_BG_BOTTOM, t)
        )
        if y < border or y >= height - border:
            row = gold_px * width
        elif y < border + accent_h or y >= height - border - accent_h:
            row = amber_px * border + violet_px * (width - 2 * border) + amber_px * border
        else:
            row_buf = bytearray(bg * width)
            if card_y0 <= y < card_y1:
                row_buf[card_x0 * 4 : card_x1 * 4] = card_px * (card_x1 - card_x0)
                if y < card_y0 + 3 or y >= card_y1 - 3:
                    row_buf[card_x0 * 4 : card_x1 * 4] = gold_px * (card_x1 - card_x0)
            if emblem_y0 <= y < emblem_y1:
                row_buf[emblem_x0 * 4 : emblem_x1 * 4] = violet_px * (emblem_x1 - emblem_x0)
            row_buf[0 : border * 4] = gold_px * border
            row_buf[(width - border) * 4 : width * 4] = gold_px * border
            row = bytes(row_buf)
        rows.append(row)

    return _encode_png_rgba(width, height, rows)


def _draw_umbran_triple_moon(draw, cx: int, cy: int, radius: int, *, draw_text_band: bool = True) -> None:
    """Draw procedural Umbran Triple-Moon Seal in obsidian, amethyst, and moonlit gold."""
    r_outer = radius
    r_inner = int(r_outer * 0.80)
    stroke_gold = max(3, r_outer // 18)
    stroke_violet = max(2, r_outer // 24)

    # Outer obsidian disc + moonlit gold circle + magenta-violet inner ring
    draw.ellipse(
        [cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer],
        fill=(14, 7, 26, 240),
        outline=PALETTE_GOLD,
        width=stroke_gold,
    )
    draw.arc(
        [cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner],
        start=20,
        end=340,
        fill=PALETTE_VIOLET,
        width=stroke_violet,
    )

    # Arcane crosshairs + diagonal diamond points
    tick = int(r_outer * 0.92)
    draw.line([(cx, cy - tick), (cx, cy + tick)], fill=(196, 155, 69, 130), width=max(1, stroke_violet // 2))
    draw.line([(cx - tick, cy), (cx + tick, cy)], fill=(196, 155, 69, 130), width=max(1, stroke_violet // 2))

    # Left and right flanking waxing/waning crescents
    side_r = int(r_outer * 0.32)
    side_dx = int(r_outer * 0.44)
    for sign in (-1, 1):
        scx = cx + sign * side_dx
        draw.ellipse(
            [scx - side_r, cy - side_r, scx + side_r, cy + side_r],
            outline=PALETTE_VIOLET,
            width=max(2, stroke_violet),
        )
        draw.arc(
            [scx - int(side_r * 0.85), cy - int(side_r * 0.85), scx + int(side_r * 0.85), cy + int(side_r * 0.85)],
            start=210 if sign < 0 else 30,
            end=150 if sign < 0 else 330,
            fill=PALETTE_GOLD,
            width=max(2, stroke_violet),
        )

    # Central full/crescent witch-moon seal
    c_r = int(r_outer * 0.40)
    draw.ellipse(
        [cx - c_r, cy - c_r, cx + c_r, cy + c_r],
        fill=(32, 14, 58, 235),
        outline=PALETTE_GOLD,
        width=max(2, stroke_violet),
    )
    pts: list[tuple[float, float]] = []
    for deg in range(-55, 120, 5):
        rad = math.radians(deg)
        pts.append((cx + math.cos(rad) * c_r * 0.72, cy + math.sin(rad) * c_r * 0.72))
    for deg in range(115, -60, -5):
        rad = math.radians(deg)
        pts.append((cx - c_r * 0.22 + math.cos(rad) * c_r * 0.54, cy + math.sin(rad) * c_r * 0.54))
    if len(pts) >= 3:
        draw.polygon(pts, fill=PALETTE_GOLD, outline=PALETTE_AMBER)

    if draw_text_band:
        jewel_r = max(3, r_outer // 18)
        for jx, jy in ((cx, cy - r_outer), (cx + r_outer, cy), (cx, cy + r_outer), (cx - r_outer, cy)):
            draw.ellipse([jx - jewel_r, jy - jewel_r, jx + jewel_r, jy + jewel_r], fill=PALETTE_MAGENTA, outline=PALETTE_GOLD)


def _render_with_pillow(width: int, height: int, variant: str) -> bytes:
    """Rich procedural Umbran Triple-Moon PS5 artwork via Pillow driven by port_config.json."""
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGBA", (width, height), PALETTE_BG_TOP)
    draw = ImageDraw.Draw(img)

    # Vertical deep obsidian-amethyst gradient.
    top = PALETTE_BG_BOTTOM if variant == "pic0.png" else PALETTE_BG_TOP
    bot = PALETTE_BG_TOP if variant == "pic0.png" else PALETTE_BG_BOTTOM
    for y in range(height):
        t = y / max(1, height - 1)
        color = (
            int(top[0] * (1.0 - t) + bot[0] * t),
            int(top[1] * (1.0 - t) + bot[1] * t),
            int(top[2] * (1.0 - t) + bot[2] * t),
            255,
        )
        draw.line([(0, y), (width, y)], fill=color)

    # Subtle diagonal amethyst & magenta arcane beams.
    step = max(32, width // 14)
    for x in range(-height, width + height, step):
        draw.line([(x, height), (x + height // 2, 0)], fill=(157, 78, 221, 26), width=max(2, width // 256))

    # Double-beveled gothic gold & amethyst frame.
    pad = max(8, min(width, height) // 48)
    draw.rectangle([pad, pad, width - pad - 1, height - pad - 1], outline=PALETTE_GOLD, width=max(3, pad // 3))
    inner = pad * 2
    draw.rectangle(
        [inner, inner, width - inner - 1, height - inner - 1],
        outline=PALETTE_VIOLET,
        width=max(2, pad // 5),
    )

    # Central Umbran Triple-Moon medallion (pic1 stays backdrop-clean).
    cx, cy = width // 2, int(height * (0.43 if variant == "icon0.png" else 0.44))
    r_outer = int(min(width, height) * (0.28 if variant == "icon0.png" else 0.26))
    _draw_umbran_triple_moon(draw, cx, cy, r_outer)

    def _load_font(size: int):
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()

    title_size = max(24, min(width, height) // (8 if variant == "icon0.png" else 11))
    sub_size = max(14, title_size // 2)
    font_title = _load_font(title_size)
    font_sub = _load_font(sub_size)

    if variant == "icon0.png":
        headline = f"{PORT_SLUG.upper()} PS5"
        subtitle = TITLE_ID
    elif variant == "pic0.png":
        headline = APP_TITLE.upper()
        subtitle = f"PS5 NATIVE RECOMPILATION  |  {TITLE_ID}  |  1440P 60 FPS"
    else:
        headline = f"{PORT_SLUG.upper()}-PS5-RECOMP"
        subtitle = f"UMBRAN EDITION  |  DUALSENSE  |  {TITLE_ID}"

    draw.text((cx, int(height * 0.77)), headline, fill=PALETTE_CREAM, font=font_title, anchor="mm")
    draw.text((cx, int(height * 0.87)), subtitle, fill=PALETTE_GOLD, font=font_sub, anchor="mm")

    import io

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _fit_cover_image(
    cover_rgba,
    target_w: int,
    target_h: int,
    *,
    fit_mode: str = "cover",
    zoom: float = 1.0,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
):
    """Resize and frame a user-supplied cover image onto a (target_w, target_h) RGBA canvas."""
    from PIL import Image, ImageFilter

    zoom = max(1.0, min(2.5, float(zoom)))
    offset_x = max(-0.5, min(0.5, float(offset_x)))
    offset_y = max(-0.5, min(0.5, float(offset_y)))

    src_w, src_h = cover_rgba.size
    if fit_mode == "contain":
        # Blurred full-bleed backdrop + sharp centered image.
        scale_bg = max(target_w / max(1, src_w), target_h / max(1, src_h))
        bg = cover_rgba.resize(
            (max(1, int(round(src_w * scale_bg))), max(1, int(round(src_h * scale_bg)))),
            Image.Resampling.LANCZOS,
        )
        bx0 = (bg.width - target_w) // 2
        by0 = (bg.height - target_h) // 2
        canvas = bg.crop((bx0, by0, bx0 + target_w, by0 + target_h)).filter(ImageFilter.GaussianBlur(radius=24))
        fg_scale = min(target_w / max(1, src_w), target_h / max(1, src_h)) * zoom
        fg_w = max(1, int(round(src_w * fg_scale)))
        fg_h = max(1, int(round(src_h * fg_scale)))
        fg = cover_rgba.resize((fg_w, fg_h), Image.Resampling.LANCZOS)
        px = (target_w - fg_w) // 2 + int(round(offset_x * target_w))
        py = (target_h - fg_h) // 2 + int(round(offset_y * target_h))
        canvas.alpha_composite(fg, (px, py))
        return canvas

    # Default "cover" mode: full-bleed center crop with zoom & pan offsets.
    scale = max(target_w / max(1, src_w), target_h / max(1, src_h)) * zoom
    rw = max(target_w, int(round(src_w * scale)))
    rh = max(target_h, int(round(src_h * scale)))
    resized = cover_rgba.resize((rw, rh), Image.Resampling.LANCZOS)
    max_dx = rw - target_w
    max_dy = rh - target_h
    cx = int(round((0.5 - offset_x) * max_dx))
    cy = int(round((0.5 - offset_y) * max_dy))
    cx = max(0, min(max_dx, cx))
    cy = max(0, min(max_dy, cy))
    return resized.crop((cx, cy, cx + target_w, cy + target_h))


def _overlay_logo(
    canvas,
    logo_rgba,
    *,
    scale_frac: float,
    offset_x: float,
    offset_y: float,
    add_bottom_vignette: bool = True,
) -> None:
    """Composite a transparent user-supplied logo with soft drop shadow onto *canvas*."""
    from PIL import Image, ImageDraw, ImageFilter

    w, h = canvas.size
    if add_bottom_vignette:
        vig = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        vdraw = ImageDraw.Draw(vig)
        y_start = int(h * 0.56)
        span = max(1, h - y_start)
        for y in range(y_start, h):
            alpha = int(165 * ((y - y_start) / span) ** 1.4)
            vdraw.line([(0, y), (w, y)], fill=(0, 0, 0, alpha))
        canvas.alpha_composite(vig)

    scale_frac = max(0.20, min(1.0, float(scale_frac)))
    lw, lh = logo_rgba.size
    max_w = int(round(w * scale_frac))
    max_h = int(round(h * 0.48))
    ratio = min(max_w / max(1, lw), max_h / max(1, lh))
    nw = max(1, int(round(lw * ratio)))
    nh = max(1, int(round(lh * ratio)))
    logo_resized = logo_rgba.resize((nw, nh), Image.Resampling.LANCZOS)

    cx = int(round(w * (0.5 + max(-0.5, min(0.5, float(offset_x))))))
    cy = int(round(h * (0.5 + max(-0.5, min(0.5, float(offset_y))))))
    px = max(8, min(w - nw - 8, cx - nw // 2))
    py = max(8, min(h - nh - 8, cy - nh // 2))

    # Subtle drop shadow behind the logo for high contrast on bright covers.
    alpha_mask = logo_resized.getchannel("A")
    shadow = Image.new("RGBA", (nw, nh), (0, 0, 0, 180))
    shadow.putalpha(alpha_mask)
    pad = max(6, nw // 40)
    sh_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sh_layer.paste(shadow, (px, min(h - nh, py + pad // 2)))
    sh_layer = sh_layer.filter(ImageFilter.GaussianBlur(radius=max(3, pad // 2)))
    canvas.alpha_composite(sh_layer)
    canvas.alpha_composite(logo_resized, (px, py))


def compose_custom_artwork(out_dir: Path, options: ArtworkOptions) -> dict[str, Path]:
    """Compose PS5 ``icon0.png`` (512x512), ``pic0.png`` (1920x1080), and ``pic1.png`` (1920x1080)
    from user-supplied cover and/or logo files."""
    import io
    from PIL import Image

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    cover_im = (
        Image.open(options.cover_image).convert("RGBA")
        if options.cover_image is not None and Path(options.cover_image).is_file()
        else None
    )
    logo_im = (
        Image.open(options.logo_image).convert("RGBA")
        if options.logo_image is not None and Path(options.logo_image).is_file()
        else None
    )
    if cover_im is None and logo_im is None:
        return generate_port_artwork(out_path)

    written: dict[str, Path] = {}
    for filename, (width, height) in ARTWORK_SPECS.items():
        if cover_im is not None:
            eff_zoom = options.cover_zoom * (1.06 if filename == "icon0.png" else 1.0)
            canvas = _fit_cover_image(
                cover_im,
                width,
                height,
                fit_mode=options.fit_mode,
                zoom=eff_zoom,
                offset_x=options.cover_offset_x,
                offset_y=options.cover_offset_y,
            )
        else:
            canvas = Image.open(io.BytesIO(_render_with_pillow(width, height, filename))).convert("RGBA")

        if logo_im is not None:
            if filename == "icon0.png":
                _overlay_logo(
                    canvas,
                    logo_im,
                    scale_frac=options.logo_scale,
                    offset_x=options.logo_offset_x,
                    offset_y=options.logo_offset_y,
                    add_bottom_vignette=True,
                )
            elif filename == "pic0.png":
                pic_ox = options.logo_offset_x if options.logo_offset_x != 0.0 else -0.26
                pic_oy = options.logo_offset_y if options.logo_offset_y != 0.30 else 0.28
                _overlay_logo(
                    canvas,
                    logo_im,
                    scale_frac=max(0.24, min(0.65, options.logo_scale * 0.50)),
                    offset_x=pic_ox,
                    offset_y=pic_oy,
                    add_bottom_vignette=True,
                )

        buf = io.BytesIO()
        canvas.save(buf, format="PNG", optimize=True)
        target = out_path / filename
        target.write_bytes(buf.getvalue())
        written[filename] = target

    return written


def generate_port_artwork(
    out_dir: Path,
    *,
    use_pillow: bool = True,
    options: ArtworkOptions | None = None,
) -> dict[str, Path]:
    """Generate ``icon0.png`` (512x512), ``pic0.png`` (1920x1080), and ``pic1.png`` (1920x1080)."""
    if options is not None and (options.cover_image is not None or options.logo_image is not None):
        return compose_custom_artwork(out_dir, options)

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    pillow_available = False
    if use_pillow:
        try:
            import PIL.Image  # noqa: F401
            pillow_available = True
        except ImportError:
            pillow_available = False

    written: dict[str, Path] = {}
    for filename, (width, height) in ARTWORK_SPECS.items():
        if pillow_available:
            data = _render_with_pillow(width, height, filename)
        else:
            data = _render_pure_python_banner(width, height, filename)
        target = out_path / filename
        target.write_bytes(data)
        written[filename] = target
    return written


def generate_umbran_builder_assets(assets_dir: Path) -> dict[str, Path]:
    """Generate procedural builder GUI assets: builder-icon.png (256x256), check.png, chevron.png."""
    from PIL import Image, ImageDraw

    assets = Path(assets_dir)
    assets.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    # 1. builder-icon.png (256x256 Umbran Triple-Moon shield emblem with transparent corners)
    icon_sz = 256
    icon = Image.new("RGBA", (icon_sz, icon_sz), (0, 0, 0, 0))
    idraw = ImageDraw.Draw(icon)
    idraw.rounded_rectangle([10, 10, icon_sz - 11, icon_sz - 11], radius=48, fill=(14, 7, 26, 255), outline=PALETTE_GOLD, width=6)
    idraw.rounded_rectangle([20, 20, icon_sz - 21, icon_sz - 21], radius=40, outline=PALETTE_VIOLET, width=3)
    _draw_umbran_triple_moon(idraw, icon_sz // 2, icon_sz // 2, 84)
    icon_path = assets / "builder-icon.png"
    icon.save(icon_path, format="PNG", optimize=True)
    written["builder-icon.png"] = icon_path

    # 2. check.png (24x24 crisp Umbran obsidian-gold checkmark on transparent bg)
    chk = Image.new("RGBA", (24, 24), (0, 0, 0, 0))
    cdraw = ImageDraw.Draw(chk)
    cdraw.line([(5, 12), (10, 17), (19, 7)], fill=(12, 8, 20, 255), width=4, joint="curve")
    cdraw.line([(5, 12), (10, 17), (19, 7)], fill=PALETTE_GOLD, width=2, joint="curve")
    chk_path = assets / "check.png"
    chk.save(chk_path, format="PNG", optimize=True)
    written["check.png"] = chk_path

    # 3. chevron.png (24x24 downward moonlit-gold chevron on transparent bg)
    chev = Image.new("RGBA", (24, 24), (0, 0, 0, 0))
    vdraw = ImageDraw.Draw(chev)
    vdraw.line([(6, 9), (12, 15), (18, 9)], fill=PALETTE_GOLD, width=3, joint="curve")
    chev_path = assets / "chevron.png"
    chev.save(chev_path, format="PNG", optimize=True)
    written["chevron.png"] = chev_path

    return written
