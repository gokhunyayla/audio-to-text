"""Audio to Text – masaüstü uygulaması.

Arayüzü tarayıcı yerine kendi yerel penceresinde açar. Pencere kapanınca uygulama tamamen kapanır.
Çalıştırmak için:  python desktop.py
"""
import os
import shutil
import socket
import sys
import threading

import webview
from werkzeug.serving import make_server

import app as backend

APP_NAME = "Audio to Text"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
AUDIO_TYPES = ("Ses dosyaları (*.m4a;*.mp3;*.wav;*.mp4;*.mpeg;*.mpga;*.webm;*.ogg;*.flac;*.aac)",)


class Api:
    """Sayfadaki JavaScript'in çağırabildiği yerel işlemler (window.pywebview.api)."""

    def __init__(self):
        self.window = None

    def pick_audio(self):
        """Yerel dosya seçme penceresini açar ve seçilen dosyayı girdi olarak ayarlar."""
        paths = self.window.create_file_dialog(webview.FileDialog.OPEN, file_types=AUDIO_TYPES)
        if not paths:
            return {"cancelled": True}
        src = paths[0]
        error = backend.set_input(os.path.basename(src), lambda dst: shutil.copyfile(src, dst))
        return {"error": error} if error else {"ok": True}

    def save_file(self, rel_path):
        """Çıktı dosyasını yerel 'Farklı Kaydet' penceresiyle istenen yere kopyalar."""
        src = backend.safe_workspace_path(rel_path)
        if not os.path.isfile(src):
            return {"error": "Dosya bulunamadı."}
        dest = self.window.create_file_dialog(webview.FileDialog.SAVE, save_filename=os.path.basename(src))
        if not dest:
            return {"cancelled": True}
        dest = dest if isinstance(dest, str) else dest[0]
        shutil.copyfile(src, dest)
        return {"ok": True}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def set_mac_app_identity():
    """Menü çubuğunda ve Dock'ta 'Python' yerine uygulama adı ve ikonu görünsün."""
    if sys.platform != "darwin":
        return
    try:
        from AppKit import NSApplication, NSImage
        from Foundation import NSBundle

        info = NSBundle.mainBundle().localizedInfoDictionary() or NSBundle.mainBundle().infoDictionary()
        if info is not None:
            info["CFBundleName"] = APP_NAME
        icon_path = os.environ.get("AUDIO_TO_TEXT_ICON")
        if icon_path and os.path.exists(icon_path):
            NSApplication.sharedApplication().setApplicationIconImage_(
                NSImage.alloc().initWithContentsOfFile_(icon_path))
    except Exception:
        pass  # görünüm ayarı; başarısız olsa da uygulama çalışır


def main():
    set_mac_app_identity()

    port = free_port()
    server = make_server("127.0.0.1", port, backend.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    api = Api()
    window = webview.create_window(
        APP_NAME, f"http://127.0.0.1:{port}/?desktop=1", js_api=api,
        width=540, height=720, min_size=(440, 520),
    )
    api.window = window

    webview.start()

    # Pencere kapandı: sürmekte olan işi durdur ve çık
    backend.stop_event.set()
    server.shutdown()


if __name__ == "__main__":
    main()
