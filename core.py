"""Ses hazırlama, metne çevirme ve Claude ile düzenleme işlemlerinin ortak mantığı.

Doğruluk için alınan önlemler:
  - Kayıt sabit sürelerle değil, konuşmadaki sessizliklerden bölünür (kelime kesilmez).
  - Her parçaya bir önceki parçanın sonu ve kullanıcının terim listesi bağlam olarak verilir.
  - Yerel motor kelime bazında güven skoru verir; düşük güvenli kelimeler işaretlenir.
  - "Çift kontrol"de aynı parça iki motorla çevrilir, farklı duyulan kelimeler işaretlenir.

Metni düzeltme ve özetleme (isteğe bağlı) Claude ya da OpenAI ile yapılabilir. Bu adım okunabilirlik içindir;
doğruluk kontrolü değildir. Claude API ses dosyası kabul etmediği için sesi yazıya dökmekte kullanılmaz.
"""
import difflib
import importlib.util
import os
import re
import subprocess

# Seçme penceresinde gösterilen uzantılar. Bunların dışındaki dosyalar da içinde ses varsa kabul edilir.
SUPPORTED_EXTENSIONS = (".m4a", ".mp3", ".wav", ".mp4", ".mov", ".qta", ".caf", ".aif", ".aiff", ".aac",
                        ".flac", ".ogg", ".opus", ".webm", ".mpeg", ".mpga", ".m4b", ".3gp", ".amr", ".wma", ".mkv")

# FFmpeg'in çözemediği ses kodekleri (ör. Sesli Notlar'ın uzamsal ses kanalı)
UNDECODABLE_CODECS = {"apple_apac", "unknown", "none"}

OPENAI_MODEL = "gpt-transcribe"
LOCAL_MODELS = {
    "accurate": "mlx-community/whisper-large-v3-mlx",     # en doğru, daha yavaş (~3 GB)
    "fast": "mlx-community/whisper-large-v3-turbo",       # hızlı (~1,6 GB)
}
CLAUDE_MODEL = "claude-opus-5-5"
OPENAI_TEXT_MODEL = "gpt-6.3-astra"
TEXT_PROVIDERS = ("anthropic", "openai")

# Yerel motorda bu olasılığın altındaki kelimeler "kontrol edilmeli" diye işaretlenir
LOW_WORD_PROBABILITY = 0.5
# Karşılaştırmada fark sayılmayan dolgu sesleri
FILLERS = {"uh", "um", "uhm", "eh", "ah", "hmm", "mm", "mhm", "ee", "eee", "ıı", "ııı", "şey"}


def local_engine_available():
    return importlib.util.find_spec("mlx_whisper") is not None


# --- Ses hazırlama ----------------------------------------------------------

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


def detect_silences(file_path, stream, noise_db=-35, min_silence=0.35):
    """Kayıttaki sessiz aralıkları [(başlangıç, bitiş), ...] olarak döndürür."""
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", file_path, "-map", f"0:a:{stream}",
         "-af", f"silencedetect=noise={noise_db}dB:d={min_silence}", "-f", "null", "-"],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    silences, start = [], None
    for line in result.stderr.splitlines():
        m = re.search(r"silence_start: (-?[\d.]+)", line)
        if m:
            start = max(0.0, float(m.group(1)))
            continue
        m = re.search(r"silence_end: ([\d.]+)", line)
        if m and start is not None:
            silences.append((start, float(m.group(1))))
            start = None
    return silences


