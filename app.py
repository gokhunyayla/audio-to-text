"""Audio to Text – tarayıcıda açılan yerel arayüz.

Çalıştırmak için:  python app.py
Tarayıcıda otomatik olarak http://127.0.0.1:5050 açılır.
"""
import os
import platform
import shutil
import subprocess
import threading
import webbrowser

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, render_template, request, send_from_directory
from openai import AuthenticationError, OpenAI
from werkzeug.utils import secure_filename

import core

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE = os.path.join(BASE_DIR, "workspace")
INPUT_DIR = os.path.join(WORKSPACE, "girdi")
SEGMENTS_DIR = os.path.join(WORKSPACE, "parcalar")
ENV_PATH = os.path.join(BASE_DIR, ".env")
HOST, PORT = "127.0.0.1", 5050

LANGUAGES = [
    ("", "Otomatik algıla"),
    ("tr", "Türkçe"),
    ("en", "English"),
    ("de", "Deutsch"),
    ("fr", "Français"),
    ("es", "Español"),
    ("it", "Italiano"),
    ("ar", "العربية"),
    ("ru", "Русский"),
]

load_dotenv(ENV_PATH)
app = Flask(__name__)

lock = threading.Lock()
stop_event = threading.Event()
state = {}


def reset_state():
    state.clear()
    state.update({
        "status": "idle",      # idle | ready | running | done | stopped | error
        "phase": "",           # split | transcribe
        "current": 0,
        "total": 0,
        "message": "",
        "input_name": None,
        "duration": None,
        "transcript": None,
        "key_invalid": False,
    })


def restore_previous_input():
    """Sunucu yeniden başlatıldığında daha önce yüklenen dosyayı hatırla."""
    if not os.path.isdir(INPUT_DIR):
        return
    names = [n for n in os.listdir(INPUT_DIR) if n.lower().endswith(core.SUPPORTED_EXTENSIONS)]
    if not names:
        return
    try:
        duration = core.get_duration(os.path.join(INPUT_DIR, names[0]))
    except Exception:
        return
    state.update(status="ready", input_name=names[0], duration=duration,
                 message="Önceki dosya yüklendi. Dili seçip Başlat'a basın.")


reset_state()
restore_previous_input()


def log(message, **updates):
    with lock:
        state["message"] = message
        state.update(updates)
    print(message, flush=True)


def has_api_key():
    return bool(os.getenv("OPENAI_API_KEY", "").strip())


def list_outputs():
    files = []
    for folder, kind in ((WORKSPACE, "transcript"), (SEGMENTS_DIR, "segment")):
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name)
            if not os.path.isfile(path) or name.startswith("."):
                continue
            if kind == "transcript" and not name.endswith(".txt"):
                continue
            files.append({
                "name": name,
                "path": os.path.relpath(path, WORKSPACE),
                "kind": kind,
                "size": os.path.getsize(path),
            })
    return files


def safe_workspace_path(rel_path):
    full = os.path.realpath(os.path.join(WORKSPACE, rel_path or ""))
    if full != os.path.realpath(WORKSPACE) and not full.startswith(os.path.realpath(WORKSPACE) + os.sep):
        abort(400)
    return full


def run_job(input_path, language, segment_minutes):
    stop_event.clear()
    try:
        shutil.rmtree(SEGMENTS_DIR, ignore_errors=True)

        log("Ses dosyası parçalara bölünüyor…", phase="split", current=0, total=0)
        segments = core.split_audio(
            input_path, SEGMENTS_DIR, segment_seconds=int(segment_minutes * 60),
            on_progress=lambda i, n: log(f"Parça {i}/{n} hazırlandı", current=i, total=n),
            should_stop=stop_event.is_set,
        )
        if stop_event.is_set():
            log("İşlem durduruldu.", status="stopped")
            return

        stem = os.path.splitext(os.path.basename(input_path))[0]
        transcript_name = f"{stem}-transkript.txt"
        client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

        log("Metne çevriliyor…", phase="transcribe", current=0, total=len(segments), transcript=transcript_name)
        core.transcribe_segments(
            client, segments, os.path.join(WORKSPACE, transcript_name),
            language=language or None,
            on_progress=lambda i, n: log(f"Bölüm {i}/{n} metne çevrildi", current=i, total=n),
            should_stop=stop_event.is_set,
        )
        if stop_event.is_set():
            log("İşlem durduruldu. O ana kadar çevrilen kısım kaydedildi.", status="stopped")
        else:
            log("Tamamlandı! Transkript hazır.", status="done")
    except AuthenticationError:
        log("Hata: OpenAI API anahtarı geçersiz. Yeni bir anahtar girip tekrar başlatın.",
            status="error", key_invalid=True)
    except Exception as exc:  # arayüze hata mesajı göstermek için
        log(f"Hata: {exc}", status="error")
    finally:
        # Hiç metin yazılamadıysa boş transkript dosyasını bırakma
        name = state.get("transcript")
        path = os.path.join(WORKSPACE, name) if name else None
        if path and os.path.exists(path) and os.path.getsize(path) == 0:
            os.remove(path)
            with lock:
                state["transcript"] = None


