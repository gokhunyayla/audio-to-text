"""Audio to Text – arayüzün arka planı (Flask).

Masaüstü uygulaması bunu desktop.py üzerinden kendi penceresinde açar.
Tarayıcıda denemek için:  python app.py   →  http://127.0.0.1:5050
"""
import os
import platform
import shutil
import subprocess
import threading
import webbrowser
from datetime import datetime

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, render_template, request, send_from_directory

import core

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE = os.path.join(BASE_DIR, "workspace")
INPUT_DIR = os.path.join(WORKSPACE, "girdi")
RESULTS_DIR = os.path.join(WORKSPACE, "sonuclar")
ENV_PATH = os.path.join(BASE_DIR, ".env")
HOST, PORT = "127.0.0.1", 5050

LANGUAGES = [
    ("", "Otomatik"), ("tr", "Türkçe"), ("en", "English"), ("de", "Deutsch"), ("fr", "Français"),
    ("es", "Español"), ("it", "Italiano"), ("ar", "العربية"), ("ru", "Русский"),
]
KEY_NAMES = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
KEY_PREFIXES = {"openai": "sk-", "anthropic": "sk-ant-"}
KIND_ORDER = {"ozet": 0, "duzenlenmis": 1, "transkript": 2}

load_dotenv(ENV_PATH)
app = Flask(__name__)

lock = threading.Lock()
stop_event = threading.Event()
state = {
    "status": "idle",       # idle | ready | running | done | stopped | error
    "progress": 0,
    "message": "",
    "input_name": None,
    "duration": None,
    "current_run": None,
    "invalid_key": None,    # "openai" | "anthropic" – hatalı anahtarı ayarlarda işaretlemek için
}


def restore_previous_input():
    """Uygulama yeniden açıldığında daha önce seçilen dosyayı hatırla."""
    if not os.path.isdir(INPUT_DIR):
        return
    names = [n for n in os.listdir(INPUT_DIR) if not n.startswith(".")]
    if not names:
        return
    try:
        state.update(status="ready", input_name=names[0],
                     duration=core.get_duration(os.path.join(INPUT_DIR, names[0])))
    except Exception:
        pass


restore_previous_input()


def update(**changes):
    with lock:
        state.update(changes)
    if "message" in changes:
        print(changes["message"], flush=True)


def get_key(provider):
    return os.getenv(KEY_NAMES[provider], "").strip()


def mask(key):
    return f"{key[:7]}…{key[-4:]}" if len(key) > 14 else "kayıtlı"


def save_env(values):
    """Verilen anahtarları .env'ye yazar (boş olanları siler); diğer satırlara dokunmaz."""
    lines = []
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, encoding="utf-8") as f:
            lines = f.read().splitlines()
    lines = [ln for ln in lines if ln.split("=", 1)[0].strip() not in values]
    for name, value in values.items():
        if value:
            lines.append(f"{name}={value}")
            os.environ[name] = value
        else:
            os.environ.pop(name, None)
    with open(ENV_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))
    os.chmod(ENV_PATH, 0o600)


def safe_workspace_path(rel_path):
    root = os.path.realpath(WORKSPACE)
    full = os.path.realpath(os.path.join(WORKSPACE, rel_path or ""))
    if full != root and not full.startswith(root + os.sep):
        abort(400)
    return full


def file_entry(path):
    name = os.path.basename(path)
    return {"name": name, "path": os.path.relpath(path, WORKSPACE),
            "kind": name.rsplit(".", 1)[0].rsplit("-", 1)[-1], "size": os.path.getsize(path)}


