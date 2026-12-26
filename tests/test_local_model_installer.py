"""Yerel artemis-4b indirici, Ollama otomatik başlatma, GUI ve CLI testleri."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import threading
import time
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
    is_artemis_4b_up_to_date,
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
from artemis.tools import credentials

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


class _FakePopen:
    def __init__(
        self,
        *,
        poll_results: list[int | None] | None = None,
        returncode: int = 0,
        wait_timeout_once: bool = False,
    ) -> None:
        self._polls = iter(poll_results if poll_results is not None else [returncode])
        self.returncode: int | None = None
        self._final_code = returncode
        self._wait_timeout_once = wait_timeout_once
        self.terminated = False
        self.killed = False
        self.wait_calls: list[float | None] = []

    def poll(self) -> int | None:
        if self.returncode is not None:
            return self.returncode
        nxt = next(self._polls, self._final_code)
        if nxt is not None:
            self.returncode = nxt
        return nxt

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        self.wait_calls.append(timeout)
        if self._wait_timeout_once and not self.killed:
            self._wait_timeout_once = False
            raise subprocess.TimeoutExpired(cmd="ollama", timeout=timeout or 0)
        if self.returncode is None:
            self.returncode = -15
        return self.returncode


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
    assert ARTEMIS_4B_FILENAME == "artemis-4b-ft38.Q4_K_M.gguf"
    assert ARTEMIS_4B_SIZE_BYTES == 2_497_281_120
    expected_url = (
        f"https://huggingface.co/{ARTEMIS_4B_REPO}/resolve/main/{ARTEMIS_4B_FILENAME}"
    )
    assert expected_url == ARTEMIS_4B_URL


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://127.0.0.1:11434", True),
        ("http://127.0.0.1:11434/v1", True),
        ("http://localhost:11434/v1/chat/completions", True),
        ("http://[::1]:11434/v1", True),
        ("https://127.0.0.1:11434", False),
        ("https://[::1]:11434/v1", False),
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
    expected_sha = "a" * 64
    monkeypatch.setattr(installer, "ARTEMIS_4B_SHA256", expected_sha)

    def fake_get_ok(url: str, *, timeout: float, follow_redirects: bool) -> httpx.Response:
        calls.append((url, follow_redirects))
        return httpx.Response(
            200,
            json={"models": [{"name": "artemis-4b:latest"}, {"name": "other:7b"}]},
        )

    monkeypatch.setattr(installer.httpx, "get", fake_get_ok)
    monkeypatch.setattr(
        installer.httpx,
        "post",
        lambda *_a, **_kw: httpx.Response(
            200, json={"modelfile": f"FROM /blobs/sha256-{expected_sha}\n"}
        ),
    )
    assert is_ollama_running("http://127.0.0.1:11434/v1") is True
    assert is_artemis_4b_installed_in_ollama("http://[::1]:11434/v1") is True
    assert calls[0] == ("http://127.0.0.1:11434/api/tags", False)
    assert calls[1] == ("http://[::1]:11434/api/tags", False)

    # Farklı GGUF özeti -> eski sürüm, yeniden kurulum gerekir
    monkeypatch.setattr(
        installer.httpx,
        "post",
        lambda *_a, **_kw: httpx.Response(
            200, json={"modelfile": f"FROM /blobs/sha256-{'b' * 64}\n"}
        ),
    )
    assert is_artemis_4b_installed_in_ollama("http://[::1]:11434/v1") is False

    # `/api/show` hatasında bilinmiyor sayılır, eski sürüm sayılmaz
    def fake_post_err(*_a: Any, **_kw: Any) -> httpx.Response:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(installer.httpx, "post", fake_post_err)
    assert is_artemis_4b_installed_in_ollama("http://[::1]:11434/v1") is True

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


def test_is_artemis_4b_up_to_date_matching_outdated_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected_sha = "19c6bf21bfe288a6e295d67c9f42a0ac3eaf175dcb387d65d76efd3d7682bdd2"
    old_sha = "f" * 64
    monkeypatch.setattr(installer, "ARTEMIS_4B_SHA256", expected_sha)

    post_calls: list[tuple[str, Any, bool]] = []

    def fake_post_match(
        url: str, *, json: Any, timeout: float, follow_redirects: bool
    ) -> httpx.Response:
        post_calls.append((url, json, follow_redirects))
        modelfile = (
            '# Modelfile generated by "ollama show"\n'
            "# FROM artemis-4b:latest\n\n"
            f'FROM "C:\\Users\\Artemis\\.ollama\\models\\blobs\\sha256-{expected_sha.upper()}"\n'
            'TEMPLATE "{{ .Prompt }}"\n'
        )
        return httpx.Response(200, json={"modelfile": modelfile})

    monkeypatch.setattr(installer.httpx, "post", fake_post_match)
    assert is_artemis_4b_up_to_date("http://127.0.0.1:11434/v1") is True
    assert post_calls == [
        ("http://127.0.0.1:11434/api/show", {"model": "artemis-4b"}, False)
    ]

    # Farklı özet -> eski (False)
    monkeypatch.setattr(
        installer.httpx,
        "post",
        lambda *_a, **_kw: httpx.Response(
            200,
            json={"modelfile": f"FROM /usr/share/ollama/.ollama/models/blobs/sha256-{old_sha}\n"},
        ),
    )
    assert is_artemis_4b_up_to_date() is False

    # Ollama hatası / ayrıştırılamayan yanıt -> bilinmiyor (None, eski değil)
    def raise_connect(*_a: Any, **_kw: Any) -> httpx.Response:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(installer.httpx, "post", raise_connect)
    assert is_artemis_4b_up_to_date() is None

    for bad_response in (
        httpx.Response(404, json={"error": "not found"}),
        httpx.Response(500, text="server error"),
        httpx.Response(200, text="not-json"),
        httpx.Response(200, json=["unexpected-list"]),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"modelfile": "# FROM /blobs/sha256-" + old_sha + "\n"}),
        httpx.Response(200, json={"modelfile": "FROM qwen3:4b\n"}),
        httpx.Response(200, json={"modelfile": "FROM /blobs/sha256-1234\n"}),
    ):
        monkeypatch.setattr(
            installer.httpx, "post", lambda *_a, _r=bad_response, **_kw: _r
        )
        assert is_artemis_4b_up_to_date() is None

    # Yerel olmayan adresler hiç istek atmadan None döner
    def unexpected_post(*_a: Any, **_kw: Any) -> httpx.Response:
        raise AssertionError("Yerel olmayan adrese /api/show isteği gitmemeli")

    monkeypatch.setattr(installer.httpx, "post", unexpected_post)
    assert is_artemis_4b_up_to_date("https://example.com:11434") is None
    assert is_artemis_4b_up_to_date("http://192.168.1.50:11434") is None
    assert is_artemis_4b_up_to_date("https://127.0.0.1:11434") is None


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
                headers={"location": f"https://cdn-lfs.hf.co/{ARTEMIS_4B_FILENAME}"},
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
    assert list(tmp_path.glob("*.tmp")) == []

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
    assert list(tmp_path.glob("*.tmp")) == []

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
    assert list(tmp_path.glob("*.tmp")) == []

    # 3. İptalde .tmp temizlenir
    with pytest.raises(ValueError, match="iptal"):
        download_artemis_4b_gguf(tmp_path, cancelled=lambda: True)
    assert list(tmp_path.glob("*.tmp")) == []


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
    assert list(tmp_path.glob("*.tmp")) == []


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
    ran: list[tuple[list[str], bool, object, object]] = []
    statuses: list[str] = []

    def fake_popen(cmd: list[str], **kwargs: Any) -> _FakePopen:
        ran.append((cmd, bool(kwargs.get("shell")), kwargs.get("stdout"), kwargs.get("stderr")))
        return _FakePopen(poll_results=[0], returncode=0)

    monkeypatch.setattr(installer.subprocess, "Popen", fake_popen)
    result = install_artemis_4b(tmp_path, status=statuses.append)
    assert result == gguf
    assert (tmp_path / "Modelfile").is_file()
    assert ran == [
        (
            [str(exe), "create", "artemis-4b", "-f", str(tmp_path / "Modelfile")],
            False,
            subprocess.DEVNULL,
            subprocess.DEVNULL,
        )
    ]
    assert statuses == ["Model indiriliyor...", "Ollama'ya kaydediliyor..."]

    monkeypatch.setattr(
        installer.subprocess,
        "Popen",
        lambda _cmd, **_kw: _FakePopen(poll_results=[2], returncode=2),
    )
    with pytest.raises(RuntimeError, match="çıkış kodu 2"):
        install_artemis_4b(tmp_path)


def test_install_artemis_4b_cancel_during_create_terminates_process(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    gguf = tmp_path / ARTEMIS_4B_FILENAME
    gguf.write_bytes(b"gguf")
    exe = tmp_path / "ollama.exe"
    exe.write_bytes(b"exe")
    monkeypatch.setattr(installer, "download_artemis_4b_gguf", lambda *_a, **_kw: gguf)
    monkeypatch.setattr(installer, "find_ollama_executable", lambda: exe)
    monkeypatch.setattr(installer, "ensure_ollama_running", lambda _url: True)
    monkeypatch.setattr(installer.time, "sleep", lambda _s: None)

    proc = _FakePopen(poll_results=[None, None, None], returncode=0)
    cancel_now = False

    def fake_popen(_cmd: list[str], **_kwargs: Any) -> _FakePopen:
        nonlocal cancel_now
        cancel_now = True
        return proc

    monkeypatch.setattr(installer.subprocess, "Popen", fake_popen)
    with pytest.raises(ValueError, match="Kurulum iptal edildi"):
        install_artemis_4b(tmp_path, cancelled=lambda: cancel_now)
    assert proc.terminated is True
    assert proc.killed is False


def test_install_artemis_4b_create_timeout_kills_unresponsive_process(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    gguf = tmp_path / ARTEMIS_4B_FILENAME
    gguf.write_bytes(b"gguf")
    exe = tmp_path / "ollama.exe"
    exe.write_bytes(b"exe")
    monkeypatch.setattr(installer, "download_artemis_4b_gguf", lambda *_a, **_kw: gguf)
    monkeypatch.setattr(installer, "find_ollama_executable", lambda: exe)
    monkeypatch.setattr(installer, "ensure_ollama_running", lambda _url: True)
    monkeypatch.setattr(installer, "_OLLAMA_CREATE_TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(installer.time, "sleep", lambda _s: None)
    ticks = iter([100.0, 102.0])
    monkeypatch.setattr(installer.time, "monotonic", lambda: next(ticks, 102.0))

    proc = _FakePopen(poll_results=[None, None], returncode=0, wait_timeout_once=True)
    monkeypatch.setattr(installer.subprocess, "Popen", lambda _cmd, **_kw: proc)
    with pytest.raises(RuntimeError, match="zaman aşımına uğradı"):
        install_artemis_4b(tmp_path)
    assert proc.terminated is True
    assert proc.killed is True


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
    started: list[tuple[str, float]] = []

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

    def fake_ensure_ollama(url: str, *, timeout_s: float = 8.0) -> bool:
        started.append((url, timeout_s))
        return True

    monkeypatch.setattr(providers, "ensure_ollama_running", fake_ensure_ollama)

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
    assert attempts == 2 and len(started) == 1 and 0 < started[0][1] <= 5.0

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
    assert attempts == 2 and len(started) == 1 and 0 < started[0][1] <= 5.0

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

    # https://127.0.0.1:11434 yerel otomatik başlatma için geçerli değildir
    attempts = 0
    started.clear()
    https_local = Settings(
        workspace=tmp_path,
        state_dir=tmp_path / "s",
        audit_path=tmp_path / "a.jsonl",
        endpoints={
            "ollama_tls": EndpointConfig(base_url="https://127.0.0.1:11434/v1", api_key=False)
        },
    )
    https_model = ModelConfig(
        provider="openai_compatible",
        endpoint="ollama_tls",
        model="artemis-4b:latest",
        input_per_million=0,
        output_per_million=0,
    )
    with pytest.raises(RetryableProviderError):
        await OpenAICompatibleProvider(https_local, https_model).complete(
            [Message(role="user", content="selam")], [], timeout=5
        )
    assert started == []


async def test_provider_autostart_respects_remaining_timeout_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, float]] = []

    def fake_ensure(url: str, *, timeout_s: float = 8.0) -> bool:
        calls.append((url, timeout_s))
        return False

    monkeypatch.setattr(providers, "ensure_ollama_running", fake_ensure)

    class _FailClient:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FailClient:
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def post(self, _url: str, **_kwargs: Any) -> httpx.Response:
            raise httpx.ConnectError("refused")

    monkeypatch.setattr(providers.httpx, "AsyncClient", _FailClient)
    ticks = iter([10.0, 10.0, 10.5])
    monkeypatch.setattr(providers.time, "monotonic", lambda: next(ticks, 10.5))
    with pytest.raises(RetryableProviderError):
        await providers._post("http://127.0.0.1:11434/api/chat", {}, {}, timeout=2.0)
    assert calls == [("http://127.0.0.1:11434/api/chat", pytest.approx(1.5))]

    calls.clear()
    ticks_big = iter([10.0, 10.0, 10.5])
    monkeypatch.setattr(providers.time, "monotonic", lambda: next(ticks_big, 10.5))
    with pytest.raises(RetryableProviderError):
        await providers._post("http://127.0.0.1:11434/api/chat", {}, {}, timeout=20.0)
    assert calls == [("http://127.0.0.1:11434/api/chat", 8.0)]

    calls.clear()
    ticks_expired = iter([10.0, 10.0, 13.0])
    monkeypatch.setattr(providers.time, "monotonic", lambda: next(ticks_expired, 13.0))
    with pytest.raises(RetryableProviderError):
        await providers._post("http://127.0.0.1:11434/api/chat", {}, {}, timeout=2.0)
    assert calls == []


def test_build_window_autostarts_ollama_only_when_not_demo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop import app as desktop_app
    from artemis.channels.desktop import bridge as desktop_bridge
    from artemis.channels.desktop.demo import create_demo_parts
    from artemis.channels.desktop.settings_panel import SettingsPanel
    from artemis.channels.runtime import create_runtime as real_create_runtime
    from tests.test_desktop_gui import _close_cleanly

    qt_app = QApplication.instance() or QApplication([])
    cfg = _base_config(tmp_path)
    register_artemis_4b_in_config(cfg, set_primary=True)

    called: list[str] = []
    started = threading.Event()

    def fake_ensure_ollama(url: str = OLLAMA_DEFAULT_BASE_URL) -> bool:
        called.append(url)
        started.set()
        return True

    monkeypatch.setattr(installer, "ensure_ollama_running", fake_ensure_ollama)
    monkeypatch.setattr(installer, "is_artemis_4b_up_to_date", lambda _url: True)

    demo_win = desktop_app.build_window(cfg, demo=True, app=qt_app)
    _close_cleanly(qt_app, demo_win)
    assert called == []

    monkeypatch.setattr(SettingsPanel, "_refresh_devices", lambda _self, _settings: None)

    def fake_create_runtime(
        path: Path, approve: Any, *, on_record: Any = None, **_kwargs: Any
    ) -> Any:
        settings, provider, registry, audit = create_demo_parts(tmp_path / "rt", on_record)
        return real_create_runtime(
            path,
            approve,
            settings=settings,
            provider=provider,
            registry=registry,
            audit=audit,
        )

    monkeypatch.setattr(desktop_bridge, "create_runtime", fake_create_runtime)

    real_win = desktop_app.build_window(cfg, demo=False, app=qt_app)
    try:
        assert started.wait(timeout=5.0)
    finally:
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
    deadline = time.monotonic() + 10.0  # sabit tur sayısı yavaş CI'da iş parçacığını beklemiyordu
    while not installed_hits and time.monotonic() < deadline:
        qt_app.processEvents()
        time.sleep(0.01)
    assert installed_hits == [1]
    assert box.progress_bar.value() == 100
    assert box.install_button.isEnabled()
    box.shutdown()
    box.deleteLater()


def test_local_model_box_update_check_offers_without_auto_download(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop.local_model_box import LocalModelBox

    qt_app = QApplication.instance() or QApplication([])
    install_calls: list[int] = []

    def fake_installer(*_a: Any, **_kw: Any) -> Path:
        install_calls.append(1)
        return tmp_path / ARTEMIS_4B_FILENAME

    box = LocalModelBox(demo=False, installer=fake_installer)
    offered: list[int] = []
    box.update_available.connect(lambda: offered.append(1))

    # Güncel veya bilinmiyor iken güncelleme önerilmez
    for status in (True, None):
        checked = threading.Event()

        def fake_check(
            _url: str,
            _res: bool | None = status,
            _ev: threading.Event = checked,
        ) -> bool | None:
            _ev.set()
            return _res

        monkeypatch.setattr(installer, "is_artemis_4b_up_to_date", fake_check)
        box.check_for_update()
        assert checked.wait(timeout=5.0)
        deadline = time.monotonic() + 5.0
        while box._check_thread is not None and time.monotonic() < deadline:
            qt_app.processEvents()
            time.sleep(0.01)
        assert offered == []
        assert box.install_button.text() == "artemis-4b indir ve kur"

    # Eski sürümde kullanıcıya sunulur ama sessiz indirme başlamaz
    monkeypatch.setattr(installer, "is_artemis_4b_up_to_date", lambda _url: False)
    box.check_for_update()
    deadline = time.monotonic() + 5.0
    while not offered and time.monotonic() < deadline:
        qt_app.processEvents()
        time.sleep(0.01)
    assert offered == [1]
    assert install_calls == []
    assert box.install_button.text() == "artemis-4b güncelle"
    assert "2.5 GB" in box.status_label.text()

    # Kullanıcı açıkça başlattığında kurulum çalışır ve düğme normale döner
    installed_hits: list[int] = []
    box.installed.connect(lambda: installed_hits.append(1))
    box.start_install()
    deadline = time.monotonic() + 5.0
    while not installed_hits and time.monotonic() < deadline:
        qt_app.processEvents()
        time.sleep(0.01)
    assert install_calls == [1]
    assert box.install_button.text() == "artemis-4b indir ve kur"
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

    monkeypatch.setattr(credentials, "load_into_environment", lambda: None)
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


def test_cli_model_install_hides_raw_yaml_and_validation_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    leak_marker = "SAHTE-GIZLI-ANAHTAR-999"
    monkeypatch.setattr(
        installer, "install_artemis_4b", lambda **_kw: tmp_path / ARTEMIS_4B_FILENAME
    )

    bad_yaml = tmp_path / "broken.yaml"
    bad_yaml.write_text(f"primary_model: [{leak_marker}\n", encoding="utf-8")
    assert cli.install_local_model(bad_yaml) == 1
    err_yaml = capsys.readouterr().err
    assert leak_marker not in err_yaml
    assert "Error" in err_yaml

    bad_cfg = tmp_path / "invalid.yaml"
    bad_cfg.write_text(
        yaml.safe_dump({"primary_model": "x", "daily_budget_usd": leak_marker}),
        encoding="utf-8",
    )
    assert cli.install_local_model(bad_cfg) == 1
    err_val = capsys.readouterr().err
    assert leak_marker not in err_val
    assert "ValidationError" in err_val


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

    def fake_popen(_cmd: list[str], **kwargs: Any) -> _FakePopen:
        assert kwargs.get("shell", False) is False
        envs.append(kwargs["env"])
        return _FakePopen(poll_results=[0], returncode=0)

    checks = iter([False, False, False, True])
    monkeypatch.setattr(installer, "is_ollama_running", lambda _url: next(checks, True))
    monkeypatch.setattr(installer.time, "sleep", lambda _s: None)
    monkeypatch.setattr(installer.subprocess, "Popen", fake_popen)
    assert ensure_ollama_running(OLLAMA_DEFAULT_BASE_URL, timeout_s=2.0) is True

    gguf = tmp_path / ARTEMIS_4B_FILENAME
    gguf.write_bytes(b"gguf")
    monkeypatch.setattr(installer, "download_artemis_4b_gguf", lambda *_a, **_kw: gguf)
    monkeypatch.setattr(installer, "ensure_ollama_running", lambda _url: True)
    install_artemis_4b(tmp_path)

    assert len(envs) == 2
    for env in envs:
        assert not {"OPENROUTER_API_KEY", "TELEGRAM_BOT_TOKEN", "OLLAMA_API_KEY"} & set(env)
        assert env["OLLAMA_MODELS"] == str(tmp_path / "models")


def test_ollama_serve_keeps_hidden_console(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """DETACHED_PROCESS, CREATE_NO_WINDOW'u geçersiz kılıp açılışta cmd pencereleri açtırıyordu."""
    spawned: dict[str, int] = {}
    states = iter([False, False, True])
    monkeypatch.setattr(installer.os, "name", "nt")
    monkeypatch.setattr(installer.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(installer.subprocess, "DETACHED_PROCESS", 0x00000008, raising=False)
    monkeypatch.setattr(installer, "is_ollama_running", lambda _url: next(states))
    monkeypatch.setattr(installer, "find_ollama_executable", lambda: tmp_path / "ollama.exe")
    monkeypatch.setattr(installer, "_ollama_environment", dict)
    monkeypatch.setattr(installer.subprocess, "Popen", lambda _args, **kw: spawned.update(kw))
    assert ensure_ollama_running(OLLAMA_DEFAULT_BASE_URL, timeout_s=1.0) is True
    assert spawned["creationflags"] == 0x08000000


@pytest.mark.parametrize(
    "role",
    [
        None,
        {"primary_model": "yerel"},
        {"hard_model": "yerel"},
        {"fallback_model": "yerel"},
        {"computer_use": {"model": "yerel"}},
        {"computer_use": {"planner_model": "yerel"}},
        {"computer_use": {"fallback_models": ["yerel"]}},
    ],
)
@pytest.mark.parametrize("native", [True, False])
def test_startup_wakes_ollama_only_for_assigned_roles(
    tmp_path: Path, role: dict[str, Any] | None, native: bool
) -> None:
    """Listede duran ama hiçbir rolde olmayan yerel model açılışta Ollama başlatmaz."""
    cfg = _base_config(tmp_path, primary="bulut-model")
    raw = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    raw["endpoints"]["ollama"] = {"base_url": "http://127.0.0.1:11434/v1", "api_key": False}
    raw["models"]["yerel"] = {
        **({"provider": "ollama"} if native else
           {"provider": "openai_compatible", "endpoint": "ollama"}),
        "model": "qwen3:4b",
        "input_per_million": "0",
        "output_per_million": "0",
    }
    raw.update(role or {})
    cfg.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    expected = "http://127.0.0.1:11434" + ("" if native else "/v1")
    assert installer.local_ollama_startup_url(cfg) == (expected if role else None)


def _fake_ollama_create(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[list[str]]:
    commands: list[list[str]] = []

    def fake_popen(cmd: list[str], **_kw: Any) -> _FakePopen:
        commands.append(cmd)
        return _FakePopen(poll_results=[0], returncode=0)

    monkeypatch.setattr(installer, "find_ollama_executable", lambda: tmp_path / "ollama.exe")
    monkeypatch.setattr(installer, "ensure_ollama_running", lambda _url: True)
    monkeypatch.setattr(installer.subprocess, "Popen", fake_popen)
    return commands


def test_install_artemis_vlm_4b_downloads_both_files_and_creates_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    payloads = {"dil.gguf": b"a" * 300, "mmproj.gguf": b"b" * 100}
    monkeypatch.setattr(
        installer,
        "ARTEMIS_VLM_4B_FILES",
        tuple((n, hashlib.sha256(d).hexdigest(), len(d)) for n, d in payloads.items()),
    )
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, content=payloads[request.url.path.rsplit("/", 1)[1]])

    _mock_hf_client(monkeypatch, handler)
    commands = _fake_ollama_create(monkeypatch, tmp_path)
    progress: list[tuple[int, int | None]] = []
    installer.install_artemis_vlm_4b(tmp_path, progress=lambda d, n: progress.append((d, n)))

    root = "/ArtemisUmut/artemis-vlm-4b-GGUF/resolve/main/"
    assert asked == [root + "dil.gguf", root + "mmproj.gguf"]
    assert progress == [(300, 400), (400, 400)]  # iki dosya tek çubukta ilerler
    assert commands[0][1:3] == ["create", "artemis-vlm-4b"]
    modelfile = (tmp_path / "Modelfile").read_text(encoding="utf-8")
    assert [line.rsplit("/", 1)[1] for line in modelfile.splitlines()[:2]] == [
        'dil.gguf"', 'mmproj.gguf"',
    ]
    assert "RENDERER qwen3-vl-instruct" in modelfile and "PARAMETER num_ctx 8192" in modelfile


def test_install_artemis_vlm_4b_stops_when_second_file_is_corrupt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    good = hashlib.sha256(b"iyi").hexdigest()
    monkeypatch.setattr(
        installer, "ARTEMIS_VLM_4B_FILES", (("dil.gguf", good, 3), ("mmproj.gguf", "0" * 64, 3))
    )
    _mock_hf_client(monkeypatch, lambda _request: httpx.Response(200, content=b"iyi"))
    commands = _fake_ollama_create(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="SHA-256"):
        installer.install_artemis_vlm_4b(tmp_path)
    assert commands == []
    assert not (tmp_path / "mmproj.gguf").exists()


def test_register_artemis_vlm_4b_adds_model_without_any_role(tmp_path: Path) -> None:
    cfg = _base_config(tmp_path, primary="mevcut")
    installer.register_artemis_vlm_4b_in_config(cfg)
    settings = load_settings(cfg)
    model = settings.models["artemis-vlm-4b"]
    assert (model.provider, model.context_window) == ("ollama", 8192)
    assert settings.primary_model == "mevcut"
    assert (settings.computer_use.model, settings.computer_use.planner_model) == ("", "")

    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))  # var olan kayda dokunulmaz
    data["models"]["artemis-vlm-4b"]["context_window"] = 16384
    cfg.write_text(yaml.safe_dump(data), encoding="utf-8")
    installer.register_artemis_vlm_4b_in_config(cfg)
    assert load_settings(cfg).models["artemis-vlm-4b"].context_window == 16384

    empty = _base_config(tmp_path)  # beyin seçilmemişse görsel model beyin yapılmaz
    installer.register_artemis_vlm_4b_in_config(empty)
    assert load_settings(empty).primary_model == ""


