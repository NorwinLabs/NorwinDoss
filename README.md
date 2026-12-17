# NorwinDoss

A chat assistant that runs on a **local AI model** and never uses the Internet.

- Model runs on your machine: in-process GGUF via `llama-cpp-python`, or a local Ollama server on `127.0.0.1`.
- Offline is enforced in code: `norwindoss/offline.py` blocks every non-loopback connection, UDP packet and DNS lookup, so even a misconfigured backend can't reach out.
- Streaming replies, automatic context-window trimming, save/load conversations.

## Setup

Download a GGUF chat model once (on any connected machine), copy it into `models/`, then:

```bash
pip install -e '.[llama]'
norwindoss                        # uses the single .gguf in ./models
norwindoss --model path/to/model.gguf --ctx 8192 --gpu-layers 35
norwindoss -p "Explain TCP in two sentences"
```

Using Ollama instead (already pulled a model):

```bash
norwindoss --backend ollama --model llama3.2
```

In chat: `/help`, `/reset`, `/save FILE`, `/load FILE`, `/system TEXT`, `/quit`.

Good small models: Llama 3.2 3B Instruct, Qwen2.5 3B/7B Instruct, Phi-3.5 mini (Q4_K_M quantizations).

## Voice (free, open-source, offline)

- **Speech-to-text:** [Vosk](https://alphacephei.com/vosk/models) (Apache-2.0). Download e.g. `vosk-model-small-en-us-0.15`, unzip to `models/vosk`.
- **Text-to-speech:** [Piper](https://github.com/OHF-Voice/piper1-gpl) neural voices ([download](https://huggingface.co/rhasspy/piper-voices), need the `.onnx` and `.onnx.json`), or eSpeak NG / the built-in Windows voice as zero-download fallbacks.

```bash
sudo apt install libportaudio2 espeak-ng     # audio + fallback voice
pip install -e '.[llama,voice]'
norwindoss --voice --piper-voice models/en_US-lessac-medium.onnx
```

It sleeps using almost no CPU until you say **"Hey Doss"** (plain "Doss" works too), replies "Yes?", then listens. You can also say it in one breath ("Hey Doss, tell me a joke"). After 8 seconds of silence (`--awake-secs`) it goes back to sleep. Each reply is spoken sentence by sentence as it is generated.

### Choosing Doss's voice

Settings -> **Voice** has a voice picker with 14 natural Piper voices (American and British, male and female, including "Alan", a British butler-style voice), any Piper voices you already have, and the voices built into Windows. Voices you don't have yet download once (about 60 MB). Sliders set **speed**, **pitch** (Piper voices) and **volume**, and **Preview** lets you hear it before saving. On the command line: `--piper-voice FILE.onnx` or `--piper-voice "windows:Microsoft Zira Desktop"`, plus `--voice-speed`, `--voice-pitch`, `--voice-volume`.

You can also just ask: "Hey Doss, talk faster / slower / louder / quieter / deeper / higher" or "normal voice". Polite versions work too ("could you talk a bit slower, please"), and the change is saved.

Voice commands while awake: "go to sleep", "reset", "quit". Add or change wake words with `--wake-word` (repeatable); by default "doss" plus near-sounds the recognizer often confuses it with (dos, dose, boss, toss). `--vosk-model` / `$VOSK_MODEL` and `--piper-voice` / `$PIPER_VOICE` set the paths. The offline guard stays on in voice mode.

## Desktop companion (Windows): the glass island

Doss lives in a liquid-glass "island" at the top of your screen. Asleep, it is a small glass notch peeking down from the top edge; hover to see it, **click it to type** a question, **right-click** for the menu. Say "Hey Doss" and it drops down on the monitor you're working on and morphs into a pill with a liquid orb that ripples with your voice and shows your words as you speak. It shimmers while thinking, grows into a card with the answer while Doss talks, keeps the answer up while it listens for a follow-up, then glides back up. Click a card to put it away.

The glass is real: it bends and frosts whatever is behind it (Windows lets the island leave itself out of screen captures so it can read what's underneath), with a lit rim and a soft shadow. Every size and position is a spring, so changes flow and settle. Needs `pip install -e ".[ui]"` (numpy and Pillow; included in the exe). Turn it off with `--no-overlay` or Settings -> Voice for a plain chat window instead. Because the island is invisible to screen captures, set `NORWINDOSS_ISLAND_SNAPSHOTS=<folder>` to have it save what it shows in each state.

```bat
norwindoss --gui                          rem typing only
norwindoss --gui --voice --piper-voice models\en_US-lessac-medium.onnx   rem say "Doss"
run-windows.bat                           rem double-click launcher, no console window
```

Start automatically when you log in (adds one per-user registry entry, no admin needed):

```bat
norwindoss --install-startup --voice --piper-voice C:\path\to\voice.onnx
norwindoss --uninstall-startup
```

Any options you pass alongside `--install-startup` are saved into the login launcher. Models in `models\` are found relative to the install folder, so it works when Windows starts it from elsewhere.

## Eye control (move the cursor with your eyes)

Uses any webcam and [MediaPipe Face Landmarker](https://ai.google.dev/edge/mediapipe/solutions/vision/face_landmarker) (Apache-2.0), fully offline. Download [`face_landmarker.task`](https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task) (about 4 MB) into `models\`, then:

```bat
pip install -e ".[eyes]"
norwindoss --gui --voice --eye-tracking            rem cursor follows your eyes at start
norwindoss --gui --voice --eye-tracking --blink-click   rem long blink (~0.5 s) = left click
```

Try eye control on its own (no chat model needed): `python -m norwindoss.eyetrack` (add `--calibrate` to redo the calibration, `--blink-click` for blink clicks).

- **See what it sees:** right-click Doss -> **Eye tracking view**, or say *"Hey Doss, show my eyes"*, or run `python -m norwindoss.eyeview`. It shows your webcam (mirrored) with the 478-point face mesh, eye outlines, irises and gaze arrows drawn on, gauges for eye and head movement, and a live map of your monitors with where the tracker thinks you're looking (and where the cursor is). The camera runs while the view is open.
- **Ctrl+Alt+E** turns eye control on and off from anywhere, or say *"Hey Doss, track my eyes"* / *"stop eye tracking"* / *"calibrate"*, or right-click Doss.
- The first time, a calibration runs: follow each dot with your eyes (Esc cancels). With multiple monitors the dot visits every screen (9 dots each for one or two monitors, 5 each for three or more), and the cursor can then move across all of them. Mixed display scaling (e.g. 150% laptop + 125% monitors) is handled: gaze is learned in real pixels, so screens line up as they physically sit. It is saved in `%APPDATA%\NorwinDoss\eye_calibration.json`; recalibrate if you move the camera or your seat. Plugging in, removing or rearranging a monitor asks for a fresh calibration automatically.
- The cursor is smoothed and holds still inside a small dead zone. Move the real mouse and eye control pauses for a moment so you can always take over.
- Webcam gaze tracking is roughly accurate to a button or a link, not a pixel. Even lighting on your face and a fresh calibration help most. `--camera N` picks another webcam.

## NorwinDoss.exe (settings window + on/off switch)

`NorwinDoss.exe` opens a settings window with a **Turn agent ON/OFF** button and tabs for setup (model downloads), the model (engine, GGUF file, context, creativity, GPU layers), voice (wake name, Vosk/Piper paths, glass island), eyes (eye control, blink click, webcam, face model), and general options (start with Windows, start the agent when the app opens, personality). Settings are saved to `%APPDATA%\NorwinDoss\settings.json`. Turning the agent on shows Doss's glass island; the agent keeps running if you close the settings window, and reopening the exe shows its state. Right-click Doss -> **Settings, setup & updates...** opens this window from the companion.

### Setup (first run)

The **Setup** tab downloads everything Doss needs with one click (**Download everything missing**): speech recognition (Vosk, 41 MB), a natural voice (Piper, 63 MB), eye tracking (MediaPipe, 4 MB) and the chat model (Qwen2.5 3B Instruct, 2.1 GB). They go to `%LOCALAPPDATA%\NorwinDoss\models`, which updates never touch, and the settings point at them automatically. If the agent is running it restarts to load them.

### Always listening

Out of the box Doss is always on: voice is enabled, it starts with Windows, and opening the app starts the agent. The agent is a small supervisor that restarts the companion if it ever crashes (quickly at first, backing off to once a minute). Choosing **Quit** from Doss's menu stops it for real.

- Missing chat model? Doss still starts, listens and tells you to finish setup instead of failing silently.
- No speech model yet, or no microphone? It keeps retrying and starts listening as soon as one appears, with no restart needed.
- It always has a voice: Piper if downloaded, otherwise the built-in Windows voice.

### Updates

The settings window checks GitHub for a newer release when it opens (toggle in Settings -> General) and has a **Check for updates** button. When an update is available, **Install update** downloads it, checks it against the SHA-256 published with the release (a release without one is refused), and restarts into the new version (the agent comes back on if it was on). Settings and downloaded models are kept. Running from source, it opens the release page instead (use `git pull`).

Network access happens only in the settings window (update checks, installs and model downloads you click). The agent itself stays offline.

### Getting the exe

- **Download a release:** grab `NorwinDoss-windows.zip` from the [Releases page](https://github.com/NorwinLabs/NorwinDoss/releases/latest), unzip it anywhere and run `NorwinDoss.exe`.
- **Build locally on Windows:** run `build_exe.bat`, then use `dist\NorwinDoss\NorwinDoss.exe`.
- **Releases are automatic:** bump `__version__` in `norwindoss/__init__.py` and push to `main`; GitHub Actions runs the tests, builds the exe and publishes release `v<version>` with the zip and its `.sha256` (skipped if the release already exists).

Without the exe: `python -m norwindoss.launcher`.

## Tests

```bash
python -m unittest discover tests
```

No models, microphone or webcam are needed. Tests that draw the glass island need numpy and Pillow, and the settings-window tests need tkinter; they are skipped when those are missing. GitHub Actions runs the suite for every pull request on Windows (Python 3.9 and 3.12) and Linux (3.12).
