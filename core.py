"""Ses bölme ve transkripsiyon işlemlerinin ortak mantığı.

Hem arayüz (app.py) hem de komut satırı betikleri bu modülü kullanabilir.
"""
import os
import subprocess
from math import ceil

SUPPORTED_EXTENSIONS = (".m4a", ".mp3", ".wav", ".mp4", ".mpeg", ".mpga", ".webm", ".ogg", ".flac", ".aac")


def get_duration(file_path):
    """ffprobe ile ses dosyasının toplam süresini (saniye) döndürür."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", file_path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe dosyayı okuyamadı: {result.stderr.strip()}")
    return float(result.stdout.strip())


def split_audio(input_file, output_folder, segment_seconds=8 * 60, on_progress=None, should_stop=None):
    """Ses dosyasını eşit uzunlukta parçalara böler ve parça yollarını döndürür.

    on_progress(index, total) her parça bittiğinde çağrılır.
    should_stop() True dönerse işlem yarıda bırakılır.
    """
    os.makedirs(output_folder, exist_ok=True)
    total_duration = get_duration(input_file)
    num_segments = max(1, ceil(total_duration / segment_seconds))
    paths = []

    for i in range(num_segments):
        if should_stop and should_stop():
            break
        start_time = i * segment_seconds
        output_path = os.path.join(output_folder, f"output_{i + 1:03d}.m4a")
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-ss", str(start_time),
            "-i", input_file,
            "-t", str(segment_seconds),
            "-vn",
            "-c:a", "aac", "-b:a", "128k",
            output_path,
        ]
        result = subprocess.run(cmd, stderr=subprocess.PIPE, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"ffmpeg {i + 1}. parçada hata verdi: {result.stderr.strip()}")
        paths.append(output_path)
        if on_progress:
            on_progress(i + 1, num_segments)

    return paths


def transcribe_segments(client, segment_paths, output_file, language=None, model="whisper-1",
                        on_progress=None, should_stop=None):
    """Parçaları sırayla metne çevirir ve tek bir dosyaya yazar.

    language None ise Whisper dili kendisi algılar.
    """
    with open(output_file, "w", encoding="utf-8") as out:
        total = len(segment_paths)
        for index, path in enumerate(segment_paths, start=1):
            if should_stop and should_stop():
                break
            with open(path, "rb") as audio_file:
                kwargs = {"model": model, "file": audio_file}
                if language:
                    kwargs["language"] = language
                transcript = client.audio.transcriptions.create(**kwargs)

            out.write(f"\n--- Bölüm {index}: {os.path.basename(path)} ---\n")
            out.write(transcript.text)
            out.write("\n")
            out.flush()
            if on_progress:
                on_progress(index, total)