def list_runs():
    """workspace/sonuclar altındaki her çalıştırmayı (en yenisi önce) listeler."""
    runs = []
    if not os.path.isdir(RESULTS_DIR):
        return runs
    for run_id in sorted(os.listdir(RESULTS_DIR), reverse=True):
        run_dir = os.path.join(RESULTS_DIR, run_id)
        if not os.path.isdir(run_dir):
            continue
        files = [file_entry(os.path.join(run_dir, n)) for n in os.listdir(run_dir)
                 if os.path.isfile(os.path.join(run_dir, n)) and not n.startswith(".")]
        files.sort(key=lambda f: KIND_ORDER.get(f["kind"], 9))
        seg_dir = os.path.join(run_dir, "parcalar")
        segments = [file_entry(os.path.join(seg_dir, n)) for n in sorted(os.listdir(seg_dir))] \
            if os.path.isdir(seg_dir) else []
        parts = run_id.split("_", 2)
        try:
            created = datetime.strptime(f"{parts[0]}_{parts[1]}", "%Y-%m-%d_%H-%M-%S").strftime("%d.%m.%Y %H:%M")
        except (ValueError, IndexError):
            created = ""
        runs.append({"id": run_id, "title": parts[2] if len(parts) == 3 else run_id, "created": created,
                     "files": files, "segments": segments,
                     "active": state["status"] == "running" and run_id == state["current_run"]})
    return runs


# --- İş akışı ---------------------------------------------------------------

def run_job(input_path, options):
    """Seçilen dosyayı böler, metne çevirir ve istenirse Claude ile düzenler/özetler."""
    stop_event.clear()
    engine, language = options["engine"], options["language"] or None
    polish, summary = options["polish"], options["summary"]

    stem = os.path.splitext(os.path.basename(input_path))[0]
    run_id = f"{datetime.now():%Y-%m-%d_%H-%M-%S}_{stem}"
    run_dir = os.path.join(RESULTS_DIR, run_id)
    os.makedirs(run_dir, exist_ok=True)
    update(current_run=run_id)

    # Aşamaların toplam ilerlemedeki payları
    weights = {"split": 0.06, "transcribe": 0.94, "polish": 0.0, "summary": 0.0}
    if polish:
        weights.update(transcribe=weights["transcribe"] - 0.3, polish=0.3)
    if summary:
        weights.update(transcribe=weights["transcribe"] - 0.08, summary=0.08)
    done = [0.0]

    def progress(stage, fraction, message):
        update(progress=round((done[0] + weights[stage] * fraction) * 100), message=message)

    def finish(stage):
        done[0] += weights[stage]

    try:
        import anthropic
        import openai

        openai_client = openai.OpenAI(api_key=get_key("openai")) if engine == "openai" else None
        claude_client = anthropic.Anthropic(api_key=get_key("anthropic")) if (polish or summary) else None

        progress("split", 0, "Ses parçalara bölünüyor…")
        segments = core.split_audio(
            input_path, os.path.join(run_dir, "parcalar"), segment_seconds=int(options["segment_minutes"] * 60),
            on_progress=lambda i, n: progress("split", i / n, f"Parça {i}/{n} hazırlandı"),
            should_stop=stop_event.is_set)
        finish("split")

        texts = []
        with open(os.path.join(run_dir, f"{stem}-transkript.txt"), "w", encoding="utf-8") as out:
            for i, seg in enumerate(segments, start=1):
                if stop_event.is_set():
                    break
                note = " · ilk kullanımda model indirilir" if engine == "local" and i == 1 else ""
                progress("transcribe", (i - 1) / len(segments), f"Metne çevriliyor: bölüm {i}/{len(segments)}{note}")
                text = core.transcribe_file(seg, engine, language, openai_client)
                texts.append(text)
                out.write(text + "\n\n")
                out.flush()
        finish("transcribe")

        if polish and texts and not stop_event.is_set():
            polished = []
            with open(os.path.join(run_dir, f"{stem}-duzenlenmis.txt"), "w", encoding="utf-8") as out:
                for i, text in enumerate(texts, start=1):
                    if stop_event.is_set():
                        break
                    progress("polish", (i - 1) / len(texts), f"Claude metni düzenliyor: bölüm {i}/{len(texts)}")
                    fixed = core.polish_text(claude_client, text)
                    polished.append(fixed)
                    out.write(fixed + "\n\n")
                    out.flush()
            if len(polished) == len(texts):
                texts = polished
            finish("polish")

        if summary and texts and not stop_event.is_set():
            progress("summary", 0, "Claude özet çıkarıyor…")
            summary_text = core.summarize_text(claude_client, "\n\n".join(texts))
            with open(os.path.join(run_dir, f"{stem}-ozet.md"), "w", encoding="utf-8") as out:
                out.write(summary_text + "\n")
            finish("summary")

        if stop_event.is_set():
            update(status="stopped", message="Durduruldu. O ana kadar yapılanlar kaydedildi.")
        else:
            update(status="done", progress=100, message="Tamamlandı.")
    except Exception as exc:
        update(status="error", **describe_error(exc))
        # Hata yüzünden boş kalan çıktı dosyalarını bırakma
        for name in os.listdir(run_dir):
            path = os.path.join(run_dir, name)
            if os.path.isfile(path) and os.path.getsize(path) == 0:
                os.remove(path)


