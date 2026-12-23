"""
The student ID card, drawn with ReportLab rather than HTML-to-PDF so both
faces come out at exactly credit-card size (CR80, 85.6 x 54 mm) and long
names are fitted to their space instead of breaking the layout.
"""
from io import BytesIO

from django.contrib.staticfiles import finders
from PIL import Image, ImageOps
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode import code128, qr
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

WIDTH, HEIGHT = 85.6 * mm, 53.98 * mm
NAVY, BLUE, AMBER = HexColor('#1e3a8a'), HexColor('#2563eb'), HexColor('#f59e0b')
INK, MUTED = HexColor('#111827'), HexColor('#64748b')
REGULAR, BOLD = 'Helvetica', 'Helvetica-Bold'


def _fit(text, font, sizes, width, max_lines):
    """(size, lines): the largest size in ``sizes`` at which ``text`` fits in
    ``max_lines``; at the smallest size the overflow ends in an ellipsis."""
    text = ' '.join(str(text).split())
    for size in sizes:
        lines = simpleSplit(text, font, size, width)
        if len(lines) <= max_lines and all(stringWidth(line, font, size) <= width for line in lines):
            return size, lines
    lines = simpleSplit(text, font, size, width)
    kept = lines[:max_lines]
    for index, line in enumerate(kept):
        cut = index == max_lines - 1 and len(lines) > max_lines
        if cut or stringWidth(line, font, size) > width:
            while line and stringWidth(line + '...', font, size) > width:
                line = line[:-1]
            kept[index] = line + '...'
    return size, kept


def _draw_lines(pdf, x, y, text, *, font=BOLD, sizes=(6,), width, max_lines=1, colour=INK, centred=False):
    """Draws downwards from baseline-top ``y``; returns the new ``y``."""
    size, lines = _fit(text, font, sizes, width, max_lines)
    pdf.setFillColor(colour)
    pdf.setFont(font, size)
    for line in lines:
        y -= size * 1.12
        (pdf.drawCentredString if centred else pdf.drawString)(x, y, line)
    return y


def _load_image(path, box=None):
    """An ImageReader for ``path``, centre-cropped to ``box``'s shape so a
    photo is never stretched. None if the file is missing or unreadable."""
    if not path:
        return None
    try:
        image = ImageOps.exif_transpose(Image.open(path))
        if box:
            ratio = box[0] / box[1]
            image = ImageOps.fit(image.convert('RGB'), (int(600 * ratio), 600))
        return ImageReader(image)
    except (OSError, ValueError):
        return None


def _photo_path(user):
    try:
        return user.avatar.path if user.avatar else None
    except (ValueError, NotImplementedError):
        return None


def _header(pdf, college_name, logo, band_title):
    pdf.setFillColor(NAVY)
    pdf.rect(0, HEIGHT - 11.5 * mm, WIDTH, 11.5 * mm, stroke=0, fill=1)
    text_x = 3 * mm
    if logo:
        pdf.setFillColor(white)
        pdf.circle(7 * mm, HEIGHT - 5.75 * mm, 4.9 * mm, stroke=0, fill=1)
        pdf.drawImage(logo, 2.5 * mm, HEIGHT - 10.25 * mm, 9 * mm, 9 * mm, mask='auto', preserveAspectRatio=True)
        text_x = 13.5 * mm
    size, lines = _fit(college_name.upper(), BOLD, (8, 7.5, 7, 6.5), WIDTH - text_x - 2.5 * mm, 2)
    pdf.setFillColor(white)
    pdf.setFont(BOLD, size)
    y = HEIGHT - 5.75 * mm + (len(lines) - 1) * size * 0.56 - size * 0.35
    for line in lines:
        pdf.drawString(text_x, y, line)
        y -= size * 1.12

    pdf.setFillColor(BLUE)
    pdf.rect(0, HEIGHT - 15.5 * mm, WIDTH, 4 * mm, stroke=0, fill=1)
    pdf.setFillColor(AMBER)
    pdf.rect(0, HEIGHT - 16.1 * mm, WIDTH, 0.6 * mm, stroke=0, fill=1)
    pdf.setFillColor(white)
    pdf.setFont(BOLD, 6.5)
    pdf.drawCentredString(WIDTH / 2, HEIGHT - 14.3 * mm, band_title)


