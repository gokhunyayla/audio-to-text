# Audio to Text Converter 🎙️

Uzun ses dosyalarını hızlı ve etkili bir şekilde metne dönüştüren Python tabanlı bir araç. OpenAI Whisper API kullanarak yüksek doğrulukta transkripsiyon sağlar.

## 🎯 Proje Amacı

Bu proje, uzun ses kayıtlarını işlemek için geliştirilmiş akıllı bir çözümdür. Whisper API'nin dosya boyutu sınırlamalarını aşmak için ses dosyalarını otomatik olarak parçalara böler ve her bir parçayı ayrı ayrı işleyerek tek bir metin dosyasında birleştirir.

### Neden Bu Projeye İhtiyaç Var?

- **API Limitleri**: OpenAI Whisper API'nin dosya boyutu sınırlamaları vardır
- **Uzun Kayıtlar**: Saatlerce süren ses kayıtlarını işlemek zor olabilir
- **Otomatizasyon**: Manuel parçalama ve birleştirme işlemleri zaman alıcıdır
- **Düzenli Çıktı**: Parçalar halinde işlenmiş metinler düzenli bir formatta birleştirilir

## 🚀 Ne İçin Kullanılabilir?

### 📚 Eğitim
- Online ders kayıtlarını metne dönüştürme
- Seminer ve konferans kayıtlarını dokümante etme
- Öğrenci notları için ses kayıtlarını yazıya çevirme

### 💼 İş Dünyası
- Toplantı tutanaklarını otomatik oluşturma
- Müşteri görüşmelerini kayıt altına alma
- Beyin fırtınası oturumlarını belgeleme

### 🎬 İçerik Üretimi
- Podcast bölümlerini blog yazılarına dönüştürme
- Video içerikler için altyazı oluşturma
- Röportajları makale formatına çevirme

### 🔬 Araştırma
- Saha çalışması görüşmelerini transkribe etme
- Odak grup kayıtlarını analiz için hazırlama
- Sözel anket verilerini işleme

## 🛠️ Nasıl Çalışır?

Proje iki ana bileşenden oluşur:

### 1. Ses Bölücü (`divide-audio.py`)
- Uzun ses dosyasını 8 dakikalık parçalara böler
- FFmpeg kullanarak yüksek kaliteli bölme işlemi yapar
- Parçaları sıralı olarak numaralandırır

### 2. Transkripsiyon İşleyici (`run.py`)
- Bölünmüş ses dosyalarını sırayla işler
- OpenAI Whisper API ile metne dönüştürür
- Tüm parçaları tek bir metin dosyasında birleştirir
- İlerleme durumunu gerçek zamanlı gösterir

## 📋 Sistem Gereksinimleri

- Python 3.10 veya üzeri
- FFmpeg (ses işleme için)
- OpenAI ve/veya Claude API anahtarı (yalnızca yerel motor kullanılacaksa gerekmez)
- Yeterli disk alanı (ses dosyası boyutunun ~2 katı)

## 💻 Kurulum

### 1. Projeyi İndirin
```bash
git clone https://github.com/gokhunyayla/audio-to-text.git
cd audio-to-text
```

### 2. Bağımlılıkları Yükleyin
```bash
pip install -r requirements.txt
```

### 3. FFmpeg Kurulumu

**macOS:**
```bash
brew install ffmpeg
```

**Ubuntu/Debian:**
```bash
sudo apt update && sudo apt install ffmpeg
```

