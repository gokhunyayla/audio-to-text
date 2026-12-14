"""Ses bölme, metne çevirme ve Claude ile düzenleme işlemlerinin ortak mantığı.

Metne çevirme motorları:
  - "openai": OpenAI Whisper API (bulut, OpenAI anahtarı gerekir)
  - "local":  bilgisayarda çalışan Whisper (mlx-whisper, Apple Silicon; anahtar gerekmez)

Claude API ses dosyası kabul etmediği için Claude, çıkan metni düzeltmek ve özetlemek için kullanılır.
"""
import importlib.util
import os
import subprocess
from math import ceil

# Seçme penceresinde gösterilen uzantılar. Bunların dışındaki dosyalar da içinde ses varsa kabul edilir.
SUPPORTED_EXTENSIONS = (".m4a", ".mp3", ".wav", ".mp4", ".mov", ".qta", ".caf", ".aif", ".aiff", ".aac",
                        ".flac", ".ogg", ".opus", ".webm", ".mpeg", ".mpga", ".m4b", ".3gp", ".amr", ".wma", ".mkv")

# FFmpeg'in çözemediği ses kodekleri (ör. Sesli Notlar'ın uzamsal ses kanalı)
UNDECODABLE_CODECS = {"apple_apac", "unknown", "none"}

LOCAL_WHISPER_MODEL = "mlx-community/whisper-large-v3-turbo"
OPENAI_WHISPER_MODEL = "whisper-1"
CLAUDE_MODEL = "claude-opus-5-5"


def local_engine_available():
    return importlib.util.find_spec("mlx_whisper") is not None


def get_duration(file_path):
    """ffprobe ile ses dosyasının toplam süresini (saniye) döndürür."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", file_path],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe dosyayı okuyamadı: {result.stderr.strip()}")
    return float(result.stdout.strip())


def pick_audio_stream(file_path):
    """Dosyadaki çözülebilen ilk ses kanalının sırasını döndürür; ses yoksa hata verir.

    Ör. Sesli Notlar (.qta) kayıtlarında normal bir AAC kanalının yanında FFmpeg'in
    çözemediği bir uzamsal ses (APAC) kanalı da bulunur; her zaman çözülebileni seçilir.
    """
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name",
         "-of", "csv=p=0", file_path],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    codecs = [c.strip() for c in result.stdout.splitlines() if c.strip()]
    if result.returncode != 0 or not codecs:
        raise RuntimeError("Dosyada ses bulunamadı.")
    for index, codec in enumerate(codecs):
        if codec not in UNDECODABLE_CODECS:
            return index
    raise RuntimeError(f"Bu dosyadaki ses biçimi desteklenmiyor ({', '.join(codecs)}).")


def split_audio(input_file, output_folder, segment_seconds=8 * 60, on_progress=None, should_stop=None):
    """Ses dosyasını eşit uzunlukta parçalara böler ve parça yollarını döndürür."""
    os.makedirs(output_folder, exist_ok=True)
    stream = pick_audio_stream(input_file)
    num_segments = max(1, ceil(get_duration(input_file) / segment_seconds))
    paths = []
    for i in range(num_segments):
        if should_stop and should_stop():
            break
        output_path = os.path.join(output_folder, f"parca_{i + 1:03d}.m4a")
        result = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-ss", str(i * segment_seconds), "-i", input_file,
             "-t", str(segment_seconds), "-map", f"0:a:{stream}", "-vn", "-c:a", "aac", "-b:a", "128k", output_path],
            stderr=subprocess.PIPE, text=True,
        )
        if result.returncode != 0:
            raise RuntimeError(f"ffmpeg {i + 1}. parçada hata verdi: {result.stderr.strip()}")
        paths.append(output_path)
        if on_progress:
            on_progress(i + 1, num_segments)
    return paths


def transcribe_file(path, engine, language=None, openai_client=None):
    """Tek bir ses dosyasını metne çevirir. language None ise dil otomatik algılanır."""
    if engine == "openai":
        with open(path, "rb") as audio_file:
            kwargs = {"model": OPENAI_WHISPER_MODEL, "file": audio_file}
            if language:
                kwargs["language"] = language
            return openai_client.audio.transcriptions.create(**kwargs).text.strip()
    if engine == "local":
        import mlx_whisper
        result = mlx_whisper.transcribe(path, path_or_hf_repo=LOCAL_WHISPER_MODEL, language=language or None)
        return result["text"].strip()
    raise ValueError(f"Bilinmeyen motor: {engine}")


# --- Claude ile düzenleme -------------------------------------------------

POLISH_SYSTEM = """Bir konuşma kaydının otomatik transkriptini düzenleyen bir editörsün.

Görevin metni okunur hâle getirmek, içeriğini değiştirmek değil:
- Noktalama, büyük-küçük harf ve paragraf düzenini düzelt.
- Otomatik tanımanın yaptığı bariz kelime hatalarını bağlama göre düzelt.
- "ııı", "eee" gibi dolgu seslerini ve anlamsız tekrarları çıkar.
- Konuşmanın dilini koru; çeviri yapma. Özetleme, yorum ekleme, eksik yeri tahminle doldurma.
- Emin olmadığın bir kelimeyi olduğu gibi bırak.

Yalnızca düzenlenmiş metni yaz; başlık, açıklama ya da not ekleme."""

SUMMARY_SYSTEM = """Bir konuşma kaydının transkriptinden kısa ve işe yarar bir özet çıkarıyorsun.

Özeti transkriptin dilinde, Markdown olarak yaz:
- "Özet" başlığı altında konuşmanın ne hakkında olduğunu 3-5 cümleyle anlat.
- "Ana noktalar" başlığı altında önemli noktaları madde madde sırala.
- Kararlar, görevler ya da tarihler geçiyorsa "Kararlar ve yapılacaklar" başlığı altında listele; geçmiyorsa bu başlığı hiç yazma.

Yalnızca transkriptte geçen bilgileri kullan."""


def _ask_claude(client, system, text, effort):
    # Uzun metinlerde zaman aşımına düşmemek için akış (stream) kullanılır.
    # Claude bir isteği reddederse sunucu tarafı yedek model devreye girer (fallbacks).
    with client.beta.messages.stream(
        model=CLAUDE_MODEL,
        max_tokens=64000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": effort},
        system=system,
        messages=[{"role": "user", "content": f"<transkript>\n{text}\n</transkript>"}],
    ) as stream:
        message = stream.get_final_message()
    if message.stop_reason == "refusal":
        raise RuntimeError("Claude bu metni işlemeyi reddetti.")
    return "".join(block.text for block in message.content if block.type == "text").strip()


def polish_text(client, text):
    """Bir transkript parçasının noktalama ve yazım hatalarını Claude ile düzeltir."""
    if not text.strip():
        return text
    return _ask_claude(client, POLISH_SYSTEM, text, effort="low")


def summarize_text(client, text):
    """Tam transkriptten Markdown özet üretir."""
    return _ask_claude(client, SUMMARY_SYSTEM, text, effort="medium")
