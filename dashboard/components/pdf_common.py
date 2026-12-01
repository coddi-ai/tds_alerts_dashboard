"""What every Coddi PDF shares: the page-1 header (title block + logos) and the logos themselves.

The oil report (A4 portrait) and the fleet summary (A4 landscape) both open with `build_header`, so a
change to the logo slot or to how it falls back applies to both.

Logos (requirements 17-19):
  * the client logo comes first and the Coddi logo sits to its right, in the top-right slot;
  * each one fits a slot of at most `LOGO_MAX_H` x `LOGO_MAX_W` (40 x 120 px = 30 x 90 pt) and keeps its
    aspect ratio: it is only ever scaled by one factor;
  * both are embedded in the PDF (read from disk, shrunk once and handed to ReportLab as bytes), so
    nothing is fetched while exporting and a network or file problem cannot fail the download;
  * a logo that cannot be seen on a white page (ENEX's is white on transparent, made for the dark top
    bar) is printed the way the app shows it: on a dark chip in the header colour, inside the same slot;
  * a client with no logo (no file, or an unreadable one) shows its NAME as text in the same slot.
    A missing Coddi logo is simply omitted. Neither ever blocks the PDF.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Flowable, Paragraph, Spacer, Table, TableStyle

from src.utils.logger import get_logger

logger = get_logger(__name__)

# 1 px = 0.75 pt (96 dpi): the requirement's 120 x 40 px slot.
LOGO_MAX_H = 40 * 0.75
LOGO_MAX_W = 120 * 0.75
LOGO_GAP = 16 * 0.75
# A logo is embedded at up to this many times its printed size: crisp in print, a few KB in the file.
EMBED_SCALE = 4

_DASHBOARD = Path(__file__).resolve().parents[1]
CLIENT_LOGO_DIR = _DASHBOARD / "logos"                  # {client in lower case}.png|jpg|jpeg
CODDI_LOGO = _DASHBOARD / "assets" / "pdf" / "coddi_logo.png"
LOGO_EXTENSIONS = (".png", ".jpg", ".jpeg")

# Opaque pixels brighter than this on average disappear on the white page.
INVISIBLE_ON_WHITE_LUMA = 0.92
# The app's dark header (dashboard/logos/README.md): the backing of a logo made for it.
DARK_CHIP = (26, 37, 46, 255)                           # #1a252f
CHIP_PAD_X = 0.22                                       # padding as a share of the logo's height
CHIP_PAD_Y = 0.16
CHIP_RADIUS = 0.22


@dataclass(frozen=True)
class PdfLogos:
    """The header's logos: file paths (checked when the PDF is drawn) and the client name for the fallback."""
    client_name: str = ""
    client_logo: Optional[Path] = None
    coddi_logo: Optional[Path] = None


NO_LOGOS = PdfLogos()


def find_client_logo(client, directory: Path = CLIENT_LOGO_DIR) -> Optional[Path]:
    """The client's logo file (`{client}.png|jpg|jpeg`, lower case), or None when none was provided."""
    name = str(client or "").strip().lower()
    if not name or any(sep in name for sep in "/\\") or name.startswith("."):
        return None
    for extension in LOGO_EXTENSIONS:
        path = Path(directory) / f"{name}{extension}"
        if path.is_file():
            return path
    return None


def resolve_logos(client, *, client_dir: Path = CLIENT_LOGO_DIR, coddi_logo: Optional[Path] = CODDI_LOGO) -> PdfLogos:
    """The logos of `client`'s PDFs: its own file when there is one, and the Coddi static asset."""
    return PdfLogos(
        client_name=str(client or "").strip().upper(),
        client_logo=find_client_logo(client, client_dir),
        coddi_logo=Path(coddi_logo) if coddi_logo and Path(coddi_logo).is_file() else None,
    )


# ---------------------------------------------------------------------------
# Loading: any failure means "no logo", never an exception
# ---------------------------------------------------------------------------


def _luma(pixel) -> float:
    red, green, blue = pixel[:3]
    return (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 255


def _visible_on_white(image) -> bool:
    """False for a logo drawn in white (or nearly) on a transparent background: on paper it is blank."""
    rgba = image.convert("RGBA")
    small = rgba.copy()
    small.thumbnail((64, 64))
    raw = small.tobytes()                                       # RGBA, 4 bytes a pixel
    pixels = [raw[i:i + 4] for i in range(0, len(raw), 4) if raw[i + 3] > 32]
    if not pixels:
        return False
    return sum(_luma(p) for p in pixels) / len(pixels) < INVISIBLE_ON_WHITE_LUMA


def _on_dark_chip(image):
    """`image` (a light logo on transparent) placed on a dark rounded chip, so it shows on white paper."""
    from PIL import Image as PilImage, ImageDraw

    width, height = image.size
    pad_x, pad_y = round(height * CHIP_PAD_X), round(height * CHIP_PAD_Y)
    size = (width + 2 * pad_x, height + 2 * pad_y)
    scale = 4                                           # drawn large and shrunk back: smooth corners
    mask = PilImage.new("L", (size[0] * scale, size[1] * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] * scale - 1, size[1] * scale - 1),
                                           radius=round(height * CHIP_RADIUS * scale), fill=255)
    mask = mask.resize(size, PilImage.LANCZOS)
    chip = PilImage.new("RGBA", size, DARK_CHIP[:3] + (0,))
    chip.paste(PilImage.new("RGBA", size, DARK_CHIP), (0, 0), mask)
    chip.alpha_composite(image, (pad_x, pad_y))
    return chip


