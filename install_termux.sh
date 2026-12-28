#!/data/data/com.termux/files/usr/bin/bash
set -e
echo "=========================================="
echo "  ZX OM FF - Esports Tournament Platform"
echo "  CREATED BY ZX OM FF"
echo "=========================================="
pkg update -y
pkg install python -y
pip install --upgrade pip
pip install -r requirements.txt
if [ ! -f .env ]; then
  cp .env.example .env
  echo "[+] Created .env from .env.example (edit secrets before going live)"
fi
echo "[+] Running tests..."
pytest -q || true
echo "[+] Starting ZX OM FF on http://127.0.0.1:5000"
python app.py
