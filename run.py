import os
from openai import OpenAI
from dotenv import load_dotenv

# .env dosyasını yükle
load_dotenv()

# OpenAI API istemcisi
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

# Ses dosyalarının bulunduğu klasör
input_folder = "divided"
output_file = "transcription.txt"

# Sıralı işleme için dosyaları sırala
files = sorted(f for f in os.listdir(input_folder) if f.endswith(".m4a"))

with open(output_file, "w", encoding="utf-8") as out_file:
    for index, filename in enumerate(files, start=1):
        file_path = os.path.join(input_folder, filename)
        print(f"🎧 ({index}) İşleniyor: {filename}")

        with open(file_path, "rb") as audio_file:
            transcript = client.audio.transcriptions.create(
                model="whisper-1",
                file=audio_file,
                language="tr"
            )

        # Başlık ekle (isteğe bağlı)
        out_file.write(f"\n--- Bölüm {index}: {filename} ---\n")
        out_file.write(transcript.text)
        out_file.write("\n")

print(f"\n✅ Tüm transkripsiyonlar başarıyla '{output_file}' dosyasına kaydedildi.")