@echo off
REM ── Installation de GuitarTab Pro (Windows) ───────────────────────────────

echo =^> Creation de l'environnement virtuel Python...
python -m venv .venv
call .venv\Scripts\activate.bat

echo =^> Mise a jour de pip...
pip install --upgrade pip

echo =^> Installation des dependances Python...
pip install -r requirements.txt

echo.
echo =^> ATTENTION : pour lire des fichiers MP3/MP4, installez ffmpeg :
echo     https://ffmpeg.org/download.html
echo     Puis ajoutez le dossier bin de ffmpeg au PATH systeme.

echo.
echo =^> Installation terminee !
echo     Pour lancer l'application :
echo       .venv\Scripts\activate.bat ^&^& python guitar_tab.py
pause