**Windows:**
[FFmpeg resmi sitesinden](https://ffmpeg.org/download.html) indirip PATH'e ekleyin.

### 4. API Anahtarı Ayarlama

`.env-example` dosyasını `.env` olarak kopyalayın:
```bash
cp .env-example .env
```

`.env` dosyasını açıp OpenAI API anahtarınızı ekleyin:
```
OPENAI_API_KEY=sk-xxxxxxxxxxxxxxxxxxxxxxxx
```

## 🍎 Masaüstü Uygulaması (önerilen)

Audio to Text, kendi penceresinde açılan bir Mac uygulamasıdır (tarayıcı kullanmaz).

### Kurulum

```bash
./macos/build_app.sh
```

İlk çalıştırmada proje içinde ayrı bir Python ortamı (`.venv`) kurulur, ardından `/Applications/Audio to Text.app` oluşturulur.
Launchpad, Spotlight ya da Dock'tan açabilirsiniz. Kurmadan denemek için: `.venv/bin/python desktop.py`

### Çeviri motorları ve Claude

| Seçenek | Ne yapar | Gereken |
|---|---|---|
| **OpenAI** motoru | Sesi OpenAI Whisper ile bulutta yazıya döker (dakikası ≈ $0.006) | OpenAI API anahtarı |
| **Bu Mac'te** motoru | Sesi bilgisayarınızda Whisper ile yazıya döker; ücretsiz, internet gerekmez (ilk seferde ~1,6 GB model iner) | Apple Silicon Mac |
| **Claude ile düzelt** | Transkriptin noktalama, yazım ve dolgu sözcüklerini düzeltir | Claude API anahtarı |
| **Claude ile özet çıkar** | Özet, ana noktalar ve yapılacaklar listesi çıkarır | Claude API anahtarı |

> Claude API ses dosyası kabul etmez; bu yüzden sesi yazıya dökmek için OpenAI ya da yerel motor kullanılır, Claude ise çıkan metni işler.
> Yalnızca Claude anahtarınız varsa "Bu Mac'te" motoru + Claude seçenekleriyle uygulama tamamen çalışır.

### Kullanım

1. **Seç…** ile ses dosyasını seçin (ya da pencereye sürükleyin).
2. Ses dilini, çeviri motorunu ve Claude seçeneklerini belirleyin (seçimleriniz hatırlanır).
3. **Başlat**'a basın. Daha önceki sonuçlar varsa **korunsun mu, silinsin mi** diye sorulur.
4. **Sonuçlar** bölümünde her çalıştırma ayrı görünür: Özet / Düzenlenmiş metin / Transkript'e tıklayıp okuyabilir, kopyalayabilir, **Kaydet…** ile istediğiniz yere kaydedebilirsiniz. Tek bir sonucu çöp kutusu simgesiyle silebilirsiniz.

### API anahtarları

- Sağ üstteki **⚙︎ Ayarlar**'dan eklenir. Bir kez girilir, tekrar sorulmaz.
- Aynı yerden **Değiştir** ya da **Kaldır** ile güncellenebilir. Anahtar geçersizse uygulama bunu Ayarlar'da işaretler.
- Anahtarlar yalnızca bu Mac'teki `.env` dosyasında saklanır (yalnızca sizin okuyabileceğiniz izinle).

### Notlar
- Tüm dosyalar `workspace/` klasöründedir; her çalıştırma `workspace/sonuclar/<tarih>_<dosya-adı>/` altına kaydedilir.
- Uygulama bu klasördeki kodu çalıştırır; projeyi taşırsanız `./macos/build_app.sh`'yi yeniden çalıştırın.
- Açılmazsa: `~/Library/Logs/AudioToText.log`
- Tarayıcıda kullanmak isterseniz: `.venv/bin/python app.py` (`http://127.0.0.1:5050`).

## 📖 Kullanım Kılavuzu (komut satırı)

### Adım 1: Ses Dosyasını Hazırlama

Ana dizine ses dosyanızı `full-audio.m4a` adıyla koyun.

### Adım 2: Ses Dosyasını Bölme

```bash
python divide-audio.py
```

Bu komut:
- ✂️ Ses dosyasını 8 dakikalık parçalara böler
- 📁 `divided/` klasörüne kaydeder
- 🔢 `output_001.m4a`, `output_002.m4a` şeklinde numaralandırır
- 📊 İşlem ilerlemesini gösterir

### Adım 3: Metne Dönüştürme

```bash
python run.py
```

Bu komut:
- 🔍 `divided/` klasöründeki tüm ses dosyalarını bulur
- 🎯 Her birini Whisper API ile işler
- 📝 Metinleri `transcription.txt` dosyasına yazar
- ✅ Tamamlandığında bildirim verir

## ⚙️ Özelleştirme Seçenekleri

### Parça Süresini Değiştirme

`divide-audio.py` dosyasında:
```python
segment_duration = 10 * 60  # 10 dakika
```

### Farklı Ses Formatları

`divide-audio.py` dosyasında:
```python
input_file = "full-audio.mp3"  # MP3 formatı
# veya
input_file = "full-audio.wav"  # WAV formatı
```

### Dil Değiştirme

`run.py` dosyasında:
```python
language="en"  # İngilizce
language="de"  # Almanca
language="fr"  # Fransızca
```

### Çıktı Formatı

Varsayılan olarak her parça başlıkla ayrılır:
```
--- Bölüm 1: output_001.m4a ---
[Transkripsiyon metni]

--- Bölüm 2: output_002.m4a ---
[Transkripsiyon metni]
```

## 🎯 Performans İpuçları

1. **Ses Kalitesi**: Yüksek kaliteli ses dosyaları daha iyi sonuç verir
2. **Gürültü Azaltma**: Arka plan gürültüsünü minimize edin
3. **Dosya Formatı**: M4A veya MP3 formatları önerilir
4. **İnternet Hızı**: Hızlı internet bağlantısı işlem süresini kısaltır

## 🚨 Sorun Giderme

### "API key not found" hatası
→ `.env` dosyasını kontrol edin ve API anahtarının doğru olduğundan emin olun

### "FFmpeg not found" hatası
→ FFmpeg'in kurulu olduğunu ve PATH'de bulunduğunu kontrol edin

### Transkripsiyon hataları
→ Ses kalitesini kontrol edin, dil ayarının doğru olduğundan emin olun

## 📊 Örnek Çıktı

```
--- Bölüm 1: output_001.m4a ---
Merhaba, bugün yapay zeka ve makine öğrenmesi konusunda konuşacağız...

--- Bölüm 2: output_002.m4a ---
...devam edersek, derin öğrenme modellerinin nasıl çalıştığını...
```

## 🔒 Güvenlik Notları

- API anahtarınızı asla paylaşmayın
- `.env` dosyasını `.gitignore`'a ekleyin
- Hassas içerikli ses dosyalarını güvenli tutun
- Transkripsiyon sonuçlarını uygun şekilde saklayın

## 🤝 Katkıda Bulunma

1. Fork yapın
2. Yeni bir branch oluşturun (`git checkout -b feature/amazing-feature`)
3. Değişikliklerinizi commit edin (`git commit -m 'Add amazing feature'`)
4. Branch'inizi push edin (`git push origin feature/amazing-feature`)
5. Pull Request açın

## 📄 Lisans

Bu proje MIT lisansı altında lisanslanmıştır.

## 📞 İletişim

Sorularınız veya önerileriniz için issue açabilirsiniz.

---

⭐ Bu projeyi yararlı bulduysanız, yıldız vermeyi unutmayın!