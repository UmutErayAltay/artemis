"""Yerel artemis-4b indirici, Ollama otomatik başlatma, GUI ve CLI testleri."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from artemis.brain import local_model_installer as installer
from artemis.brain import providers
from artemis.brain.errors import RetryableProviderError
from artemis.brain.local_model_installer import (
    ARTEMIS_4B_FILENAME,
    ARTEMIS_4B_MODEL_NAME,
    ARTEMIS_4B_REPO,
    ARTEMIS_4B_SIZE_BYTES,
    ARTEMIS_4B_URL,
    OLLAMA_DEFAULT_BASE_URL,
    _require_https_hf_request,
    download_artemis_4b_gguf,
    ensure_ollama_running,
    find_ollama_executable,
    install_artemis_4b,
    is_artemis_4b_installed_in_ollama,
    is_local_ollama_url,
    is_ollama_running,
    register_artemis_4b_in_config,
    render_modelfile,
)
from artemis.brain.models import Message
from artemis.brain.providers import OllamaProvider, OpenAICompatibleProvider
from artemis.channels import cli
from artemis.config.paths import local_models_dir
from artemis.config.settings import EndpointConfig, ModelConfig, Settings, load_settings

_REAL_HTTPX_CLIENT = httpx.Client


def _base_config(tmp_path: Path, *, primary: str = "") -> Path:
    path = tmp_path / "config.yaml"
    data: dict[str, Any] = {
        "workspace": "desktop",
        "state_dir": "state",
        "audit_path": "audit.jsonl",
    }
    if primary:
        data["endpoints"] = {"bulut": {"base_url": "https://api.example.com/v1", "api_key": False}}
        data["models"] = {
            primary: {
                "provider": "openai_compatible",
                "endpoint": "bulut",
                "model": "existing-model",
                "input_per_million": "0",
                "output_per_million": "0",
            }
        }
        data["primary_model"] = primary
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def test_local_models_dir_windows_and_posix(tmp_path: Path) -> None:
    win = local_models_dir(env={"LOCALAPPDATA": str(tmp_path / "LocalApp")}, windows=True)
    assert win == tmp_path / "LocalApp" / "Artemis" / "models"
    win_fallback = local_models_dir(env={}, home=tmp_path, windows=True)
    assert win_fallback == tmp_path / "AppData" / "Local" / "Artemis" / "models"
    posix = local_models_dir(env={}, home=tmp_path, windows=False)
    assert posix == tmp_path / ".local" / "share" / "artemis" / "models"
    posix_xdg = local_models_dir(env={"XDG_DATA_HOME": str(tmp_path / "xdg")}, windows=False)
    assert posix_xdg == tmp_path / "xdg" / "artemis" / "models"


def test_constants_branding() -> None:
    assert ARTEMIS_4B_MODEL_NAME == "artemis-4b"
    assert ARTEMIS_4B_REPO == "ArtemisUmut/artemis-4b-GGUF"
    assert ARTEMIS_4B_SIZE_BYTES == 2_497_281_120
    assert ARTEMIS_4B_URL.startswith("https://huggingface.co/ArtemisUmut/artemis-4b-GGUF/")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://127.0.0.1:11434", True),
        ("http://127.0.0.1:11434/v1", True),
        ("http://localhost:11434/v1/chat/completions", True),
        ("https://[::1]:11434/v1", True),
        ("http://127.0.0.1:1234/v1", False),
        ("http://192.168.1.50:11434", False),
        ("https://example.com:11434/v1", False),
        ("ftp://127.0.0.1:11434", False),
        ("http://user:pass@127.0.0.1:11434", False),
        ("not-a-url", False),
    ],
)
def test_is_local_ollama_url(url: str, expected: bool) -> None:
    assert is_local_ollama_url(url) is expected


def test_is_ollama_running_and_installed_check(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, bool]] = []

    def fake_get_ok(url: str, *, timeout: float, follow_redirects: bool) -> httpx.Response:
        calls.append((url, follow_redirects))
        return httpx.Response(
            200,
            json={"models": [{"name": "artemis-4b:latest"}, {"name": "other:7b"}]},
        )

    monkeypatch.setattr(installer.httpx, "get", fake_get_ok)
    assert is_ollama_running("http://127.0.0.1:11434/v1") is True
    assert is_artemis_4b_installed_in_ollama("http://[::1]:11434/v1") is True
    assert calls[0] == ("http://127.0.0.1:11434/api/tags", False)
    assert calls[1] == ("http://[::1]:11434/api/tags", False)

    monkeypatch.setattr(
        installer.httpx,
        "get",
        lambda *_a, **_kw: httpx.Response(200, json={"models": [{"name": "qwen3:4b"}]}),
    )
    assert is_artemis_4b_installed_in_ollama() is False

    def fake_connect_err(*_a: Any, **_kw: Any) -> httpx.Response:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(installer.httpx, "get", fake_connect_err)
    assert is_ollama_running() is False
    assert is_artemis_4b_installed_in_ollama() is False


def test_find_ollama_executable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    exe = tmp_path / "ollama.exe"
    exe.write_bytes(b"exe")
    monkeypatch.setattr(
        installer.shutil, "which", lambda name: str(exe) if name == "ollama" else None
    )
    assert find_ollama_executable() == exe

    monkeypatch.setattr(installer.shutil, "which", lambda _name: None)
    monkeypatch.setattr(installer.sys, "platform", "win32")
    local_app = tmp_path / "LocalApp"
    fallback = local_app / "Programs" / "Ollama" / "ollama.exe"
    fallback.parent.mkdir(parents=True)
    fallback.write_bytes(b"exe")
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "NoProgFiles"))
    assert find_ollama_executable() == fallback


def test_ensure_ollama_running_branches(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert ensure_ollama_running("https://example.com:11434") is False

    monkeypatch.setattr(installer, "is_ollama_running", lambda _url: True)
    assert ensure_ollama_running(OLLAMA_DEFAULT_BASE_URL) is True

    monkeypatch.setattr(installer, "is_ollama_running", lambda _url: False)
    monkeypatch.setattr(installer, "find_ollama_executable", lambda: None)
    assert ensure_ollama_running(OLLAMA_DEFAULT_BASE_URL) is False

    exe = tmp_path / "ollama.exe"
    exe.write_bytes(b"exe")
    monkeypatch.setattr(installer, "find_ollama_executable", lambda: exe)
    spawned: list[list[str]] = []
    checks = iter([False, False, False, True])

    monkeypatch.setattr(installer, "is_ollama_running", lambda _url: next(checks, True))
    monkeypatch.setattr(installer.time, "sleep", lambda _s: None)

    class _FakeProc:
        pass

    def fake_popen(cmd: list[str], **_kwargs: Any) -> _FakeProc:
        spawned.append(cmd)
        return _FakeProc()

    monkeypatch.setattr(installer.subprocess, "Popen", fake_popen)
    assert ensure_ollama_running(OLLAMA_DEFAULT_BASE_URL, timeout_s=2.0) is True
    assert spawned == [[str(exe), "serve"]]


def test_require_https_hf_request_allowlist() -> None:
    _require_https_hf_request(httpx.Request("GET", ARTEMIS_4B_URL))
    _require_https_hf_request(httpx.Request("GET", "https://cas-bridge.xethub.hf.co/blob/1"))
    _require_https_hf_request(httpx.Request("GET", "https://cdn-lfs-us-1.hf.co/obj"))
    with pytest.raises(ValueError):
        _require_https_hf_request(httpx.Request("GET", "http://huggingface.co/file.gguf"))
    with pytest.raises(ValueError):
        _require_https_hf_request(httpx.Request("GET", "https://evil.example/file.gguf"))


def _mock_hf_client(
    monkeypatch: pytest.MonkeyPatch,
    handler: Any,
) -> None:
    transport = httpx.MockTransport(handler)

    def client_factory(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs["transport"] = transport
        return _REAL_HTTPX_CLIENT(*args, **kwargs)

    monkeypatch.setattr(installer.httpx, "Client", client_factory)


def test_download_artemis_4b_gguf_redirect_sha256_skip_and_cleanup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    payload = b"gguf-test-payload-" * 100
    expected_sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(installer, "ARTEMIS_4B_SHA256", expected_sha)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "huggingface.co":
            return httpx.Response(
                302,
                headers={"location": "https://cdn-lfs.hf.co/artemis-4b.Q4_K_M.gguf"},
            )
        assert request.url.host == "cdn-lfs.hf.co"
        return httpx.Response(
            200,
            headers={"content-length": str(len(payload))},
            content=payload,
        )

    _mock_hf_client(monkeypatch, handler)
    progress_calls: list[tuple[int, int | None]] = []
    dest = download_artemis_4b_gguf(
        tmp_path, progress=lambda done, total: progress_calls.append((done, total))
    )
    assert dest == tmp_path / ARTEMIS_4B_FILENAME
    assert dest.read_bytes() == payload
    assert progress_calls[-1] == (len(payload), len(payload))
    assert not (tmp_path / f".{ARTEMIS_4B_FILENAME}.tmp").exists()

    # İkinci çağrı aynı SHA-256 ile indirmeyi atlar
    _mock_hf_client(
        monkeypatch,
        lambda _req: (_ for _ in ()).throw(AssertionError("Ağ çağrısı beklenmiyordu")),
    )
    assert download_artemis_4b_gguf(tmp_path) == dest


def test_download_artemis_4b_gguf_rejects_bad_redirect_sha_and_cancel(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    payload = b"bad-payload"
    monkeypatch.setattr(installer, "ARTEMIS_4B_SHA256", "0" * 64)

    # 1. İzin verilmeyen host yönlendirmesi reddedilir
    _mock_hf_client(
        monkeypatch,
        lambda _req: httpx.Response(302, headers={"location": "https://evil.example/x.gguf"}),
    )
    with pytest.raises(ValueError, match="yönlendirilemez"):
        download_artemis_4b_gguf(tmp_path)
    assert not (tmp_path / f".{ARTEMIS_4B_FILENAME}.tmp").exists()

    # 2. SHA-256 uyuşmazlığında .tmp temizlenir
    _mock_hf_client(
        monkeypatch,
        lambda _req: httpx.Response(
            200, headers={"content-length": str(len(payload))}, content=payload
        ),
    )
    with pytest.raises(ValueError, match="SHA-256"):
        download_artemis_4b_gguf(tmp_path)
    assert not (tmp_path / ARTEMIS_4B_FILENAME).exists()
    assert not (tmp_path / f".{ARTEMIS_4B_FILENAME}.tmp").exists()

    # 3. İptalde .tmp temizlenir
    with pytest.raises(ValueError, match="iptal"):
        download_artemis_4b_gguf(tmp_path, cancelled=lambda: True)
    assert not (tmp_path / f".{ARTEMIS_4B_FILENAME}.tmp").exists()


def test_download_artemis_4b_gguf_enforces_max_bytes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(installer, "ARTEMIS_4B_MAX_BYTES", 8)
    _mock_hf_client(
        monkeypatch,
        lambda _req: httpx.Response(200, content=b"0123456789"),
    )
    with pytest.raises(OSError, match="boyut"):
        download_artemis_4b_gguf(tmp_path)
    assert not (tmp_path / f".{ARTEMIS_4B_FILENAME}.tmp").exists()


def test_render_modelfile_template(tmp_path: Path) -> None:
    gguf = tmp_path / ARTEMIS_4B_FILENAME
    text = render_modelfile(gguf)
    expected_path = gguf.resolve().as_posix()
    assert f'FROM "{expected_path}"' in text
    assert 'TEMPLATE "{{ .Prompt }}"' in text
    assert "PARAMETER temperature 0.25" in text
    assert "PARAMETER top_p 0.9" in text
    assert "PARAMETER num_ctx 6144" in text
    assert 'PARAMETER stop "<|im_end|>"' in text


def test_install_artemis_4b_missing_ollama_and_success(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    gguf = tmp_path / ARTEMIS_4B_FILENAME
    gguf.write_bytes(b"gguf")
    monkeypatch.setattr(installer, "download_artemis_4b_gguf", lambda *_a, **_kw: gguf)
    monkeypatch.setattr(installer, "find_ollama_executable", lambda: None)

    with pytest.raises(RuntimeError, match="https://ollama.com/download"):
        install_artemis_4b(tmp_path)
    assert gguf.is_file()  # indirilen dosya korunur

    exe = tmp_path / "ollama.exe"
    exe.write_bytes(b"exe")
    monkeypatch.setattr(installer, "find_ollama_executable", lambda: exe)
    monkeypatch.setattr(installer, "ensure_ollama_running", lambda _url: True)
    ran: list[tuple[list[str], bool]] = []
    statuses: list[str] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        ran.append((cmd, bool(kwargs.get("shell"))))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(installer.subprocess, "run", fake_run)
    result = install_artemis_4b(tmp_path, status=statuses.append)
    assert result == gguf
    assert (tmp_path / "Modelfile").is_file()
    assert ran == [([str(exe), "create", "artemis-4b", "-f", str(tmp_path / "Modelfile")], False)]
    assert statuses == ["Model indiriliyor...", "Ollama'ya kaydediliyor..."]


def test_register_artemis_4b_in_config_primary_and_preserve(tmp_path: Path) -> None:
    empty_cfg = _base_config(tmp_path)
    register_artemis_4b_in_config(empty_cfg, set_primary=False)
    settings = load_settings(empty_cfg)
    assert settings.endpoints["ollama"].base_url == "http://127.0.0.1:11434/v1"
    assert settings.endpoints["ollama"].api_key is False
    assert settings.models["artemis-4b"].provider == "openai_compatible"
    assert settings.models["artemis-4b"].endpoint == "ollama"
    assert settings.models["artemis-4b"].model == "artemis-4b:latest"
    assert settings.primary_model == "artemis-4b"

    sub_dir = tmp_path / "sub"
    sub_dir.mkdir(exist_ok=True)
    existing_cfg = _base_config(sub_dir, primary="mevcut")
    register_artemis_4b_in_config(existing_cfg, set_primary=False)
    assert load_settings(existing_cfg).primary_model == "mevcut"
    register_artemis_4b_in_config(existing_cfg, set_primary=True)
    assert load_settings(existing_cfg).primary_model == "artemis-4b"


async def test_provider_connect_error_autostarts_local_ollama_and_retries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    attempts = 0
    started: list[str] = []

    class _FakeAsyncClient:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeAsyncClient:
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def post(self, url: str, **_kwargs: Any) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise httpx.ConnectError("refused")
            if url.endswith("/api/chat"):
                return httpx.Response(
                    200,
                    json={
                        "message": {"content": "Merhaba"},
                        "done": True,
                        "prompt_eval_count": 10,
                        "eval_count": 5,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "Merhaba"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

    monkeypatch.setattr(providers.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setattr(
        providers,
        "ensure_ollama_running",
        lambda url: (started.append(url) or True),
    )

    compat_settings = Settings(
        workspace=tmp_path,
        state_dir=tmp_path / "s",
        audit_path=tmp_path / "a.jsonl",
        endpoints={"ollama": EndpointConfig(base_url="http://127.0.0.1:11434/v1", api_key=False)},
    )
    compat_model = ModelConfig(
        provider="openai_compatible",
        endpoint="ollama",
        model="artemis-4b:latest",
        input_per_million=0,
        output_per_million=0,
    )
    done = await OpenAICompatibleProvider(compat_settings, compat_model).complete(
        [Message(role="user", content="selam")], [], timeout=5
    )
    assert done.content == "Merhaba"
    assert attempts == 2 and len(started) == 1

    attempts = 0
    started.clear()
    ollama_model = ModelConfig(
        provider="ollama",
        model="artemis-4b:latest",
        input_per_million=0,
        output_per_million=0,
    )
    done_native = await OllamaProvider(compat_settings, ollama_model).complete(
        [Message(role="user", content="selam")], [], timeout=5
    )
    assert done_native.content == "Merhaba"
    assert attempts == 2 and len(started) == 1

    # Yerel Ollama olmayan adresler için ensure_ollama_running çağrılmaz
    attempts = 0
    started.clear()
    remote_settings = Settings(
        workspace=tmp_path,
        state_dir=tmp_path / "s",
        audit_path=tmp_path / "a.jsonl",
        endpoints={"remote": EndpointConfig(base_url="https://api.example.com/v1", api_key=False)},
    )
    remote_model = ModelConfig(
        provider="openai_compatible",
        endpoint="remote",
        model="m",
        input_per_million=0,
        output_per_million=0,
    )
    with pytest.raises(RetryableProviderError):
        await OpenAICompatibleProvider(remote_settings, remote_model).complete(
            [Message(role="user", content="selam")], [], timeout=5
        )
    assert started == []


def test_build_window_autostarts_ollama_only_when_not_demo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop import app as desktop_app
    from tests.test_desktop_gui import _close_cleanly

    qt_app = QApplication.instance() or QApplication([])
    cfg = _base_config(tmp_path)
    register_artemis_4b_in_config(cfg, set_primary=True)

    called: list[str] = []
    monkeypatch.setattr(
        desktop_app,
        "ensure_ollama_running",
        lambda url=OLLAMA_DEFAULT_BASE_URL: (called.append(url) or True),
    )

    demo_win = desktop_app.build_window(cfg, demo=True, app=qt_app)
    _close_cleanly(qt_app, demo_win)
    assert called == []

    real_win = desktop_app.build_window(cfg, demo=False, app=qt_app)
    for _ in range(50):
        qt_app.processEvents()
        if called:
            break
    _close_cleanly(qt_app, real_win)
    assert called == ["http://127.0.0.1:11434/v1"]


def test_local_model_box_demo_and_install_flow(tmp_path: Path) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop.local_model_box import LocalModelBox

    qt_app = QApplication.instance() or QApplication([])
    demo_called: list[int] = []
    demo_box = LocalModelBox(
        demo=True, installer=lambda *_a, **_kw: (demo_called.append(1) or tmp_path)
    )
    assert not demo_box.install_button.isEnabled()
    demo_box.start_install()
    assert demo_called == []
    demo_box.deleteLater()

    installed_hits: list[int] = []

    def fake_installer(
        _dest: Path | None,
        *,
        base_url: str,
        progress: Any,
        cancelled: Any,
        status: Any,
    ) -> Path:
        assert base_url == OLLAMA_DEFAULT_BASE_URL
        assert not cancelled()
        status("Model indiriliyor...")
        progress(50 * 1024 * 1024, 100 * 1024 * 1024)
        status("Ollama'ya kaydediliyor...")
        return tmp_path / ARTEMIS_4B_FILENAME

    box = LocalModelBox(demo=False, installer=fake_installer)
    box.installed.connect(lambda: installed_hits.append(1))
    box.start_install()
    for _ in range(100):
        qt_app.processEvents()
        if installed_hits:
            break
    assert installed_hits == [1]
    assert box.progress_bar.value() == 100
    assert box.install_button.isEnabled()
    box.shutdown()
    box.deleteLater()


def test_cli_model_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _base_config(tmp_path)
    calls: list[str] = []

    def fake_install(*, progress: Any = None, status: Any = None) -> Path:
        if status is not None:
            status("Model indiriliyor...")
        if progress is not None:
            progress(10, 10)
        calls.append("installed")
        return tmp_path / ARTEMIS_4B_FILENAME

    monkeypatch.setattr(installer, "install_artemis_4b", fake_install)
    monkeypatch.setattr(
        sys, "argv", ["artemis", "model", "install", "artemis-4b", "--config", str(cfg)]
    )
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    assert calls == ["installed"]
    settings = load_settings(cfg)
    assert settings.primary_model == "artemis-4b"
    assert settings.models["artemis-4b"].endpoint == "ollama"
    assert "artemis-4b kuruldu" in capsys.readouterr().out


def test_connect_wizard_and_provider_section_wiring(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop import connect_wizard as cw_mod
    from artemis.channels.desktop.provider_section import ProviderSection

    qt_app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(cw_mod, "probe_local_services", lambda: [])

    wiz_cfg = _base_config(tmp_path)
    wizard = cw_mod.ConnectWizard(
        wiz_cfg,
        open_url=lambda _u: None,
        oauth=cw_mod.OpenRouterPkce(http=object()),
        run_cli=lambda _n: None,
        store_key=lambda _ep, _k: None,
    )
    accepted: list[int] = []
    wizard.accepted.connect(lambda: accepted.append(1))
    wizard.local_model_box.installed.emit()
    assert accepted == [1]
    assert load_settings(wiz_cfg).primary_model == "artemis-4b"
    wizard.close()
    wizard.deleteLater()

    sec_dir = tmp_path / "sec"
    sec_dir.mkdir()
    sec_cfg = _base_config(sec_dir, primary="mevcut")
    section = ProviderSection(sec_cfg)
    changed: list[int] = []
    section.changed.connect(lambda: changed.append(1))
    section.local_model_box.installed.emit()
    qt_app.processEvents()
    assert changed == [1]
    sec_settings = load_settings(sec_cfg)
    assert sec_settings.primary_model == "mevcut"
    assert "artemis-4b" in sec_settings.models
    section.shutdown()
    section.deleteLater()


def test_ollama_subprocesses_do_not_inherit_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#88: `ollama serve` ve `ollama create` sağlayıcı/bot sırlarını devralmaz."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "sahte-or")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "sahte-tg")
    monkeypatch.setenv("OLLAMA_API_KEY", "sahte-ollama")
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "models"))
    exe = tmp_path / "ollama.exe"
    exe.write_bytes(b"exe")
    monkeypatch.setattr(installer, "find_ollama_executable", lambda: exe)
    envs: list[dict[str, str]] = []

    def fake_popen(_cmd: list[str], **kwargs: Any) -> object:
        envs.append(kwargs["env"])
        return object()

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        envs.append(kwargs["env"])
        return subprocess.CompletedProcess(cmd, 0)

    checks = iter([False, False, False, True])
    monkeypatch.setattr(installer, "is_ollama_running", lambda _url: next(checks, True))
    monkeypatch.setattr(installer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(installer.subprocess, "Popen", fake_popen)
    assert ensure_ollama_running(OLLAMA_DEFAULT_BASE_URL, timeout_s=2.0) is True

    gguf = tmp_path / ARTEMIS_4B_FILENAME
    gguf.write_bytes(b"gguf")
    monkeypatch.setattr(installer, "download_artemis_4b_gguf", lambda *_a, **_kw: gguf)
    monkeypatch.setattr(installer, "ensure_ollama_running", lambda _url: True)
    monkeypatch.setattr(installer.subprocess, "run", fake_run)
    install_artemis_4b(tmp_path)

    assert len(envs) == 2
    for env in envs:
        assert not {"OPENROUTER_API_KEY", "TELEGRAM_BOT_TOKEN", "OLLAMA_API_KEY"} & set(env)
        assert env["OLLAMA_MODELS"] == str(tmp_path / "models")