@app.get("/")
def index():
    return render_template("index.html", languages=LANGUAGES)


@app.get("/api/state")
def api_state():
    with lock:
        snapshot = dict(state)
    snapshot["files"] = list_outputs()
    snapshot["has_api_key"] = has_api_key()
    return jsonify(snapshot)


def set_input(original_name, save_to):
    """Yeni girdi dosyasını workspace/girdi altına koyar. Hata varsa mesaj döndürür.

    save_to(hedef_yol) dosyayı hedefe yazan fonksiyondur (yükleme ya da kopyalama).
    """
    if state["status"] == "running":
        return "Bir işlem sürüyor, önce durdurun."
    name = secure_filename(original_name) or "ses.m4a"
    if not name.lower().endswith(core.SUPPORTED_EXTENSIONS):
        return "Desteklenmeyen dosya türü."

    shutil.rmtree(INPUT_DIR, ignore_errors=True)
    os.makedirs(INPUT_DIR, exist_ok=True)
    path = os.path.join(INPUT_DIR, name)
    save_to(path)

    try:
        duration = core.get_duration(path)
    except Exception as exc:
        os.remove(path)
        return f"Ses dosyası okunamadı: {exc}"

    with lock:
        state.update(status="ready", input_name=name, duration=duration, phase="",
                     current=0, total=0, message="Dosya hazır. Dili seçip Başlat'a basın.")
    return None


@app.post("/api/upload")
def api_upload():
    uploaded = request.files.get("audio")
    if not uploaded or not uploaded.filename:
        return jsonify(error="Dosya seçilmedi."), 400
    error = set_input(uploaded.filename, uploaded.save)
    if error:
        return jsonify(error=error), 400
    return jsonify(ok=True)


@app.post("/api/start")
def api_start():
    data = request.get_json(silent=True) or {}
    if state["status"] == "running":
        return jsonify(error="Zaten çalışıyor."), 409
    if not state["input_name"]:
        return jsonify(error="Önce bir ses dosyası seçin."), 400
    if not has_api_key():
        return jsonify(error="OpenAI API anahtarı eksik."), 400

    language = data.get("language", "")
    if language not in {code for code, _ in LANGUAGES}:
        return jsonify(error="Geçersiz dil."), 400
    try:
        minutes = float(data.get("segment_minutes", 8))
    except (TypeError, ValueError):
        minutes = 8
    minutes = min(max(minutes, 1), 20)

    with lock:
        state.update(status="running", transcript=None, current=0, total=0)
    input_path = os.path.join(INPUT_DIR, state["input_name"])
    threading.Thread(target=run_job, args=(input_path, language, minutes), daemon=True).start()
    return jsonify(ok=True)


@app.post("/api/stop")
def api_stop():
    stop_event.set()
    log("Durduruluyor… (sürmekte olan parça bitince duracak)")
    return jsonify(ok=True)


@app.post("/api/clear")
def api_clear():
    if state["status"] == "running":
        return jsonify(error="Bir işlem sürüyor, önce durdurun."), 409
    shutil.rmtree(WORKSPACE, ignore_errors=True)
    with lock:
        reset_state()
    return jsonify(ok=True)


@app.post("/api/apikey")
def api_key():
    key = ((request.get_json(silent=True) or {}).get("key") or "").strip()
    if not key.startswith("sk-"):
        return jsonify(error="Geçerli bir OpenAI anahtarı girin (sk- ile başlar)."), 400
    lines = []
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, encoding="utf-8") as f:
            lines = [ln for ln in f.read().splitlines() if not ln.startswith("OPENAI_API_KEY=")]
    lines.append(f"OPENAI_API_KEY={key}")
    with open(ENV_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.environ["OPENAI_API_KEY"] = key
    with lock:
        state["key_invalid"] = False
    return jsonify(ok=True)


@app.post("/api/reveal")
def api_reveal():
    rel = (request.get_json(silent=True) or {}).get("path", "")
    target = safe_workspace_path(rel)
    os.makedirs(WORKSPACE, exist_ok=True)
    if not os.path.exists(target):
        target = WORKSPACE
    system = platform.system()
    if system == "Darwin":
        cmd = ["open", "-R", target] if os.path.isfile(target) else ["open", target]
    elif system == "Windows":
        cmd = ["explorer", f"/select,{target}"] if os.path.isfile(target) else ["explorer", target]
    else:
        cmd = ["xdg-open", os.path.dirname(target) if os.path.isfile(target) else target]
    subprocess.Popen(cmd)
    return jsonify(ok=True)


@app.get("/files/<path:rel>")
def files(rel):
    safe_workspace_path(rel)
    return send_from_directory(WORKSPACE, rel, as_attachment=request.args.get("download") == "1")


if __name__ == "__main__":
    url = f"http://{HOST}:{PORT}"
    print(f"Arayüz açılıyor: {url}  (kapatmak için Ctrl+C)")
    if not os.environ.get("NO_BROWSER"):
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host=HOST, port=PORT, debug=False, threaded=True)
