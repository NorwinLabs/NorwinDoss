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

## Tests

```bash
python -m unittest discover tests
```