def describe_error(exc):
    """Hata nesnesini kullanıcıya gösterilecek anlaşılır bir mesaja çevirir."""
    import anthropic
    import openai
    if isinstance(exc, openai.AuthenticationError):
        return {"message": "OpenAI anahtarı geçersiz. Ayarlar'dan güncelleyin.", "invalid_key": "openai"}
    if isinstance(exc, anthropic.AuthenticationError):
        return {"message": "Claude anahtarı geçersiz. Ayarlar'dan güncelleyin.", "invalid_key": "anthropic"}
    if isinstance(exc, (openai.RateLimitError, anthropic.RateLimitError)):
        return {"message": "Servis şu an yoğun ya da hesabınızın kotası doldu. Biraz sonra tekrar deneyin."}
    if isinstance(exc, (openai.APIConnectionError, anthropic.APIConnectionError)):
        return {"message": "İnternet bağlantısı kurulamadı."}
    return {"message": f"Hata: {exc}"}


# --- API ---------------------------------------------------------------------

@app.get("/")
def index():
    return render_template("index.html", languages=LANGUAGES)


@app.get("/api/state")
def api_state():
    with lock:
        snapshot = dict(state)
    snapshot["runs"] = list_runs()
    snapshot["keys"] = {p: bool(get_key(p)) for p in KEY_NAMES}
    snapshot["local_available"] = core.local_engine_available()
    return jsonify(snapshot)


def set_input(original_name, save_to):
    """Yeni girdi dosyasını workspace/girdi altına koyar. Hata varsa mesaj döndürür."""
    if state["status"] == "running":
        return "Bir işlem sürüyor, önce durdurun."
    # Adı olduğu gibi koru (boşluk, Türkçe karakter); yalnızca klasör ayırıcılarını ve baştaki noktayı temizle
    name = os.path.basename(original_name.replace("\\", "/")).replace(os.sep, "_").lstrip(".").strip() or "ses"
    shutil.rmtree(INPUT_DIR, ignore_errors=True)
    os.makedirs(INPUT_DIR, exist_ok=True)
    path = os.path.join(INPUT_DIR, name)
    save_to(path)
    try:
        core.pick_audio_stream(path)  # içinde çözülebilen ses var mı?
        duration = core.get_duration(path)
    except Exception as exc:
        shutil.rmtree(INPUT_DIR, ignore_errors=True)
        return f"Bu dosya kullanılamıyor: {exc}"
    update(status="ready", input_name=name, duration=duration, progress=0, message="")
    return None


@app.post("/api/upload")
def api_upload():
    uploaded = request.files.get("audio")
    if not uploaded or not uploaded.filename:
        return jsonify(error="Dosya seçilmedi."), 400
    error = set_input(uploaded.filename, uploaded.save)
    return (jsonify(error=error), 400) if error else jsonify(ok=True)


@app.post("/api/input/clear")
def api_input_clear():
    if state["status"] == "running":
        return jsonify(error="Bir işlem sürüyor."), 409
    shutil.rmtree(INPUT_DIR, ignore_errors=True)
    update(status="idle", input_name=None, duration=None, progress=0, message="")
    return jsonify(ok=True)


