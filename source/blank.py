"""빈 HWPX 문서(A4, 바탕글 10pt)를 메모리에서 만들어 준다."""

import io
import time
import zipfile
from xml.sax.saxutils import escape

NS = (
    'xmlns:ha="http://www.hancom.co.kr/hwpml/2011/app" '
    'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" '
    'xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
    'xmlns:hc="http://www.hancom.co.kr/hwpml/2011/core" '
    'xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head" '
    'xmlns:hpf="http://www.hancom.co.kr/schema/2011/hpf" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'xmlns:opf="http://www.idpf.org/2007/opf/"'
)
DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
LANGS = ["HANGUL", "LATIN", "HANJA", "JAPANESE", "OTHER", "SYMBOL", "USER"]
FONTS = {"HANGUL": "함초롬바탕", "HANJA": "함초롬바탕", "JAPANESE": "함초롬바탕"}

VERSION = DECL + (
    '<hv:HCFVersion xmlns:hv="http://www.hancom.co.kr/hwpml/2011/version" '
    'tagetApplication="WORDPROCESSOR" major="5" minor="1" micro="0" buildNumber="1" '
    'os="1" xmlVersion="1.4" application="Hancom Office Hangul" appVersion="11, 0, 0, 0"/>'
)

CONTAINER = DECL + (
    '<ocf:container xmlns:ocf="urn:oasis:names:tc:opendocument:xmlns:container" '
    'xmlns:hpf="http://www.hancom.co.kr/schema/2011/hpf"><ocf:rootfiles>'
    '<ocf:rootfile full-path="Contents/content.hpf" media-type="application/hwpml-package+xml"/>'
    '<ocf:rootfile full-path="Preview/PrvText.txt" media-type="text/plain"/>'
    '</ocf:rootfiles></ocf:container>'
)

MANIFEST = DECL + '<odf:manifest xmlns:odf="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"/>'

SETTINGS = DECL + (
    '<ha:HWPApplicationSetting xmlns:ha="http://www.hancom.co.kr/hwpml/2011/app" '
    'xmlns:config="urn:oasis:names:tc:opendocument:xmlns:config:1.0">'
    '<ha:CaretPosition listIDRef="0" paraIDRef="0" pos="0"/></ha:HWPApplicationSetting>'
)


def content_hpf(title):
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return DECL + (
        f'<opf:package {NS} version="" unique-identifier="" id="">'
        f'<opf:metadata><opf:title>{escape(title)}</opf:title><opf:language>ko</opf:language>'
        f'<opf:meta name="CreatedDate" content="text">{now}</opf:meta>'
        f'<opf:meta name="ModifiedDate" content="text">{now}</opf:meta></opf:metadata>'
        '<opf:manifest>'
        '<opf:item id="header" href="Contents/header.xml" media-type="application/xml"/>'
        '<opf:item id="section0" href="Contents/section0.xml" media-type="application/xml"/>'
        '<opf:item id="settings" href="settings.xml" media-type="application/xml"/>'
        '</opf:manifest><opf:spine>'
        '<opf:itemref idref="header" linear="yes"/><opf:itemref idref="section0" linear="yes"/>'
        '</opf:spine></opf:package>'
    )


def _border(name, kind):
    return f'<hh:{name} type="{kind}" width="0.12 mm" color="#000000"/>'


def _border_fill(i, kind):
    return (
        f'<hh:borderFill id="{i}" threeD="0" shadow="0" centerLine="NONE" breakCellSeparateLine="0">'
        '<hh:slash type="NONE" Crooked="0" isCounter="0"/>'
        '<hh:backSlash type="NONE" Crooked="0" isCounter="0"/>'
        + _border("leftBorder", kind) + _border("rightBorder", kind)
        + _border("topBorder", kind) + _border("bottomBorder", kind)
        + '<hh:diagonal type="SOLID" width="0.1 mm" color="#000000"/>'
        '</hh:borderFill>'
    )


