"""HWPX 편집기 - Windows 데스크톱 앱.

내장 HTTP 서버(server.py)를 빈 포트에 띄우고, 그 화면을 WebView2 창(pywebview)으로 보여준다.
열기/저장/PDF 저장은 Windows 기본 파일 대화상자를 쓴다.

실행:  python app.py [열 파일.hwpx]
"""

import os
import sys
import threading
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

import webview

import server
from hwpx_model import Package

APP_NAME = "HWPX 편집기"
HWPX_TYPES = ("HWPX 문서 (*.hwpx)", "모든 파일 (*.*)")
OPEN_TYPES = ("한글 문서 (*.hwpx;*.hwp)", "HWPX 문서 (*.hwpx)", "구형 한글 문서 (*.hwp)", "모든 파일 (*.*)")
PDF_TYPES = ("PDF 문서 (*.pdf)",)


class Api:
    """화면(JavaScript)에서 window.pywebview.api.<이름>(...) 으로 부르는 함수들.

    pywebview는 이 객체의 공개 속성을 모두 훑어 JavaScript에 연결하므로,
    창 객체 같은 내부 상태는 반드시 _ 로 시작하는 이름으로 둔다 (안 그러면 끝없이 훑는다).
    """

    def __init__(self, port, start_file=None):
        self._port = port
        self._start_file = start_file
        self._window = None
        self._dirty = False
        self._force_close = False

    # ---------------------------------------------------------------- 내부
    def _register(self, path):
        pkg = Package.from_bytes(Path(path).read_bytes())
        name = server.hwpx_name(os.path.basename(path))
        doc_id = server.register(name, pkg)
        if pkg.from_hwp:
            # 구형 .hwp에서 바꾼 문서: 원본을 덮어쓰지 않도록 경로를 비워 두어, 처음 저장할 때 새 이름을 묻는다
            server.DOCS[doc_id].update(from_hwp=True, skipped=pkg.skipped, start_dir=os.path.dirname(str(path)))
        else:
            server.DOCS[doc_id]["path"] = str(path)
        view = server.view_of(doc_id, server.DOCS[doc_id])
        view["path"] = str(path)
        return view

    def _dialog(self, kind, types, name=None, directory=""):
        res = self._window.create_file_dialog(kind, directory=directory, save_filename=name or "",
                                             file_types=types)
        if not res:
            return None
        return res if isinstance(res, str) else res[0]

    # ---------------------------------------------------------------- 열기
    def startup_view(self):
        """명령줄로 받은 파일(더블클릭으로 연 .hwpx)이 있으면 열어 준다."""
        path, self._start_file = self._start_file, None
        if path and os.path.isfile(path) and path.lower().endswith((".hwpx", ".hwp")):
            try:
                return self._register(path)
            except Exception as e:  # noqa: BLE001
                return {"error": f"{os.path.basename(path)} 열기 실패: {e}"}
        return None

    def open_dialog(self):
        path = self._dialog(webview.FileDialog.OPEN, OPEN_TYPES)
        if not path:
            return None
        try:
            return self._register(path)
        except Exception as e:  # noqa: BLE001
            return {"error": f"열기 실패: {e}"}

    # ---------------------------------------------------------------- 저장
    def write_hwpx(self, doc_id, name, save_as=False):
        """서버에 저장된(적용된) 문서를 디스크에 쓴다. 경로가 없거나 save_as면 대화상자."""
        doc = server.DOCS.get(doc_id)
        if not doc:
            return {"error": "문서를 찾을 수 없습니다."}
        path = doc.get("path")
        if save_as or not path:
            start_dir = os.path.dirname(path) if path else (doc.get("start_dir") or str(Path.home() / "Documents"))
            path = self._dialog(webview.FileDialog.SAVE, HWPX_TYPES, server.hwpx_name(name), start_dir)
            if not path:
                return None
            if not path.lower().endswith(".hwpx"):
                path += ".hwpx"
        try:
            data = doc["pkg"].to_bytes()
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)  # 다 쓴 뒤에 바꿔치기: 쓰다 실패해도 원본이 남는다
        except OSError as e:
            return {"error": f"저장 실패: {e}"}
        doc["path"] = path
        doc["name"] = os.path.basename(path)
        return {"path": path, "name": doc["name"]}

    def save_pdf(self, doc_id, name, html):
        doc = server.DOCS.get(doc_id)
        if not doc:
            return {"error": "문서를 찾을 수 없습니다."}
        base = os.path.splitext(server.hwpx_name(name))[0] + ".pdf"
        start_dir = os.path.dirname(doc["path"]) if doc.get("path") else str(Path.home() / "Documents")
        path = self._dialog(webview.FileDialog.SAVE, PDF_TYPES, base, start_dir)
        if not path:
            return None
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        key = uuid.uuid4().hex
        server.PDF_SRC[key] = html
        try:
            data = server.html_to_pdf(f"http://127.0.0.1:{self._port}/api/pdfsrc?k={key}")
            with open(path, "wb") as f:
                f.write(data)
        except FileNotFoundError as e:
            return {"error": str(e), "noBrowser": True}
        except Exception as e:  # noqa: BLE001
            return {"error": f"PDF 저장 실패: {e}"}
        finally:
            server.PDF_SRC.pop(key, None)
        return {"path": path}

    def open_url(self, url):
        """기본 브라우저로 열기 (안내용 한컴 다운로드 페이지만 허용)."""
        if isinstance(url, str) and url.startswith("https://www.hancom.com/"):
            import webbrowser
            webbrowser.open(url)
            return True
        return False

    def show_in_folder(self, path):
        if path and os.path.exists(path):
            os.system(f'explorer /select,"{os.path.normpath(path)}"')

    # ---------------------------------------------------------------- 창 상태
    def set_state(self, name, dirty):
        self._dirty = bool(dirty)
        if self._window:
            self._window.title = f"{'* ' if dirty else ''}{name or '새 문서'} - {APP_NAME}"

    def new_window(self):
        """새 창(빈 편집기)을 하나 더 띄운다."""
        open_window(self._port)

    # ---------------------------------------------------------------- 파일 연결
    def associate(self):
        """.hwpx를 더블클릭하면 이 앱으로 열리게 (현재 사용자 계정에만, 관리자 권한 불필요)."""
        if not getattr(sys, "frozen", False):
            return {"error": "exe로 만든 앱에서만 설정할 수 있습니다."}
        import winreg
        exe = sys.executable
        prog = "HWPXEditor.hwpx"
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\.hwpx\OpenWithProgids") as k:
                winreg.SetValueEx(k, prog, 0, winreg.REG_NONE, b"")
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog}") as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "HWPX 문서")
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog}\DefaultIcon") as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'"{exe}",0')
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog}\shell\open\command") as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'"{exe}" "%1"')
            import ctypes
            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)  # 탐색기에 알림
        except OSError as e:
            return {"error": f"설정 실패: {e}"}
        return {"ok": True}


