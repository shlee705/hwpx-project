"""구형 한글 문서(.hwp, HWP 5.x)를 읽어 편집기 모델로 바꾼다.

본 제품은 한글과컴퓨터의 한/글 문서 파일(.hwp) 공개 문서를 참고하여 개발하였습니다.

옮기는 것: 글자(글꼴·크기·색·굵게·기울임·밑줄·취소선·첨자·자간·형광펜), 문단(정렬·줄 간격·여백·
들여쓰기·간격·쪽 나누기), 표(합친 칸·칸 너비/높이·배경·테두리·세로 정렬), 그림(PNG/JPEG/GIF/BMP,
크기·배치·효과), 쪽 설정(용지·여백·방향), 머리말·꼬리말 글, 쪽 번호 위치.
옮기지 않는 것: 글상자·도형·수식·각주·차트·OLE 개체, 문단 번호/글머리표 자동 번호, 스타일 이름 등.
"""

import base64
import struct
import zlib

OLE_SIG = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
MM = 7200 / 25.4
PX = 75

# ---------------------------------------------------------------- OLE(CFB) 복합 파일 읽기


def read_cfb(data):
    """{경로: 바이트} (예: "BodyText/Section0")."""
    if data[:8] != OLE_SIG:
        raise ValueError("OLE 복합 문서가 아닙니다.")
    u16 = lambda o: struct.unpack_from("<H", data, o)[0]  # noqa: E731
    u32 = lambda o: struct.unpack_from("<I", data, o)[0]  # noqa: E731
    ssz = 1 << u16(30)
    msz = 1 << u16(32)
    n_fat, dir_start = u32(44), u32(48)
    cutoff, mfat_start, n_mfat = u32(56), u32(60), u32(64)
    difat_start, n_difat = u32(68), u32(72)
    END = 0xFFFFFFFA

    def sector(i):
        o = (i + 1) * ssz
        return data[o:o + ssz]

    difat = [u32(76 + 4 * i) for i in range(109)]
    s = difat_start
    for _ in range(n_difat):
        if s >= END:
            break
        sec = sector(s)
        difat += list(struct.unpack_from(f"<{ssz // 4 - 1}I", sec))
        s = struct.unpack_from("<I", sec, ssz - 4)[0]
    fat = []
    for fs in [x for x in difat if x < END][:n_fat]:
        fat += struct.unpack(f"<{ssz // 4}I", sector(fs))

    def chain(start, table):
        out, s, seen = [], start, set()
        while s < END and s < len(table) and s not in seen:
            seen.add(s)
            out.append(s)
            s = table[s]
        return out

    def read_big(start):
        return b"".join(sector(s) for s in chain(start, fat))

    dirdata = read_big(dir_start)
    entries = []
    for i in range(len(dirdata) // 128):
        e = dirdata[i * 128:(i + 1) * 128]
        nlen = struct.unpack_from("<H", e, 64)[0]
        name = e[:max(nlen - 2, 0)].decode("utf-16-le", "replace")
        typ = e[66]
        left, right, child = struct.unpack_from("<III", e, 68)
        start = struct.unpack_from("<I", e, 116)[0]
        size = struct.unpack_from("<Q", e, 120)[0] & 0xFFFFFFFF
        entries.append({"name": name, "type": typ, "l": left, "r": right, "c": child, "start": start, "size": size})
    if not entries:
        raise ValueError("빈 OLE 문서입니다.")
    root = entries[0]
    ministream = read_big(root["start"])
    mfat = []
    for s in chain(mfat_start, fat)[:n_mfat or 10**9]:
        mfat += struct.unpack(f"<{ssz // 4}I", sector(s))

    def read_stream(e):
        if e["size"] < cutoff:
            raw = b"".join(ministream[s * msz:(s + 1) * msz] for s in chain(e["start"], mfat))
        else:
            raw = read_big(e["start"])
        return raw[:e["size"]]

    files = {}

    def walk(idx, prefix, depth=0):
        stack, seen = [idx], set()
        while stack:
            i = stack.pop()
            if i >= len(entries) or i in seen or depth > 32:
                continue
            seen.add(i)
            e = entries[i]
            stack += [e["l"], e["r"]]
            path = prefix + e["name"]
            if e["type"] == 2:
                files[path] = read_stream(e)
            elif e["type"] == 1 and e["c"] < len(entries):
                walk(e["c"], path + "/", depth + 1)
    if root["c"] < len(entries):
        walk(root["c"], "")
    return files


# ---------------------------------------------------------------- 레코드

def inflate(raw):
    for wbits in (-15, 15):
        try:
            return zlib.decompress(raw, wbits)
        except zlib.error:
            pass
    return raw


def records(data):
    out, i, n = [], 0, len(data)
    while i + 4 <= n:
        h = struct.unpack_from("<I", data, i)[0]
        i += 4
        tag, level, size = h & 0x3FF, (h >> 10) & 0x3FF, (h >> 20) & 0xFFF
        if size == 0xFFF:
            if i + 4 > n:
                break
            size = struct.unpack_from("<I", data, i)[0]
            i += 4
        out.append((tag, level, data[i:i + size]))
        i += size
    return out


def tree(recs):
    root = {"tag": None, "level": -1, "data": b"", "kids": []}
    stack = [root]
    for tag, lv, d in recs:
        node = {"tag": tag, "level": lv, "data": d, "kids": []}
        while stack[-1]["level"] >= lv:
            stack.pop()
        stack[-1]["kids"].append(node)
        stack.append(node)
    return root["kids"]


T_ID_MAPPINGS, T_BIN_DATA, T_FACE_NAME, T_BORDER_FILL, T_CHAR_SHAPE, T_PARA_SHAPE = 17, 18, 19, 20, 21, 25
T_PARA_HEADER, T_PARA_TEXT, T_PARA_CHAR_SHAPE = 66, 67, 68
T_CTRL_HEADER, T_LIST_HEADER, T_PAGE_DEF, T_TABLE = 71, 72, 73, 77
T_SHAPE_PICTURE, T_SHAPE_CONTAINER = 85, 86


def _u(fmt, d, o, default=0):
    try:
        return struct.unpack_from(fmt, d, o)[0]
    except struct.error:
        return default


def color(c):
    if c is None or c == 0xFFFFFFFF:
        return ""
    return "#%02x%02x%02x" % (c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF)


def ctrl_id(d):
    return d[:4][::-1].decode("latin-1") if len(d) >= 4 else ""


# ---------------------------------------------------------------- DocInfo

# 한글이 같은 .hwp를 HWPX로 저장할 때 쓰는 이름과 맞춘 것 (3 → DASH는 실제 비교로 확인)
BORDER_TYPES = {0: "NONE", 1: "SOLID", 2: "LONG_DASH", 3: "DASH", 4: "DASH_DOT", 5: "DASH_DOT_DOT", 6: "LONG_DASH",
                7: "CIRCLE", 8: "DOUBLE_SLIM", 9: "SLIM_THICK", 10: "THICK_SLIM", 11: "SLIM_THICK_SLIM"}
BORDER_MM = [0.1, 0.12, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.7, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0]
ALIGNS = {0: "justify", 1: "left", 2: "right", 3: "center", 4: "justify", 5: "justify"}


class DocInfo:
    def __init__(self, data):
        self.counts, self.faces, self.bins, self.borders, self.chars, self.paras = [], [], [], [], [], []
        for tag, _lv, d in records(data):
            if tag == T_ID_MAPPINGS:
                self.counts = list(struct.unpack_from(f"<{len(d) // 4}i", d))
            elif tag == T_FACE_NAME:
                n = _u("<H", d, 1)
                self.faces.append(d[3:3 + 2 * n].decode("utf-16-le", "replace"))
            elif tag == T_BIN_DATA:
                self.bins.append(self._bin(d))
            elif tag == T_BORDER_FILL:
                self.borders.append(self._border(d))
            elif tag == T_CHAR_SHAPE:
                self.chars.append(self._char(d))
            elif tag == T_PARA_SHAPE:
                self.paras.append(self._para(d))
        n_hangul = self.counts[1] if len(self.counts) > 1 else len(self.faces)
        self.hangul_faces = self.faces[:max(n_hangul, 0)] or self.faces

    @staticmethod
    def _bin(d):
        attr = _u("<H", d, 0)
        typ, comp = attr & 0xF, (attr >> 4) & 0x3
        if typ == 0:  # 바깥 파일 연결 - 못 옮김
            return {"type": "link"}
        bid = _u("<H", d, 2)
        n = _u("<H", d, 4)
        ext = d[6:6 + 2 * n].decode("utf-16-le", "replace").lower()
        return {"type": "embed", "id": bid, "ext": ext, "comp": comp}

    @staticmethod
    def _border(d):
        sides = {}
        for k, off in (("l", 2), ("r", 8), ("t", 14), ("b", 20)):
            t, w, c = _u("<B", d, off), _u("<B", d, off + 1), _u("<I", d, off + 2)
            sides[k] = f"{BORDER_TYPES.get(t, 'SOLID')}|{BORDER_MM[min(w, 15)]} mm|{color(c) or '#000000'}"
        fill = _u("<I", d, 32)
        bg = color(_u("<I", d, 36, None)) if fill & 1 else ""
        return {"bd": sides, "bg": "" if bg in ("#ffffff",) else bg}

    def _char(self, d):
        face = _u("<H", d, 0)
        attr = _u("<I", d, 46)
        under = (attr >> 2) & 3
        shade = _u("<I", d, 60, 0xFFFFFFFF)
        return {"face": face, "size": _u("<i", d, 42, 1000) / 100, "sp": _u("<b", d, 21), "ra": _u("<B", d, 14, 100),
                "i": bool(attr & 1), "b": bool(attr & 2), "u": under != 0,
                "sup": bool(attr & (1 << 15)), "sub": bool(attr & (1 << 16)),
                "s": ((attr >> 18) & 7) != 0, "color": color(_u("<I", d, 52)) or "#000000",
                "bg": "" if shade in (0xFFFFFFFF, 0x00FFFFFF) else color(shade)}

    @staticmethod
    def _para(d):
        a1 = _u("<I", d, 0)
        if len(d) >= 54:
            ls_type, ls = _u("<I", d, 46) & 0x1F, _u("<I", d, 50)
        else:
            ls_type, ls = a1 & 3, _u("<i", d, 24)
        pt = lambda o: round(_u("<i", d, o) / 200 * 2) / 2  # noqa: E731  (값은 HWPUNIT의 2배)
        return {"align": ALIGNS.get((a1 >> 2) & 7, "justify"), "ls": ls if ls_type == 0 and 30 <= ls <= 1000 else None,
                "ml": pt(4), "mr": pt(8), "ti": pt(12), "sb": pt(16), "sa": pt(20)}

    def style(self, cid):
        c = self.chars[cid] if 0 <= cid < len(self.chars) else None
        if c is None:
            return {"font": "함초롬바탕", "size": 10, "color": "#000000", "bg": "", "b": False, "i": False,
                    "u": False, "s": False, "sup": False, "sub": False, "sp": 0, "ra": 100}
        font = self.hangul_faces[c["face"]] if 0 <= c["face"] < len(self.hangul_faces) else "함초롬바탕"
        return {"font": font, "size": c["size"], "color": c["color"], "bg": c["bg"], "b": c["b"], "i": c["i"],
                "u": c["u"], "s": c["s"], "sup": c["sup"], "sub": c["sub"] and not c["sup"],
                "sp": max(-50, min(50, c["sp"])), "ra": max(50, min(200, c["ra"] or 100))}

    def para(self, pid):
        return self.paras[pid] if 0 <= pid < len(self.paras) else {"align": "justify", "ls": None, "ml": 0, "mr": 0,
                                                                   "ti": 0, "sb": 0, "sa": 0}

    def border(self, bid):  # bid는 1부터
        return self.borders[bid - 1] if 1 <= bid <= len(self.borders) else None


# ---------------------------------------------------------------- 본문

CHAR_CTRL = {0, 10, 13, 24, 25, 26, 27, 28, 29, 30, 31}
INLINE_CTRL = {4, 5, 6, 7, 8, 9, 19, 20}
WRAP = {0: "square", 1: "square", 2: "square", 3: "block", 4: "behind", 5: "front"}
HALIGN = {0: "left", 1: "center", 2: "right", 3: "left", 4: "right"}
PAGE_POS = {1: "TOP_LEFT", 2: "TOP_CENTER", 3: "TOP_RIGHT", 4: "BOTTOM_LEFT", 5: "BOTTOM_CENTER",
            6: "BOTTOM_RIGHT", 7: "TOP_OUTER", 8: "BOTTOM_OUTER", 9: "TOP_INNER", 10: "BOTTOM_INNER"}
MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "bmp": "image/bmp"}


