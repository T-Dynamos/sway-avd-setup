# sway-avd-setup

Self-contained Android Emulator (AVD) setup and launcher scripts for **Sway (Wayland)** on Arch Linux / EndeavourOS.

Keeps all Android SDK, AVD disk images, `.android` config/keys, and temp logs inside `/run/media/tdynamos/Primary/Android/` (without cluttering `~/` or `~/.android/`), and fixes Sway fractional-scaling blurriness using **`xwayland-satellite`** plus a Sway window-alignment watcher.

## Features

- **Self-contained paths:** Sets `ANDROID_HOME`, `ANDROID_SDK_ROOT`, `ANDROID_USER_HOME`, `ANDROID_AVD_HOME`, and `TMPDIR`.
- **Sharp fractional scaling on Sway:** Auto-launches `xwayland-satellite` on a free X11 display (`:1`, `:2`, …) and applies your active Sway output scale (`QT_SCALE_FACTOR`) so the emulator renders crisply without XWayland upscaling blur.
- **Sway toolbar sync & auto-float:** `watch_sway_windows.py` floats the main emulator window on launch and keeps the `Emulator` side toolbar on the same workspace and aligned beside it (even across floating mouse-drags).
- **Clean `Ctrl+C` shutdown:** Stops the emulator via `adb -e emu kill` and cleans up the entire process group (`emulator`, `qemu-system-x86_64`, `watch_sway_windows.py`, and `xwayland-satellite`).
- **Performance & Play Store:** Latest Play Store `x86_64` system image with KVM hardware virtualization, host GPU acceleration (`-gpu host`), `libndk_translation` for ARM64 APKs, 16 CPU cores, 8 GB RAM, and `-use-keycode-forwarding`.

## Required Arch Linux Packages

Install all required system packages with `pacman`:

```bash
sudo pacman -S --needed jdk17-openjdk android-tools curl unzip mesa vulkan-radeon libpulse nss xwayland-satellite python sway
```

*(Swap `vulkan-radeon` for your GPU's Vulkan driver if not on AMD, e.g., `vulkan-intel` or `nvidia-utils`.)*

### Prerequisites

- Hardware virtualization enabled (`AMD-V` / `Intel VT-x`) with `/dev/kvm` readable/writable by your user.
- Storage path `/run/media/tdynamos/Primary/Android` mounted (if using a different path, update `BASE_DIR` in the scripts).

## Scripts

| File | Purpose |
| --- | --- |
| `setup-avd.sh` | Installs missing Arch packages, downloads Android Command-line Tools, installs `platform-tools`, `emulator`, latest `platforms/android-*` & `google_apis_playstore/x86_64` image, creates the `Android` AVD (`medium_phone`, no bezel), and writes `env.sh`. |
| `start_android.py` | Main launcher: starts `xwayland-satellite`, `watch_sway_windows.py`, and the emulator (`-gpu host -no-snapshot -use-keycode-forwarding`), streams `[emu]` boot logs, and cleanly kills all processes on `Ctrl+C`. |
| `start-android.sh` | Thin wrapper that executes `start_android.py`. |
| `watch_sway_windows.py` | Subscribes to Sway window events (`swaymsg -t subscribe`) to float the main window on launch and keep the `Emulator` toolbar on the same workspace and aligned. |
| `env.sh` | Exports `ANDROID_*` environment variables and `PATH` for manual `adb` / `sdkmanager` / `avdmanager` use. |

## Usage

### 1. First-time setup

```bash
/run/media/tdynamos/Primary/Android/setup-avd.sh
```

### 2. Launch the emulator

```bash
# Windowed with xwayland-satellite + Sway window watcher (default)
/run/media/tdynamos/Primary/Android/start_android.py

# Headless (ADB only, no GUI window)
/run/media/tdynamos/Primary/Android/start_android.py --headless

# Without xwayland-satellite
/run/media/tdynamos/Primary/Android/start_android.py --no-satellite
```

Press **`Ctrl+C`** in the launcher terminal to shut down the emulator cleanly.

### 3. ADB & Orientation Tips

```bash
source /run/media/tdynamos/Primary/Android/env.sh
adb devices
adb install path/to/app.apk
```

- **Rotate window (Portrait ↔ Landscape):** Press **`Ctrl+F11`** or **`Ctrl+F12`** (or use the Rotate buttons on the `Emulator` toolbar).