def test_register_artemis_vlm_4b_with_remote_ollama_uses_local_endpoint(tmp_path: Path) -> None:
    cfg = _base_config(tmp_path)
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    data["ollama_base_url"] = "https://gpu.example.com"
    cfg.write_text(yaml.safe_dump(data), encoding="utf-8")
    installer.register_artemis_vlm_4b_in_config(cfg)
    settings = load_settings(cfg)
    model = settings.models["artemis-vlm-4b"]
    assert (model.provider, model.endpoint) == ("openai_compatible", "ollama")
    assert settings.endpoints["ollama"].base_url == "http://127.0.0.1:11434/v1"
    assert model.relative_coords


def test_local_model_texts_survive_live_language_switch() -> None:
    from artemis.i18n import retarget

    for name in ("artemis-4b", "artemis-vlm-4b"):
        for turkish, english in (
            (f"Yerel model: {name}", f"Local model: {name}"),
            (f"{name} indir ve kur", f"Download and install {name}"),
        ):
            assert retarget(turkish, "en") == english
            assert retarget(english, "tr") == turkish


def test_visual_model_uses_relative_coords_on_every_endpoint() -> None:
    def model(name: str, provider: str = "openai_compatible") -> ModelConfig:
        endpoint = "ollama" if provider == "openai_compatible" else None
        return ModelConfig.model_validate(
            {"provider": provider, "endpoint": endpoint, "model": name,
             "input_per_million": "0", "output_per_million": "0"}
        )

    assert model("artemis-vlm-4b:latest").relative_coords
    assert model("artemis-vlm-4b", "ollama").relative_coords
    assert not model("artemis-4b:latest").relative_coords
    assert not model("haiku 5-5").relative_coords