def plan_chunks(duration, silences, target=75.0, min_len=40.0, max_len=120.0):
    """Kaydı, sessizliklerden kesilen ~target saniyelik parçalara böler: [(başlangıç, bitiş), ...]

    Kesim noktası her zaman bir sessizliğin ortasıdır; konuşma ortasından kesilmez.
    Uzun süre hiç sessizlik yoksa (nadir) max_len'de kesilir.
    """
    chunks, start = [], 0.0
    while duration - start > max_len:
        candidates = [(s + e) / 2 for s, e in silences if start + min_len <= (s + e) / 2 <= start + max_len]
        if candidates:
            # Hedefe en yakın ve tercihen uzun sessizlik
            cut = min(candidates, key=lambda c: abs(c - (start + target)))
        else:
            cut = start + max_len
        chunks.append((start, cut))
        start = cut
    chunks.append((start, duration))
    return chunks


def export_chunk(file_path, stream, start, end, output_path):
    """Parçayı kayıpsız FLAC (16 kHz, mono) olarak çıkarır; ses tanıma için en uygun biçim."""
    _ffmpeg(["-ss", f"{start:.3f}", "-i", file_path, "-t", f"{end - start:.3f}", "-map", f"0:a:{stream}",
             "-vn", "-ac", "1", "-ar", "16000", "-c:a", "flac", output_path])


def export_playback(file_path, stream, output_path):
    """İnceleme ekranında dinlemek için kaydın oynatılabilir bir kopyasını (AAC) çıkarır."""
    _ffmpeg(["-i", file_path, "-map", f"0:a:{stream}", "-vn", "-c:a", "aac", "-b:a", "96k", output_path])


def _ffmpeg(args):
    result = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], stderr=subprocess.PIPE, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg hata verdi: {result.stderr.strip()}")


# --- Metne çevirme -----------------------------------------------------------

def language_options(choice):
    """Arayüzdeki dil seçimini (ör. "", "tr", "tr+en") motorların beklediği biçime çevirir."""
    codes = [c for c in (choice or "").split("+") if c]
    return {"openai": codes, "local": codes[0] if len(codes) == 1 else None}


def clean_keywords(glossary):
    """Terim listesini OpenAI'nin kabul ettiği biçime getirir (satır başına bir terim, < > yok)."""
    out = []
    for line in glossary or []:
        term = re.sub(r"[<>\r\n]", " ", line).strip()
        if term and term not in out:
            out.append(term[:100])
    return out[:100]


def transcribe_openai(client, path, languages, keywords, previous_text):
    """Bir parçayı OpenAI gpt-transcribe ile metne çevirir."""
    kwargs = {"model": OPENAI_MODEL}
    if languages:
        kwargs["languages"] = languages
    if keywords:
        kwargs["keywords"] = keywords
    if previous_text:
        # Önceki parçanın sonu: cümle bütünlüğünü korur (sesin dilinde olduğu için uygundur)
        kwargs["prompt"] = previous_text[-400:]
    with open(path, "rb") as audio_file:
        return client.audio.transcriptions.create(file=audio_file, **kwargs).text.strip()


def transcribe_local(path, language, glossary, previous_text, model="accurate"):
    """Bir parçayı yerel Whisper ile çevirir; kelime güven skorlarıyla birlikte cümleleri döndürür.

    Dönüş: [{"start", "end", "text", "marks": [düşük güvenli kelime sırası...]}, ...]
    """
    import mlx_whisper

    # Whisper bağlamın son kısmını kullanır; terimler sona konur ki kesilmesin
    prompt = " ".join(p for p in [(previous_text or "")[-300:], ", ".join(glossary or [])] if p).strip() or None
    result = mlx_whisper.transcribe(
        path,
        path_or_hf_repo=LOCAL_MODELS.get(model, LOCAL_MODELS["accurate"]),
        language=language,
        initial_prompt=prompt,
        word_timestamps=True,
        condition_on_previous_text=False,       # tekrar döngülerini önler
        hallucination_silence_threshold=2.0,    # sessizlikte uydurma metni atlar
    )
    sentences = []
    for seg in result.get("segments", []):
        words = seg.get("words") or []
        text = "".join(w["word"] for w in words).strip() if words else seg["text"].strip()
        if not text:
            continue
        marks, index = [], 0
        for w in words:
            count = len(w["word"].split())
            if w.get("probability", 1.0) < LOW_WORD_PROBABILITY:
                marks.extend(range(index, index + count))
            index += count
        if seg.get("avg_logprob", 0) < -1.0 or seg.get("compression_ratio", 0) > 2.4:
            marks = list(range(len(text.split())))   # cümlenin tamamı şüpheli
        sentences.append({"start": seg["start"], "end": seg["end"], "text": text, "marks": sorted(set(marks))})
    return sentences


