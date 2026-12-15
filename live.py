"""Canlı mod: mikrofonu ve bilgisayarın ses çıkışını dinleyip anında yazıya döker.

Her ses kaynağı (mikrofon = "Ben", bilgisayar sesi = "Karşı taraf") ayrı bir OpenAI canlı
transkripsiyon bağlantısına (gpt-live-transcribe) gider; böylece kimin konuştuğu kendiliğinden ayrılır.

Doğruluk notu: canlı metin anlık takip içindir. Kayıt da diske yazılır; görüşme bitince
"Doğru metni çıkar" ile dosya akışından (çift kontrol + İncele) geçirilebilir.
"""
import base64
import json
import math
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from array import array
from datetime import datetime

import core

LIVE_MODEL = "gpt-live-transcribe"
LIVE_PRICE_PER_MINUTE = 0.017          # OpenAI fiyat sayfası, kaynak başına
RATE = 24000                           # örnek/sn, PCM16 mono
CHUNK_BYTES = RATE * 2 // 10           # 100 ms
SOURCES = {"mic": "Ben", "system": "Karşı taraf"}

# İstemci tarafı konuşma algılama (model sunucu tarafında algılama yapmıyor)
# Parça çok kısa kalırsa model az bağlam görür; bu yüzden kısa duraklamalarda parça kapatılmaz.
SHORT_PAUSE = 0.6                      # en az MIN_TURN sürmüş konuşma bu kadar duraklamada tamamlanır (sn)
LONG_PAUSE = 1.5                       # kısa konuşma da bu kadar sessizlikte tamamlanır (sn)
MIN_TURN = 4.0
MAX_TURN = 15.0                        # çok uzun konuşmalar bu sürede bölünür (sn)
PRE_ROLL_CHUNKS = 3                    # konuşma başlamadan önceki 300 ms de gönderilir
MIN_SPEECH_RMS = 0.012                 # bunun altı her zaman sessizlik sayılır
PARAGRAPH_GAP = 4.0                    # aynı kişinin parçaları arasında bundan uzun ara olursa yeni paragraf (sn)


def helper_path():
    """Ses yakalayıcı (audiocap) yolunu bulur: uygulama paketi içi ya da proje bin/ klasörü."""
    candidates = [os.environ.get("AUDIO_TO_TEXT_HELPER"),
                  os.path.join(os.path.dirname(os.path.abspath(__file__)), "bin", "audiocap")]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def rms(chunk):
    samples = array("h", chunk)
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768.0