class Converter:
    def __init__(self, files, compressed):
        self.files = {k.lower(): v for k, v in files.items()}
        self.compressed = compressed
        self.info = DocInfo(self._stream("DocInfo"))
        self.setup = None
        self.skipped = {}

    def _stream(self, name, force=None):
        raw = self.files.get(name.lower())
        if raw is None:
            return b""
        comp = self.compressed if force is None else force
        return inflate(raw) if comp else raw

    def note(self, what):
        self.skipped[what] = self.skipped.get(what, 0) + 1

    # --- 문단들
    def paragraphs(self, nodes):
        """같은 수준의 노드 목록에서 문단(PARA_HEADER)들을 블록으로."""
        out = []
        for n in nodes:
            if n["tag"] == T_PARA_HEADER:
                out += self.paragraph(n)
        return out

    def paragraph(self, node):
        d = node["data"]
        pid = _u("<H", d, 8)
        brk = _u("<B", d, 11)
        kids = node["kids"]
        text = next((k["data"] for k in kids if k["tag"] == T_PARA_TEXT), b"")
        cs = next((k["data"] for k in kids if k["tag"] == T_PARA_CHAR_SHAPE), b"")
        ctrls = [k for k in kids if k["tag"] == T_CTRL_HEADER]
        shapes = [struct.unpack_from("<II", cs, i) for i in range(0, len(cs) - 7, 8)] or [(0, 0)]

        def shape_at(pos):
            sid = shapes[0][1]
            for p, s in shapes:
                if p <= pos:
                    sid = s
                else:
                    break
            return sid

        n = len(text) // 2
        codes = struct.unpack(f"<{n}H", text[:n * 2]) if n else ()
        items, objs, i, ci = [], [], 0, 0
        while i < n:
            c = codes[i]
            if c >= 32:
                items.append((i, chr(c)))
                i += 1
            elif c in CHAR_CTRL:
                if c == 10:
                    items.append((i, "\n"))
                elif c in (30, 31):
                    items.append((i, " "))
                elif c == 24:
                    items.append((i, "-"))
                i += 1
            elif c in INLINE_CTRL:
                if c == 9:
                    items.append((i, "\t"))
                i += 8
            else:
                if ci < len(ctrls):
                    objs += self.control(ctrls[ci])
                ci += 1
                i += 8
        for k in ctrls[ci:]:  # 글자 자리 없이 붙은 개체(드묾)
            objs += self.control(k)
        # 글자 모양별 run
        runs = []
        for pos, ch in items:
            st = self.info.style(shape_at(pos))
            if runs and runs[-1]["st"] == st:
                runs[-1]["t"] += ch
            else:
                runs.append({"t": ch, "st": st})
        ps = self.info.para(pid)
        p = {"type": "p", "align": ps["align"], "ls": ps["ls"], "ml": ps["ml"], "mr": ps["mr"], "ti": ps["ti"],
             "sb": ps["sb"], "sa": ps["sa"], "pb": bool(brk & 0x04), "runs": runs}
        if not runs:
            p["runs"] = [{"t": "", "st": self.info.style(shapes[0][1])}]
        has_text = any(r["t"].strip() for r in runs)
        # 글 뒤/앞·어울림 그림은 붙은 문단 앞에 둔다 (위치 기준이 그 문단의 윗변)
        floats = [o for o in objs if o["type"] == "image" and o.get("wrap") in ("behind", "front", "square")]
        objs = [o for o in objs if o not in floats]
        if floats and not objs:
            return floats + [p]
        if floats:
            return floats + self._with_objs(p, objs, has_text, ps)
        return self._with_objs(p, objs, has_text, ps)

    def _with_objs(self, p, objs, has_text, ps):
        if objs and not has_text:
            apara = {k: p[k] for k in ("align", "ls", "ml", "mr", "ti", "sb", "sa")}
            objs[0]["apara"] = dict(apara, pb=p["pb"])
            for o in objs:  # 개체만 담은 문단: 문단 정렬을 개체에 넘긴다
                if o.get("wrap", "inline") == "inline" and o["type"] == "image" or o["type"] == "table" and not o.get("align"):
                    o["align"] = ps["align"] if ps["align"] != "justify" else "left"
            return objs
        return [p] + objs

    # --- 컨트롤
    def control(self, node):
        cid = ctrl_id(node["data"])
        if cid == "tbl ":
            t = self.table(node)
            return [t] if t else []
        if cid == "gso ":
            im = self.picture(node)
            if im:
                return [im]
            self.note("도형·글상자")
            return []
        if cid in ("secd",):
            self.section_def(node)
        elif cid in ("head", "foot"):
            self.header_footer(node, cid)
        elif cid == "pgnp":
            if self.setup is not None:
                pos = (_u("<I", node["data"], 4) >> 8) & 0xF
                self.setup["pageNum"] = PAGE_POS.get(pos, "")
        elif cid in ("eqed",):
            self.note("수식")
        elif cid in ("fn  ", "en  "):
            self.note("각주·미주")
        return []

    @staticmethod
    def obj_props(d):
        attr = _u("<I", d, 4)
        return {"inline": bool(attr & 1), "wrap": WRAP.get((attr >> 21) & 7, "block"),
                "halign": HALIGN.get((attr >> 10) & 7, "left"),
                "y": _u("<i", d, 8) / PX, "x": _u("<i", d, 12) / PX,
                "w": round(_u("<I", d, 16) / PX, 2), "h": round(_u("<I", d, 20) / PX, 2)}

    def section_def(self, node):
        pd = next((k["data"] for k in node["kids"] if k["tag"] == T_PAGE_DEF), None)
        if not pd or len(pd) < 40:
            return
        v = struct.unpack_from("<9I", pd, 0)
        attr = _u("<I", pd, 36)
        mm = lambda x: round(x / MM, 1)  # noqa: E731
        w, h = mm(v[0]), mm(v[1])
        if self.setup is None:
            self.setup = {"w": min(w, h), "h": max(w, h), "landscape": bool(attr & 1),
                          "margin": {"left": mm(v[2]), "right": mm(v[3]), "top": mm(v[4]), "bottom": mm(v[5]),
                                     "header": mm(v[6]), "footer": mm(v[7]), "gutter": mm(v[8])},
                          "pageNum": "", "header": "", "footer": ""}

    def _list_text(self, node):
        lines = []
        for b in self.paragraphs(self._flatten_lists(node)):
            if b["type"] == "p":
                lines.append("".join(r["t"] for r in b["runs"]))
        return "\n".join(lines).strip("\n")

    @staticmethod
    def _flatten_lists(node):
        out = []
        for k in node["kids"]:
            if k["tag"] == T_LIST_HEADER:
                out += [x for x in k["kids"] if x["tag"] == T_PARA_HEADER]
            elif k["tag"] == T_PARA_HEADER:
                out.append(k)
        return out

    def header_footer(self, node, cid):
        if self.setup is None:
            return
        key = "header" if cid == "head" else "footer"
        if not self.setup.get(key):
            self.setup[key] = self._list_text(node)

    def table(self, node):
        d = node["data"]
        op = self.obj_props(d)
        kids = node["kids"]
        tinfo = next((k["data"] for k in kids if k["tag"] == T_TABLE), b"")
        nrows, ncols = _u("<H", tinfo, 4), _u("<H", tinfo, 6)
        tpad = [_u("<H", tinfo, 10 + 2 * i) for i in range(4)] if len(tinfo) >= 18 else None
        cells, cur = [], None
        for k in kids:
            if k["tag"] == T_LIST_HEADER:
                cur = {"hdr": k["data"], "paras": [x for x in k["kids"] if x["tag"] == T_PARA_HEADER]}
                cells.append(cur)
            elif k["tag"] == T_PARA_HEADER and cur is not None:
                cur["paras"].append(k)
        if not cells:
            return None
        rows = {}
        for c in cells:
            h = c["hdr"]
            cell = None
            for off in (8, 6):   # 문단 수 뒤에 붙는 속성 길이가 판마다 달라서 둘 다 시도
                col, row, cs, rs = (_u("<H", h, off + 2 * i) for i in range(4))
                if 1 <= cs <= max(ncols, 1) and 1 <= rs <= max(nrows, 1) and col < max(ncols, 1) and row < max(nrows, 1):
                    w, hh = _u("<I", h, off + 8), _u("<I", h, off + 12)
                    pad = [_u("<H", h, off + 16 + 2 * i) for i in range(4)]
                    bf = _u("<H", h, off + 24)
                    cell = (col, row, cs, rs, w, hh, bf, pad)
                    break
            if cell is None:
                continue
            col, row, cs, rs, w, hh, bf, pad = cell
            flags = _u("<I", h, 4) if len(h) >= 8 else _u("<I", h, 2)
            va = {0: "top", 1: "middle", 2: "bottom"}.get((flags >> 5) & 3, "middle")
            b = self.info.border(bf) or {}
            rows.setdefault(row, []).append((col, {
                "colSpan": cs, "rowSpan": rs, "w": round(w / PX, 2) or None, "h": round(hh / PX, 2) or None,
                # 한글은 .hwp를 열 때 칸마다 적힌 여백이 아니라 표 전체 안쪽 여백을 쓴다 (hasMargin=0)
                "va": va, "bg": b.get("bg", ""), "bd": b.get("bd"),
                "paras": self.paragraphs(c["paras"]) or [{"type": "p", "runs": []}]}))
        out_rows = [[c for _, c in sorted(rows[r], key=lambda x: x[0])] for r in sorted(rows)]
        t = {"type": "table", "rows": out_rows, "tw": round(op["w"], 2) or None}
        if tpad:
            t["pad"] = tpad
        if not op["inline"]:
            t["align"] = op["halign"]
        return t

    def picture(self, node):
        def find(n, tag):
            for k in n["kids"]:
                if k["tag"] == T_SHAPE_CONTAINER:
                    return None   # 묶음 개체는 옮기지 않는다
                if k["tag"] == tag:
                    return k
                r = find(k, tag)
                if r is not None:
                    return r
            return None
        pic = find(node, T_SHAPE_PICTURE)
        if pic is None:
            return None
        pd = pic["data"]
        bright, contrast, effect = _u("<b", pd, 68), _u("<b", pd, 69), _u("<B", pd, 70)
        bin_id = _u("<H", pd, 71)
        data, mime = self.bin_data(bin_id)
        if data is None:
            self.note("그림(지원하지 않는 형식)")
            return None
        op = self.obj_props(node["data"])
        w, h = max(round(op["w"]), 10), max(round(op["h"]), 10)
        im = {"type": "image", "data": f"data:{mime};base64," + base64.b64encode(data).decode(),
              "w": w, "h": h, "nw": w, "nh": h,
              "effect": {1: "gray", 2: "bw"}.get(effect, "real"),
              "bright": max(-100, min(100, bright)), "contrast": max(-100, min(100, contrast)),
              "wrap": "inline" if op["inline"] else op["wrap"], "align": op["halign"]}
        if im["wrap"] in ("behind", "front"):
            im["x"], im["y"] = max(0, round(op["x"])), round(op["y"])
        return im

    def bin_data(self, bin_id):
        if not (1 <= bin_id <= len(self.info.bins)):
            return None, None
        b = self.info.bins[bin_id - 1]
        if b.get("type") != "embed" or b["ext"] not in MIME:
            return None, None
        name = "BinData/BIN%04X.%s" % (b["id"], b["ext"])
        raw = self.files.get(name.lower())
        if raw is None:
            return None, None
        comp = {1: True, 2: False}.get(b["comp"], self.compressed)
        return (inflate(raw) if comp else raw), MIME[b["ext"]]

    # --- 전체
    def convert(self):
        blocks = []
        k = 0
        while f"bodytext/section{k}" in self.files:
            recs = records(self._stream(f"BodyText/Section{k}"))
            sec = self.paragraphs(tree(recs))
            if k > 0 and sec:   # 구역이 여럿이면 쪽을 나눠 이어 붙인다
                if sec[0]["type"] == "p":
                    sec[0]["pb"] = True
                else:
                    sec.insert(0, {"type": "p", "pb": True, "runs": []})
            blocks += sec
            k += 1
        if k == 0:
            raise ValueError("본문(BodyText)이 없는 HWP 문서입니다.")
        return blocks, self.setup, self.skipped


