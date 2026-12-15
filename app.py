"""Audio to Text – arayüzün arka planı (Flask).

Masaüstü uygulaması bunu desktop.py üzerinden kendi penceresinde açar.
Tarayıcıda denemek için:  python app.py   →  http://127.0.0.1:5050
"""
import json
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
import live

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE = os.path.join(BASE_DIR, "workspace")
INPUT_DIR = os.path.join(WORKSPACE, "girdi")
RESULTS_DIR = os.path.join(WORKSPACE, "sonuclar")
ENV_PATH = os.path.join(BASE_DIR, ".env")
SETTINGS_PATH = os.path.join(BASE_DIR, "ayarlar.json")
LIVE_DIR = os.path.join(WORKSPACE, "canli")
HOST, PORT = "127.0.0.1", 5050

LANGUAGES = [
    ("", "Otomatik"), ("tr+en", "Türkçe + English"), ("tr", "Türkçe"), ("en", "English"),
    ("de", "Deutsch"), ("fr", "Français"), ("es", "Español"), ("it", "Italiano"),
    ("ar", "العربية"), ("ru", "Русский"),
]
KEY_NAMES = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
KEY_PREFIXES = {"openai": "sk-", "anthropic": "sk-ant-"}
# Sonuç klasöründeki dosya türleri (dosya adının son "-" sonrası kısmı)
KIND_ORDER = {"ozet": 0, "duzenlenmis": 1, "transkript": 2}
HIDDEN_KINDS = {"segmentler", "kayit"}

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


# --- Ayarlar ve anahtarlar ----------------------------------------------------

def load_settings():
    settings = {"glossary": [], "local_model": "accurate"}
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            settings.update(json.load(f))
    except (OSError, ValueError):
        pass
    return settings


def save_settings(changes):
    settings = load_settings()
    settings.update(changes)
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=2)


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


# --- Sonuçlar -----------------------------------------------------------------

def safe_workspace_path(rel_path):
    root = os.path.realpath(WORKSPACE)
    full = os.path.realpath(os.path.join(WORKSPACE, rel_path or ""))
    if full != root and not full.startswith(root + os.sep):
        abort(400)
    return full


def run_dir_for(run_id):
    """Bir sonucun klasörünü döndürür; yalnızca sonuclar/ altındaki doğrudan klasörlere izin verir."""
    target = safe_workspace_path(os.path.join("sonuclar", run_id or ""))
    if os.path.dirname(target) != os.path.realpath(RESULTS_DIR):
        abort(400)
    return target


def file_kind(name):
    return name.rsplit(".", 1)[0].rsplit("-", 1)[-1]


def find_file(run_dir, kind):
    for name in os.listdir(run_dir):
        if file_kind(name) == kind:
            return os.path.join(run_dir, name)
    return None