def _char_pr(i, height, bold=False):
    langs = lambda v: " ".join(f'{l.lower()}="{v}"' for l in LANGS)  # noqa: E731
    return (
        f'<hh:charPr id="{i}" height="{height}" textColor="#000000" shadeColor="none" '
        'useFontSpace="0" useKerning="0" symMark="NONE" borderFillIDRef="1">'
        f'<hh:fontRef {langs(0)}/><hh:ratio {langs(100)}/><hh:spacing {langs(0)}/>'
        f'<hh:relSz {langs(100)}/><hh:offset {langs(0)}/>'
        + ('<hh:bold/>' if bold else '')
        + '<hh:underline type="NONE" shape="SOLID" color="#000000"/>'
        '<hh:strikeout shape="NONE" color="#000000"/><hh:outline type="NONE"/>'
        '<hh:shadow type="NONE" color="#B2B2B2" offsetX="10" offsetY="10"/></hh:charPr>'
    )


def _para_pr(i, align):
    return (
        f'<hh:paraPr id="{i}" tabPrIDRef="0" condense="0" fontLineHeight="0" snapToGrid="1" '
        'suppressLineNumbers="0" checked="0">'
        f'<hh:align horizontal="{align}" vertical="BASELINE"/>'
        '<hh:heading type="NONE" idRef="0" level="0"/>'
        '<hh:breakSetting breakLatinWord="KEEP_WORD" breakNonLatinWord="KEEP_WORD" '
        'widowOrphan="0" keepWithNext="0" keepLines="0" pageBreakBefore="0" lineWrap="BREAK"/>'
        '<hh:autoSpacing eAsianEng="0" eAsianNum="0"/>'
        '<hh:margin><hc:intent value="0" unit="HWPUNIT"/><hc:left value="0" unit="HWPUNIT"/>'
        '<hc:right value="0" unit="HWPUNIT"/><hc:prev value="0" unit="HWPUNIT"/>'
        '<hc:next value="0" unit="HWPUNIT"/></hh:margin>'
        '<hh:lineSpacing type="PERCENT" value="160" unit="HWPUNIT"/>'
        '<hh:border borderFillIDRef="1" offsetLeft="0" offsetRight="0" offsetTop="0" '
        'offsetBottom="0" connect="0" ignoreMargin="0"/></hh:paraPr>'
    )


def header_xml():
    faces = "".join(
        f'<hh:fontface lang="{l}" fontCnt="1"><hh:font id="0" face="{FONTS.get(l, "함초롬돋움")}" '
        'type="TTF" isEmbedded="0"/></hh:fontface>'
        for l in LANGS
    )
    return DECL + (
        f'<hh:head {NS} version="1.4" secCnt="1">'
        '<hh:beginNum page="1" footnote="1" endnote="1" pic="1" tbl="1" equation="1"/>'
        '<hh:refList>'
        f'<hh:fontfaces itemCnt="{len(LANGS)}">{faces}</hh:fontfaces>'
        f'<hh:borderFills itemCnt="2">{_border_fill(1, "NONE")}{_border_fill(2, "SOLID")}</hh:borderFills>'
        # 0: 본문 10pt, 1: 제목 16pt 굵게
        f'<hh:charProperties itemCnt="2">{_char_pr(0, 1000)}{_char_pr(1, 1600, True)}</hh:charProperties>'
        '<hh:tabProperties itemCnt="1"><hh:tabPr id="0" autoTabLeft="0" autoTabRight="0"/></hh:tabProperties>'
        # 0: 양쪽 정렬, 1: 가운데 정렬
        f'<hh:paraProperties itemCnt="2">{_para_pr(0, "JUSTIFY")}{_para_pr(1, "CENTER")}</hh:paraProperties>'
        '<hh:styles itemCnt="1"><hh:style id="0" type="PARA" name="바탕글" engName="Normal" '
        'paraPrIDRef="0" charPrIDRef="0" nextStyleIDRef="0" langID="1042" lockForm="0"/></hh:styles>'
        '</hh:refList>'
        '<hh:compatibleDocument targetProgram="HWP201X"><hh:layoutCompatibility/></hh:compatibleDocument>'
        '<hh:docOption><hh:linkinfo path="" pageInherit="0" footnoteInherit="0"/></hh:docOption>'
        '</hh:head>'
    )


