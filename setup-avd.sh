#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Self-contained Android AVD Setup Script (Arch / EndeavourOS)
# All SDK, AVD, config, and temp files are kept inside:
#   /run/media/tdynamos/Primary/Android
# ==============================================================================

BASE_DIR="/run/media/tdynamos/Primary/Android"
AVD_NAME="Android"

export ANDROID_HOME="$BASE_DIR/sdk"
export ANDROID_SDK_ROOT="$ANDROID_HOME"
export ANDROID_USER_HOME="$BASE_DIR/.android"
export ANDROID_AVD_HOME="$BASE_DIR/avd"
export TMPDIR="$BASE_DIR/tmp"
export PATH="$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/emulator:$ANDROID_HOME/platform-tools:$PATH"

log() {
  printf '\n\033[1;34m==>\033[0m %s\n' "$1"
}

die() {
  printf '\n\033[1;31mERROR:\033[0m %s\n' "$1" >&2
  exit 1
}

# 1. Verify mount & KVM
[[ -d "$BASE_DIR" ]] || die "Directory $BASE_DIR does not exist. Is the Primary drive mounted?"
[[ -r /dev/kvm && -w /dev/kvm ]] || die "/dev/kvm is not accessible. Ensure AMD-V/VT-x is enabled in BIOS and your user has kvm permissions."

# 2. Check / install required Arch Linux packages
REQUIRED_PKGS=(jdk17-openjdk android-tools curl unzip mesa vulkan-radeon libpulse nss xwayland-satellite)
MISSING_PKGS=()
for pkg in "${REQUIRED_PKGS[@]}"; do
  if ! pacman -Qi "$pkg" &>/dev/null; then
    MISSING_PKGS+=("$pkg")
  fi
done

