import os
import subprocess
from math import ceil

# Girdi dosyası ve ayarlar
input_file = "full-audio.m4a"
segment_duration = 8 * 60  # 8 dakika = 480 saniye
output_folder = "divided"
os.makedirs(output_folder, exist_ok=True)

# ffprobe ile toplam süreyi al
def get_duration(file):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", file],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT
    )
    return float(result.stdout)

# Toplam süre
total_duration = get_duration(input_file)
num_segments = ceil(total_duration / segment_duration)

# Segmentleri oluştur
for i in range(num_segments):
    start_time = i * segment_duration
    output_path = os.path.join(output_folder, f"output_{i+1:03d}.m4a")
    
    ffmpeg_cmd = [
        "ffmpeg",
        "-y",  # overwrite
        "-i", input_file,
        "-ss", str(start_time),
        "-t", str(segment_duration),
        "-c:a", "aac",
        "-b:a", "128k",
        output_path
    ]
    
    print(f"🎧 {i+1}. segment: {start_time} → {start_time + segment_duration}")
    subprocess.run(ffmpeg_cmd)

print("✅ Tüm parçalar keskin şekilde oluşturuldu.")