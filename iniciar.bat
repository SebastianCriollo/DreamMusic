@echo off
cd /d "%~dp0"
echo Comprobando dependencias...
python -m pip install -q -r requirements.txt
echo Actualizando yt-dlp (YouTube cambia seguido y las versiones viejas dejan de funcionar)...
python -m pip install -q -U "yt-dlp[default]"
if errorlevel 1 echo No se pudo actualizar yt-dlp (sin internet?). Se usara la version instalada.
start "" http://127.0.0.1:5000
python app.py
pause
