# NorwinDoss

A chat assistant that runs on a **local AI model** and never uses the Internet.

- Model runs on your machine: in-process GGUF via `llama-cpp-python`, or a local Ollama server on `127.0.0.1`.
- Offline is enforced in code: `norwindoss/offline.py` blocks every non-loopback socket connection, so even a misconfigured backend can't reach out.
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
- **Text-to-speech:** [Piper](https://github.com/OHF-Voice/piper1-gpl) neural voices ([download](https://huggingface.co/rhasspy/piper-voices), need the `.onnx` and `.onnx.json`), or eSpeak NG as a zero-download fallback.

```bash
sudo apt install libportaudio2 espeak-ng     # audio + fallback voice
pip install -e '.[llama,voice]'
norwindoss --voice --piper-voice models/en_US-lessac-medium.onnx
```

It sleeps using almost no CPU until you say **"Doss"**, replies "Yes?", then listens. You can also say it in one breath ("Doss, tell me a joke"). After 8 seconds of silence (`--awake-secs`) it goes back to sleep. Each reply is spoken sentence by sentence as it is generated.

Voice commands while awake: "go to sleep", "reset", "quit". Add or change wake words with `--wake-word` (repeatable); by default "doss" plus near-sounds the recognizer often confuses it with (dos, dose, boss, toss). `--vosk-model` / `$VOSK_MODEL` and `--piper-voice` / `$PIPER_VOICE` set the paths. The offline guard stays on in voice mode.

## Tests

```bash
python -m unittest discover tests
```