def load_logo(path: Optional[Path], *, ensure_visible: bool = False) -> Optional[Tuple[ImageReader, float, float]]:
    """`(embedded image, width pt, height pt)` of a logo scaled into its box, or None when it cannot be used.

    The width/height keep the file's proportions (one scale factor for both, never above 1 so a small logo
    is not blown up past the box). Transparent margins are trimmed so the box is filled by the mark itself.
    With `ensure_visible`, a logo that would vanish on white paper gets a dark chip behind it (the chip is
    part of the image, so the whole thing stays inside the box)."""
    if not path:
        return None
    try:
        from PIL import Image as PilImage

        with PilImage.open(path) as source:
            image = source.convert("RGBA")
        alpha_box = image.getchannel("A").getbbox()
        if alpha_box is None:
            return None
        image = image.crop(alpha_box)
        if ensure_visible and not _visible_on_white(image):
            image = _on_dark_chip(image)
        width, height = image.size
        if width < 1 or height < 1:
            return None
        scale = min(LOGO_MAX_W / width, LOGO_MAX_H / height)
        draw_w, draw_h = width * scale, height * scale
        # embed at most EMBED_SCALE x the printed size
        target = (max(1, round(draw_w * EMBED_SCALE)), max(1, round(draw_h * EMBED_SCALE)))
        if target[0] < width:
            image = image.resize(target, PilImage.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=True)
        buffer.seek(0)
        return ImageReader(buffer), draw_w, draw_h
    except Exception:
        logger.warning("Logo %s could not be loaded for the PDF; it is omitted", path, exc_info=True)
        return None


# ---------------------------------------------------------------------------
# The header
# ---------------------------------------------------------------------------

_NAME_STYLE = ParagraphStyle("pdf_logo_name", fontName="Helvetica-Bold", fontSize=11, leading=13,
                             textColor=colors.HexColor("#111827"), alignment=TA_RIGHT)


class _EmbeddedImage(Flowable):
    """An already-loaded logo drawn at its own size."""

    def __init__(self, reader: ImageReader, width: float, height: float):
        super().__init__()
        self.reader, self.width, self.height = reader, width, height

    def wrap(self, availWidth, availHeight):
        return self.width, self.height

    def draw(self):
        self.canv.drawImage(self.reader, 0, 0, self.width, self.height, mask="auto")


def logo_strip(logos: PdfLogos) -> Optional[Tuple[Flowable, float]]:
    """`(flowable, width)` of the logo slot, or None when there is nothing at all to put in it."""
    from xml.sax.saxutils import escape

    cells: List = []
    widths: List[float] = []
    client = load_logo(logos.client_logo, ensure_visible=True)
    if client is not None:
        cells.append(_EmbeddedImage(*client))
        widths.append(client[1])
    elif logos.client_name:
        # the client's name stands in for its logo: the same slot, text instead of an image
        text = Paragraph(escape(logos.client_name), _NAME_STYLE)
        text_w = min(LOGO_MAX_W, max(text.wrap(LOGO_MAX_W, 1000)[0], 1))
        cells.append(text)
        widths.append(text_w)
    coddi = load_logo(logos.coddi_logo)
    if coddi is not None:
        cells.append(_EmbeddedImage(*coddi))
        widths.append(coddi[1])
    if not cells:
        return None
    columns, col_widths = [], []
    for index, (cell, width) in enumerate(zip(cells, widths)):
        if index:
            columns.append("")
            col_widths.append(LOGO_GAP)
        columns.append(cell)
        col_widths.append(width)
    strip = Table([columns], colWidths=col_widths)
    strip.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    strip.hAlign = "RIGHT"
    return strip, sum(col_widths)


def build_header(eyebrow: Paragraph, title: Paragraph, subtitle: Optional[Paragraph], logos: PdfLogos,
                 width: float, *, gap_eyebrow: float = 1 * mm, gap_title: float = 1.2 * mm) -> Table:
    """The first-page header: eyebrow, title and subtitle on the left, the logo slot on the right."""
    block: list = [eyebrow, Spacer(1, gap_eyebrow), title]
    if subtitle is not None:
        block += [Spacer(1, gap_title), subtitle]
    strip = logo_strip(logos)
    if strip is None:
        head = Table([[block]], colWidths=[width])
    else:
        slot, slot_w = strip
        gap = 4 * mm
        head = Table([[block, slot]], colWidths=[width - slot_w - gap, slot_w + gap])
        head.setStyle(TableStyle([("ALIGN", (1, 0), (1, 0), "RIGHT")]))
    head.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return head
