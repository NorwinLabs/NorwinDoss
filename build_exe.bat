@echo off
rem Builds dist\NorwinDoss\NorwinDoss.exe  (run from this folder, Python 3.10-3.12 on Windows)
python -m pip install --upgrade pip pyinstaller || exit /b 1
rem Compile llama.cpp for the AVX2 baseline (any x86-64 PC from ~2013 on). The prebuilt
rem wheels target the build machine's CPU and crash with "illegal instruction" on CPUs
rem without AVX-512, such as AMD Ryzen 5000 laptops. Needs the MSVC C++ build tools.
set CMAKE_ARGS=-DGGML_NATIVE=OFF -DGGML_AVX=ON -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON -DGGML_AVX512=OFF -DLLAMA_CURL=OFF
set FORCE_CMAKE=1
python -m pip install --no-binary llama-cpp-python "llama-cpp-python==0.3.38" || exit /b 1
set CMAKE_ARGS=
python -m pip install -e ".[voice,eyes,ui]" --only-binary=:all: || exit /b 1
python -m PyInstaller --noconfirm --windowed --name NorwinDoss --paths . --hidden-import norwindoss.launcher --hidden-import norwindoss.cli --hidden-import norwindoss.updater --hidden-import norwindoss.island --hidden-import norwindoss.win32layer --hidden-import norwindoss.eyeview --hidden-import norwindoss.voices --hidden-import PIL.ImageTk --hidden-import norwindoss.eyetrack --hidden-import norwindoss.models --hidden-import norwindoss.monitors --hidden-import norwindoss.selftest ^
  --collect-all llama_cpp --collect-all vosk --collect-all sounddevice --collect-all piper --collect-all piper_tts --collect-all mediapipe ^
  norwindoss_app.py || exit /b 1
if not exist dist\NorwinDoss\models mkdir dist\NorwinDoss\models
echo.
echo Done: dist\NorwinDoss\NorwinDoss.exe  (copy your .gguf model into dist\NorwinDoss\models)