def test_cli_installs_visual_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _base_config(tmp_path, primary="mevcut")
    monkeypatch.setattr(credentials, "load_into_environment", lambda: None)
    monkeypatch.setattr(installer, "install_artemis_vlm_4b", lambda **_kw: tmp_path)
    monkeypatch.setattr(
        sys, "argv", ["artemis", "model", "install", "artemis-vlm-4b", "--config", str(cfg)]
    )
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    settings = load_settings(cfg)
    assert "artemis-vlm-4b" in settings.models and settings.primary_model == "mevcut"
    assert "artemis-vlm-4b kuruldu" in capsys.readouterr().out


def test_settings_page_installs_visual_model(tmp_path: Path) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop.provider_section import ProviderSection

    qt_app = QApplication.instance() or QApplication([])
    cfg = _base_config(tmp_path, primary="mevcut")
    section = ProviderSection(cfg)
    box = section.screen_model_box
    assert box._installer is installer.install_artemis_vlm_4b
    assert box.install_button.text() == "artemis-vlm-4b indir ve kur"
    assert "3.3 GB" in box.info_label.text()
    changed: list[int] = []
    section.changed.connect(lambda: changed.append(1))
    box._on_finished_ok()  # indirme iş parçacığı başarıyla bitti
    qt_app.processEvents()
    settings = load_settings(cfg)
    assert changed == [1]
    assert "artemis-vlm-4b" in settings.models and "artemis-4b" not in settings.models
    assert '"Bilgisayar"' in box.status_label.text()

    cfg.write_text("models: [bozuk\n", encoding="utf-8")
    box._on_finished_ok()
    assert changed == [1]
    assert "Kuruldu" not in box.status_label.text()  # kayıt yazılamadı, başarı görünmesin
    section.shutdown()
    section.deleteLater()