def _normalize(token):
    return re.sub(r"[^\w']", "", token.lower())


def differing_words(primary, other):
    """primary metninde, other metniyle uyuşmayan kelimelerin sırasını döndürür (dolgu sesleri hariç)."""
    p_tokens = primary.split()
    p = [(i, _normalize(t)) for i, t in enumerate(p_tokens)]
    p = [(i, t) for i, t in p if t and t not in FILLERS]
    o = [t for t in (_normalize(t) for t in other.split()) if t and t not in FILLERS]
    marks = set()
    matcher = difflib.SequenceMatcher(a=[t for _, t in p], b=o, autojunk=False)
    for op, i1, i2, _, _ in matcher.get_opcodes():
        if op == "equal":
            continue
        if i1 == i2:  # other'da fazladan kelime var: komşu kelimeyi işaretle
            neighbor = min(i1, len(p) - 1)
            if neighbor >= 0:
                marks.add(p[neighbor][0])
        else:
            marks.update(p[k][0] for k in range(i1, i2))
    return sorted(marks)


# --- Metni düzenleme ve özetleme (Claude ya da OpenAI) -------------------

POLISH_SYSTEM = """Bir konuşma kaydının otomatik transkriptini düzenleyen titiz bir editörsün.

Görevin metni okunur hâle getirmek; içeriğini değiştirmek değil:
- Noktalama, büyük-küçük harf ve paragraf düzenini düzelt.
- "ııı", "eee", "uh" gibi dolgu seslerini ve anlamsız tekrarları çıkar.
- Bir kelime bağlama göre açıkça yanlış duyulmuşsa ve doğrusundan eminsen düzelt. Emin değilsen kelimeyi olduğu gibi bırak ve hemen arkasına [?] koy.
- Rakamları, tarihleri, isimleri ve kararları asla değiştirme, tahmin etme ya da yuvarlama.
- Konuşmanın dilini koru; birden fazla dil varsa her cümleyi kendi dilinde bırak. Çeviri yapma, özetleme, yorum ekleme.
- [00:12:34] biçimindeki zaman işaretlerini olduğu yerde bırak.

Yalnızca düzenlenmiş metni yaz; başlık, açıklama ya da not ekleme."""

SUMMARY_SYSTEM = """Bir konuşma kaydının transkriptinden kısa ve işe yarar bir özet çıkarıyorsun.

Özeti transkriptin ağırlıklı dilinde, Markdown olarak yaz:
- "Özet" başlığı altında konuşmanın ne hakkında olduğunu 3-5 cümleyle anlat.
- "Ana noktalar" başlığı altında önemli noktaları madde madde sırala.
- Kararlar, görevler ya da tarihler geçiyorsa "Kararlar ve yapılacaklar" başlığı altında, kimin ne yapacağını belirterek listele; geçmiyorsa bu başlığı hiç yazma.

Yalnızca transkriptte açıkça geçen bilgileri kullan; tahmin yürütme. Transkriptte [?] ile işaretli ya da belirsiz bir yer bir karar veya rakamla ilgiliyse, bunu maddede "(kayıttan doğrulanmalı)" diye belirt."""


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


