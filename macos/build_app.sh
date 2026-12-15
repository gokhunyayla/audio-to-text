#!/bin/bash
# "Audio to Text.app" masaüstü uygulamasını oluşturup /Applications altına kurar.
#
# Kullanım:   ./macos/build_app.sh
# Seçenekler: PYTHON=/yol/python3  DEST=~/Applications  ./macos/build_app.sh
#
# Uygulama kendi penceresinde açılır (tarayıcı kullanmaz). Pencere kapanınca ya da ⌘Q ile tamamen kapanır.
set -euo pipefail

APP_NAME="Audio to Text"
EXEC_NAME="AudioToText"
BUNDLE_ID="com.gokhunyayla.audio-to-text"
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${DEST:-/Applications}"
LOG_FILE="$HOME/Library/Logs/AudioToText.log"
VERSION="$(git -C "$REPO_DIR" describe --tags --abbrev=0 2>/dev/null | sed 's/^v//' || true)"
VERSION="${VERSION:-1.0}"

# Python: projeye özel .venv ortamı (yoksa oluşturulur ve paketler kurulur)
if [ -z "${PYTHON:-}" ]; then
  if [ ! -x "$REPO_DIR/.venv/bin/python" ]; then
    BASE_PY="$(command -v pyenv >/dev/null && pyenv which python3 2>/dev/null || command -v python3)"
    echo "Python ortamı hazırlanıyor (.venv)…"
    "$BASE_PY" -m venv "$REPO_DIR/.venv"
    "$REPO_DIR/.venv/bin/pip" install -q -r "$REPO_DIR/requirements.txt"
  fi
  PYTHON="$REPO_DIR/.venv/bin/python"
fi
if ! "$PYTHON" -c "import flask, openai, anthropic, dotenv, webview, websockets" 2>/dev/null; then
  echo "Eksik Python paketleri kuruluyor…"
  "$PYTHON" -m pip install -q -r "$REPO_DIR/requirements.txt" || {
    echo "Hata: paketler kurulamadı. Elle deneyin: $PYTHON -m pip install -r requirements.txt" >&2; exit 1; }
fi

# ffmpeg'in bulunduğu klasörü PATH'e ekle (uygulamalar kabuk PATH'ini görmez)
FFMPEG_DIR="$(dirname "$(command -v ffmpeg || echo /opt/homebrew/bin/ffmpeg)")"
APP_PATH="$FFMPEG_DIR:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
APP="$WORK/$APP_NAME.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

# Başlatıcı: Python'u bu süreç yerine çalıştırır (exec), böylece Dock'ta tek simge görünür
cat > "$APP/Contents/MacOS/$EXEC_NAME" <<LAUNCHER
#!/bin/bash
export PATH="$APP_PATH"
export AUDIO_TO_TEXT_ICON="\$(cd "\$(dirname "\$0")/../Resources" && pwd)/AppIcon.icns"
export AUDIO_TO_TEXT_HELPER="\$(cd "\$(dirname "\$0")/../Resources" && pwd)/audiocap"
if [ ! -f "$REPO_DIR/desktop.py" ]; then
  osascript -e 'display alert "Audio to Text açılamadı" message "Proje klasörü bulunamadı: $REPO_DIR\n\nKlasörü taşıdıysanız macos/build_app.sh betiğini yeniden çalıştırın." as critical'
  exit 1
fi
cd "$REPO_DIR"
echo "--- \$(date) başlatılıyor" >> "$LOG_FILE"
exec "$PYTHON" desktop.py >> "$LOG_FILE" 2>&1
LAUNCHER
chmod +x "$APP/Contents/MacOS/$EXEC_NAME"

# Canlı mod için ses yakalayıcı (mikrofon + bilgisayar sesi)
echo "Ses yakalayıcı derleniyor…"
mkdir -p "$REPO_DIR/bin"
xcrun swiftc -O -swift-version 5 -suppress-warnings -o "$REPO_DIR/bin/audiocap" "$REPO_DIR/macos/audiocap.swift"
cp "$REPO_DIR/bin/audiocap" "$APP/Contents/Resources/audiocap"

# İkon
"$PYTHON" "$REPO_DIR/macos/make_icon.py" "$WORK/icon.png"
ICONSET="$WORK/AppIcon.iconset"
mkdir -p "$ICONSET"
for size in 16 32 128 256 512; do
  sips -z $size $size "$WORK/icon.png" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
  sips -z $((size * 2)) $((size * 2)) "$WORK/icon.png" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$APP_NAME</string>
  <key>CFBundleDisplayName</key><string>$APP_NAME</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleExecutable</key><string>$EXEC_NAME</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>Canlı modda sizin konuşmanızı anlık yazıya dökmek için mikrofon kullanılır.</string>
  <key>NSAudioCaptureUsageDescription</key><string>Canlı modda görüşmedeki karşı tarafın sesini yazıya dökmek için bilgisayarın ses çıkışı dinlenir.</string>
</dict>
</plist>
PLIST

# Yerel (ad-hoc) imza
codesign --force --deep --sign - "$APP" >/dev/null 2>&1

# Açıksa kapat, eskisini değiştir
# (Uygulama çalışırken süreç "python desktop.py" olarak görünür)
if pgrep -f "$DEST/$APP_NAME.app/Contents/MacOS/|python[0-9.]* desktop.py" >/dev/null; then
  osascript -e "tell application id \"$BUNDLE_ID\" to quit" >/dev/null 2>&1 || true
  for _ in 1 2 3 4 5; do pgrep -f "python[0-9.]* desktop.py" >/dev/null || break; sleep 1; done
fi
mkdir -p "$DEST"
rm -rf "$DEST/$APP_NAME.app"
cp -R "$APP" "$DEST/"
touch "$DEST/$APP_NAME.app"
# Finder/Dock ikon önbelleğini güncelle
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$DEST/$APP_NAME.app" >/dev/null 2>&1 || true

echo "Kuruldu: $DEST/$APP_NAME.app"
echo "Python:  $PYTHON"
echo "Günlük:  $LOG_FILE"
