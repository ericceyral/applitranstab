#!/usr/bin/env bash
# ── Installation de GuitarTab Pro ────────────────────────────────────────────
set -e

echo "==> Création d'un environnement virtuel Python..."
python3 -m venv .venv
source .venv/bin/activate

echo "==> Mise à jour de pip..."
pip install --upgrade pip

echo "==> Installation des dépendances Python..."
pip install -r requirements.txt

echo ""
echo "==> Vérification de ffmpeg (nécessaire pour MP3/MP4)..."
if command -v ffmpeg &>/dev/null; then
    echo "    ffmpeg trouvé : $(ffmpeg -version 2>&1 | head -1)"
else
    echo "    ATTENTION : ffmpeg non trouvé."
    echo "    Pour MP3/MP4, installez-le :"
    echo "      macOS  : brew install ffmpeg"
    echo "      Ubuntu : sudo apt install ffmpeg"
    echo "      Windows: https://ffmpeg.org/download.html"
fi

echo ""
echo "==> Installation terminée !"
echo "    Pour lancer l'application :"
echo "      source .venv/bin/activate && python guitar_tab.py"
