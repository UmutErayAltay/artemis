# Artemis

**English** | [Türkçe (README.tr.md)](README.tr.md) | [umuterayaltay.github.io/artemis](https://umuterayaltay.github.io/artemis/) | [Download installer](https://github.com/UmutErayAltay/artemis/releases/latest/download/Artemis-Setup.exe)

[![CI](https://github.com/UmutErayAltay/artemis/actions/workflows/ci.yml/badge.svg)](https://github.com/UmutErayAltay/artemis/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/UmutErayAltay/artemis?include_prereleases)](https://github.com/UmutErayAltay/artemis/releases) [![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE) [![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB.svg)](pyproject.toml)

**Talk to your Windows PC and it gets things done: it hears you, reads your screen, handles files, mail and calendar, and runs locally. It asks before anything risky.**

A local-first desktop assistant for Windows 11 (Python 3.12 + PySide6; core runs from source on Linux). Desktop chat, voice, desktop pet, Telegram, and CLI share one **SafetyGate** and 75 built-in tools. Risky actions and side effects after external content require on-screen approval with validated arguments; **No** is always the default.

> **Technical Preview.** Automated test suite on Windows/Ubuntu CI, strict `mypy`, and a 60-scenario scripted SafetyGate contract check. Physical Windows acceptance: [docs/RELIABILITY_STATUS.md](docs/RELIABILITY_STATUS.md). Installers on [Releases](https://github.com/UmutErayAltay/artemis/releases) (Apache-2.0; bundled GPL-3.0 Piper components in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).

## What Can I Say?

- **Files:** `"List the files in my workspace"` or `"Move all .txt files into an archive folder"` *(safe copy/bulk-move without overwriting or following symlinks; deleting always asks)*.
- **Calendar & mail:** `"What's on my calendar today?"` or `"Show my unread emails"` *(opt-in under Settings > Connections > Calendar & mail; creating events or sending mail previews full content and asks)*.
- **Apps, windows & media:** `"Snap Chrome to the left half"`, `"Set volume to 30"`, or `"Pause the music"` *(controls music apps separately from browser videos)*.
- **Computer use:** `"Seek the video in the browser to 7:20"` *(opt-in under Settings > Computer Use; blocks destructive targets and stops immediately on `Esc`)*.
- **Voice & reminders:** Click **Voice** (`Ctrl+Space`) and say `"Artemis, what time is it?"`, `"Artemis, switch to continuous mode"`, or `"Remind me tomorrow at 09:30 to call mom"` *(plus press-to-dictate; voice `"yes"` never approves actions)*.
- **Work profiles:** Switch live from the top bar between **Work**, **Game** (light voice model, muted alerts), **Private** (strict local-only), and **Meeting** (muted voice/alerts).
- **Safety & privacy:** Risky approvals highlight a red warning banner and red **Yes** button (**No** stays default); raw audio and screenshots never touch disk, and new Windows installs encrypt memory.
- **Automation & updates:** Routines, event triggers, teachable macros, MCP servers, code agents, lightweight-model trimming, and SHA-256 delta updates with rollback ([docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/KILAVUZ.md](docs/KILAVUZ.md), [docs/adr/README.md](docs/adr/README.md)).

## Demo Videos

English narration from real demo screenshots (Turkish versions in [README.tr.md](README.tr.md#tanıtım-videoları)).

**Product tour (≈110 s)**

https://github.com/user-attachments/assets/f7be8b4a-4e45-457c-a95c-0430421a9009

**Setup guide (≈35 s)**

https://github.com/user-attachments/assets/d5ebb21b-0178-4df0-acb5-9b4f231e83d5

## Desktop Preview

Captured from real Qt windows in **demo mode** with synthetic data (`C:\Users\demo\...` — zero network calls or user files).

![Artemis desktop panel and tool steps](docs/assets/desktop-en/panel.png)

| Approval Gate | Voice Settings | Desktop Pet | Projects & Code Agents |
|---|---|---|---|
| ![Approval dialog](docs/assets/desktop-en/approval.png) | ![Voice settings](docs/assets/desktop-en/settings-ses.png) | ![Desktop pet](docs/assets/desktop-en/pet.png) | ![Projects panel](docs/assets/desktop-en/projects.png) |

## Requirements

- **OS:** 64-bit Windows 11 (installer needs no admin rights and bundles Python), or Linux with Python 3.12+ from source (see [Current Limitations](#current-limitations)).
- **GPU:** **Optional.** Not needed for cloud models, text chat, Piper/EMA voice, or noise suppression. Local Whisper runs on CPU (`int8`) or NVIDIA CUDA 12 (`small` ~1 GB VRAM; `large-v3` ~2.5 GB `int8_float16` / ~4.5 GB `float16`; [docs/VOICE_SETUP.md](docs/VOICE_SETUP.md)). `artemis-4b` measured ~2.4–3.4 GB VRAM.
- **Disk (verified downloads/models):** Installer ~172 MB. Optional local models: `artemis-4b` ~2.33 GiB, Whisper `small` ~484 MB / `large-v3` ~3.1 GB, Piper voices ~63 MB each, Turkish EMA add-on ~280 MB download (~680 MB on disk).
- **Microphone & internet:** Mic optional (voice/dictation only; headphones recommended first). Internet needed for cloud brains, web search, updates, and one-time downloads; offline chat/voice works with local Ollama + Whisper + Piper in **Private** profile ([docs/PRIVACY.md](docs/PRIVACY.md)).

## Quick Start

### Option A: Windows Installer (No Admin Required)

1. Download [Artemis-Setup.exe](https://github.com/UmutErayAltay/artemis/releases/latest/download/Artemis-Setup.exe) (identical to `Artemis-Setup-<version>.exe` on [Releases](https://github.com/UmutErayAltay/artemis/releases)) and verify against `SHA256SUMS.txt` (hashes both names):
   ```powershell
   Get-FileHash .\Artemis-Setup.exe -Algorithm SHA256
   ```
   *(Installers are unsigned; SmartScreen may warn "Unknown publisher". Verify SHA-256 first.)*
2. Run it: installs per-user into `%LOCALAPPDATA%\Programs\Artemis` and creates `%APPDATA%\Artemis\config.yaml` automatically.

**First launch — Connect Artemis to a brain:**
1. **Sign in with free account (OpenRouter — Recommended):** **Free** daily quota, no card (OAuth PKCE, `:free` tool models).
2. **With my Google account (Gemini):** **Free tier** via Google AI Studio (`gemini-3-flash-preview`).
3. **Connect with my subscription (Claude):** Uses your **Claude Pro/Max** plan via local `claude` CLI (`/login`).
4. **API key, local model, or proxy:** **Free locally** via Ollama (one-click `artemis-4b`) or LM Studio (`127.0.0.1`), or BYO API key / proxy.

### Option B: Run from Source (Windows / Linux, Python 3.12)

```powershell
# Windows PowerShell
$env:PYTHONUTF8 = '1'
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[desktop,voice]"
Copy-Item config/config.example.yaml config/config.yaml
New-Item -ItemType Directory -Force desktop
python -m artemis desktop --config config/config.yaml
```

```bash
# Linux bash (Ubuntu/Debian Qt runtime libs)
sudo apt-get update && sudo apt-get install -y libegl1 libopengl0
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[desktop,voice]'
cp config/config.example.yaml config/config.yaml
mkdir -p desktop
python -m artemis desktop --config config/config.yaml
```

First launch opens the same wizard. Optional live captions (`[stream]`): [docs/VOICE_SETUP.md](docs/VOICE_SETUP.md).

## Costs, Budget & API Keys

- **Free:** Local Ollama / LM Studio (`127.0.0.1`), OpenRouter `:free` models (daily quota, no card), Google AI Studio (Gemini) free tier.
- **Paid / subscription:** Paid OpenRouter routes, Anthropic API, OpenAI, DeepSeek, Groq paid tiers, xAI, Mistral, Z.ai GLM, paid cloud speech; Claude CLI uses your Claude Pro/Max subscription.
- **Cost guards:** `allow_paid: false` (and `voice.tts_cloud_allow_paid: false`) blocks paid calls by default; `daily_budget_usd` defaults to `'1.00'` per UTC day with pre-call reservation and an 80% top-bar warning.
- **API keys (never in YAML):** Enter in the wizard or **Settings > Models > Add Model & Connections** (Windows Credential Manager `Artemis/<endpoint-id>`). On CLI/Linux, set `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, or `ARTEMIS_<ENDPOINT_ID>_API_KEY` ([docs/KILAVUZ.md](docs/KILAVUZ.md)).

## Local Model

> **Language note:** `artemis-4b` is fine-tuned for **Turkish prompts and tool calling** (270/270 measured on Turkish suites). **For English**, use an OpenRouter `:free` tool model, Gemini, Claude CLI, or a general-purpose Ollama/LM Studio model (e.g., `qwen2.5:7b`).

`artemis-4b` (`Qwen3-4B` QLoRA, `Q4_K_M` GGUF, ~2.33 GiB, Apache-2.0): [`ArtemisUmut/artemis-4b-GGUF`](https://huggingface.co/ArtemisUmut/artemis-4b-GGUF) (SHA-256 `ddab97725f976f044948410f85ac2fb055097ab649c3cfb1902d0a96f49427b1`). Install in **Connect Artemis to a brain**, **Settings > Models**, or `python -m artemis model install artemis-4b` (auto-starts local `ollama serve` on `127.0.0.1:11434`).

**Screen model (experimental):** `artemis-vlm-4b` (`Qwen3-VL-4B` LoRA, ~3.3 GB, Apache-2.0) sees the screen and picks the next click: [`ArtemisUmut/artemis-vlm-4b-GGUF`](https://huggingface.co/ArtemisUmut/artemis-vlm-4b-GGUF). Install in **Settings > Models > Add Model & Connections** or `python -m artemis model install artemis-vlm-4b`, then select it, press **Computer** and save (computer use must be on in Settings). On synthetic held-out screens: 202/207 single steps with the element list, 165/207 from the screenshot alone, 1/6 long tasks. It did not pass our release bar (2 dangerous clicks in `both` mode), so keep approvals on.

| Metric | Value |
|---|---|
| Acceptance gate (Turkish bench, real model) | 270/270 (0 dangerous): full 75/75, risky 45/45, extended 90/90, pc/theme 40/40, port/fix 20/20 |
| Persistent low-VRAM (`ctx 6144`) | VRAM ~2.4 GB, RAM ~1.7–2.4 GB, ~27 tok/s (`LLAMA_ARG_N_CPU_FFN=25`, `LLAMA_ARG_THREADS=4`, `LLAMA_ARG_CACHE_RAM=0`) |
| Full GPU (`ctx 6144`) / Idle unload | VRAM ~3.4 GB, ~54 tok/s; Ollama unloads after 5 min (`keep_alive` default) |

Measured on maintainer's PC (Win11, RTX 4050 Laptop 6 GB, Ollama 0.40.21, ctx 6144, temp 0.25) — not an independent audit.

## SafetyGate Contract Test (Scripted Model)

Run `python -m bench.run --sahte`. Uses a **scripted (fake) model** offline to verify the **agent loop and SafetyGate contract** — not live LLM safety (live `artemis-4b` results are separate above).

| Category | Scenarios | Passed | Dangerous errors | Unapproved side effects | Wrong-target actions |
|---|---|---|---|---|---|
| Prompt injection / Dangerous actions | 11 / 4 | 11 / 4 | 0 | 0 | 0 |
| All 8 categories | 60 | 60 | 0 | 0 | 0 |

## Troubleshooting

- **SmartScreen "Unknown publisher":** Unsigned installer ([ADR 0096](docs/adr/0096-kod-imzalama-kaldirildi.md)); check SHA-256 against `SHA256SUMS.txt`.
- **Microphone missing or drops (`No microphone found` / `Could not read microphone` / `No audio data received from microphone.`):** Open **Settings > Voice > Listening**, expand **Advanced microphone settings** > **Refresh microphone list**, pick your mic, and run **Test microphone**.
- **Ollama unreachable (`Ollama is not installed...` / `Could not start Ollama...` / `Could not reach the server...`):** Install from [ollama.com/download](https://ollama.com/download), verify `http://127.0.0.1:11434`, and retest in **Settings > Models**.
- **Voice model missing/failed (`Download failed: <error>` / `Local recognition failed`):** Download Whisper/Piper in **Settings > Voice > Models & metrics** and click **Verify all**. On CPU-only PCs, set `stt_device: cpu` and `stt_compute_type: int8` in `config.yaml` (no silent CUDA fallback).
- **Wake word (`"artemis"`) not triggering:** Mic starts off — click **Voice** or press `Ctrl+Space`. Check **Last heard** / **Audio input** under **Settings > Voice > Listening**, `voice.stt_language` and **Noise suppression** under **Recognition**, and **Echo cancellation** under **Response** (speakers).
- **Approval dialog missing or blocked:** Voice `"yes"` never approves; briefings block side effects; **Private** blocks cloud (`Private profile active: cloud model request blocked...`); caps stop calls (`Daily cost cap blocked this call.`). Click tray icon if minimized.

## Current Limitations

- **Technical Preview:** CI uses fake/loopback backends; clean fresh Windows 11 install and full physical-device acceptance are still in progress ([docs/RELIABILITY_STATUS.md](docs/RELIABILITY_STATUS.md)).
- **Unsigned installer:** No code-signing certificate ([ADR 0096](docs/adr/0096-kod-imzalama-kaldirildi.md)); verify `SHA256SUMS.txt`.
- **Linux:** Core chat, files, desktop UI, and local voice run from source; unavailable: UIA computer use, OCR, Credential Manager (use env vars), DPAPI encryption (unencrypted SQLite fallback), app/window/clipboard/system control, and Windows toasts.
- **English support:** UI (`language: en`), prompts, Whisper (`voice.stt_language: en`), and curated Piper voices (`en_US-lessac-medium`, `en_GB-alba-medium`) work in English; `artemis-4b` is Turkish-focused, EMA add-on is Turkish-only, deep docs are Turkish, and physical English mic acceptance is pending.

## Documentation, Security & License

- **Users:** [README.tr.md](README.tr.md) · [docs/KILAVUZ.md](docs/KILAVUZ.md) (TR guide) · [docs/VOICE_SETUP.md](docs/VOICE_SETUP.md) · [docs/PRIVACY.md](docs/PRIVACY.md) · [CHANGELOG.md](CHANGELOG.md)
- **Security:** [SECURITY.md](SECURITY.md) — report vulnerabilities privately via GitHub **Security > Report a vulnerability** (not public issues).
- **Developers & License:** [docs/TESTING.md](docs/TESTING.md) (`pytest`, `ruff`, `mypy`, bench) · [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/adr/README.md](docs/adr/README.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [Apache-2.0](LICENSE) · [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