WINDOWS = []


def open_window(port, start_file=None):
    api = Api(port, start_file)
    win = webview.create_window(APP_NAME, f"http://127.0.0.1:{port}/?app=1", js_api=api,
                                width=1280, height=900, min_size=(800, 560), text_select=True)
    api._window = win

    def on_closing():
        if api._dirty and not api._force_close:
            def ask():
                if win.create_confirmation_dialog(APP_NAME, "저장하지 않은 변경이 있습니다.\n저장하지 않고 닫을까요?"):
                    api._force_close = True
                    win.destroy()
            threading.Thread(target=ask, daemon=True).start()
            return False
        return True

    win.events.closing += on_closing
    WINDOWS.append(win)
    return win


def main():
    # 콘솔 없는 exe에서는 stdout/stderr가 없어서 print가 실패하므로 기록 파일로 돌린다
    if sys.stdout is None or sys.stderr is None:
        log_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "HWPXEditor"
        log_dir.mkdir(parents=True, exist_ok=True)
        log = open(log_dir / "app.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    start_file = next((a for a in sys.argv[1:] if a.lower().endswith((".hwpx", ".hwp"))), None)
    open_window(port, start_file)
    data_dir = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "HWPXEditor"
    webview.start(gui="edgechromium", private_mode=False, storage_path=str(data_dir),
                  debug="--debug" in sys.argv)
    httpd.shutdown()


if __name__ == "__main__":
    main()