def _note_pr(tag, line_len, place):
    return (
        f'<hp:{tag}><hp:autoNumFormat type="DIGIT" userChar="" prefixChar="" suffixChar=")" supscript="0"/>'
        f'<hp:noteLine length="{line_len}" type="SOLID" width="0.12 mm" color="#000000"/>'
        '<hp:noteSpacing betweenNotes="283" belowLine="567" aboveLine="850"/>'
        '<hp:numbering type="CONTINUOUS" newNum="1"/>'
        f'<hp:placement place="{place}" beneathText="0"/></hp:{tag}>'
    )


SEC_PR = (
    '<hp:secPr id="" textDirection="HORIZONTAL" spaceColumns="1134" tabStop="8000" '
    'tabStopVal="4000" tabStopUnit="HWPUNIT" outlineShapeIDRef="0" memoShapeIDRef="0" '
    'textVerticalWidthHead="0" masterPageCnt="0">'
    '<hp:grid lineGrid="0" charGrid="0" wonggojiFormat="0"/>'
    '<hp:startNum pageStartsOn="BOTH" page="0" pic="0" tbl="0" equation="0"/>'
    '<hp:visibility hideFirstHeader="0" hideFirstFooter="0" hideFirstMasterPage="0" '
    'border="SHOW_ALL" fill="SHOW_ALL" hideFirstPageNum="0" hideFirstEmptyLine="0" showLineNumber="0"/>'
    '<hp:lineNumberShape restartType="0" countBy="0" distance="0" startNumber="0"/>'
    # A4 (210 x 297 mm), 여백: 좌우 30mm, 위 20mm, 아래 15mm, 머리말/꼬리말 15mm
    '<hp:pagePr landscape="WIDELY" width="59528" height="84186" gutterType="LEFT_ONLY">'
    '<hp:margin header="4252" footer="4252" gutter="0" left="8504" right="8504" top="5668" bottom="4252"/>'
    '</hp:pagePr>'
    + _note_pr("footNotePr", -1, "EACH_COLUMN")
    + _note_pr("endNotePr", 14692344, "END_OF_DOCUMENT")
    + "".join(
        f'<hp:pageBorderFill type="{t}" borderFillIDRef="1" textBorder="PAPER" headerInside="0" '
        'footerInside="0" fillArea="PAPER"><hp:offset left="1417" right="1417" top="1417" bottom="1417"/>'
        '</hp:pageBorderFill>'
        for t in ("BOTH", "EVEN", "ODD")
    )
    + '</hp:secPr>'
)

COL_PR = ('<hp:ctrl><hp:colPr id="" type="NEWSPAPER" layout="LEFT" colCount="1" '
          'sameSz="1" sameGap="0"/></hp:ctrl>')


def _p(pid, para, char, text, first=False):
    head = f'<hp:run charPrIDRef="{char}">{SEC_PR}{COL_PR}</hp:run>' if first else ""
    return (
        f'<hp:p id="{pid}" paraPrIDRef="{para}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
        f'{head}<hp:run charPrIDRef="{char}"><hp:t>{escape(text)}</hp:t></hp:run></hp:p>'
    )


def section_xml(title):
    if title:
        body = _p(0, 1, 1, title, first=True) + _p(1, 0, 0, "")
    else:
        body = _p(0, 0, 0, "", first=True)
    return DECL + f'<hs:sec {NS}>{body}</hs:sec>'


def new_hwpx(title=""):
    """빈 문서 HWPX의 바이트를 돌려준다. title이 있으면 가운데 정렬 굵은 제목 문단을 넣는다."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/hwp+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("version.xml", VERSION)
        z.writestr("Contents/header.xml", header_xml())
        z.writestr("Contents/section0.xml", section_xml(title))
        z.writestr("Preview/PrvText.txt", title)
        z.writestr("settings.xml", SETTINGS)
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("META-INF/manifest.xml", MANIFEST)
        z.writestr("Contents/content.hpf", content_hpf(title))
    return buf.getvalue()
