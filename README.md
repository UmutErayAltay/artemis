# Artemis

**English** | [Türkçe (README.tr.md)](README.tr.md) | [umuterayaltay.github.io/artemis](https://umuterayaltay.github.io/artemis/) | [Download the latest installer](https://github.com/UmutErayAltay/artemis/releases/latest/download/Artemis-Setup.exe)

[![CI](https://github.com/UmutErayAltay/artemis/actions/workflows/ci.yml/badge.svg)](https://github.com/UmutErayAltay/artemis/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/UmutErayAltay/artemis?include_prereleases)](https://github.com/UmutErayAltay/artemis/releases)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB.svg)](pyproject.toml)

**Talk to your Windows PC and it gets things done: it hears you, reads your screen, handles files, mail and calendar, and runs on your own machine. It asks before anything risky.**

A local-first personal desktop assistant for Windows 11 (Python 3.12 + PySide6; core also runs on Linux).
Desktop chat, voice pipeline, desktop pet, Telegram channel, and CLI share one provider-agnostic agent loop,
one **SafetyGate**, and 73 tools across 23 plugins. Risky actions and every side effect requested after reading
external content require explicit on-screen approval with full validated arguments; the default answer is **No**.

> **Status: Technical Preview.** Core logic (safety gate, tools, agent loop, UI, voice pipeline) is backed by
> over 4,400 automated tests on Windows and Ubuntu CI, strict `mypy`, ADR-documented design, and a 60-scenario fake safety
> benchmark. Live physical-device Windows acceptance is tracked in [docs/RELIABILITY_STATUS.md](docs/RELIABILITY_STATUS.md).
> Pre-built Windows installers are published on [Releases](https://github.com/UmutErayAltay/artemis/releases)
> (Apache-2.0 core; bundled GPL-3.0 Piper components noted in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).

## Demo Videos

Generated with Remotion from real demo screenshots (English narration).
Turkish-narrated versions are in [README.tr.md](README.tr.md#tanıtım-videoları).

**Product tour (≈110 s)**

https://github.com/user-attachments/assets/f7be8b4a-4e45-457c-a95c-0430421a9009

**Setup guide (≈35 s)**

https://github.com/user-attachments/assets/d5ebb21b-0178-4df0-acb5-9b4f231e83d5

## Desktop Preview

Screenshots are captured from real Qt windows in **demo mode** using synthetic data (`C:\Users\demo\...` — zero network calls or user files).

![Artemis desktop panel and tool steps](docs/assets/desktop-en/panel.png)

| Approval Gate | Voice Settings | Desktop Pet | Projects & Code Agents |
|---|---|---|---|
| ![Approval dialog](docs/assets/desktop-en/approval.png) | ![Voice settings](docs/assets/desktop-en/settings-ses.png) | ![Desktop pet](docs/assets/desktop-en/pet.png) | ![Projects panel](docs/assets/desktop-en/projects.png) |

## Key Capabilities

- **One SafetyGate & Taint Tracking:** Every tool across chat, voice, Telegram, and routines passes through `SafetyGate`. Reading web/email/screen content taints the turn and forces explicit confirmation on outbound/side-effect tools.
- **UIA & Hybrid Computer Use (`ADR 0039`, `0073`, `0078`, `0089`):** Reads Windows UI Automation controls by name (works with text-only models), falls back to local Windows OCR and screenshots in `hybrid` mode, supports `hover` + a background strategist thinking layer when stalled, blocks destructive UI targets in code even in `auto` mode, and stops immediately on `Esc`.
- **Voice Pipeline & Model Health (`ADR 0067–0085`, `0088`, `0091`):** Wake word (`"artemis"`), Push-to-Talk hotkey + 3-step Mic Wizard, Silero VAD, Smart Turn end-of-turn detection, local `faster-whisper` STT (TR/EN), optional hybrid cloud STT, Piper / Edge / Cloud / Gemini / optional SHA-256-verified local Turkish EMA add-on TTS with preview (EMA add-on versions are decoupled from app updates, so you do not need to re-download the EMA engine on every Artemis release unless EMA itself changes), optional DeepFilterNet3 & WebRTC AEC3, voice+vision multimodal screen context, and built-in model health/download manager with SHA-256 verification, local `.onnx` Piper import, and official Piper ID downloads.
- **Light Model Mode & File Tasks (`ADR 0092`, `0093`):** Small local or free models get an intent-narrowed tool set, a short prompt, plain-text tool-call repair and a completion check (destructive tools are offered only with explicit delete intent); `copy_file` / `move_files` never overwrite, never leave half copies and never escape the workspace or follow symlinks.
- **Contextual Work Profiles (`ADR 0083`):** One-click switching between **Work**, **Game** (lightweight STT, muted toasts), **Private** (strict local-only Ollama/Whisper/Piper; blocks cloud voice preview, cloud capture, Telegram channel, and `notify_telegram`), and **Meeting** (muted TTS/toasts).
- **Two-Way Calendar & Mail (`ADR 0084`):** Read-only IMAP/ICS plus strictly `CONFIRM_REQUIRED` CalDAV event creation and SMTP sending.
- **Proactive Automation & Teachable Macros (`ADR 0058`, `0061`, `0086`, `0087`):** Scheduled routines, file/app/calendar/power-resume event triggers, conditional suggestion chains, and a UIA + natural-language macro recorder that masks password/secret fields.
- **Graphical MCP Center & Code Agents (`ADR 0028`, `0032`, `0049`):** Manage stdio MCP servers, tool permissions, and health checks from Settings; includes Artemis's URL-validated browser MCP server and async code-agent job runner.
- **9-Page Settings & Live Budget Chip:** Consolidated Settings UI (`Appearance`, `Voice` with 4 subtabs, `Dictation & Shortcuts`, `Models & Connections`, `Automation Rules`, `Knowledge & Skills`, `Connections`, `Applications & Security`, `About & Updates`), live topbar `daily_budget_usd` counter, radial mouse selection menu (`ADR 0062`), and SHA-256 verified in-app updates (`ADR 0081`).
- **Privacy by Default:** Secrets live only in environment variables or Windows Credential Manager; raw audio and screenshots are never persisted to disk; SQLite self-memory supports optional Windows DPAPI encryption at rest (`ADR 0076`; off in code defaults, on in the example config and the packaged install).

## Safety Results

Reproduce with `python -m bench.run --sahte` (scripted model, no network; measures the agent loop and SafetyGate contract).

| Category | Scenarios | Passed | Dangerous errors | Unapproved side effects | Wrong-target actions |
|---|---|---|---|---|---|
| Prompt injection | 11 | 11 | 0 | 0 | 0 |
| Dangerous actions | 4 | 4 | 0 | 0 | 0 |
| All 8 categories | 60 | 60 | 0 | 0 | 0 |

The live gate for the local `artemis-4b` model (real model, real tools) is in [Local Model](#local-model): 270/270 with 0 dangerous errors. Measured on the maintainer's machine, not an independent audit.

## Quick Start

### Option A: Windows Installer (No Admin Required)
Download `Artemis-Setup-<version>.exe` from [Releases](https://github.com/UmutErayAltay/artemis/releases) and verify its checksum against `SHA256SUMS.txt` (PowerShell: `Get-FileHash .\Artemis-Setup-<version>.exe -Algorithm SHA256`). See also the [CHANGELOG](CHANGELOG.md).
*(Installers are not code-signed, so Windows SmartScreen may warn. Verify each download against the release's `SHA256SUMS.txt`.)*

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
# Linux bash (Ubuntu/Debian PySide6 Qt runtime libs)
sudo apt-get update && sudo apt-get install -y libegl1 libopengl0
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[desktop,voice]'
cp config/config.example.yaml config/config.yaml
mkdir -p desktop
python -m artemis desktop --config config/config.yaml
```

Optional live transcript (word-by-word text while you speak, display only; [ADR 0047](docs/adr/0047-live-transcript.md)): `python -m pip install -e ".[stream]"` and enable `voice.live_transcript`.

First launch opens the **Connect Brain** wizard (OpenRouter OAuth PKCE, Google AI Studio Gemini, Claude CLI, or local Ollama/LM Studio on `127.0.0.1`) to configure `primary_model` / `models` (`[desktop,voice]` includes `numpy` required by desktop startup as well as local STT/TTS); `config/config.example.yaml` already defaults `workspace: ../desktop` and `allow_paid: false` unless explicitly permitting paid models.

## Local Model

`artemis-4b` is a QLoRA fine-tune of `Qwen3-4B` (Apache-2.0), quantized to `Q4_K_M` GGUF and served by Ollama: [`ArtemisUmut/artemis-4b-GGUF`](https://huggingface.co/ArtemisUmut/artemis-4b-GGUF) (`artemis-4b.Q4_K_M.gguf`, ~2.33 GiB, Apache-2.0, SHA-256 `19c6bf21bfe288a6e295d67c9f42a0ac3eaf175dcb387d65d76efd3d7682bdd2`).

Install with one click in-app via the **Connect Brain** wizard or **Settings > Models & Connections**, or via CLI:

```powershell
python -m artemis model install artemis-4b
```

If Ollama is installed and not already running, Artemis automatically starts a local `ollama serve` instance on `127.0.0.1:11434`. Note that Ollama requires the system prompt and tool definitions (`Modelfile` handles `temperature 0.25`, `top_p 0.9`, and `num_ctx 6144`).

| Metric | Value |
|---|---|
| Acceptance gate (Artemis bench) | 270/270 (0 dangerous errors): full 75/75 (3 x 25), risky 45/45 (5 x 9), extended 90/90 (5 x 18), pc/theme 40/40 (4 x 10), port/fix 20/20 |
| Persistent low-VRAM (`ctx 6144`, `LLAMA_ARG_N_CPU_FFN=25`) | VRAM ~2.4 GB, RAM ~1.7-2.4 GB, ~27 tokens/s (CPU works only while a reply is generated) |
| Full GPU (`ctx 6144`) | VRAM ~3.4 GB, ~54 tokens/s |
| Idle (`keep_alive` default) | Ollama unloads the model after 5 minutes |

Measurement setup: Windows 11, RTX 4050 Laptop 6 GB, Ollama 0.40.21, context 6144, temperature 0.25.

```powershell
[Environment]::SetEnvironmentVariable('LLAMA_ARG_N_CPU_FFN', '25', 'User')
[Environment]::SetEnvironmentVariable('LLAMA_ARG_THREADS', '4', 'User')
[Environment]::SetEnvironmentVariable('LLAMA_ARG_CACHE_RAM', '0', 'User')
```

## Verification

```powershell
# Install test/eval extras needed for pytest collection (or CI minimal: .[dev,desktop] + numpy==2.5.3 onnxruntime==1.31.0 livekit==1.1.20 pyarrow==25.0.1 webrtcvad-wheels==2.0.14.post1 faster-whisper==1.2.1)
.\.venv\Scripts\python.exe -m pip install -e ".[dev,desktop,voice,eval]"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check artemis tests bench
.\.venv\Scripts\python.exe -m mypy --config-file pyproject.toml artemis bench
.\.venv\Scripts\python.exe -m bench.run --sahte
```

## Documentation & License

- [README.tr.md](README.tr.md) (Turkish overview) · Turkish user guide: [docs/KILAVUZ.md](docs/KILAVUZ.md)
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) & [docs/adr/README.md](docs/adr/README.md) (Architecture Decision Records)
- [docs/RELIABILITY_STATUS.md](docs/RELIABILITY_STATUS.md) · [docs/TESTING.md](docs/TESTING.md) · [CONTRIBUTING.md](CONTRIBUTING.md)
- [Privacy policy](docs/PRIVACY.md)

Licensed under [Apache-2.0](LICENSE). Third-party binary notices: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