@app.post("/api/start")
def api_start():
    data = request.get_json(silent=True) or {}
    if state["status"] == "running":
        return jsonify(error="Zaten çalışıyor."), 409
    if not state["input_name"]:
        return jsonify(error="Önce bir ses dosyası seçin."), 400

    engine = data.get("engine", "openai")
    if engine not in ("openai", "local"):
        return jsonify(error="Geçersiz motor."), 400
    if engine == "local" and not core.local_engine_available():
        return jsonify(error="Yerel motor bu bilgisayarda kurulu değil."), 400
    if engine == "openai" and not get_key("openai"):
        return jsonify(error="OpenAI anahtarı yok. Ayarlar'dan ekleyin ya da Yerel motoru seçin.",
                       need_key="openai"), 400
    polish, summary = bool(data.get("polish")), bool(data.get("summary"))
    if (polish or summary) and not get_key("anthropic"):
        return jsonify(error="Claude seçenekleri için Claude anahtarı gerekli. Ayarlar'dan ekleyin.",
                       need_key="anthropic"), 400
    language = data.get("language", "")
    if language not in {code for code, _ in LANGUAGES}:
        return jsonify(error="Geçersiz dil."), 400
    try:
        minutes = min(max(float(data.get("segment_minutes", 8)), 1), 20)
    except (TypeError, ValueError):
        minutes = 8

    if data.get("previous") == "delete":
        shutil.rmtree(RESULTS_DIR, ignore_errors=True)

    update(status="running", progress=0, message="Başlatılıyor…", invalid_key=None)
    options = {"engine": engine, "language": language, "polish": polish, "summary": summary,
               "segment_minutes": minutes}
    threading.Thread(target=run_job, args=(os.path.join(INPUT_DIR, state["input_name"]), options),
                     daemon=True).start()
    return jsonify(ok=True)


@app.post("/api/stop")
def api_stop():
    stop_event.set()
    update(message="Durduruluyor… (sürmekte olan bölüm bitince duracak)")
    return jsonify(ok=True)


@app.post("/api/run/delete")
def api_run_delete():
    run_id = (request.get_json(silent=True) or {}).get("run", "")
    if not run_id or (state["status"] == "running" and run_id == state["current_run"]):
        return jsonify(error="Bu sonuç silinemez."), 409
    target = safe_workspace_path(os.path.join("sonuclar", run_id))
    # Yalnızca sonuclar/ klasörünün doğrudan alt klasörü silinebilir
    if os.path.dirname(target) != os.path.realpath(RESULTS_DIR):
        return jsonify(error="Geçersiz sonuç."), 400
    if os.path.isdir(target):
        shutil.rmtree(target)
    return jsonify(ok=True)


@app.get("/api/settings")
def api_settings_get():
    return jsonify({p: (mask(get_key(p)) if get_key(p) else None) for p in KEY_NAMES})


@app.post("/api/settings")
def api_settings_set():
    data = request.get_json(silent=True) or {}
    changes = {}
    for provider, env_name in KEY_NAMES.items():
        if provider not in data:
            continue
        value = (data[provider] or "").strip()
        if value and not value.startswith(KEY_PREFIXES[provider]):
            label = "OpenAI" if provider == "openai" else "Claude"
            return jsonify(error=f"{label} anahtarı '{KEY_PREFIXES[provider]}' ile başlamalı."), 400
        changes[env_name] = value or None
    if changes:
        save_env(changes)
        update(invalid_key=None)
    return jsonify(ok=True)


@app.post("/api/reveal")
def api_reveal():
    target = safe_workspace_path((request.get_json(silent=True) or {}).get("path", ""))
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
    print(f"Arayüz: {url}  (kapatmak için Ctrl+C)")
    if not os.environ.get("NO_BROWSER"):
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host=HOST, port=PORT, debug=False, threaded=True)
