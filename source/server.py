"""HWPX 웹 편집기 서버.

실행:  py server.py  [--port 8000] [--host 127.0.0.1]
브라우저에서 http://127.0.0.1:8000 접속.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from lxml import etree

import blank
from hwpx_model import Package, build_view, save_model

# PyInstaller로 묶였을 때는 압축이 풀린 임시 폴더(_MEIPASS)에서 index.html을 읽는다
BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
MAX_UPLOAD = 200 * 1024 * 1024
DOC_TTL = 12 * 60 * 60

DOCS = {}  # id -> {"name", "pkg", "time"}
DOCS_LOCK = threading.Lock()
PDF_SRC = {}  # 일회용 키 -> PDF로 찍을 HTML


def find_browser():
    """PDF 변환에 쓸 Edge/Chrome 실행 파일 (환경변수 HWPX_PDF_BROWSER로 지정 가능)."""
    pf = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    cands = [os.environ.get("HWPX_PDF_BROWSER")]
    for base in filter(None, pf):
        cands += [os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                  os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")]
    cands += [shutil.which(n) for n in ("msedge", "chrome", "google-chrome", "chromium", "chromium-browser")]
    return next((c for c in cands if c and os.path.isfile(c)), None)


def html_to_pdf(url):
    exe = find_browser()
    if not exe:
        raise FileNotFoundError("Edge 또는 Chrome을 찾을 수 없습니다.")
    with tempfile.TemporaryDirectory(prefix="hwpx-pdf-") as tmp:
        out = os.path.join(tmp, "out.pdf")
        cmd = [exe, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
               "--disable-extensions", f"--user-data-dir={os.path.join(tmp, 'profile')}",
               "--no-pdf-header-footer", "--run-all-compositor-stages-before-draw",
               "--virtual-time-budget=15000", f"--print-to-pdf={out}", url]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if not os.path.isfile(out) or os.path.getsize(out) == 0:
            raise RuntimeError("PDF를 만들지 못했습니다.")
        with open(out, "rb") as f:
            return f.read()


def cleanup_docs():
    now = time.time()
    with DOCS_LOCK:
        for k in [k for k, v in DOCS.items() if now - v["time"] > DOC_TTL]:
            del DOCS[k]


def hwpx_name(name):
    name = (name or "새 문서").strip().replace("/", "_").replace("\\", "_")
    if name.lower().endswith(".hwp"):
        name = name[:-4]
    return name if name.lower().endswith(".hwpx") else name + ".hwpx"


def register(name, pkg):
    cleanup_docs()
    doc_id = uuid.uuid4().hex
    with DOCS_LOCK:
        DOCS[doc_id] = {"name": name, "pkg": pkg, "time": time.time()}
    return doc_id


def get_doc(doc_id):
    with DOCS_LOCK:
        doc = DOCS.get(doc_id)
        if doc:
            doc["time"] = time.time()
    if not doc:
        raise ValueError("문서를 찾을 수 없습니다. 파일을 다시 열어 주세요.")
    return doc


def view_of(doc_id, doc):
    view = build_view(doc["pkg"])
    view.update({"id": doc_id, "name": doc["name"]})
    if doc.get("from_hwp"):
        view["fromHwp"] = True
        view["skipped"] = doc.get("skipped") or {}
    return view


class Handler(BaseHTTPRequestHandler):
    server_version = "HWPXEditor/2.0"

    def log_message(self, fmt, *args):
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))

    def send_body(self, body, ctype, status=200, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, status=200):
        self.send_body(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8", status)

    def read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD:
            raise ValueError("파일이 너무 큽니다.")
        return self.rfile.read(length)

    def query(self):
        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    def route(self, method):
        path = urlparse(self.path).path.strip("/")
        return getattr(self, f"{method}_{path.replace('/', '_') or 'index'}", None)

    def handle_call(self, method):
        fn = self.route(method)
        if fn is None:
            self.send_error(404)
            return
        try:
            fn()
        except zipfile.BadZipFile:
            self.send_json({"error": "올바른 HWPX(ZIP) 파일이 아닙니다."}, 400)
        except subprocess.TimeoutExpired:
            self.send_json({"error": "PDF 변환 시간이 너무 오래 걸립니다."}, 500)
        except (ValueError, KeyError, etree.XMLSyntaxError) as e:
            self.send_json({"error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            self.send_json({"error": f"서버 오류: {e}"}, 500)

    def do_GET(self):
        self.handle_call("get")

    def do_POST(self):
        self.handle_call("post")

    # ------------------------------------------------------------ GET
    def get_index(self):
        self.send_body((BASE_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")

    def get_api_bin(self):
        q = self.query()
        data, media = get_doc(q.get("id"))["pkg"].bin_data(q.get("item"))
        if data is None:
            self.send_error(404)
            return
        self.send_body(data, media)

    def get_api_pdfsrc(self):
        html = PDF_SRC.get(self.query().get("k"))
        if html is None:
            self.send_error(404)
            return
        self.send_body(html.encode("utf-8"), "text/html; charset=utf-8")

    def get_api_pdfinfo(self):
        self.send_json({"available": bool(find_browser())})

    def get_api_download(self):
        q = self.query()
        doc = get_doc(q.get("id"))
        name = hwpx_name(q.get("name") or doc["name"])
        self.send_body(doc["pkg"].to_bytes(), "application/hwp+zip",
                       headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name)})

    # ------------------------------------------------------------ POST
    def post_api_open(self):
        name = hwpx_name(self.query().get("name"))
        pkg = Package.from_bytes(self.read_body())
        doc_id = register(name, pkg)
        if pkg.from_hwp:   # 첫 화면에만 "구형 .hwp에서 바꿈" 안내
            DOCS[doc_id].update(from_hwp=True, skipped=pkg.skipped)
        self.send_json(view_of(doc_id, DOCS[doc_id]))

    def post_api_new(self):
        req = json.loads(self.read_body() or b"{}")
        title = (req.get("title") or "").strip()
        pkg = Package.from_bytes(blank.new_hwpx(title))
        doc_id = register(hwpx_name(req.get("name") or title or "새 문서"), pkg)
        self.send_json(view_of(doc_id, DOCS[doc_id]))

    def post_api_pdf(self):
        req = json.loads(self.read_body() or b"{}")
        get_doc(req.get("id"))  # 열린 문서인지 확인
        key = uuid.uuid4().hex
        PDF_SRC[key] = str(req.get("html") or "")
        try:
            port = self.server.server_address[1]
            try:
                data = html_to_pdf(f"http://127.0.0.1:{port}/api/pdfsrc?k={key}")
            except FileNotFoundError as e:
                self.send_json({"error": str(e), "noBrowser": True}, 501)
                return
        finally:
            PDF_SRC.pop(key, None)
        name = hwpx_name(req.get("name")).rsplit(".", 1)[0] + ".pdf"
        self.send_body(data, "application/pdf",
                       headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name)})

    def post_api_save(self):
        req = json.loads(self.read_body() or b"{}")
        doc = get_doc(req.get("id"))
        new_pkg = save_model(doc["pkg"], req.get("sections") or {})
        new_pkg.to_bytes()  # 직렬화가 되는지 미리 확인
        with DOCS_LOCK:
            doc["pkg"] = new_pkg
            doc.pop("from_hwp", None)
            if req.get("name"):
                doc["name"] = hwpx_name(req["name"])
        view = view_of(req["id"], doc)
        view["srcmap"] = getattr(new_pkg, "srcmap", {}) or {}
        self.send_json(view)


def main():
    ap = argparse.ArgumentParser(description="HWPX 웹 편집기")
    ap.add_argument("--host", default="127.0.0.1",
                    help="0.0.0.0 으로 주면 같은 네트워크의 다른 기기에서도 접속 가능")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    shown = "127.0.0.1" if args.host == "0.0.0.0" else args.host
    print(f"HWPX 편집기 실행 중: http://{shown}:{args.port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