if (( ${#MISSING_PKGS[@]} > 0 )); then
  log "Installing missing Arch Linux packages: ${MISSING_PKGS[*]}"
  sudo pacman -S --needed --noconfirm "${MISSING_PKGS[@]}"
else
  log "All required Arch Linux packages are already installed."
fi

# 3. Create directory structure inside $BASE_DIR
mkdir -p "$ANDROID_HOME/cmdline-tools" "$ANDROID_USER_HOME" "$ANDROID_AVD_HOME" "$TMPDIR"

# 4. Download & install Android Command-line Tools if missing
SDKMANAGER="$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager"
if [[ ! -x "$SDKMANAGER" ]]; then
  log "Fetching latest Android Command-line Tools URL..."
  ZIP_NAME="$(curl -fsSL https://dl.google.com/android/repository/repository2-1.xml \
    | grep -oE 'commandlinetools-linux-[0-9]+_latest\.zip' \
    | head -n 1 || true)"
  ZIP_NAME="${ZIP_NAME:-commandlinetools-linux-17093898_latest.zip}"
  ZIP_URL="https://dl.google.com/android/repository/${ZIP_NAME}"
  ZIP_PATH="$TMPDIR/${ZIP_NAME}"

  log "Downloading $ZIP_URL..."
  curl -fL --progress-bar "$ZIP_URL" -o "$ZIP_PATH"

  log "Extracting Command-line Tools to $ANDROID_HOME/cmdline-tools/latest..."
  rm -rf "$ANDROID_HOME/cmdline-tools/cmdline-tools" "$ANDROID_HOME/cmdline-tools/latest"
  unzip -q "$ZIP_PATH" -d "$ANDROID_HOME/cmdline-tools"
  mv "$ANDROID_HOME/cmdline-tools/cmdline-tools" "$ANDROID_HOME/cmdline-tools/latest"
  rm -f "$ZIP_PATH"
else
  log "Command-line Tools already installed."
fi

# 5. Accept SDK licenses
log "Accepting Android SDK licenses..."
{ yes || true; } | "$SDKMANAGER" --licenses >/dev/null

# 6. Resolve latest stable numeric API level with Play Store + x86_64 image
log "Checking latest stable Android Play Store (x86_64) system image..."
SYS_IMG="$("$SDKMANAGER" --list 2>&1 \
  | grep -oE 'system-images[;/]android-[0-9]+[;/]google_apis_playstore[;/]x86_64' \
  | sort -Vu \
  | tail -n 1 || true)"

[[ -n "$SYS_IMG" ]] || die "Could not find a google_apis_playstore x86_64 system image via sdkmanager."

SEP="/"
[[ "$SYS_IMG" == *";"* ]] && SEP=";"
API_LEVEL="$(printf '%s' "$SYS_IMG" | sed -E 's|system-images[;/]android-([0-9]+)[;/].*|\1|')"
PLATFORM_PKG="platforms${SEP}android-${API_LEVEL}"

log "Installing platform-tools, emulator, $PLATFORM_PKG, and $SYS_IMG..."
"$SDKMANAGER" "platform-tools" "emulator" "$PLATFORM_PKG" "$SYS_IMG"

# 7. Create AVD named "Android" if it does not already exist
AVDMANAGER="$ANDROID_HOME/cmdline-tools/latest/bin/avdmanager"
if [[ -d "$ANDROID_AVD_HOME/${AVD_NAME}.avd" ]]; then
  log "AVD '$AVD_NAME' already exists at $ANDROID_AVD_HOME/${AVD_NAME}.avd"
else
  DEVICE_PROFILE="$("$AVDMANAGER" list device -c | grep -E '^pixel_[0-9]+$' | sort -V | tail -n 1 || true)"
  DEVICE_PROFILE="${DEVICE_PROFILE:-pixel}"
  AVD_SYS_IMG="${SYS_IMG//\//;}"
  log "Creating AVD '$AVD_NAME' (device: $DEVICE_PROFILE, image: $AVD_SYS_IMG)..."
  echo "no" | "$AVDMANAGER" create avd \
    -n "$AVD_NAME" \
    -k "$AVD_SYS_IMG" \
    -d "$DEVICE_PROFILE" \
    --force
fi

# 8. Ensure GPU acceleration and keyboard support in AVD config.ini
CONFIG_INI="$ANDROID_AVD_HOME/${AVD_NAME}.avd/config.ini"
if [[ -f "$CONFIG_INI" ]]; then
  log "Configuring GPU acceleration and RAM in $CONFIG_INI..."
  set_kv() {
    local key="$1" val="$2"
    if grep -qE "^${key}=" "$CONFIG_INI"; then
      sed -i "s|^${key}=.*|${key}=${val}|" "$CONFIG_INI"
    else
      printf '%s=%s\n' "$key" "$val" >> "$CONFIG_INI"
    fi
  }
  set_kv "hw.gpu.enabled" "yes"
  set_kv "hw.gpu.mode" "host"
  set_kv "hw.keyboard" "yes"
  set_kv "hw.cpu.ncore" "16"
  set_kv "hw.ramSize" "8192"
  set_kv "showDeviceFrame" "yes"
fi

# 9. Write env.sh and start-android.sh helper scripts
cat > "$BASE_DIR/env.sh" <<'EOF'
# Source this file to use adb / emulator / sdkmanager with all paths in /run/media/tdynamos/Primary/Android
export ANDROID_HOME="/run/media/tdynamos/Primary/Android/sdk"
export ANDROID_SDK_ROOT="$ANDROID_HOME"
export ANDROID_USER_HOME="/run/media/tdynamos/Primary/Android/.android"
export ANDROID_AVD_HOME="/run/media/tdynamos/Primary/Android/avd"
export TMPDIR="/run/media/tdynamos/Primary/Android/tmp"
export PATH="$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/emulator:$ANDROID_HOME/platform-tools:$PATH"
EOF

cat > "$BASE_DIR/start-android.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
exec /run/media/tdynamos/Primary/Android/start_android.py "$@"
EOF
chmod +x "$BASE_DIR/start-android.sh"

log "Setup complete!"
cat <<EOF

Next steps:
  1. Launch the emulator with GPU acceleration:
       $BASE_DIR/start-android.sh

  2. In another terminal, load the environment and test with ADB:
       source $BASE_DIR/env.sh
       adb devices
       adb install path/to/your-app.apk
EOF
