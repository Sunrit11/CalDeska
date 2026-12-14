#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKETCH_DIR="$ROOT_DIR/arduino/caldeska_lcd"
VENV_DIR="$ROOT_DIR/.venv"
REQ_FILE="$ROOT_DIR/requirements.txt"
DEPS_MARKER="$VENV_DIR/.deps_installed"
CREDS_FILE="$ROOT_DIR/credentials.json"
ARDUINO_CLI="${ARDUINO_CLI:-$HOME/.local/bin/arduino-cli}"
FQBN="${FQBN:-arduino:avr:nano}"
PORT="${CALDESKA_PORT:-}"

DO_FLASH=1
INSTALL_SERVICE=0

for arg in "$@"; do
  case "$arg" in
    --no-flash) DO_FLASH=0 ;;
    --service) INSTALL_SERVICE=1 ;;
    --port=*) PORT="${arg#--port=}" ;;
    -h|--help)
      cat <<EOF
Usage: $(basename "$0") [OPTIONS]

All-in-one setup, flash, and runner for CalDeska.

Options:
  --no-flash      Skip compiling and flashing the Arduino sketch
  --service       Install and start a systemd --user background service
  --port=PATH     Specify serial port (default: auto-detect /dev/ttyUSB* or /dev/ttyACM*)
  -h, --help      Show this help message
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

detect_port() {
  local p
  for p in /dev/ttyUSB* /dev/ttyACM*; do
    if [[ -e "$p" ]]; then
      echo "$p"
      return 0
    fi
  done
  return 1
}

echo "==> [1/5] Checking arduino-cli..."
if ! command -v "$ARDUINO_CLI" >/dev/null 2>&1; then
  if command -v arduino-cli >/dev/null 2>&1; then
    ARDUINO_CLI="$(command -v arduino-cli)"
  else
    echo "Installing arduino-cli to $HOME/.local/bin..."
    mkdir -p "$HOME/.local/bin"
    curl -fsSL https://raw.githubusercontent.com/arduino/arduino-cli/master/install.sh | BINDIR="$HOME/.local/bin" sh
    ARDUINO_CLI="$HOME/.local/bin/arduino-cli"
  fi
fi

if ! "$ARDUINO_CLI" core list | grep -q "^arduino:avr"; then
  echo "Installing arduino:avr core..."
  "$ARDUINO_CLI" core update-index
  "$ARDUINO_CLI" core install arduino:avr
fi

if ! "$ARDUINO_CLI" lib list | grep -q "^LiquidCrystal"; then
  echo "Installing LiquidCrystal library..."
  "$ARDUINO_CLI" lib install LiquidCrystal
fi

echo "==> [2/5] Stopping any running caldeska.py instance..."
pkill -f "$ROOT_DIR/caldeska.py" 2>/dev/null || true
if systemctl --user is-active --quiet caldeska.service 2>/dev/null; then
  systemctl --user stop caldeska.service
fi
sleep 0.5

if [[ -z "$PORT" ]]; then
  PORT="$(detect_port || true)"
fi

if [[ "$DO_FLASH" -eq 1 ]]; then
  echo "==> [3/5] Compiling and flashing Arduino sketch..."
  if [[ -z "$PORT" ]]; then
    echo "Error: No Arduino serial port found (/dev/ttyUSB* or /dev/ttyACM*)." >&2
    echo "Plug in the Arduino or pass --no-flash / --port=/dev/ttyUSB0." >&2
    exit 1
  fi
  "$ARDUINO_CLI" compile --fqbn "$FQBN" "$SKETCH_DIR"
  "$ARDUINO_CLI" upload -p "$PORT" --fqbn "$FQBN" "$SKETCH_DIR"
else
  echo "==> [3/5] Skipping Arduino flash (--no-flash)."
fi

echo "==> [4/5] Checking Python virtual environment..."
if [[ ! -d "$VENV_DIR" ]]; then
  python3 -m venv "$VENV_DIR"
fi

if [[ ! -f "$DEPS_MARKER" || "$REQ_FILE" -nt "$DEPS_MARKER" ]]; then
  "$VENV_DIR/bin/pip" install -q -r "$REQ_FILE"
  touch "$DEPS_MARKER"
fi

if [[ ! -f "$CREDS_FILE" ]]; then
  echo "Error: Missing $CREDS_FILE" >&2
  echo "Download your OAuth Desktop JSON from Google Cloud Console and save it as $CREDS_FILE." >&2
  exit 1
fi

echo "==> [5/5] Starting CalDeska..."
if [[ "$INSTALL_SERVICE" -eq 1 ]]; then
  SERVICE_DIR="$HOME/.config/systemd/user"
  SERVICE_FILE="$SERVICE_DIR/caldeska.service"
  mkdir -p "$SERVICE_DIR"

  cat > "$SERVICE_FILE" <<EOF
[Unit]
Description=CalDeska Google Calendar to Arduino LCD Sync
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$ROOT_DIR
ExecStart=$VENV_DIR/bin/python3 -u $ROOT_DIR/caldeska.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF

  systemctl --user daemon-reload
  systemctl --user enable --now caldeska.service
  systemctl --user restart caldeska.service
  echo "caldeska.service enabled and running!"
  echo "Check logs with: journalctl --user -u caldeska.service -f"
else
  PORT_ARGS=()
  if [[ -n "$PORT" ]]; then
    PORT_ARGS+=(--port "$PORT")
  fi
  exec "$VENV_DIR/bin/python3" -u "$ROOT_DIR/caldeska.py" "${PORT_ARGS[@]}"
fi
