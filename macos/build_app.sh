#!/bin/bash
# "Audio to Text.app" uygulamasını oluşturup /Applications altına kurar.
#
# Kullanım:   ./macos/build_app.sh
# Seçenekler: PYTHON=/yol/python3  DEST=~/Applications  ./macos/build_app.sh
#
# Uygulama açılınca arka planda app.py'yi başlatır ve arayüzü tarayıcıda açar.
# Dock'taki simge açık kaldıkça sunucu çalışır; uygulamadan çıkınca (⌘Q) sunucu da kapanır.
set -euo pipefail

APP_NAME="Audio to Text"
BUNDLE_ID="com.gokhunyayla.audio-to-text"
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${DEST:-/Applications}"
LOG_FILE="$HOME/Library/Logs/AudioToText.log"
VERSION="$(git -C "$REPO_DIR" describe --tags --abbrev=0 2>/dev/null | sed 's/^v//' || true)"
VERSION="${VERSION:-1.0}"

# Python: pyenv shim'i yerine gerçek yolu kullan (uygulama pyenv ortamını yüklemez)
PYTHON="${PYTHON:-$(command -v pyenv >/dev/null && pyenv which python3 2>/dev/null || command -v python3)}"
if ! "$PYTHON" -c "import flask, openai, dotenv" 2>/dev/null; then
  echo "Hata: $PYTHON içinde gerekli paketler yok. Önce: $PYTHON -m pip install -r requirements.txt" >&2
  exit 1
fi

# ffmpeg'in bulunduğu klasörü PATH'e ekle (uygulamalar kabuk PATH'ini görmez)
FFMPEG_DIR="$(dirname "$(command -v ffmpeg || echo /opt/homebrew/bin/ffmpeg)")"
APP_PATH="$FFMPEG_DIR:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

cat > "$WORK/launcher.applescript" <<APPLESCRIPT
property repoDir : "$REPO_DIR"
property pythonBin : "$PYTHON"
property appURL : "http://127.0.0.1:5050"
property logFile : "$LOG_FILE"
property pathEnv : "$APP_PATH"
global serverPID

on run
	set serverPID to ""
	if not serverIsUp() then
		-- Yalnızca python süreci arka plana atılır ve tüm çıktıları dosyaya yönlenir;
		-- böylece komut hemen döner ve \$! doğrudan python'un PID'i olur.
		set serverPID to do shell script "cd " & quoted form of repoDir & "; export PATH=" & quoted form of pathEnv & " NO_BROWSER=1 PYTHONUNBUFFERED=1; " & quoted form of pythonBin & " app.py >> " & quoted form of logFile & " 2>&1 < /dev/null & echo \$!"
		repeat 80 times
			if serverIsUp() then exit repeat
			delay 0.25
		end repeat
		if not serverIsUp() then
			display dialog "Audio to Text başlatılamadı. Ayrıntılar için günlük dosyasına bakın:" & return & return & logFile buttons {"Tamam"} default button 1 with icon stop
			quit
			return
		end if
	end if
	open location appURL
end run

on reopen
	open location appURL
end reopen

on idle
	-- Sunucu kendiliğinden kapanırsa uygulama da kapansın
	if serverPID is not "" then
		try
			do shell script "kill -0 " & serverPID
		on error
			set serverPID to ""
			quit
		end try
	end if
	return 5
end idle

on quit
	if serverPID is not "" then
		try
			do shell script "kill " & serverPID
		end try
	end if
	continue quit
end quit

on serverIsUp()
	try
		do shell script "curl -sf -o /dev/null --max-time 1 " & appURL & "/api/state"
		return true
	on error
		return false
	end try
end serverIsUp
APPLESCRIPT

APP="$WORK/$APP_NAME.app"
osacompile -s -o "$APP" "$WORK/launcher.applescript"

# İkon
"$PYTHON" "$REPO_DIR/macos/make_icon.py" "$WORK/icon.png"
ICONSET="$WORK/AppIcon.iconset"
mkdir -p "$ICONSET"
for size in 16 32 128 256 512; do
  sips -z $size $size "$WORK/icon.png" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
  sips -z $((size * 2)) $((size * 2)) "$WORK/icon.png" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/applet.icns"
rm -f "$APP/Contents/Resources/Assets.car"   # yeni macOS'ta varsayılan ikonu bastırır

# Uygulama bilgileri
PLIST="$APP/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier $BUNDLE_ID" "$PLIST" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleIdentifier string $BUNDLE_ID" "$PLIST"
/usr/libexec/PlistBuddy -c "Set :CFBundleName $APP_NAME" "$PLIST"
/usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $VERSION" "$PLIST" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VERSION" "$PLIST"
/usr/libexec/PlistBuddy -c "Delete :CFBundleIconName" "$PLIST" 2>/dev/null || true

# Değişikliklerden sonra yerel (ad-hoc) imzayı yenile
codesign --force --deep --sign - "$APP" >/dev/null 2>&1

# Açıksa kapat, eskisini değiştir
if pgrep -f "$DEST/$APP_NAME.app/Contents/MacOS/" >/dev/null; then
  osascript -e "tell application id \"$BUNDLE_ID\" to quit" >/dev/null 2>&1 || true
  sleep 1
fi
mkdir -p "$DEST"
rm -rf "$DEST/$APP_NAME.app"
cp -R "$APP" "$DEST/"
touch "$DEST/$APP_NAME.app"

echo "Kuruldu: $DEST/$APP_NAME.app"
echo "Python:  $PYTHON"
echo "Günlük:  $LOG_FILE"