class SourceWorker(threading.Thread):
    """Bir ses kaynağını yakalar, kaydeder ve OpenAI canlı transkripsiyona gönderir."""

    def __init__(self, session, source, command):
        super().__init__(daemon=True)
        self.session, self.source, self.command = session, source, command
        self.proc = None
        self.conn = None
        self.stop_flag = threading.Event()
        self.sent_seconds = 0.0
        self.turn_start = None     # oturum başından itibaren saniye
        self.pending_turn_start = {}  # item_id -> başlangıç zamanı
        self.turn_queue = []       # commit edilmiş ama item_id'si gelmemiş turların başlangıçları

    # --- OpenAI bağlantısı ---
    def connect(self):
        conn_manager = self.session.client.realtime.connect(extra_query={"intent": "transcription"})
        self.conn = conn_manager.enter()
        transcription = {"model": LIVE_MODEL, "delay": "low"}
        if self.session.languages:
            transcription["languages"] = self.session.languages
        if self.session.keywords:
            transcription["keywords"] = self.session.keywords
        self.conn.send({"type": "session.update", "session": {
            "type": "transcription",
            "audio": {"input": {"format": {"type": "audio/pcm", "rate": RATE},
                                "transcription": transcription, "turn_detection": None}},
        }})
        threading.Thread(target=self.receive_loop, daemon=True).start()

    def receive_loop(self):
        try:
            for event in self.conn:
                kind = event.type
                if kind == "error":
                    self.session.set_error(f"OpenAI hatası ({SOURCES[self.source]}): {event.error.message}")
                elif kind == "input_audio_buffer.committed":
                    start = self.turn_queue.pop(0) if self.turn_queue else self.session.elapsed()
                    self.pending_turn_start.setdefault(event.item_id, start)
                    self.session.touch_line(self.source, event.item_id, self.pending_turn_start[event.item_id])
                elif kind == "conversation.item.input_audio_transcription.delta":
                    start = self.pending_turn_start.setdefault(event.item_id, self.turn_start or self.session.elapsed())
                    self.session.add_delta(self.source, event.item_id, start, event.delta or "")
                elif kind == "conversation.item.input_audio_transcription.completed":
                    start = self.pending_turn_start.get(event.item_id, self.session.elapsed())
                    self.session.complete_line(self.source, event.item_id, start, event.transcript or "")
                elif kind == "conversation.item.input_audio_transcription.failed":
                    self.session.complete_line(self.source, event.item_id,
                                               self.pending_turn_start.get(event.item_id, 0), "", failed=True)
        except Exception as exc:  # bağlantı kapandı
            if not self.stop_flag.is_set():
                self.session.set_error(f"Bağlantı koptu ({SOURCES[self.source]}): {exc}")

    def send_audio(self, chunk):
        self.conn.send({"type": "input_audio_buffer.append", "audio": base64.b64encode(chunk).decode("ascii")})
        self.sent_seconds += len(chunk) / (RATE * 2)

    def commit(self):
        if self.turn_start is not None:
            self.turn_queue.append(self.turn_start)
            self.conn.send({"type": "input_audio_buffer.commit"})
            self.turn_start = None

    # --- Yakalama döngüsü ---
    def run(self):
        try:
            self.connect()
        except Exception as exc:
            self.session.set_error(core_error_message(exc))
            return
        record = open(os.path.join(self.session.folder, f"{self.source}.pcm"), "wb")
        written = 0  # yazılan örnek sayısı (iki kaynağı zamanda hizalamak için)
        try:
            self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, bufsize=0)
            threading.Thread(target=self.watch_stderr, daemon=True).start()
            noise = 0.004
            pre_roll, silence, turn_len = [], 0.0, 0.0
            while not self.stop_flag.is_set():
                chunk = self.proc.stdout.read(CHUNK_BYTES)
                if not chunk:
                    break
                if len(chunk) % 2:
                    chunk = chunk[:-1]
                # Kaynak bir süre ses vermediyse (ör. sistem sesi sessizken) boşluğu sıfırla doldur
                expected = int(self.session.elapsed() * RATE) - len(chunk) // 2
                if expected - written > RATE // 5:
                    gap = expected - written
                    record.write(b"\x00\x00" * gap)
                    written += gap
                record.write(chunk)
                written += len(chunk) // 2

                level = rms(chunk)
                speaking = level > max(MIN_SPEECH_RMS, noise * 3)
                if not speaking:
                    noise = noise * 0.95 + level * 0.05   # ortam gürültüsünü izle
                if self.turn_start is None:
                    pre_roll = (pre_roll + [chunk])[-PRE_ROLL_CHUNKS:]
                    if speaking:
                        self.turn_start = max(0.0, self.session.elapsed() - 0.1 * len(pre_roll))
                        for c in pre_roll:
                            self.send_audio(c)
                        pre_roll, silence, turn_len = [], 0.0, 0.1 * PRE_ROLL_CHUNKS
                    continue
                self.send_audio(chunk)
                turn_len += 0.1
                silence = 0.0 if speaking else silence + 0.1
                if (silence >= SHORT_PAUSE and turn_len >= MIN_TURN) or silence >= LONG_PAUSE or turn_len >= MAX_TURN:
                    self.commit()
        except Exception as exc:
            if not self.stop_flag.is_set():
                self.session.set_error(f"Ses yakalama hatası ({SOURCES[self.source]}): {exc}")
        finally:
            record.close()
            try:
                self.commit()
            except Exception:
                pass

    def watch_stderr(self):
        for raw in self.proc.stderr:
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("PERMISSION_DENIED"):
                self.session.set_permission_error(self.source)
            elif line.startswith("READY"):
                self.session.mark_ready(self.source)
            elif line:
                print(f"[audiocap {self.source}] {line}", flush=True)

    def stop(self):
        self.stop_flag.set()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def close(self):
        try:
            if self.conn:
                self.conn.close()
        except Exception:
            pass


def core_error_message(exc):
    import openai
    if isinstance(exc, openai.AuthenticationError):
        return "OpenAI anahtarı geçersiz. Ayarlar'dan güncelleyin."
    return f"OpenAI'ye bağlanılamadı: {exc}"