def read_segments(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def list_runs():
    """workspace/sonuclar altındaki her çalıştırmayı (en yenisi önce) listeler."""
    runs = []
    if not os.path.isdir(RESULTS_DIR):
        return runs
    for run_id in sorted(os.listdir(RESULTS_DIR), reverse=True):
        run_dir = os.path.join(RESULTS_DIR, run_id)
        if not os.path.isdir(run_dir):
            continue
        files, segments_path, audio_path = [], None, None
        for name in os.listdir(run_dir):
            path = os.path.join(run_dir, name)
            if not os.path.isfile(path) or name.startswith("."):
                continue
            kind = file_kind(name)
            if kind == "segmentler":
                segments_path = path
            elif kind == "kayit":
                audio_path = path
            if kind not in HIDDEN_KINDS:
                files.append({"name": name, "path": os.path.relpath(path, WORKSPACE), "kind": kind})
        files.sort(key=lambda f: KIND_ORDER.get(f["kind"], 9))
        review = None
        data = read_segments(segments_path) if segments_path else None
        if data:
            items = data.get("items", [])
            review = {
                "path": os.path.relpath(segments_path, WORKSPACE),
                "audio": os.path.relpath(audio_path, WORKSPACE) if audio_path else None,
                "total": len(items),
                "flagged": sum(1 for it in items if it.get("marks") and not it.get("reviewed")),
            }
        parts = run_id.split("_", 2)
        try:
            created = datetime.strptime(f"{parts[0]}_{parts[1]}", "%Y-%m-%d_%H-%M-%S").strftime("%d.%m.%Y %H:%M")
        except (ValueError, IndexError):
            created = ""
        runs.append({"id": run_id, "title": parts[2] if len(parts) == 3 else run_id, "created": created,
                     "files": files, "review": review,
                     "active": state["status"] == "running" and run_id == state["current_run"]})
    return runs


def fmt_time(seconds):
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def write_outputs(run_dir, stem, data):
    """segmentler.json ve ondan üretilen, zaman işaretli düz metin transkripti yazar."""
    with open(os.path.join(run_dir, f"{stem}-segmentler.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    with open(os.path.join(run_dir, f"{stem}-transkript.txt"), "w", encoding="utf-8") as f:
        for item in data["items"]:
            f.write(f"[{fmt_time(item['start'])}] {item['text']}\n")


# --- İş akışı ---------------------------------------------------------------

def run_job(input_path, options):
    """Kaydı sessizliklerden böler, metne çevirir ve istenirse Claude ile düzenler/özetler."""
    stop_event.clear()
    engine, crosscheck = options["engine"], options["crosscheck"]
    polish, summary = options["polish"], options["summary"]
    text_provider = options["text_provider"]
    text_label = "Claude" if text_provider == "anthropic" else "OpenAI"
    langs = core.language_options(options["language"])
    settings = load_settings()
    glossary = settings.get("glossary", [])
    keywords = core.clean_keywords(glossary)
    local_model = settings.get("local_model", "accurate")

    stem = os.path.splitext(os.path.basename(input_path))[0]
    run_id = f"{datetime.now():%Y-%m-%d_%H-%M-%S}_{stem}"
    run_dir = os.path.join(RESULTS_DIR, run_id)
    tmp_dir = os.path.join(run_dir, ".parcalar")
    os.makedirs(tmp_dir, exist_ok=True)
    update(current_run=run_id)

    # Aşamaların toplam ilerlemedeki payları
    weights = {"prepare": 0.06, "transcribe": 0.94, "polish": 0.0, "summary": 0.0}
    if polish:
        weights.update(transcribe=weights["transcribe"] - 0.25, polish=0.25)
    if summary:
        weights.update(transcribe=weights["transcribe"] - 0.06, summary=0.06)
    done = [0.0]

    def progress(stage, fraction, message):
        update(progress=round((done[0] + weights[stage] * fraction) * 100), message=message)

    def finish(stage):
        done[0] += weights[stage]

    engine_label = {"openai": "OpenAI", "local": "yerel motor"}[engine]
    data = {"engine": engine, "crosscheck": crosscheck, "language": options["language"], "items": []}
    try:
        import anthropic
        import openai

        needs_openai = engine == "openai" or ((polish or summary) and text_provider == "openai")
        openai_client = openai.OpenAI(api_key=get_key("openai")) if needs_openai else None
        if polish or summary:
            text_client = openai_client if text_provider == "openai" else anthropic.Anthropic(api_key=get_key("anthropic"))

        progress("prepare", 0, "Kayıt inceleniyor (konuşma araları bulunuyor)…")
        stream = core.pick_audio_stream(input_path)
        duration = core.get_duration(input_path)
        chunks = core.plan_chunks(duration, core.detect_silences(input_path, stream))
        progress("prepare", 0.5, "Dinleme kopyası hazırlanıyor…")
        core.export_playback(input_path, stream, os.path.join(run_dir, f"{stem}-kayit.m4a"))
        finish("prepare")

        previous = ""
        for i, (start, end) in enumerate(chunks, start=1):
            if stop_event.is_set():
                break
            note = " · ilk kullanımda model indirilir" if (engine == "local" or crosscheck) and i == 1 else ""
            check = " + çift kontrol" if crosscheck else ""
            progress("transcribe", (i - 1) / len(chunks),
                     f"Metne çevriliyor ({engine_label}{check}): {fmt_time(start)} / {fmt_time(duration)}{note}")
            chunk_path = os.path.join(tmp_dir, f"{i:04d}.flac")
            core.export_chunk(input_path, stream, start, end, chunk_path)

            if engine == "local":
                for s in core.transcribe_local(chunk_path, langs["local"], glossary, previous, local_model):
                    data["items"].append({"start": start + s["start"], "end": start + s["end"], "text": s["text"],
                                          "marks": s["marks"], "reason": "low" if s["marks"] else None})
            else:
                text = core.transcribe_openai(openai_client, chunk_path, langs["openai"], keywords, previous)
                item = {"start": start, "end": end, "text": text, "marks": [], "reason": None}
                if crosscheck and text:
                    other = " ".join(s["text"] for s in
                                     core.transcribe_local(chunk_path, langs["local"], glossary, previous, local_model))
                    item["alt"] = other
                    item["marks"] = core.differing_words(text, other)
                    item["reason"] = "mismatch" if item["marks"] else None
                if text:
                    data["items"].append(item)
            previous = " ".join(it["text"] for it in data["items"][-3:])
            write_outputs(run_dir, stem, data)
            os.remove(chunk_path)
        finish("transcribe")

        if polish and data["items"] and not stop_event.is_set():
            # ~8 dakikalık bloklar halinde düzenlenir; her bloğun başına zaman işareti konur
            blocks, current = [], []
            for item in data["items"]:
                if current and item["start"] - current[0]["start"] > 480:
                    blocks.append(current)
                    current = []
                current.append(item)
            blocks.append(current)
            with open(os.path.join(run_dir, f"{stem}-duzenlenmis.txt"), "w", encoding="utf-8") as out:
                for i, block in enumerate(blocks, start=1):
                    if stop_event.is_set():
                        break
                    progress("polish", (i - 1) / len(blocks), f"{text_label} metni düzenliyor: bölüm {i}/{len(blocks)}")
                    raw = f"[{fmt_time(block[0]['start'])}]\n" + " ".join(it["text"] for it in block)
                    out.write(core.polish_text(text_provider, text_client, raw, glossary) + "\n\n")
                    out.flush()
            finish("polish")

        if summary and data["items"] and not stop_event.is_set():
            progress("summary", 0, f"{text_label} özet çıkarıyor…")
            source = os.path.join(run_dir, f"{stem}-duzenlenmis.txt")
            text = open(source, encoding="utf-8").read() if os.path.exists(source) else \
                "\n".join(f"[{fmt_time(it['start'])}] {it['text']}" for it in data["items"])
            with open(os.path.join(run_dir, f"{stem}-ozet.md"), "w", encoding="utf-8") as out:
                out.write(core.summarize_text(text_provider, text_client, text) + "\n")
            finish("summary")

        if stop_event.is_set():
            update(status="stopped", message="Durduruldu. O ana kadar yapılanlar kaydedildi.")
        else:
            flagged = sum(1 for it in data["items"] if it["marks"])
            update(status="done", progress=100,
                   message=f"Tamamlandı · {flagged} yer kontrol edilmeli" if flagged else "Tamamlandı.")
    except Exception as exc:
        update(status="error", **describe_error(exc))
        for name in os.listdir(run_dir):
            path = os.path.join(run_dir, name)
            if os.path.isfile(path) and os.path.getsize(path) == 0:
                os.remove(path)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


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
    if isinstance(exc, openai.BadRequestError):
        return {"message": f"OpenAI isteği reddetti: {exc.message}"}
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
    crosscheck = bool(data.get("crosscheck")) and engine == "openai"
    if engine not in ("openai", "local"):
        return jsonify(error="Geçersiz motor."), 400
    if (engine == "local" or crosscheck) and not core.local_engine_available():
        return jsonify(error="Yerel motor bu bilgisayarda kurulu değil."), 400
    if engine == "openai" and not get_key("openai"):
        return jsonify(error="OpenAI anahtarı yok. Ayarlar'dan ekleyin ya da 'Bu Mac'te' motorunu seçin.",
                       need_key="openai"), 400
    polish, summary = bool(data.get("polish")), bool(data.get("summary"))
    text_provider = data.get("text_provider", "anthropic")
    if text_provider not in core.TEXT_PROVIDERS:
        return jsonify(error="Geçersiz metin işleme seçimi."), 400
    if (polish or summary) and not get_key(text_provider):
        label = "Claude" if text_provider == "anthropic" else "OpenAI"
        return jsonify(error=f"Düzeltme ve özet için {label} anahtarı gerekli. Ayarlar'dan ekleyin.",
                       need_key=text_provider), 400
    language = data.get("language", "")
    if language not in {code for code, _ in LANGUAGES}:
        return jsonify(error="Geçersiz dil."), 400

    if data.get("previous") == "delete":
        shutil.rmtree(RESULTS_DIR, ignore_errors=True)

    update(status="running", progress=0, message="Başlatılıyor…", invalid_key=None)
    options = {"engine": engine, "crosscheck": crosscheck, "language": language,
               "polish": polish, "summary": summary, "text_provider": text_provider}
    threading.Thread(target=run_job, args=(os.path.join(INPUT_DIR, state["input_name"]), options),
                     daemon=True).start()
    return jsonify(ok=True)


@app.post("/api/stop")
def api_stop():
    stop_event.set()
    update(message="Durduruluyor… (sürmekte olan parça bitince duracak)")
    return jsonify(ok=True)


@app.post("/api/run/delete")
def api_run_delete():
    run_id = (request.get_json(silent=True) or {}).get("run", "")
    if not run_id or (state["status"] == "running" and run_id == state["current_run"]):
        return jsonify(error="Bu sonuç silinemez."), 409
    target = run_dir_for(run_id)
    if os.path.isdir(target):
        shutil.rmtree(target)
    return jsonify(ok=True)


@app.post("/api/segment")
def api_segment():
    """İnceleme ekranından bir satırı düzeltir ya da 'kontrol edildi' olarak işaretler."""
    data = request.get_json(silent=True) or {}
    run_dir = run_dir_for(data.get("run"))
    if state["status"] == "running" and data.get("run") == state["current_run"]:
        return jsonify(error="Çeviri bitince düzenleyebilirsiniz."), 409
    path = find_file(run_dir, "segmentler")
    segments = read_segments(path) if path else None
    index = data.get("index")
    if not segments or not isinstance(index, int) or not 0 <= index < len(segments["items"]):
        return jsonify(error="Satır bulunamadı."), 404
    item = segments["items"][index]
    if isinstance(data.get("text"), str):
        new_text = " ".join(data["text"].split())
        if new_text != item["text"]:
            item["text"] = new_text
            item["edited"] = True
            item["marks"] = []
    if "reviewed" in data:
        item["reviewed"] = bool(data["reviewed"])
    stem = os.path.basename(path).rsplit("-segmentler.json", 1)[0]
    write_outputs(run_dir, stem, segments)
    return jsonify(ok=True, item=item)


@app.get("/api/settings")
def api_settings_get():
    settings = load_settings()
    return jsonify({**{p: (mask(get_key(p)) if get_key(p) else None) for p in KEY_NAMES},
                    "glossary": settings["glossary"], "local_model": settings["local_model"]})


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
    other = {}
    if isinstance(data.get("glossary"), str):
        other["glossary"] = [ln.strip() for ln in data["glossary"].splitlines() if ln.strip()][:100]
    if data.get("local_model") in core.LOCAL_MODELS:
        other["local_model"] = data["local_model"]
    if other:
        save_settings(other)
    return jsonify(ok=True)


# --- Canlı mod ----------------------------------------------------------------

live_session = None


@app.post("/api/live/start")
def api_live_start():
    global live_session
    data = request.get_json(silent=True) or {}
    if live_session and live_session.status in ("starting", "live", "stopping"):
        return jsonify(error="Canlı dinleme zaten açık."), 409
    if not get_key("openai"):
        return jsonify(error="Canlı mod için OpenAI anahtarı gerekli. Ayarlar'dan ekleyin.", need_key="openai"), 400
    sources = [s for s in data.get("sources", []) if s in live.SOURCES]
    if not sources:
        return jsonify(error="En az bir ses kaynağı seçin."), 400
    language = data.get("language", "")
    if language not in {code for code, _ in LANGUAGES}:
        return jsonify(error="Geçersiz dil."), 400
    translate_to = data.get("translate_to") or None
    translator = None
    if translate_to:
        if translate_to not in core.LANGUAGE_NAMES:
            return jsonify(error="Geçersiz çeviri dili."), 400
        provider = data.get("translate_provider", "openai")
        if provider not in core.TEXT_PROVIDERS:
            return jsonify(error="Geçersiz çeviri servisi."), 400
        if not get_key(provider):
            label = "Claude" if provider == "anthropic" else "OpenAI"
            return jsonify(error=f"Çeviri için {label} anahtarı gerekli. Ayarlar'dan ekleyin.", need_key=provider), 400
        import anthropic
        import openai
        translator = (provider, openai.OpenAI(api_key=get_key("openai")) if provider == "openai"
                      else anthropic.Anthropic(api_key=get_key("anthropic")))
    import openai
    try:
        live_session = live.LiveSession(openai.OpenAI(api_key=get_key("openai")), LIVE_DIR, sources,
                                        language, load_settings().get("glossary", []),
                                        translate_to=translate_to, translator=translator)
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 400
    live_session.start()
    return jsonify(ok=True, id=live_session.id)


@app.post("/api/live/stop")
def api_live_stop():
    if live_session:
        threading.Thread(target=live_session.stop, daemon=True).start()
    return jsonify(ok=True)


@app.get("/api/live/state")
def api_live_state():
    if not live_session:
        return jsonify(status="idle", lines=[], version=0)
    snap = live_session.snapshot()
    snap["folder"] = os.path.relpath(live_session.folder, WORKSPACE)
    if snap["recording"]:
        snap["recording"] = os.path.relpath(snap["recording"], WORKSPACE)
    return jsonify(snap)


@app.post("/api/live/use-recording")
def api_live_use_recording():
    """Canlı oturumun kaydını, doğru metin için dosya akışına girdi olarak verir."""
    if not live_session or not live_session.recording or not os.path.exists(live_session.recording):
        return jsonify(error="Kullanılabilir kayıt yok."), 404
    src = live_session.recording
    error = set_input(os.path.basename(src), lambda dst: shutil.copyfile(src, dst))
    return (jsonify(error=error), 400) if error else jsonify(ok=True)


@app.post("/api/open-privacy")
def api_open_privacy():
    pane = "Privacy_Microphone" if (request.get_json(silent=True) or {}).get("source") == "mic" \
        else "Privacy_ScreenCapture"
    if platform.system() == "Darwin":
        subprocess.Popen(["open", f"x-apple.systempreferences:com.apple.preference.security?{pane}"])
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