def file_flags(files):
    fh = files.get("FileHeader") or next((v for k, v in files.items() if k.lower() == "fileheader"), b"")
    if not fh.startswith(b"HWP Document File"):
        raise ValueError("한글 문서(.hwp)가 아닙니다.")
    return _u("<I", fh, 36)


def preview_text(files):
    raw = next((v for k, v in files.items() if k.lower() == "prvtext"), b"")
    return raw.decode("utf-16-le", "replace")


def hwp_to_model(data):
    """(blocks, setup, skipped) - .hwp 바이트를 편집기 모델로."""
    files = read_cfb(data)
    flags = file_flags(files)
    if flags & 0x02:
        raise ValueError("암호가 걸린 한글 문서입니다. 한글에서 암호를 푼 뒤 다시 여세요.")
    if flags & 0x04:
        raise ValueError("배포용(읽기 전용) 한글 문서라 내용을 꺼낼 수 없습니다.")
    if flags & (0x10 | 0x100 | 0x400):
        raise ValueError("보안(DRM·인증서 암호화)이 걸린 한글 문서라 열 수 없습니다.")
    return Converter(files, bool(flags & 0x01)).convert()


def hwp_to_hwpx(data):
    """.hwp 바이트를 새 HWPX Package로 바꾼다. (pkg, skipped)"""
    import blank
    from hwpx_model import Package, save_model
    blocks, setup, skipped = hwp_to_model(data)
    pkg = Package.from_bytes(blank.new_hwpx(""))
    sec = pkg.sections()[0]
    payload = {"blocks": blocks}
    if setup:
        payload["setup"] = setup
    return save_model(pkg, {sec: payload}), skipped
