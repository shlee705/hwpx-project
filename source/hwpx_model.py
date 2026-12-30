"""HWPX 패키지 <-> 편집기 문서 모델 변환.

편집기 모델(JSON):
  문단  {"type":"p", "src":원본문단번호|None, "tpl":스타일을 이어받을 원본문단번호,
         "align":"left|center|right|justify", "ls":줄간격%|None, "pb":쪽나누기,
         "runs":[{"t":텍스트, "st":{font,size,color,bg,b,i,u,s}}], "same":변경없음}
  표    {"type":"table", "src":원본표번호|None, "rows":[[{"colSpan","rowSpan","w","paras":[블록...]}]], "same"}
  그림  {"type":"image", "src":원본그림번호|None, "bin":BinData id, "data":dataURL(새 그림),
         "w","h","nw","nh"(px), "align", "same"}

저장할 때 "same"이 붙은 블록은 원본 XML을 그대로 복사하고, 바뀐 블록만 새로 만든다.
글자/문단 모양은 header.xml의 charPr/paraPr를 복제·수정해 만들고, 같은 모양이 이미 있으면 재사용한다.
"""

import base64
import copy
import io
import random
import re
import time
import zipfile

from lxml import etree

PX = 75  # HWPUNIT per CSS px (7200 / 96)
LANGS = ("hangul", "latin", "hanja", "japanese", "other", "symbol", "user")
ALIGN_IN = {"LEFT": "left", "CENTER": "center", "RIGHT": "right", "JUSTIFY": "justify",
            "DISTRIBUTE": "justify", "DISTRIBUTE_SPACE": "justify"}
ALIGN_OUT = {"left": "LEFT", "center": "CENTER", "right": "RIGHT", "justify": "JUSTIFY"}
OBJ_TAGS = ("tbl", "pic")
CHIP = {"rect": "도형", "ellipse": "도형", "arc": "도형", "polygon": "도형", "curve": "도형",
        "line": "선", "connectLine": "선", "container": "묶음 개체", "equation": "수식",
        "ole": "OLE 개체", "textart": "글맵시", "video": "동영상", "chart": "차트"}
CTRL_CHIP = {"header": "머리말", "footer": "꼬리말", "footNote": "각주", "endNote": "미주"}
IMG_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/bmp": "bmp"}
HP = "http://www.hancom.co.kr/hwpml/2011/paragraph"
BORDER_TYPES = ("NONE", "SOLID", "DASH", "DOT", "DASH_DOT", "DASH_DOT_DOT", "LONG_DASH", "CIRCLE",
                "DOUBLE_SLIM", "SLIM_THICK", "THICK_SLIM", "SLIM_THICK_SLIM")
VALIGN_IN = {"TOP": "top", "CENTER": "middle", "BOTTOM": "bottom"}
VALIGN_OUT = {"top": "TOP", "middle": "CENTER", "bottom": "BOTTOM"}
HALIGN_IN = {"LEFT": "left", "CENTER": "center", "RIGHT": "right", "INSIDE": "left", "OUTSIDE": "right"}
HALIGN_OUT = {"left": "LEFT", "center": "CENTER", "right": "RIGHT", "justify": "LEFT"}
EFFECTS = {"REAL_PIC": "real", "GRAY_SCALE": "gray", "BLACK_WHITE": "bw"}
FLOAT_WRAPS = ("behind", "front", "square")   # 문단에 붙어 떠 있는 그림
WRAP_IN = {"TOP_AND_BOTTOM": "block", "SQUARE": "square", "TIGHT": "square", "THROUGH": "square",
           "BEHIND_TEXT": "behind", "IN_FRONT_OF_TEXT": "front"}
HC = "http://www.hancom.co.kr/hwpml/2011/core"
DEFAULT_STYLE = {"font": "함초롬바탕", "size": 10.0, "color": "#000000", "bg": "",
                 "b": False, "i": False, "u": False, "s": False, "sup": False, "sub": False}


# ---------------------------------------------------------------- XML 헬퍼

def lname(el):
    tag = el.tag
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def ns_of(el):
    tag = el.tag
    return tag[1:].split("}", 1)[0] if isinstance(tag, str) and tag.startswith("{") else ""


def children(el, name):
    return [c for c in el if lname(c) == name]


def first(el, name):
    if el is None:
        return None
    return next((c for c in el if lname(c) == name), None)


def desc(el, name):
    return [c for c in el.iter() if lname(c) == name]


def _attrs(a):
    return {k.replace("_", "-") if k == "media_type" else k: str(v) for k, v in a.items()}


def mk(ns, tag, /, **a):
    return etree.Element(f"{{{ns}}}{tag}", _attrs(a))


def sub(parent, ns, tag, /, **a):
    return etree.SubElement(parent, f"{{{ns}}}{tag}", _attrs(a))


def parse_xml(data):
    return etree.fromstring(data, etree.XMLParser(remove_blank_text=False, huge_tree=True))


def to_bytes(root):
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def rand_id():
    return str(random.randint(1, 2**31 - 1))


def all_paras(root):
    return [el for el in root.iter() if lname(el) == "p" and "paragraph" in ns_of(el)]


def t_text(t):
    out = [t.text or ""]
    for c in t:
        n = lname(c)
        if n == "tab":
            out.append("\t")
        elif n == "lineBreak":
            out.append("\n")
        elif n in ("nbSpace", "fwSpace"):
            out.append(" ")
        out.append(c.tail or "")
    return "".join(out)


def fill_t(t, text):
    for c in list(t):
        t.remove(c)
    t.text = None
    ns = ns_of(t)
    last = None
    for part in re.split(r"(\t|\n)", text):
        if part in ("\t", "\n"):
            last = sub(t, ns, "tab" if part == "\t" else "lineBreak")
        elif part:
            if last is None:
                t.text = (t.text or "") + part
            else:
                last.tail = (last.tail or "") + part


def norm_color(c, default="#000000"):
    if isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c):
        return c.lower()
    return default


def norm_style(st):
    st = st or {}
    try:
        size = round(float(st.get("size", 10)) * 2) / 2
    except (TypeError, ValueError):
        size = 10.0
    size = min(max(size, 1.0), 4096.0)
    bg = st.get("bg") or ""
    return {
        "font": str(st.get("font") or "").strip(),
        "size": size,
        "color": norm_color(st.get("color")),
        "bg": norm_color(bg, "") if bg else "",
        "b": bool(st.get("b")), "i": bool(st.get("i")),
        "u": bool(st.get("u")), "s": bool(st.get("s")),
        "sup": bool(st.get("sup")), "sub": bool(st.get("sub")) and not st.get("sup"),
        "sp": _clamp_int(st.get("sp"), -50, 50),
        "ra": _clamp_int(st.get("ra", 100), 50, 200, 100),
    }


def _margins(el):
    """[왼, 오른, 위, 아래] HWPUNIT"""
    if el is None:
        return None
    return [_clamp_int(el.get(k, 0), 0, 30000) for k in ("left", "right", "top", "bottom")]


def _pad_ok(v):
    return isinstance(v, (list, tuple)) and len(v) == 4


def _clamp_int(v, lo, hi, default=0):
    try:
        return min(max(int(round(float(v))), lo), hi)
    except (TypeError, ValueError):
        return default


def pt(v, default=0.0):
    try:
        return round(float(v) * 2) / 2
    except (TypeError, ValueError):
        return default


MARGIN_TAGS = (("ti", "intent"), ("ml", "left"), ("mr", "right"), ("sb", "prev"), ("sa", "next"))


def margin_els(para_pr):
    """paraPr 안의 hh:margin 요소와 배율. hp:switch의 hp:default 쪽은 예전 단위(2배)로 저장된다."""
    out = []
    for m in desc(para_pr, "margin"):
        par = m.getparent()
        legacy = (lname(par) == "default" and par.getparent() is not None
                  and any(lname(x) == "case" for x in par.getparent()))
        out.append((m, 2 if legacy else 1))
    out.sort(key=lambda x: x[1])
    return out


# ---------------------------------------------------------------- 패키지

def section_names(names):
    secs = [n for n in names if re.fullmatch(r"Contents/section\d+\.xml", n)]
    return sorted(secs, key=lambda n: int(re.search(r"(\d+)", n).group(1)))


