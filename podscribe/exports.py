"""EPUB 3 for Apple Books, mobile PDF and a plain Markdown transcript."""
import io
import os
import re
import uuid
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED

from podscribe.reading import clock, sections
from podscribe.srt_formatter import sentences_to_srt


def safe(value):
    return escape(re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', '', value))


def chapters(book):
    for i, group in enumerate(sections(book['raw'])):
        edit = book['edits'][i] if i < len(book['edits']) else None
        name = edit['title'] if edit else f'第 {i+1} 节 · 原稿'
        summary = edit['summary'] if edit else ''
        turns = []
        for n, turn in enumerate(group):
            text = edit['paragraphs'][n] if edit else turn['text']
            where = clock(turn['ms']) if book['raw']['sentences'] else ''
            label = '  '.join(filter(None, [where, turn['speaker']]))
            turns.append((label, text))
        yield name, summary, turns


def markdown(book):
    lines = ['# ' + book['title'], book['url'], '## 转写原稿']
    for group in sections(book['raw']):
        for turn in group:
            where = clock(turn['ms']) if book['raw']['sentences'] else ''
            label = ' '.join(filter(None, [where, turn['speaker']]))
            if label:
                lines.append('**' + label + '**')
            lines.append(turn['text'])
    return ('\n\n'.join(lines) + '\n').encode()


CSS = """
body{line-height:1.85;font-family:serif;margin:4%;overflow-wrap:anywhere}
h1,h2{line-height:1.4;break-after:avoid;font-weight:600}
h1{font-size:1.65em;margin:1em 0 .9em} h2{font-size:1.18em}
p{margin:0 0 1.25em;orphans:2;widows:2}
.tag,.cue{font-family:sans-serif;font-size:.78em;letter-spacing:.05em;
opacity:.8;break-after:avoid;margin:0 0 .45em}
.tag{border-top:.18em solid #399583;padding-top:1em;letter-spacing:.16em}
.summary{padding-left:.9em;border-left:.16em solid #399583;margin:0 0 2em}
a{color:inherit;text-decoration:underline}li{margin:.75em 0}
"""


def xhtml(title, body):
    return ('<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
            'lang="zh-CN" xml:lang="zh-CN"><head><title>' + safe(title) + '</title>'
            '<link rel="stylesheet" href="style.css" type="text/css"/></head><body>'
            + body + '</body></html>')


def epub(book):
    uid = uuid.uuid5(uuid.NAMESPACE_URL, book['url']).urn
    modified = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    title = safe(book['title'])
    out = io.BytesIO()
    with ZipFile(out, 'w', ZIP_DEFLATED) as z:
        z.writestr('mimetype', 'application/epub+zip', compress_type=ZIP_STORED)
        z.writestr('META-INF/container.xml',
                   '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="EPUB/package.opf" '
                   'media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr('EPUB/style.css', CSS)
        items = ['<item id="css" href="style.css" media-type="text/css"/>',
                 '<item id="nav" href="index.xhtml" media-type="application/xhtml+xml" properties="nav"/>']
        spine = ['<itemref idref="nav"/>']
        links = []
        for i, (name, summary, turns) in enumerate(chapters(book), 1):
            parts = [f'<p class="tag">PODSCRIBE　/　{i:02}</p><h1>{safe(name)}</h1>']
            if summary:
                parts.append(f'<p class="summary">{safe(summary)}</p>')
            for label, text in turns:
                if label:
                    parts.append(f'<p class="cue">{safe(label)}</p>')
                parts.append('<p>' + safe(text).replace('\n', '<br/>') + '</p>')
            page = f'c{i}.xhtml'
            z.writestr('EPUB/' + page, xhtml(name, ''.join(parts)))
            links.append(f'<li><a href="{page}">{safe(name)}</a></li>')
            items.append(f'<item id="c{i}" href="{page}" media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="c{i}"/>')
        intro = ('<p class="tag">PODSCRIBE　/　播客阅读</p><h1>' + title + '</h1>'
                 + '<p><a href="' + safe(book['url']) + '">收听原节目</a></p>'
                 + '<p class="cue">机器转写与分段，引用前请核对音频。</p>'
                 + '<nav epub:type="toc"><h2>目录</h2><ol>' + ''.join(links) + '</ol></nav>')
        z.writestr('EPUB/index.xhtml', xhtml(book['title'], intro))
        z.writestr('EPUB/package.opf',
                   '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">'
                   '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                   f'<dc:identifier id="uid">{uid}</dc:identifier><dc:title>{title}</dc:title>'
                   '<dc:language>zh-CN</dc:language><dc:creator>PodScribe</dc:creator>'
                   f'<meta property="dcterms:modified">{modified}</meta></metadata>'
                   '<manifest>' + ''.join(items) + '</manifest><spine>' + ''.join(spine)
                   + '</spine></package>')
    return out.getvalue()


def pdf(book):
    from reportlab.lib.colors import HexColor
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate

    fonts = [os.getenv('PODSCRIBE_FONT'), '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
             'C:/Windows/Fonts/msyh.ttc', '/System/Library/Fonts/STHeiti Light.ttc']
    if 'ReaderCN' not in pdfmetrics.getRegisteredFontNames():
        font = next((p for p in fonts if p and Path(p).is_file()), None)
        if not font:
            raise FileNotFoundError('PODSCRIBE_FONT')
        pdfmetrics.registerFont(TTFont('ReaderCN', font))
    output = io.BytesIO()
    doc = SimpleDocTemplate(output, pagesize=(360, 610), title=book['title'], author='PodScribe',
                            leftMargin=21, rightMargin=21, topMargin=40, bottomMargin=30)
    def decorate(c, doc):
        c.setFillColor(HexColor('#146C64'))
        c.setFont('Helvetica-Bold', 9)
        c.drawString(25, 581, 'P O D S C R I B E')
        c.drawRightString(335, 581, f'{doc.page:02}')
        c.setStrokeColor(HexColor('#93BBB6'))
        c.line(25, 573, 335, 573)

    story = []
    def line(content, size, color, gap, keep=False):
        style = ParagraphStyle('reading', fontName='ReaderCN', fontSize=size, wordWrap='CJK',
                               leading=size * 1.6, textColor=HexColor(color), spaceAfter=gap,
                               keepWithNext=keep, allowWidows=False, allowOrphans=False)
        story.append(Paragraph(safe(content).replace('\n', '<br/>'), style))

    line(book['title'], 21, '#163936', 12)
    for i, (name, summary, turns) in enumerate(chapters(book), 1):
        line(f'{i:02}  /  {name}', 16, '#146C64', 7, True)
        if summary:
            line(summary, 12.5, '#416360', 15, True)
        for label, text in turns:
            if label:
                line(label, 10.5, '#146C64', 3, True)
            line(text, 14, '#202C2D', 15)
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return output.getvalue()


def render(book, fmt):
    if fmt == 'srt':
        if not book['raw']['sentences']:
            raise ValueError('No sentence timestamps')
        return sentences_to_srt(book['raw']['sentences']).encode()
    return {'epub': epub, 'md': markdown, 'pdf': pdf}[fmt](book)
