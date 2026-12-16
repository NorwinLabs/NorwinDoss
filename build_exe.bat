@echo off
rem Builds dist\NorwinDoss\NorwinDoss.exe  (run from this folder, Python 3.10-3.12 on Windows)
python -m pip install --upgrade pip pyinstaller || exit /b 1
python -m pip install -e ".[llama,voice,eyes]" --only-binary=:all: --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu || exit /b 1
python -m PyInstaller --noconfirm --windowed --name NorwinDoss --paths . --hidden-import norwindoss.launcher --hidden-import norwindoss.cli --hidden-import norwindoss.updater --hidden-import norwindoss.overlay --hidden-import norwindoss.eyetrack --hidden-import norwindoss.models --hidden-import norwindoss.monitors --hidden-import norwindoss.selftest ^
  --collect-all llama_cpp --collect-all vosk --collect-all sounddevice --collect-all piper --collect-all piper_tts --collect-all mediapipe ^
  norwindoss_app.py || exit /b 1
if not exist dist\NorwinDoss\models mkdir dist\NorwinDoss\models
echo.
echo Done: dist\NorwinDoss\NorwinDoss.exe  (copy your .gguf model into dist\NorwinDoss\models)