class Package:
    from_hwp = False   # 구형 .hwp에서 바꾼 문서인지
    skipped = None

    def __init__(self, entries):
        self.infos = [i for i, _ in entries]
        self.files = {i.filename: b for i, b in entries}

    @classmethod
    def from_bytes(cls, data):
        if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":   # OLE 복합 문서 = 구형 .hwp (HWP 5.x)
            if b"HWP Document File" not in data[:1 << 20] and b"FileHeader" not in data[:1 << 20].replace(b"\x00", b""):
                raise ValueError("HWPX 문서가 아닙니다 (Word 같은 다른 프로그램의 구형 문서 형식입니다).")
            import hwp5
            pkg, skipped = hwp5.hwp_to_hwpx(data)
            pkg.from_hwp = True
            pkg.skipped = skipped
            return pkg
        if data[:4] != b"PK\x03\x04":
            raise ValueError("HWPX 문서가 아닙니다. 파일이 손상되었거나 다른 형식의 파일입니다.")
        zf = zipfile.ZipFile(io.BytesIO(data))
        entries = [(i, zf.read(i.filename)) for i in zf.infolist() if not i.is_dir()]
        pkg = cls(entries)
        if not pkg.sections():
            raise ValueError("HWPX 문서가 아닙니다 (Contents/section0.xml 없음).")
        return pkg

    def clone(self):
        return Package([(i, self.files[i.filename]) for i in self.infos])

    def sections(self):
        return section_names(self.files)

    def set(self, name, data):
        if name not in self.files:
            info = zipfile.ZipInfo(name, date_time=time.localtime()[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            self.infos.append(info)
        self.files[name] = data

    def to_bytes(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for info in sorted(self.infos, key=lambda i: i.filename != "mimetype"):
                zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                zi.external_attr = info.external_attr
                zi.compress_type = zipfile.ZIP_STORED if info.filename == "mimetype" else info.compress_type
                zf.writestr(zi, self.files[info.filename])
        return buf.getvalue()

    def manifest(self):
        """content.hpf의 (루트, {id: (href, media-type)})"""
        data = self.files.get("Contents/content.hpf")
        if not data:
            return None, {}
        root = parse_xml(data)
        items = {i.get("id"): (i.get("href"), i.get("media-type")) for i in desc(root, "item")}
        return root, items

    def bin_data(self, item_id):
        _, items = self.manifest()
        href, media = items.get(item_id, (None, None))
        if not href:
            return None, None
        for cand in (href, "Contents/" + href):
            if cand in self.files:
                return self.files[cand], media or "application/octet-stream"
        return None, None

    def update_preview(self):
        if "Preview/PrvText.txt" not in self.files:
            return
        lines = []
        for name in self.sections():
            root = parse_xml(self.files[name])
            for p in children(root, "p"):
                lines.append("".join(t_text(t) for r in children(p, "run") for t in children(r, "t")))
        self.files["Preview/PrvText.txt"] = "\r\n".join(lines)[:1024].encode("utf-8")


# ---------------------------------------------------------------- header.xml

class Header:
    def __init__(self, data):
        self.dirty = False
        self.root = parse_xml(data)
        self.ns = ns_of(self.root)
        self.char, self.para, self.bf = {}, {}, {}
        self.fontface = {}
        self.style0 = None
        for el in self.root.iter():
            n = lname(el)
            if n == "charPr":
                self.char[el.get("id")] = el
            elif n == "paraPr" and lname(el.getparent()) == "paraProperties":
                self.para[el.get("id")] = el
            elif n == "borderFill":
                self.bf[el.get("id")] = el
            elif n == "fontface":
                self.fontface[(el.get("lang") or "").lower()] = el
            elif n == "style" and self.style0 is None:
                self.style0 = el
        s0 = self.style0
        self.default_char = (s0.get("charPrIDRef") if s0 is not None else None) or next(iter(self.char), "0")
        self.default_para = (s0.get("paraPrIDRef") if s0 is not None else None) or next(iter(self.para), "0")
        self._cache = {}
        self._canon = {}

    # --- 읽기
    def font_face(self, lang, fid):
        ff = self.fontface.get(lang)
        if ff is None:
            return ""
        for f in children(ff, "font"):
            if f.get("id") == fid:
                return f.get("face") or ""
        return ""

    def font_names(self):
        ff = self.fontface.get("hangul")
        return [f.get("face") for f in children(ff, "font")] if ff is not None else []

    def char_style(self, cid):
        el = self.char.get(cid)
        if el is None:
            el = self.char.get(self.default_char)
        if el is None:
            return dict(DEFAULT_STYLE)
        fr = first(el, "fontRef")
        ul, so = first(el, "underline"), first(el, "strikeout")
        shade = el.get("shadeColor", "none")
        return norm_style({
            "font": self.font_face("hangul", fr.get("hangul", "0")) if fr is not None else "",
            "size": int(el.get("height", "1000")) / 100,
            "color": el.get("textColor", "#000000"),
            "bg": shade if shade.startswith("#") and shade.lower() != "#ffffff" else "",
            "b": first(el, "bold") is not None,
            "i": first(el, "italic") is not None,
            "u": ul is not None and ul.get("type", "NONE") != "NONE",
            "s": so is not None and so.get("shape", "NONE") != "NONE",
            "sup": first(el, "supscript") is not None,
            "sub": first(el, "subscript") is not None,
            "sp": (first(el, "spacing").get("hangul", "0") if first(el, "spacing") is not None else 0),
            "ra": (first(el, "ratio").get("hangul", "100") if first(el, "ratio") is not None else 100),
        })

    def para_style(self, pid):
        el = self.para.get(pid)
        if el is None:
            el = self.para.get(self.default_para)
        if el is None:
            return {"align": "justify", "ls": None, "ml": 0.0, "mr": 0.0, "ti": 0.0, "sb": 0.0, "sa": 0.0}
        al = next(iter(desc(el, "align")), None)
        ls = next(iter(desc(el, "lineSpacing")), None)
        val = None
        if ls is not None and ls.get("type", "PERCENT") == "PERCENT":
            try:
                val = int(ls.get("value", "160"))
            except ValueError:
                val = None
        out = {"align": ALIGN_IN.get(al.get("horizontal", "LEFT") if al is not None else "LEFT", "left"),
               "ls": val, "ml": 0.0, "mr": 0.0, "ti": 0.0, "sb": 0.0, "sa": 0.0}
        ms = margin_els(el)
        if ms:
            m, f = ms[0]
            for key, tag in MARGIN_TAGS:
                e = first(m, tag)
                if e is not None and e.get("unit", "HWPUNIT") == "HWPUNIT":
                    out[key] = pt(int(e.get("value", "0") or 0) / (100 * f))
        return out

    # --- 쓰기
    def _canon_of(self, el):
        c = copy.deepcopy(el)
        c.attrib.pop("id", None)
        return etree.tostring(c)

    def _add_or_find(self, el, table):
        kind = lname(el)
        if kind not in self._canon:
            self._canon[kind] = {self._canon_of(e): i for i, e in reversed(list(table.items()))}
        canon = self._canon_of(el)
        found = self._canon[kind].get(canon)
        if found is not None:
            return found
        parent = next(iter(table.values())).getparent()
        nid = str(max([int(i) for i in table if str(i).isdigit()] + [-1]) + 1)
        el.set("id", nid)
        parent.append(el)
        parent.set("itemCnt", str(len(children(parent, kind))))
        table[nid] = el
        self._canon[kind][canon] = nid
        self.dirty = True
        return nid

    def font_ids(self, name):
        ids = {}
        for lang in LANGS:
            ff = self.fontface.get(lang)
            if ff is None:
                ids[lang] = "0"
                continue
            fonts = children(ff, "font")
            hit = next((f for f in fonts if f.get("face") == name), None)
            if hit is None:
                nid = str(max([int(f.get("id", "0")) for f in fonts] + [-1]) + 1)
                attrs = {"id": nid, "face": name, "type": "TTF", "isEmbedded": "0"}
                hit = sub(ff, ns_of(ff), "font", **attrs)
                ff.set("fontCnt", str(len(children(ff, "font"))))
                self.dirty = True
            ids[lang] = hit.get("id")
        return ids

    def char_id(self, base, st):
        st = norm_style(st)
        if base not in self.char:
            base = self.default_char
        if base not in self.char:
            return base or "0"
        cur = self.char_style(base)
        if cur == st:
            return base
        key = ("c", base, tuple(sorted(st.items())))
        if key in self._cache:
            return self._cache[key]
        el = copy.deepcopy(self.char[base])
        ns = ns_of(el)
        el.set("height", str(int(round(st["size"] * 100))))
        el.set("textColor", st["color"])
        el.set("shadeColor", st["bg"] or "none")
        if st["font"] and st["font"] != cur["font"]:
            ids = self.font_ids(st["font"])
            fr = first(el, "fontRef")
            if fr is None:
                fr = mk(ns, "fontRef")
                el.insert(0, fr)
            for lang in LANGS:
                fr.set(lang, ids[lang])
        if st["ra"] != cur["ra"]:
            rat = first(el, "ratio")
            if rat is None:
                rat = mk(ns, "ratio")
                fr0 = first(el, "fontRef")
                el.insert(el.index(fr0) + 1 if fr0 is not None else 0, rat)
            for lang in LANGS:
                rat.set(lang, str(st["ra"]))
        if st["sp"] != cur["sp"]:
            spc = first(el, "spacing")
            if spc is None:
                spc = mk(ns, "spacing")
                fr0 = first(el, "ratio") or first(el, "fontRef")
                el.insert(el.index(fr0) + 1 if fr0 is not None else 0, spc)
            for lang in LANGS:
                spc.set(lang, str(st["sp"]))
        for n in ("bold", "italic"):
            for c in children(el, n):
                el.remove(c)
        lead = ("fontRef", "ratio", "spacing", "relSz", "offset")
        idx = 0
        for i, c in enumerate(el):
            if lname(c) in lead:
                idx = i + 1
        new = []
        if st["i"]:
            new.append(mk(ns, "italic"))
        if st["b"]:
            new.append(mk(ns, "bold"))
        for k, e in enumerate(new):
            el.insert(idx + k, e)
        idx += len(new)
        ul = first(el, "underline")
        if ul is None:
            ul = mk(ns, "underline", type="NONE", shape="SOLID", color="#000000")
            el.insert(idx, ul)
        ul.set("type", "BOTTOM" if st["u"] else "NONE")
        if st["u"]:
            ul.set("color", st["color"])
        so = first(el, "strikeout")
        if so is None:
            so = mk(ns, "strikeout", shape="NONE", color="#000000")
            el.insert(el.index(ul) + 1, so)
        so.set("shape", "SOLID" if st["s"] else "NONE")
        if st["s"]:
            so.set("color", st["color"])
        for n in ("supscript", "subscript"):
            for c in children(el, n):
                el.remove(c)
        if st["sup"] or st["sub"]:
            after = [i for i, c in enumerate(el) if lname(c) in ("strikeout", "outline", "shadow", "emboss", "engrave")]
            el.insert((after[-1] + 1) if after else len(el), mk(ns, "supscript" if st["sup"] else "subscript"))
        cid = self._add_or_find(el, self.char)
        self._cache[key] = cid
        return cid

    def para_id(self, base, want):
        """base paraPr를 want(align, ls, ml, mr, ti, sb, sa; None이면 유지)대로 바꾼 paraPr id."""
        if base not in self.para:
            base = self.default_para
        if base not in self.para:
            return base or "0"
        cur = self.para_style(base)
        new = dict(cur)
        if want.get("align") in ALIGN_OUT:
            new["align"] = want["align"]
        try:
            if want.get("ls"):
                new["ls"] = int(want["ls"])
        except (TypeError, ValueError):
            pass
        for key, _ in MARGIN_TAGS:
            if want.get(key) is not None:
                new[key] = min(max(pt(want[key]), -1000.0), 1000.0)
        if new == cur:
            return base
        key = ("p", base, tuple(sorted(new.items(), key=lambda kv: kv[0])))
        if key in self._cache:
            return self._cache[key]
        el = copy.deepcopy(self.para[base])
        aligns = desc(el, "align")
        if not aligns:
            aligns = [mk(ns_of(el), "align", horizontal="LEFT", vertical="BASELINE")]
            el.insert(0, aligns[0])
        if new["align"] != cur["align"]:
            for a in aligns:
                a.set("horizontal", ALIGN_OUT[new["align"]])
        if new["ls"] and new["ls"] != cur["ls"]:
            for l in desc(el, "lineSpacing"):
                l.set("type", "PERCENT")
                l.set("value", str(new["ls"]))
                l.set("unit", "HWPUNIT")
        if any(new[k] != cur[k] for k, _ in MARGIN_TAGS):
            ms = margin_els(el)
            if not ms:
                m = mk(ns_of(el), "margin")
                el.insert(el.index(aligns[0]) + 1, m)
                ms = [(m, 1)]
            for m, f in ms:
                for k, tag in MARGIN_TAGS:
                    e = first(m, tag)
                    if e is None:
                        e = sub(m, HC, tag, value="0", unit="HWPUNIT")
                    if new[k] != cur[k] or e.get("unit", "HWPUNIT") != "HWPUNIT":
                        e.set("value", str(int(round(new[k] * 100 * f))))
                        e.set("unit", "HWPUNIT")
        pid = self._add_or_find(el, self.para)
        self._cache[key] = pid
        return pid

    def bf_fill(self, bid):
        el = self.bf.get(bid)
        wb = first(first(el, "fillBrush"), "winBrush") if el is not None else None
        c = wb.get("faceColor") if wb is not None else None
        return norm_color(c, "") if c and c.lower() not in ("none", "#ffffff") else ""

    SIDES = (("l", "leftBorder"), ("r", "rightBorder"), ("t", "topBorder"), ("b", "bottomBorder"))

    def bf_borders(self, bid):
        """테두리 {l,r,t,b: "종류|굵기|색"} (예: "SOLID|0.12 mm|#000000")."""
        el = self.bf.get(bid)
        out = {}
        for k, tag in self.SIDES:
            e = first(el, tag) if el is not None else None
            out[k] = (f'{e.get("type", "NONE")}|{e.get("width", "0.12 mm")}|{norm_color(e.get("color"))}'
                      if e is not None else "NONE|0.12 mm|#000000")
        return out

    def bf_with(self, bid, bg=None, borders=None):
        """bid 테두리/배경을 바탕으로 bg(배경색)·borders(테두리)를 바꾼 borderFill id."""
        if bid not in self.bf:
            bid = self.solid_border_fill()
        if bid not in self.bf:
            return bid
        want_bg = self.bf_fill(bid) if bg is None else (norm_color(bg, "") if bg else "")
        cur_bd = self.bf_borders(bid)
        want_bd = dict(cur_bd)
        for k, v in (borders or {}).items():
            parts = str(v).split("|")
            if k in want_bd and len(parts) == 3 and parts[0] in BORDER_TYPES:
                want_bd[k] = f"{parts[0]}|{parts[1]}|{norm_color(parts[2])}"
        if want_bg == self.bf_fill(bid) and want_bd == cur_bd:
            return bid
        el = copy.deepcopy(self.bf[bid])
        for k, tag in self.SIDES:
            if want_bd[k] != cur_bd[k]:
                e = first(el, tag)
                if e is None:
                    e = sub(el, ns_of(el), tag)
                t, w, c = want_bd[k].split("|")
                e.set("type", t)
                e.set("width", w)
                e.set("color", c)
        if want_bg != self.bf_fill(bid):
            for fb in children(el, "fillBrush"):
                el.remove(fb)
            if want_bg:
                fb = sub(el, HC, "fillBrush")
                sub(fb, HC, "winBrush", faceColor=want_bg, hatchColor="#999999", alpha="0")
        return self._add_or_find(el, self.bf)

    def bf_with_fill(self, bid, color):
        color = norm_color(color, "") if color else ""
        if bid not in self.bf:
            bid = self.solid_border_fill()
        if bid not in self.bf or self.bf_fill(bid) == color:
            return bid
        el = copy.deepcopy(self.bf[bid])
        for fb in children(el, "fillBrush"):
            el.remove(fb)
        if color:
            fb = sub(el, HC, "fillBrush")
            sub(fb, HC, "winBrush", faceColor=color, hatchColor="#999999", alpha="0")
        return self._add_or_find(el, self.bf)

    def solid_border_fill(self):
        def is_solid(bf):
            sides = [first(bf, n) for n in ("leftBorder", "rightBorder", "topBorder", "bottomBorder")]
            return all(s is not None and s.get("type") == "SOLID" for s in sides) and first(bf, "fillBrush") is None
        for i, bf in self.bf.items():
            if is_solid(bf):
                return i
        if not self.bf:
            return "1"
        el = copy.deepcopy(next(iter(self.bf.values())))
        for n in ("leftBorder", "rightBorder", "topBorder", "bottomBorder"):
            s = first(el, n)
            if s is None:
                s = sub(el, ns_of(el), n)
            s.set("type", "SOLID")
            s.set("width", "0.12 mm")
            s.set("color", "#000000")
        fb = first(el, "fillBrush")
        if fb is not None:
            el.remove(fb)
        return self._add_or_find(el, self.bf)


# ---------------------------------------------------------------- 섹션 색인

class SectionIndex:
    def __init__(self, root):
        self.root = root
        self.paras = all_paras(root)
        self.pidx = {id(p): i for i, p in enumerate(self.paras)}
        self.objs = [e for e in root.iter() if lname(e) in OBJ_TAGS]
        self.oidx = {id(o): i for i, o in enumerate(self.objs)}
        self.owner = {}
        for i, o in enumerate(self.objs):
            run = o.getparent()
            p = run.getparent() if run is not None else None
            if run is not None and lname(run) == "run" and p is not None and id(p) in self.pidx:
                self.owner[i] = self.pidx[id(p)]


def page_info(root):
    pp = next(iter(desc(root, "pagePr")), None)
    w, h = 59528, 84186
    m = {"left": 8504, "right": 8504, "top": 5668, "bottom": 4252, "header": 4252, "footer": 4252}
    if pp is not None:
        w, h = int(pp.get("width", w)), int(pp.get("height", h))
        if pp.get("landscape") == "NARROWLY" and w < h:
            w, h = h, w
        mg = first(pp, "margin")
        if mg is not None:
            for k in m:
                m[k] = int(mg.get(k, m[k]))
    return {"w": w // PX, "h": h // PX, "ml": m["left"] // PX, "mr": m["right"] // PX,
            "mt": (m["top"] + m["header"]) // PX, "mb": (m["bottom"] + m["footer"]) // PX,
            "tw": max(w - m["left"] - m["right"], 2000)}


# ---------------------------------------------------------------- 읽기 (XML -> 모델)

class Reader:
    def __init__(self, hdr, ix):
        self.hdr, self.ix = hdr, ix

    def blocks(self, paras):
        """문단과 그 안의 개체를 블록 목록으로. 글 뒤/앞·어울림 그림은 붙어 있는 문단의 '앞'에 둔다
        (한글은 그 문단의 윗변을 기준으로 위치를 재므로, 화면에서도 문단 앞에 그려야 같은 자리에 온다)."""
        out = []
        for p in paras:
            pm = self.para(p)
            floats, after = [], []
            for run in children(p, "run"):
                for c in run:
                    n = lname(c)
                    if n == "tbl":
                        after.append(self.table(c))
                    elif n == "pic":
                        im = self.image(c)
                        im["align"] = pm["align"] if im["wrap"] == "inline" else im.pop("halign", "left")
                        (floats if im["wrap"] in FLOAT_WRAPS else after).append(im)
            if floats and not after and pm.get("anchor"):
                pm.pop("anchor")   # 떠 있는 그림만 담은 문단은 빈 줄로 그대로 보인다
            out += floats
            out.append(pm)
            out += after
        return out

    def para(self, p):
        ps = self.hdr.para_style(p.get("paraPrIDRef"))
        runs, chips, base = [], [], None
        for run in children(p, "run"):
            cid = run.get("charPrIDRef")
            for c in run:
                n = lname(c)
                if n == "t":
                    st = self.hdr.char_style(cid)
                    if base is None:
                        base = st
                    txt = t_text(c)
                    if txt:
                        if runs and runs[-1]["st"] == st:
                            runs[-1]["t"] += txt
                        else:
                            runs.append({"t": txt, "st": st})
                elif n in CHIP:
                    chips.append(CHIP[n])
                elif n == "ctrl":
                    chips += [CTRL_CHIP[lname(cc)] for cc in c if lname(cc) in CTRL_CHIP]
        if base is None:
            rs = children(p, "run")
            base = self.hdr.char_style(rs[0].get("charPrIDRef") if rs else self.hdr.default_char)
        has_obj = any(lname(c) in OBJ_TAGS for r in children(p, "run") for c in r)
        out = {"type": "p", "src": self.ix.pidx[id(p)], "align": ps["align"], "ls": ps["ls"],
               "ml": ps["ml"], "mr": ps["mr"], "ti": ps["ti"], "sb": ps["sb"], "sa": ps["sa"],
               "pb": p.get("pageBreak") == "1", "base": base, "runs": runs, "chips": chips}
        if has_obj and not chips and not any(r["t"].strip() for r in runs):
            out["anchor"] = True  # 표/그림만 담은 문단: 화면에서는 개체와 한 덩어리로 그린다
        return out

    def table(self, tbl):
        rows = []
        for tr in children(tbl, "tr"):
            row = []
            for tc in children(tr, "tc"):
                span, sz = first(tc, "cellSpan"), first(tc, "cellSz")
                paras = []
                for sl in children(tc, "subList"):
                    paras += self.blocks(children(sl, "p"))
                row.append({
                    "colSpan": int(span.get("colSpan", "1")) if span is not None else 1,
                    "rowSpan": int(span.get("rowSpan", "1")) if span is not None else 1,
                    "w": round(int(sz.get("width", "0")) / PX, 2) if sz is not None and sz.get("width") else None,
                    "h": round(int(sz.get("height", "0")) / PX, 2) if sz is not None and sz.get("height") else None,
                    "pad": _margins(first(tc, "cellMargin")) if tc.get("hasMargin") == "1" else None,
                    "bf": tc.get("borderFillIDRef"),
                    "bg": self.hdr.bf_fill(tc.get("borderFillIDRef")),
                    "bd": self.hdr.bf_borders(tc.get("borderFillIDRef")),
                    "va": VALIGN_IN.get((first(tc, "subList").get("vertAlign") if first(tc, "subList") is not None else "") or "CENTER", "middle"),
                    "paras": paras,
                })
            rows.append(row)
        pos = first(tbl, "pos")
        floating = pos is not None and pos.get("treatAsChar") == "0"
        return {"type": "table", "src": self.ix.oidx[id(tbl)], "rows": rows,
                "pad": _margins(first(tbl, "inMargin")),
                "align": HALIGN_IN.get(pos.get("horzAlign", "LEFT"), "left") if floating else None}

    def image(self, pic):
        img = next(iter(desc(pic, "img")), None)
        sz = first(pic, "sz")
        if sz is None or int(sz.get("width", "0") or 0) <= 0:
            sz = first(pic, "curSz")
        w = max(int(sz.get("width", "7500")) // PX, 1) if sz is not None else 100
        h = max(int(sz.get("height", "7500")) // PX, 1) if sz is not None else 100
        dim = first(pic, "imgDim")
        nw = int(dim.get("dimwidth", "0")) // PX if dim is not None else 0
        nh = int(dim.get("dimheight", "0")) // PX if dim is not None else 0
        flip, pos = first(pic, "flip"), first(pic, "pos")
        inline = pos is None or pos.get("treatAsChar", "1") == "1"
        wrap = "inline" if inline else WRAP_IN.get(pic.get("textWrap", "TOP_AND_BOTTOM"), "block")
        out = {"type": "image", "src": self.ix.oidx[id(pic)],
               "bin": img.get("binaryItemIDRef") if img is not None else None,
               "w": w, "h": h, "nw": nw or w, "nh": nh or h,
               "effect": EFFECTS.get(img.get("effect", "REAL_PIC") if img is not None else "REAL_PIC", "real"),
               "bright": _clamp_int(img.get("bright") if img is not None else 0, -100, 100),
               "contrast": _clamp_int(img.get("contrast") if img is not None else 0, -100, 100),
               "flipH": flip is not None and flip.get("horizontal") == "1",
               "flipV": flip is not None and flip.get("vertical") == "1",
               "wrap": wrap}
        if not inline:
            out["halign"] = HALIGN_IN.get(pos.get("horzAlign", "LEFT"), "left")
            out["x"] = _clamp_int(int(pos.get("horzOffset", "0") or 0) / PX, -5000, 5000)
            out["y"] = _clamp_int(int(pos.get("vertOffset", "0") or 0) / PX, -5000, 5000)
        return out


MM = 7200 / 25.4  # HWPUNIT per mm
PAGE_POS = ("BOTTOM_CENTER", "BOTTOM_RIGHT", "BOTTOM_LEFT", "TOP_CENTER", "TOP_RIGHT", "TOP_LEFT",
            "BOTTOM_OUTER", "BOTTOM_INNER", "TOP_OUTER", "TOP_INNER")


def _ctrl_children(root, kind):
    return [e for e in root.iter() if lname(e) == kind and lname(e.getparent()) == "ctrl"]


def _hf_text(el):
    lines = []
    for sl in children(el, "subList"):
        for p in children(sl, "p"):
            lines.append("".join(t_text(t) for r in children(p, "run") for t in children(r, "t")))
    return "\n".join(lines)


def read_setup(root):
    """쪽 설정(용지·여백 mm, 방향, 쪽 번호, 머리말/꼬리말 글)."""
    pp = next(iter(desc(root, "pagePr")), None)
    w, h, land = 59528, 84186, False
    m = {"left": 8504, "right": 8504, "top": 5668, "bottom": 4252, "header": 4252, "footer": 4252}
    if pp is not None:
        w, h = int(pp.get("width", w)), int(pp.get("height", h))
        land = pp.get("landscape") == "NARROWLY"
        mg = first(pp, "margin")
        if mg is not None:
            for k in m:
                m[k] = int(mg.get(k, m[k]) or 0)
    pn = _ctrl_children(root, "pageNum")
    hd, ft = _ctrl_children(root, "header"), _ctrl_children(root, "footer")
    r1 = lambda v: round(v / MM, 1)  # noqa: E731
    return {"w": r1(min(w, h)), "h": r1(max(w, h)), "landscape": land,
            "margin": {k: r1(v) for k, v in m.items()},
            "pageNum": pn[0].get("pos", "BOTTOM_CENTER") if pn else "",
            "header": _hf_text(hd[0]) if hd else "", "footer": _hf_text(ft[0]) if ft else ""}


def build_view(pkg):
    hdr = Header(pkg.files["Contents/header.xml"])
    sections = []
    for name in pkg.sections():
        root = parse_xml(pkg.files[name])
        ix = SectionIndex(root)
        sections.append({"name": name, "page": page_info(root), "setup": read_setup(root),
                         "blocks": Reader(hdr, ix).blocks(children(root, "p"))})
    return {"sections": sections, "fonts": hdr.font_names(),
            "default": hdr.char_style(hdr.default_char)}


# ---------------------------------------------------------------- 쓰기 (모델 -> XML)

class Writer:
    def __init__(self, pkg):
        self.pkg = pkg
        self.hdr = Header(pkg.files["Contents/header.xml"])
        self.hpf, self.items = pkg.manifest()
        self.hpf_dirty = False
        self.z = 1000
        self.srcmap = {}

    def save(self, sections):
        for name in self.pkg.sections():
            v = sections.get(name)
            if isinstance(v, dict):
                self.section(name, v.get("blocks"), v.get("setup"))
            elif v is not None:
                self.section(name, v)
        if self.hdr.dirty:
            self.pkg.files["Contents/header.xml"] = to_bytes(self.hdr.root)
        if self.hpf_dirty:
            self.pkg.files["Contents/content.hpf"] = to_bytes(self.hpf)
        self.pkg.update_preview()
        self.pkg.srcmap = self.srcmap
        return self.pkg

    # --- 섹션
    def section(self, name, blocks, setup=None):
        root = parse_xml(self.pkg.files[name])
        self.ix = SectionIndex(root)
        self.ns = ns_of(self.ix.paras[0]) if self.ix.paras else HP
        self.claimed_p, self.claimed_o = set(), set()
        self.copies = []   # (복사본 요소, 종류, 원래 번호): 저장 뒤 '옛 번호 → 새 번호' 대응표를 만들 때 쓴다
        self.tw = page_info(root)["tw"]
        zs = [int(o.get("zOrder", "0")) for o in self.ix.objs if (o.get("zOrder") or "").lstrip("-").isdigit()]
        self.z = max(zs + [0]) + 1
        top = children(root, "p")
        saved_sec = [copy.deepcopy(r) for r in children(top[0], "run")
                     if first(r, "secPr") is not None] if top else []
        if blocks is None:  # 본문은 그대로 두고 쪽 설정만 바꿀 때
            new = [self._copy(p) for p in top]
        else:
            new = self.container(blocks) or [self.empty_para()]
        pos = root.index(top[0]) if top else len(root)
        for p in top:
            root.remove(p)
        for k, p in enumerate(new):
            root.insert(pos + k, p)
        self.fix_secpr(new, saved_sec)
        if setup:
            self.apply_setup(root, new, setup)
        self.pkg.files[name] = to_bytes(root)
        # 옛 번호 → 새 번호 (화면의 실행 취소 기록을 저장 뒤에도 쓰기 위해)
        new_ix = SectionIndex(root)
        pos_p = {id(e): i for i, e in enumerate(new_ix.paras)}
        pos_o = {id(e): i for i, e in enumerate(new_ix.objs)}
        m = {"p": {}, "o": {}}
        for el, kind, old in self.copies:
            i = (pos_p if kind == "p" else pos_o).get(id(el))
            if i is not None:
                m[kind][str(old)] = i
        self.srcmap[name] = m
        self.copies = []

    def _copy(self, orig):
        """원본 요소를 복사하면서, 안에 든 문단/표/그림의 원래 번호를 기록한다."""
        el = copy.deepcopy(orig)
        for o, c in zip(orig.iter(), el.iter()):
            if id(o) in self.ix.pidx:
                self.copies.append((c, "p", self.ix.pidx[id(o)]))
            elif id(o) in self.ix.oidx:
                self.copies.append((c, "o", self.ix.oidx[id(o)]))
        return el

    def fix_secpr(self, paras, saved):
        def sec_run(p):
            return next((r for r in children(p, "run") if first(r, "secPr") is not None), None)
        if not paras or sec_run(paras[0]) is not None:
            return
        moved = None
        for p in paras[1:]:
            r = sec_run(p)
            if r is not None:
                p.remove(r)
                moved = [r]
                break
        runs = moved or saved
        for k, r in enumerate(runs):
            paras[0].insert(k, r)
        for l in children(paras[0], "linesegarray"):
            paras[0].remove(l)

    def container(self, blocks):
        groups, pending = [], []   # pending: 다음 문단에 붙일 떠 있는 그림들
        for b in blocks or []:
            if not isinstance(b, dict):
                continue
            t = b.get("type")
            if t == "image" and b.get("wrap") in FLOAT_WRAPS:
                pending.append(b)
                continue
            if t == "p":
                groups.append([b, pending])
                pending = []
            elif t in ("table", "image"):
                g = groups[-1] if groups else None
                src = b.get("src")
                if (g and src is not None and g[0].get("src") is not None
                        and self.ix.owner.get(src) == g[0]["src"]):
                    g[1].append(b)
                else:
                    wrap = {"type": "p", "runs": [], "align": b.get("align") if t == "image" else None}
                    if isinstance(b.get("apara"), dict):
                        wrap.update({k: v for k, v in b["apara"].items() if k in ("align", "ls", "ml", "mr", "ti", "sb", "sa", "pb")})
                    if g and g[0].get("src") is not None:
                        wrap["tpl"] = g[0]["src"]
                    groups.append([wrap, pending + [b]])
                    pending = []
        if pending:   # 뒤에 문단이 없으면 빈 문단을 만들어 붙인다
            g = groups[-1] if groups else None
            wrap = {"type": "p", "runs": []}
            if g and g[0].get("src") is not None:
                wrap["tpl"] = g[0]["src"]
            groups.append([wrap, pending])
        return [self.para(p, objs) for p, objs in groups]

    # --- 문단
    def _valid_p(self, i):
        return isinstance(i, int) and 0 <= i < len(self.ix.paras)

    def _first_char(self, p):
        for r in children(p, "run"):
            if first(r, "t") is not None:
                return r.get("charPrIDRef", self.hdr.default_char)
        rs = children(p, "run")
        return rs[0].get("charPrIDRef", self.hdr.default_char) if rs else self.hdr.default_char

    def empty_para(self):
        return self.para({"type": "p", "runs": []}, [])

    def text_runs(self, runs, base_char):
        out, last_cid = [], None
        runs = [r for r in runs or [] if isinstance(r, dict)]
        if not any(r.get("t") for r in runs):
            st = runs[0].get("st") if runs else None
            cid = self.hdr.char_id(base_char, st) if st else base_char
            run = mk(self.ns, "run", charPrIDRef=cid)
            sub(run, self.ns, "t")
            return [run]
        for r in runs:
            text = str(r.get("t") or "")
            if not text:
                continue
            cid = self.hdr.char_id(base_char, r["st"]) if r.get("st") else base_char
            if cid == last_cid:
                t = first(out[-1], "t")
                fill_t(t, t_text(t) + text)
                continue
            run = mk(self.ns, "run", charPrIDRef=cid)
            fill_t(sub(run, self.ns, "t"), text)
            out.append(run)
            last_cid = cid
        return out

    def para(self, b, objs):
        src = b.get("src")
        has_text = any(str(r.get("t") or "").strip() for r in b.get("runs") or [] if isinstance(r, dict))
        img_align = next((o.get("align") for o in objs if o.get("align")
                          and (o.get("type") == "table" or o.get("wrap", "inline") == "inline")), None)
        align = img_align if (img_align and not has_text) else b.get("align")

        if self._valid_p(src) and src not in self.claimed_p:
            self.claimed_p.add(src)
            orig = self.ix.paras[src]
            el = self._copy(orig)
            changed = False
            want = {o.get("src"): o for o in objs}
            o_orig = [c for r in children(orig, "run") for c in r if lname(c) in OBJ_TAGS]
            o_copy = [c for r in children(el, "run") for c in r if lname(c) in OBJ_TAGS]
            for oc, cc in zip(o_orig, o_copy):
                oi = self.ix.oidx[id(oc)]
                m = want.pop(oi, None)
                if m is None or oi in self.claimed_o:
                    cc.getparent().remove(cc)
                    changed = True
                elif m.get("same"):
                    self.claimed_o.add(oi)
                else:
                    cc.getparent().replace(cc, self.obj(m))
                    changed = True
            for m in want.values():  # 남은 개체는 끝에 붙인다
                run = sub(el, self.ns, "run", charPrIDRef=self._first_char(orig))
                run.append(self.obj(m))
                sub(run, self.ns, "t")
                changed = True
            if not b.get("same"):
                self.rewrite_text(el, b.get("runs"), self._first_char(orig))
                el.set("pageBreak", "1" if b.get("pb") else "0")
                changed = True
            if not b.get("same") or (img_align and not has_text):
                pr = el.get("paraPrIDRef")
                npr = self.hdr.para_id(pr, self._want(b, align))
                if npr != pr:
                    el.set("paraPrIDRef", npr)
                    changed = True
            for r in children(el, "run"):  # 비어 버린 run 정리
                if len(r) == 0 and len(children(el, "run")) > 1:
                    el.remove(r)
            if not children(el, "run"):
                r = sub(el, self.ns, "run", charPrIDRef=self.hdr.default_char)
                sub(r, self.ns, "t")
            if changed:
                for l in children(el, "linesegarray"):
                    el.remove(l)
            return el

        tpl = b.get("tpl")
        tp = self.ix.paras[tpl] if self._valid_p(tpl) else None
        base_pr = tp.get("paraPrIDRef", self.hdr.default_para) if tp is not None else self.hdr.default_para
        base_char = self._first_char(tp) if tp is not None else self.hdr.default_char
        el = mk(self.ns, "p", id=rand_id(), paraPrIDRef=self.hdr.para_id(base_pr, self._want(b, align)),
                styleIDRef=tp.get("styleIDRef", "0") if tp is not None else "0",
                pageBreak="1" if b.get("pb") else "0", columnBreak="0", merged="0")
        if has_text or not objs:
            for r in self.text_runs(b.get("runs"), base_char):
                el.append(r)
        for o in objs:
            run = sub(el, self.ns, "run", charPrIDRef=base_char)
            run.append(self.obj(o))
            sub(run, self.ns, "t")
        return el

    @staticmethod
    def _want(b, align):
        w = {"align": align, "ls": b.get("ls")}
        for k, _ in MARGIN_TAGS:
            w[k] = b.get(k)
        return w

    def rewrite_text(self, el, runs, base_char):
        new_runs = self.text_runs(runs, base_char)
        old = children(el, "run")
        pos = el.index(old[0]) if old else len([c for c in el if lname(c) != "linesegarray"])
        out, placed = [], False
        for r in old:
            ts = children(r, "t")
            for t in ts:
                r.remove(t)
            if len(r):
                out.append(r)
            if ts and not placed:
                out += new_runs
                placed = True
        if not placed:
            out += new_runs
        for r in old:
            el.remove(r)
        for k, r in enumerate(out):
            el.insert(pos + k, r)

    # --- 쪽 설정
    def apply_setup(self, root, top, st):
        def hw(v, default):
            try:
                return max(int(round(float(v) * MM)), 0)
            except (TypeError, ValueError):
                return default
        pp = next(iter(desc(root, "pagePr")), None)
        if pp is not None:
            w, h = hw(st.get("w"), 59528), hw(st.get("h"), 84186)
            w, h = min(w, h), max(w, h)
            pp.set("width", str(max(w, 2835)))
            pp.set("height", str(max(h, 2835)))
            pp.set("landscape", "NARROWLY" if st.get("landscape") else "WIDELY")
            mg = first(pp, "margin")
            if mg is None:
                mg = sub(pp, ns_of(pp), "margin")
            for k, v in (st.get("margin") or {}).items():
                if k in ("left", "right", "top", "bottom", "header", "footer", "gutter"):
                    mg.set(k, str(hw(v, 0)))
        if not top:
            return
        first_p = top[0]
        sec_run = next((r for r in children(first_p, "run") if first(r, "secPr") is not None), None)
        if sec_run is None:
            sec_run = children(first_p, "run")[0] if children(first_p, "run") else sub(first_p, self.ns, "run", charPrIDRef="0")

        def drop(el):
            ctrl = el.getparent()
            ctrl.remove(el)
            if len(ctrl) == 0:
                run = ctrl.getparent()
                run.remove(ctrl)
                if len(run) == 0 and len(children(run.getparent(), "run")) > 1:
                    run.getparent().remove(run)

        # 쪽 번호
        pos = st.get("pageNum") or ""
        pns = _ctrl_children(root, "pageNum")
        if pos in PAGE_POS:
            if pns:
                pns[0].set("pos", pos)
            else:
                ctrl = sub(sec_run, self.ns, "ctrl")
                sub(ctrl, self.ns, "pageNum", pos=pos, formatType="DIGIT", sideChar="")
        else:
            for e in pns:
                drop(e)
        # 머리말 / 꼬리말
        pinfo = page_info(root)
        for kind in ("header", "footer"):
            text = str(st.get(kind) or "")
            els = _ctrl_children(root, kind)
            if text == (_hf_text(els[0]) if els else ""):
                continue
            if not text.strip():
                for e in els:
                    drop(e)
                continue
            if els:
                el = els[0]
                sl = first(el, "subList")
                tpl = first(sl, "p") if sl is not None else None
                if sl is None:
                    sl = sub(el, self.ns, "subList")
            else:
                run = mk(self.ns, "run", charPrIDRef=sec_run.get("charPrIDRef", "0"))
                first_p.insert(first_p.index(sec_run) + 1, run)
                ctrl = sub(run, self.ns, "ctrl")
                el = sub(ctrl, self.ns, kind, id=str(len(_ctrl_children(root, kind)) + 1), applyPageType="BOTH")
                mgn = int(round(float((st.get("margin") or {}).get(kind, 15)) * MM))
                sl = sub(el, self.ns, "subList", id="", textDirection="HORIZONTAL", lineWrap="BREAK",
                         vertAlign="TOP" if kind == "header" else "BOTTOM", linkListIDRef="0",
                         linkListNextIDRef="0", textWidth=pinfo["tw"], textHeight=mgn, hasTextRef="0",
                         hasNumRef="0")
                tpl = None
            for p in children(sl, "p"):
                sl.remove(p)
            for line in text.split("\n"):
                if tpl is not None:
                    p = copy.deepcopy(tpl)
                    self.rewrite_text(p, [{"t": line}], self._first_char(tpl))
                    for l in children(p, "linesegarray"):
                        p.remove(l)
                else:
                    p = self.para({"type": "p", "runs": [{"t": line}], "align": "center"}, [])
                sl.append(p)
            for l in children(first_p, "linesegarray"):
                first_p.remove(l)

    # --- 개체
    def obj(self, m):
        kind = "tbl" if m.get("type") == "table" else "pic"
        src = m.get("src")
        if (isinstance(src, int) and 0 <= src < len(self.ix.objs) and src not in self.claimed_o
                and lname(self.ix.objs[src]) == kind):
            self.claimed_o.add(src)
            orig = self.ix.objs[src]
            if m.get("same"):
                return self._copy(orig)
            return self.patch_table(orig, m) if kind == "tbl" else self.patch_image(orig, m)
        return self.new_table(m) if kind == "tbl" else self.new_image(m)

    def next_z(self):
        self.z += 1
        return self.z

    @staticmethod
    def _shape(rows):
        return [[(max(1, int(c.get("colSpan") or 1)), max(1, int(c.get("rowSpan") or 1))) for c in r] for r in rows]

    def patch_table(self, orig, m):
        rows = [r for r in m.get("rows") or [] if r]
        o_shape = [[(int(first(tc, "cellSpan").get("colSpan", "1")) if first(tc, "cellSpan") is not None else 1,
                     int(first(tc, "cellSpan").get("rowSpan", "1")) if first(tc, "cellSpan") is not None else 1)
                    for tc in children(tr, "tc")] for tr in children(orig, "tr")]
        if o_shape != self._shape(rows):
            return self.new_table(m, template=orig)
        el = self._copy(orig)
        tcs = [tc for tr in children(el, "tr") for tc in children(tr, "tc")]
        cells = [c for r in rows for c in r]
        for tc, cell in zip(tcs, cells):
            bf = tc.get("borderFillIDRef")
            nbf = self.hdr.bf_with(bf, cell.get("bg") or "", cell.get("bd"))
            if nbf != bf:
                tc.set("borderFillIDRef", nbf)
            sl = first(tc, "subList")
            if sl is None:
                continue
            if cell.get("va") in VALIGN_OUT:
                sl.set("vertAlign", VALIGN_OUT[cell["va"]])
            csz = first(tc, "cellSz")
            if csz is not None:   # 화면에서 칸 너비/높이를 바꿨으면 반영
                for key, attr in (("w", "width"), ("h", "height")):
                    if cell.get(key):
                        v = self._hu(cell[key])
                        if abs(v - int(csz.get(attr, "0") or 0)) > PX:
                            csz.set(attr, str(v))
            for p in children(sl, "p"):
                sl.remove(p)
            for p in self.container(cell.get("paras")) or [self.empty_para()]:
                sl.append(p)
        widths = [sum(int(first(tc, "cellSz").get("width", "0")) for tc in children(tr, "tc") if first(tc, "cellSz") is not None)
                  for tr in children(el, "tr")]
        tsz = first(el, "sz")
        if tsz is not None and widths and max(widths):
            tsz.set("width", str(max(widths)))
        self._table_align(el, m)
        return el

    @staticmethod
    def _table_align(tbl, m):
        pos = first(tbl, "pos")
        if pos is not None and pos.get("treatAsChar") == "0" and m.get("align") in HALIGN_OUT:
            pos.set("horzAlign", HALIGN_OUT[m["align"]])
            pos.set("horzOffset", "0")

    def new_table(self, m, template=None):
        ns = self.ns
        rows = [r for r in m.get("rows") or [] if r] or [[{}]]
        nrows = len(rows)
        occ, cells, ncols = set(), [], 0
        for r, row in enumerate(rows):
            c = 0
            for cell in row:
                while (r, c) in occ:
                    c += 1
                cs = max(1, int(cell.get("colSpan") or 1))
                rs = min(max(1, int(cell.get("rowSpan") or 1)), nrows - r)
                for dr in range(rs):
                    for dc in range(cs):
                        occ.add((r + dr, c + dc))
                cells.append((r, c, cs, rs, cell))
                c += cs
                ncols = max(ncols, c)
        ncols = max(ncols, max((c for _, c in occ), default=0) + 1)
        tsz = first(template, "sz") if template is not None else None
        if m.get("tw"):
            total = self._hu(m["tw"])
        else:
            total = int(tsz.get("width")) if tsz is not None and tsz.get("width") else self.tw
        colw = self._solve_sizes(ncols, [(c, cs, cell.get("w")) for r, c, cs, rs, cell in cells], total, 1500)
        rowh = self._solve_sizes(nrows, [(r, rs, cell.get("h")) for r, c, cs, rs, cell in cells], None, 1000)
        tc0 = next(iter(desc(template, "tc")), None) if template is not None else None
        cell_bf = tc0.get("borderFillIDRef") if tc0 is not None else self.hdr.solid_border_fill()
        tbl_bf = template.get("borderFillIDRef", cell_bf) if template is not None else cell_bf
        tbl = mk(ns, "tbl", id=rand_id(), zOrder=self.next_z(), numberingType="TABLE",
                 textWrap="TOP_AND_BOTTOM", textFlow="BOTH_SIDES", lock="0", dropcapstyle="None",
                 pageBreak="CELL", repeatHeader="1", rowCnt=nrows, colCnt=ncols, cellSpacing="0",
                 borderFillIDRef=tbl_bf, noAdjust="0")
        sub(tbl, ns, "sz", width=sum(colw), widthRelTo="ABSOLUTE", height=sum(rowh),
            heightRelTo="ABSOLUTE", protect="0")
        for name, defaults in (
            ("pos", dict(treatAsChar="1", affectLSpacing="0", flowWithText="1", allowOverlap="0",
                         holdAnchorAndSO="0", vertRelTo="PARA", horzRelTo="COLUMN", vertAlign="TOP",
                         horzAlign="LEFT", vertOffset="0", horzOffset="0")),
            ("outMargin", dict(left="283", right="283", top="283", bottom="283")),
            ("inMargin", dict(left="510", right="510", top="141", bottom="141")),
        ):
            t = first(template, name) if template is not None else None
            if name == "inMargin" and _pad_ok(m.get("pad")):
                l, r_, t_, b_ = m["pad"]
                tbl.append(mk(ns, name, left=l, right=r_, top=t_, bottom=b_))
                continue
            tbl.append(copy.deepcopy(t) if t is not None else mk(ns, name, **defaults))
        tpad = [int(first(tbl, "inMargin").get(k, d)) for k, d in (("left", 510), ("right", 510), ("top", 141), ("bottom", 141))]
        for r in range(nrows):
            tr = sub(tbl, ns, "tr")
            for (rr, c, cs, rs, cell) in cells:
                if rr != r:
                    continue
                bf = cell.get("bf") if cell.get("bf") in self.hdr.bf else cell_bf
                bf = self.hdr.bf_with(bf, cell.get("bg") or "", cell.get("bd"))
                cpad = cell.get("pad") if _pad_ok(cell.get("pad")) else None
                tc = sub(tr, ns, "tc", name="", header="0", hasMargin="1" if cpad else "0", protect="0", editable="0",
                         dirty="0", borderFillIDRef=bf)
                sl = sub(tc, ns, "subList", id="", textDirection="HORIZONTAL", lineWrap="BREAK",
                         vertAlign=VALIGN_OUT.get(cell.get("va"), "CENTER"), linkListIDRef="0", linkListNextIDRef="0", textWidth="0",
                         textHeight="0", hasTextRef="0", hasNumRef="0")
                for p in self.container(cell.get("paras")) or [self.empty_para()]:
                    sl.append(p)
                sub(tc, ns, "cellAddr", colAddr=c, rowAddr=r)
                sub(tc, ns, "cellSpan", colSpan=cs, rowSpan=rs)
                sub(tc, ns, "cellSz", width=sum(colw[c:c + cs]), height=sum(rowh[r:r + rs]))
                l, r_, t_, b_ = cpad or tpad
                sub(tc, ns, "cellMargin", left=l, right=r_, top=t_, bottom=b_)
        self._table_align(tbl, m)
        return tbl

    @staticmethod
    def _hu(v):
        try:
            return max(int(round(float(v) * PX)), 0)
        except (TypeError, ValueError):
            return 0

    def _solve_sizes(self, n, spans, total, default):
        """칸들의 (시작, 칸 수, 크기px)로 각 열(또는 줄)의 크기(HWPUNIT)를 구한다. 합친 칸도 이용한다."""
        size = [None] * n
        for start, span, v in spans:
            if span == 1 and v and size[start] is None:
                size[start] = self._hu(v)
        for _ in range(n + 1):   # 합친 칸에서 모르는 열이 하나뿐이면 그 열을 채운다
            changed = False
            for start, span, v in spans:
                if span > 1 and v:
                    idx = list(range(start, min(start + span, n)))
                    unk = [i for i in idx if size[i] is None]
                    if len(unk) == 1:
                        size[unk[0]] = max(self._hu(v) - sum(size[i] for i in idx if size[i] is not None), 300)
                        changed = True
            if not changed:
                break
        for start, span, v in spans:   # 모르는 열만 덮은 합친 칸은 고르게 나눈다
            idx = list(range(start, min(start + span, n)))
            if span > 1 and v and idx and all(size[i] is None for i in idx):
                for i in idx:
                    size[i] = max(self._hu(v) // len(idx), 300)
        unknown = [i for i, x in enumerate(size) if x is None]
        if unknown:
            known = sum(x for x in size if x is not None)
            each = max((total - known) // len(unknown), default) if total else default
            for i in unknown:
                size[i] = each
        return size

    @staticmethod
    def _px(v, default):
        try:
            return min(max(int(float(v)), 1), 20000)
        except (TypeError, ValueError):
            return default

    def _set_pic_size(self, pic, W, H):
        for n in ("sz", "curSz"):
            e = first(pic, n)
            if e is not None:
                e.set("width", str(W))
                e.set("height", str(H))
        org = first(pic, "orgSz")
        ow = int(org.get("width", W) or W) if org is not None else W
        oh = int(org.get("height", H) or H) if org is not None else H
        ri = first(pic, "rotationInfo")
        if ri is not None:
            ri.set("centerX", str(W // 2))
            ri.set("centerY", str(H // 2))
        sca = next(iter(desc(pic, "scaMatrix")), None)
        if sca is not None and ow and oh:
            sca.set("e1", f"{W / ow:.6f}")
            sca.set("e5", f"{H / oh:.6f}")
        rect = first(pic, "imgRect")
        if rect is not None:
            pts = {lname(p): p for p in rect}
            for name, (x, y) in {"pt0": (0, 0), "pt1": (ow, 0), "pt2": (ow, oh), "pt3": (0, oh)}.items():
                if name in pts:
                    pts[name].set("x", str(x))
                    pts[name].set("y", str(y))

    def patch_image(self, orig, m):
        el = self._copy(orig)
        W = self._px(m.get("w"), 100) * PX
        H = self._px(m.get("h"), 100) * PX
        self._set_pic_size(el, W, H)
        self._pic_props(el, m)
        return el

    def _pic_props(self, pic, m):
        """효과·밝기·대비·뒤집기·배치(글자처럼/자리 차지/어울림/글 뒤로/글 앞으로)."""
        ns = ns_of(pic)
        img = next(iter(desc(pic, "img")), None)
        if img is not None:
            eff = {v: k for k, v in EFFECTS.items()}.get(m.get("effect"), "REAL_PIC")
            img.set("effect", eff)
            img.set("bright", str(_clamp_int(m.get("bright"), -100, 100)))
            img.set("contrast", str(_clamp_int(m.get("contrast"), -100, 100)))
        flip = first(pic, "flip")
        if flip is not None:
            flip.set("horizontal", "1" if m.get("flipH") else "0")
            flip.set("vertical", "1" if m.get("flipV") else "0")
        pos = first(pic, "pos")
        if pos is None:
            return
        wrap = m.get("wrap") or "inline"
        if wrap == "inline":
            pos.set("treatAsChar", "1")
            pic.set("textWrap", "TOP_AND_BOTTOM")
            return
        pos.set("treatAsChar", "0")
        pos.set("vertRelTo", "PARA")
        pos.set("horzRelTo", "COLUMN")
        pos.set("vertAlign", "TOP")
        pos.set("flowWithText", "1")
        x = _clamp_int(m.get("x"), -5000, 5000) * PX
        y = _clamp_int(m.get("y"), -5000, 5000) * PX
        if wrap in ("behind", "front"):
            pic.set("textWrap", "BEHIND_TEXT" if wrap == "behind" else "IN_FRONT_OF_TEXT")
            pos.set("allowOverlap", "1")
            pos.set("horzAlign", "LEFT")
            pos.set("horzOffset", str(max(x, 0)))
            pos.set("vertOffset", str(y))
        else:
            pic.set("textWrap", "SQUARE" if wrap == "square" else "TOP_AND_BOTTOM")
            pos.set("allowOverlap", "0")
            pos.set("horzAlign", HALIGN_OUT.get(m.get("align"), "LEFT") if wrap == "block"
                    else ("RIGHT" if m.get("align") == "right" else "LEFT"))
            pos.set("horzOffset", "0")
            pos.set("vertOffset", "0")

    def add_bin(self, data, mime):
        ext = IMG_TYPES[mime]
        if self.hpf is None:
            raise ValueError("content.hpf가 없어 그림을 넣을 수 없습니다.")
        n = 1
        while f"image{n}" in self.items or any(f"BinData/image{n}." in f for f in self.pkg.files):
            n += 1
        item_id, href = f"image{n}", f"BinData/image{n}.{ext}"
        self.pkg.set(href, data)
        manifest = next(iter(desc(self.hpf, "manifest")), None)
        if manifest is None:
            raise ValueError("content.hpf에 manifest가 없습니다.")
        sub(manifest, ns_of(manifest), "item", id=item_id, href=href, media_type=mime, isEmbeded="1")
        self.items[item_id] = (href, mime)
        self.hpf_dirty = True
        return item_id

    def new_image(self, m):
        ns, hc = self.ns, HC
        bin_id = m.get("bin") if m.get("bin") in self.items else None
        if not bin_id:
            mt = re.match(r"data:(image/[\w.+-]+);base64,(.*)", str(m.get("data") or ""), re.S)
            if not mt or mt.group(1) not in IMG_TYPES:
                raise ValueError("지원하지 않는 그림 형식입니다 (PNG, JPEG, GIF, BMP).")
            bin_id = self.add_bin(base64.b64decode(mt.group(2)), mt.group(1))
        W = self._px(m.get("w"), 100) * PX
        H = self._px(m.get("h"), 100) * PX
        NW = self._px(m.get("nw") or m.get("w"), 100) * PX
        NH = self._px(m.get("nh") or m.get("h"), 100) * PX
        pic = mk(ns, "pic", id=rand_id(), zOrder=self.next_z(), numberingType="PICTURE",
                 textWrap="TOP_AND_BOTTOM", textFlow="BOTH_SIDES", lock="0", dropcapstyle="None",
                 href="", groupLevel="0", instid=rand_id(), reverse="0")
        sub(pic, ns, "offset", x="0", y="0")
        sub(pic, ns, "orgSz", width=NW, height=NH)
        sub(pic, ns, "curSz", width=W, height=H)
        sub(pic, ns, "flip", horizontal="0", vertical="0")
        sub(pic, ns, "rotationInfo", angle="0", centerX=W // 2, centerY=H // 2, rotateimage="1")
        ri = sub(pic, ns, "renderingInfo")
        ident = dict(e1="1", e2="0", e3="0", e4="0", e5="1", e6="0")
        sub(ri, hc, "transMatrix", **ident)
        sub(ri, hc, "scaMatrix", **dict(ident, e1=f"{W / NW:.6f}", e5=f"{H / NH:.6f}"))
        sub(ri, hc, "rotMatrix", **ident)
        rect = sub(pic, ns, "imgRect")
        for name, (x, y) in (("pt0", (0, 0)), ("pt1", (NW, 0)), ("pt2", (NW, NH)), ("pt3", (0, NH))):
            sub(rect, hc, name, x=x, y=y)
        sub(pic, ns, "imgClip", left="0", right=NW, top="0", bottom=NH)
        sub(pic, ns, "inMargin", left="0", right="0", top="0", bottom="0")
        sub(pic, ns, "imgDim", dimwidth=NW, dimheight=NH)
        sub(pic, hc, "img", binaryItemIDRef=bin_id, bright="0", contrast="0", effect="REAL_PIC", alpha="0")
        sub(pic, ns, "effects")
        sub(pic, ns, "sz", width=W, widthRelTo="ABSOLUTE", height=H, heightRelTo="ABSOLUTE", protect="0")
        sub(pic, ns, "pos", treatAsChar="1", affectLSpacing="0", flowWithText="1", allowOverlap="0",
            holdAnchorAndSO="0", vertRelTo="PARA", horzRelTo="COLUMN", vertAlign="TOP", horzAlign="LEFT",
            vertOffset="0", horzOffset="0")
        sub(pic, ns, "outMargin", left="0", right="0", top="0", bottom="0")
        self._pic_props(pic, m)
        return pic


def save_model(pkg, sections):
    """pkg(Package)에 편집 모델을 적용한 새 Package를 돌려준다."""
    return Writer(pkg.clone()).save(sections or {})