class LiveSession:
    """Bir canlı dinleme oturumu: kaynaklar, anlık satırlar, kayıt dosyaları."""

    def __init__(self, client, base_folder, sources, language, glossary, commands=None,
                 translate_to=None, translator=None):
        self.client = client
        # Canlı çeviri: translate_to = hedef dil kodu, translator = (sağlayıcı, istemci)
        self.translate_to = translate_to or None
        self.translator = translator
        self.glossary = list(glossary or [])
        self.translations = {}    # paragraf kimliği -> {"source": çevrilen metin, "text": çeviri}
        self.notice = None        # çeviri hatası gibi işi durdurmayan uyarılar
        self.translate_stop = threading.Event()
        self.in_flight = set()    # şu an çevrilmekte olan paragraflar
        self.executor = ThreadPoolExecutor(max_workers=4) if self.translate_to else None
        self.id = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.folder = os.path.join(base_folder, self.id)
        os.makedirs(self.folder, exist_ok=True)
        langs = core.language_options(language)
        self.languages = langs["openai"]
        self.keywords = core.clean_keywords(glossary)
        self.lock = threading.Lock()
        self.lines = {}           # (source, item_id) -> satır
        self.version = 0
        self.status = "starting"  # starting | live | stopping | stopped | error
        self.error = None
        self.permission = None    # izin verilmeyen kaynak
        self.ready = set()
        self.started = time.monotonic()
        self.ended = None
        self.recording = None
        helper = helper_path()
        commands = commands or {}
        self.workers = {}
        for source in sources:
            command = commands.get(source) or ([helper, source] if helper else None)
            if not command:
                raise RuntimeError("Ses yakalayıcı bulunamadı. ./macos/build_app.sh ile yeniden kurun.")
            self.workers[source] = SourceWorker(self, source, command)

    # --- yaşam döngüsü ---
    def start(self):
        for worker in self.workers.values():
            worker.start()
        if self.translate_to and self.translator:
            threading.Thread(target=self.translate_loop, daemon=True).start()
        threading.Timer(1.5, self._mark_live).start()

    def _mark_live(self):
        with self.lock:
            if self.status == "starting":
                self.status = "live"

    def stop(self):
        with self.lock:
            if self.status in ("stopping", "stopped"):
                return
            self.status = "stopping"
        for worker in self.workers.values():
            worker.stop()
        for worker in self.workers.values():
            worker.join(timeout=5)
        time.sleep(2.5)  # son parçaların sonuçları gelsin
        for worker in self.workers.values():
            worker.close()
        self.ended = self.elapsed()
        self.translate_stop.set()
        if self.executor:
            self.translate_pending(wait=0)            # kalan paragrafları da kuyruğa al
            self.executor.shutdown(wait=True)          # ve bitmelerini bekle
        self.save_transcript()
        self.recording = self.build_recording()
        with self.lock:
            self.status = "error" if self.error and not self.lines else "stopped"
            self.version += 1

    def elapsed(self):
        return (self.ended if self.ended is not None else time.monotonic() - self.started)

    # --- satırlar ---
    def _line(self, source, item_id, start):
        key = (source, item_id)
        line = self.lines.get(key)
        if not line:
            line = {"id": f"{source}:{item_id}", "source": source, "label": SOURCES[source],
                    "start": round(start, 1), "text": "", "final": False}
            self.lines[key] = line
        return line

    def touch_line(self, source, item_id, start):
        with self.lock:
            self._line(source, item_id, start)

    def add_delta(self, source, item_id, start, delta):
        with self.lock:
            line = self._line(source, item_id, start)
            if not line["final"]:
                line["text"] += delta
                line["updated"] = time.monotonic()
                self.version += 1
                line["v"] = self.version

    def complete_line(self, source, item_id, start, text, failed=False):
        with self.lock:
            line = self._line(source, item_id, start)
            line["text"] = (text or line["text"]).strip()
            line["final"] = True
            line["failed"] = failed
            line["updated"] = time.monotonic()
            self.version += 1
            line["v"] = self.version

    def set_error(self, message):
        with self.lock:
            self.error = message
            self.version += 1
        print(message, flush=True)

    def set_permission_error(self, source):
        with self.lock:
            self.permission = source
            self.error = ("Mikrofon izni yok." if source == "mic" else "Bilgisayar sesini kaydetme izni yok.") + \
                " Sistem Ayarları'ndan izin verip yeniden başlatın."
            self.version += 1

    def mark_ready(self, source):
        with self.lock:
            self.ready.add(source)

    def paragraphs(self):
        """Aynı kişinin art arda gelen parçalarını tek paragrafta birleştirir.

        Model metni küçük parçalar hâlinde gönderir; konuşan değişince ya da uzun bir ara olunca
        yeni paragraf başlar. Paragrafın kimliği ilk parçasının kimliğidir.
        """
        paras = []
        for l in sorted((l for l in self.lines.values() if l["text"]), key=lambda l: (l["start"], l["id"])):
            last = paras[-1] if paras else None
            if last and last["source"] == l["source"] and l["start"] - last["last_start"] <= PARAGRAPH_GAP:
                last["text"] += " " + l["text"].strip()
                last["final"] = last["final"] and l["final"]
                last["v"] = max(last["v"], l.get("v", 0))
                last["last_start"] = l["start"]
                last["updated"] = max(last["updated"], l.get("updated", 0))
            else:
                paras.append({"id": l["id"], "source": l["source"], "label": l["label"], "start": l["start"],
                              "last_start": l["start"], "text": l["text"].strip(), "final": l["final"],
                              "v": l.get("v", 0), "updated": l.get("updated", 0)})
        for p in paras:
            tr = self.translations.get(p["id"])
            p["translation"] = tr["text"] if tr else None
            p["translation_stale"] = bool(tr) and tr["source"] != p["text"]
            p["translated"] = bool(tr)
        return paras

    # --- canlı çeviri ---
    def translate_loop(self):
        while not self.translate_stop.wait(0.4):
            self.translate_pending(wait=1.0)

    def translate_pending(self, wait):
        """Tamamlanmış ve en az `wait` saniyedir değişmemiş, çevirisi güncel olmayan paragrafları
        paralel olarak çeviriye gönderir (aynı anda en fazla 4)."""
        now = time.monotonic()
        with self.lock:
            paras = self.paragraphs()
            for i, p in enumerate(paras):
                done = self.translations.get(p["id"])
                if (not p["final"] or p["id"] in self.in_flight or (done and done["source"] == p["text"])
                        or now - p["updated"] < wait):
                    continue
                context = " ".join(q["text"] for q in paras[max(0, i - 2):i])
                self.in_flight.add(p["id"])
                try:
                    self.executor.submit(self._translate_one, p["id"], p["text"], context)
                except RuntimeError:   # oturum kapanıyor
                    self.in_flight.discard(p["id"])

    def _translate_one(self, pid, text, context):
        provider, client = self.translator
        try:
            result = core.translate_text(provider, client, text, self.translate_to, context, self.glossary)
        except Exception as exc:
            with self.lock:
                self.in_flight.discard(pid)
                self.notice = f"Çeviri yapılamadı: {exc}"
                self.version += 1
            return
        with self.lock:
            self.in_flight.discard(pid)
            current = self.translations.get(pid)
            # Daha yeni (uzamış) bir paragrafın çevirisini eskisiyle ezme
            if not current or len(text) >= len(current["source"]):
                self.translations[pid] = {"source": text, "text": result}
            self.notice = None
            self.version += 1

    def snapshot(self):
        with self.lock:
            paras = self.paragraphs()
            minutes = sum(w.sent_seconds for w in self.workers.values()) / 60
            return {
                "id": self.id, "status": self.status, "error": self.error, "permission": self.permission,
                "notice": self.notice, "translate_to": self.translate_to,
                "version": self.version, "elapsed": round(self.elapsed()),
                "sources": list(self.workers), "ready": sorted(self.ready),
                "cost": round(minutes * LIVE_PRICE_PER_MINUTE, 3),
                "lines": paras,   # her seferinde tamamı (paragraflar bölünüp birleşebilir)
                "recording": self.recording,
            }

    # --- kayıtlar ---
    def save_transcript(self):
        with self.lock:
            lines = self.paragraphs()
        with open(os.path.join(self.folder, "canli-transkript.txt"), "w", encoding="utf-8") as f:
            for l in lines:
                t = int(l["start"])
                f.write(f"[{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}] {l['label']}: {l['text']}\n")
                if l.get("translation"):
                    f.write(f"           ↳ [{self.translate_to.upper()}] {l['translation']}\n")
        with open(os.path.join(self.folder, "canli-segmentler.json"), "w", encoding="utf-8") as f:
            json.dump(lines, f, ensure_ascii=False, indent=1)

    def build_recording(self):
        """Kaynakların ham kayıtlarını tek bir dinlenebilir dosyada birleştirir (doğru metin için)."""
        inputs = [os.path.join(self.folder, f"{s}.pcm") for s in self.workers]
        inputs = [p for p in inputs if os.path.exists(p) and os.path.getsize(p) > RATE]  # en az 0,5 sn
        if not inputs:
            return None
        out = os.path.join(self.folder, f"Canli kayit {self.id}.m4a")
        args = ["ffmpeg", "-y", "-loglevel", "error"]
        for p in inputs:
            args += ["-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", p]
        if len(inputs) > 1:
            args += ["-filter_complex", f"amix=inputs={len(inputs)}:duration=longest:normalize=0"]
        args += ["-c:a", "aac", "-b:a", "96k", out]
        if subprocess.run(args, stderr=subprocess.PIPE).returncode != 0:
            return None
        for p in inputs:
            os.remove(p)
        return out
