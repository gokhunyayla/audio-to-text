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

- Python 3.8 veya üzeri
- FFmpeg (ses işleme için)
- OpenAI API anahtarı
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

## 🖥️ Arayüz ile Kullanım (önerilen)

Komut satırıyla uğraşmadan her şeyi tarayıcıdan yönetebilirsiniz:

```bash
python app.py
```

Tarayıcıda `http://127.0.0.1:5050` otomatik açılır. Ardından:

1. **Ses dosyası seç…** butonuyla dosyanızı seçin (ya da sürükleyip bırakın). Süre ve tahmini maliyet gösterilir.
2. **Ses dilini** seçin (Türkçe, English, Deutsch… ya da *Otomatik algıla*) ve isterseniz parça süresini değiştirin.
3. **Başlat**'a basın. İlerleme çubuğu bölme ve metne çevirme aşamalarını gösterir; **Durdur** ile yarıda kesebilirsiniz.
4. **Çıktılar** bölümünde transkripti sayfada **görüntüleyip kopyalayabilir**, dosyaları **indirebilir**, parçaları **dinleyebilir** ya da **Finder'da** açabilirsiniz.
5. **Temizle ve baştan başla** seçili dosyayı, parçaları ve transkripti silip arayüzü sıfırlar.

API anahtarı `.env` dosyasında yoksa arayüz sizden ister ve yalnızca bu bilgisayardaki `.env` dosyasına kaydeder.
Tüm dosyalar proje içindeki `workspace/` klasöründe tutulur (`girdi/`, `parcalar/` ve `<dosya-adı>-transkript.txt`).

## 🍎 Mac Uygulaması

Arayüzü Dock'tan ya da Launchpad'den tıklayarak açmak için uygulamayı bir kez kurun:

```bash
./macos/build_app.sh
```

Bu komut `/Applications/Audio to Text.app` uygulamasını oluşturur. Uygulamayı açtığınızda:

- Arka planda `app.py` başlar ve arayüz varsayılan tarayıcınızda açılır.
- Dock simgesi açık kaldıkça uygulama çalışır; Dock simgesine tekrar tıklamak arayüzü yeniden açar.
- Uygulamadan çıkınca (**⌘Q** ya da Dock'ta sağ tık → Çık) arka plandaki sunucu da kapanır.

Notlar:
- Uygulama bu klasördeki kodu çalıştırır; projeyi taşırsanız betiği yeniden çalıştırın.
- Kurulum sırasında kullanılan Python sabitlenir. Farklı bir Python için: `PYTHON=/yol/python3 ./macos/build_app.sh`
- Başka bir klasöre kurmak için: `DEST=~/Applications ./macos/build_app.sh`
- Açılmazsa günlük dosyasına bakın: `~/Library/Logs/AudioToText.log`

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