def _ask_openai(client, system, text, effort):
    # Responses API; uzun çıktılarda zaman aşımına düşmemek için akış kullanılır
    with client.responses.stream(
        model=OPENAI_TEXT_MODEL,
        instructions=system,
        input=f"<transkript>\n{text}\n</transkript>",
        reasoning={"effort": effort},
        max_output_tokens=64000,
    ) as stream:
        response = stream.get_final_response()
    output = (response.output_text or "").strip()
    if not output:
        raise RuntimeError("OpenAI bu metin için yanıt üretmedi.")
    return output


def _ask(provider, client, system, text, effort):
    if provider == "openai":
        return _ask_openai(client, system, text, effort)
    return _ask_claude(client, system, text, effort)


def polish_text(provider, client, text, glossary=None):
    """Bir transkript bölümünün noktalama ve yazımını düzeltir (Claude ya da OpenAI)."""
    if not text.strip():
        return text
    system = POLISH_SYSTEM
    if glossary:
        system += "\n\nBu kayıtta geçebilecek isim ve terimlerin doğru yazılışları:\n" + "\n".join(f"- {g}" for g in glossary)
    return _ask(provider, client, system, text, effort="medium")


def summarize_text(provider, client, text):
    """Tam transkriptten Markdown özet üretir (Claude ya da OpenAI)."""
    return _ask(provider, client, SUMMARY_SYSTEM, text, effort="high")


# --- Canlı çeviri --------------------------------------------------------------

OPENAI_TRANSLATE_MODEL = "gpt-6.2-sol"   # hızlı ve isabetli; canlı çeviri için düşük düşünme seviyesiyle

LANGUAGE_NAMES = {"tr": "Türkçe", "en": "İngilizce", "de": "Almanca", "fr": "Fransızca", "es": "İspanyolca",
                  "it": "İtalyanca", "ar": "Arapça", "ru": "Rusça"}

TRANSLATE_SYSTEM = """Canlı bir görüşmenin simultane çevirmenisin. Sana bir konuşmacının az önce söylediği bir paragraf verilecek; onu {target} diline çevir.

Kurallar:
- Anlamı birebir koru. Ekleme, yorum ya da özet yapma; eksik ya da yarım kalmış ifadeyi tamamlama.
- İsimleri, rakamları, tarihleri, ürün adlarını ve kısaltmaları aynen aktar.
- Doğal ve akıcı bir konuşma dili kullan; "eee", "uh" gibi dolgu seslerini atabilirsin.
- Önceki konuşma yalnızca bağlam içindir; onu çevirme.
- Paragraf zaten tamamen {target} ise yalnızca = işaretini yaz.

Yalnızca çeviriyi yaz."""


def translate_text(provider, client, text, target, context="", glossary=None):
    """Bir paragrafı hedef dile çevirir. Metin zaten o dildeyse None döner."""
    target_name = LANGUAGE_NAMES.get(target, target)
    system = TRANSLATE_SYSTEM.format(target=target_name)
    if glossary:
        system += "\n\nBu görüşmede geçebilecek isim ve terimlerin doğru yazılışları:\n" + "\n".join(f"- {g}" for g in glossary)
    prompt = (f"<onceki_konusma>\n{context}\n</onceki_konusma>\n\n" if context else "") + f"<cevrilecek>\n{text}\n</cevrilecek>"
    if provider == "openai":
        response = client.responses.create(
            model=OPENAI_TRANSLATE_MODEL, instructions=system, input=prompt,
            reasoning={"effort": "low"}, max_output_tokens=4000,
        )
        result = (response.output_text or "").strip()
    else:
        message = client.beta.messages.create(
            model=CLAUDE_MODEL, max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "low"},
            system=system, messages=[{"role": "user", "content": prompt}],
        )
        if message.stop_reason == "refusal":
            raise RuntimeError("Claude bu metni çevirmeyi reddetti.")
        result = "".join(b.text for b in message.content if b.type == "text").strip()
    same = re.sub(r"[\W_]+", "", result.lower()) == re.sub(r"[\W_]+", "", text.lower())
    return None if result in ("", "=") or same else result