def _front(pdf, student, context, logo):
    _header(pdf, context['college_name'], logo, 'STUDENT IDENTITY CARD')

    frame = (21 * mm, 26 * mm)
    x, y = 2.8 * mm, HEIGHT - 44.5 * mm
    photo = _load_image(_photo_path(student.user), frame)
    if photo:
        pdf.drawImage(photo, x, y, *frame)
    else:
        pdf.setFillColor(MUTED)
        pdf.setFont(REGULAR, 6)
        pdf.drawCentredString(x + frame[0] / 2, y + frame[1] / 2, 'PHOTO')
    pdf.setStrokeColor(NAVY)
    pdf.setLineWidth(1)
    pdf.rect(x, y, *frame, stroke=1, fill=0)

    left, width = 26.5 * mm, 39 * mm
    top = HEIGHT - 16.8 * mm
    name = student.user.get_full_name() or student.user.username
    name = name.upper()
    two_lines = _fit(name, BOLD, (9, 8, 7.2, 6.4), width, 2)[1]
    top = _draw_lines(
        pdf, left, top, name, width=width, colour=NAVY,
        **({'sizes': (6.4, 6, 5.6), 'max_lines': 3} if two_lines[-1].endswith('...')
           else {'sizes': (9, 8, 7.2, 6.4), 'max_lines': 2}),
    )
    programme = student.programme.name if student.programme else '-'
    for label, value, sizes, lines in (
        ('MATRIC NO.', student.matric_number, (7.6, 6.8, 6, 5.2), 1),
        ('PROGRAMME', programme, (6.2, 5.6, 5), 2),
        ('DEPARTMENT', student.department.name, (6.2, 5.6, 5), 2),
    ):
        top = _draw_lines(pdf, left, top - 0.5 * mm, label, font=REGULAR, sizes=(4.6,), width=width, colour=MUTED)
        top = _draw_lines(pdf, left, top, value, sizes=sizes, width=width, max_lines=lines)

    centre = 75.5 * mm
    code = qr.QrCodeWidget(student.matric_number, barBorder=0)
    x1, y1, x2, y2 = code.getBounds()
    size = 15 * mm
    drawing = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
    drawing.add(code)
    renderPDF.draw(drawing, pdf, centre - size / 2, HEIGHT - 33 * mm)
    top = HEIGHT - 34 * mm
    for label, value in (('LEVEL', student.get_level_display()), ('SESSION', context['session_name'])):
        top = _draw_lines(pdf, centre, top - 0.3 * mm, label, font=REGULAR, sizes=(4.6,), width=17 * mm, colour=MUTED, centred=True)
        top = _draw_lines(pdf, centre, top, value, sizes=(6.4, 5.6), width=17 * mm, centred=True)

    pdf.setFillColor(NAVY)
    pdf.rect(0, 0, WIDTH, 4.6 * mm, stroke=0, fill=1)
    pdf.setFillColor(white)
    pdf.setFont(REGULAR, 5)
    pdf.drawCentredString(
        WIDTH / 2, 1.6 * mm, f'Property of the college  |  Admitted {student.admission_session.name}',
    )


def _back(pdf, student, context, logo):
    _header(pdf, context['college_name'], logo, 'IMPORTANT INFORMATION')
    left, width = 3 * mm, WIDTH - 6 * mm
    top = _draw_lines(pdf, left, HEIGHT - 17 * mm, 'TERMS OF USE', sizes=(6.4,), width=width, colour=NAVY)
    for term in (
        '1. This card is the property of the college and is not transferable.',
        '2. It must be carried within the college premises and shown on request, including at examinations.',
        '3. Report a lost card to the Registrar immediately.',
        "4. If found, please return it to the College Registrar's Office.",
    ):
        top = _draw_lines(pdf, left, top, term, font=REGULAR, sizes=(5.2,), width=width, max_lines=2)

    top = _draw_lines(pdf, left, top - 1.2 * mm, 'IN CASE OF EMERGENCY', font=REGULAR, sizes=(4.6,), width=width, colour=MUTED)
    guardian = context.get('guardian')
    if guardian:
        top = _draw_lines(
            pdf, left, top, f'{guardian.full_name} ({guardian.get_relationship_display()})',
            sizes=(5.4, 5), width=42 * mm,
        )
        _draw_lines(pdf, left, top, guardian.phone_number, font=REGULAR, sizes=(5.4,), width=42 * mm)
    else:
        _draw_lines(pdf, left, top, '-', font=REGULAR, sizes=(5.4,), width=42 * mm)

    barcode = code128.Code128(student.matric_number, barWidth=0.22 * mm, barHeight=6 * mm, quiet=False)
    scale = min(1, 44 * mm / barcode.width)
    pdf.saveState()
    pdf.translate(left, 2.2 * mm)
    pdf.scale(scale, 1)
    barcode.drawOn(pdf, 0, 0)
    pdf.restoreState()

    centre = 66 * mm
    pdf.setStrokeColor(INK)
    pdf.setLineWidth(0.5)
    pdf.line(51 * mm, 9.6 * mm, 81 * mm, 9.6 * mm)
    top = _draw_lines(pdf, centre, 9.4 * mm, 'Authorized Signature', font=REGULAR, sizes=(4.8,), width=30 * mm, centred=True)
    if context.get('registrar_name'):
        top = _draw_lines(pdf, centre, top, context['registrar_name'], sizes=(5.6, 5), width=30 * mm, centred=True)
    _draw_lines(pdf, centre, top, 'Registrar', font=REGULAR, sizes=(5,), width=30 * mm, colour=MUTED, centred=True)


def render_id_card_pdf(student, context):
    """``context`` needs college_name, session_name, and optionally
    registrar_name and guardian. One A4 page: front, then back."""
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.setTitle(f'Student ID Card - {student.matric_number}')
    logo_path = finders.find('img/brand/logo1.png')
    logo = _load_image(logo_path) if logo_path else None

    page_width, page_height = A4
    x = (page_width - WIDTH) / 2
    for label, draw, y in (
        ('FRONT', _front, page_height - 25 * mm - HEIGHT),
        ('BACK', _back, page_height - 37 * mm - 2 * HEIGHT),
    ):
        pdf.setFillColor(MUTED)
        pdf.setFont(REGULAR, 8)
        pdf.drawString(x, y + HEIGHT + 2 * mm, label)
        pdf.saveState()
        pdf.translate(x, y)
        clip = pdf.beginPath()
        clip.rect(0, 0, WIDTH, HEIGHT)
        pdf.clipPath(clip, stroke=0, fill=0)
        draw(pdf, student, context, logo)
        pdf.restoreState()
        pdf.setStrokeColor(NAVY)
        pdf.setLineWidth(0.8)
        pdf.rect(x, y, WIDTH, HEIGHT, stroke=1, fill=0)

    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
