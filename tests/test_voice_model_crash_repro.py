"""Ses modeli yöneticisi ve Ayarlar QThread ömür sonu çökme yeniden üretim/regresyon testleri.

Özellikle PySide6 6.12 / Qt6Core.dll üzerinde 0xc0000409 (`QThread: Destroyed while thread is
still running`) üreten yollar offscreen Qt ile sınanır.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
import yaml

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _write_config(tmp_path: Path) -> Path:
    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({"workspace": str(tmp_path)}), encoding="utf-8")
    return cfg


def _missing_ema_entry():
    from artemis.channels.voice.model_health import EMA_ENTRY_ID, VoiceModelEntry

    return VoiceModelEntry(
        id=EMA_ENTRY_ID,
        family="ema",
        name="ema",
        label="EMA ses motoru (Türkçe, yerel)",
        path=None,
        size_bytes=0,
        status="missing",
        integrity="missing",
        bundled=False,
        can_download=True,
        can_clean=False,
        active=True,
        detail="Kurulu değil",
        language="tr",
    )


def test_model_manager_close_and_destroy_during_slow_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uzun `_ModelOpThread` sürerken kartın kapatılması ve yok edilmesi çökmez."""
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop.voice_model_manager import VoiceModelManagerWidget
    from artemis.channels.voice.model_health import EMA_ENTRY_ID

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("artemis.channels.desktop.thread_shutdown.DEFAULT_WAIT_MS", 30)
    cfg = _write_config(tmp_path)
    entry = _missing_ema_entry()

    # 1) close() + deleteLater() sırasında çalışan iş parçacığı ayrılır, sonra temiz biter.
    started = threading.Event()
    release = threading.Event()

    def slow_download(_eid: str, _cfg: Path):
        started.set()
        release.wait(5)
        return entry

    widget = VoiceModelManagerWidget(
        cfg,
        inventory_fn=lambda _p: [entry],
        download_fn=slow_download,
    )
    assert widget.trigger_download(EMA_ENTRY_ID)
    assert started.wait(3)
    thread = widget._thread
    assert thread is not None and thread.isRunning()
    widget.close()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    release.set()
    assert thread.wait(3000)
    app.processEvents()

    # 2) close() olmadan doğrudan deleteLater() + ilerleme sinyalleri akarken çökmez.
    started2 = threading.Event()
    release2 = threading.Event()

    def slow_progress(report):
        started2.set()
        for step in range(1, 50):
            report(step * 1024, 50 * 1024)
            if step == 25:
                release2.wait(5)
        return [entry], "tamam"

    widget2 = VoiceModelManagerWidget(cfg, inventory_fn=lambda _p: [entry])
    assert widget2._start_task(
        "download", "İndiriliyor…", lambda: ([entry], "ok"), progress_work=slow_progress
    )
    assert started2.wait(3)
    thread2 = widget2._thread
    assert thread2 is not None and thread2.isRunning()
    widget2.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    release2.set()
    assert thread2.wait(3000)
    app.processEvents()


def test_settings_panel_runtime_rebuild_and_tab_switch_during_slow_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ayarlar yenilenirken (runtime yeniden kurulumu) çalışan kurulum işi kesilmeden sürer."""
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop import voice_model_manager as vmm_mod
    from artemis.channels.desktop.settings_panel import SettingsPanel
    from artemis.channels.voice import stt_catalog

    app = QApplication.instance() or QApplication([])
    entry = _missing_ema_entry()
    monkeypatch.setattr(stt_catalog, "installed_path", lambda _n: None)
    monkeypatch.setattr(vmm_mod, "inventory_voice_models", lambda _p: [entry])

    cfg = _write_config(tmp_path)
    panel = SettingsPanel(cfg)
    try:
        if panel.voice_model_manager._thread is not None:
            assert panel.voice_model_manager._thread.wait(5000)
        if panel.gpu_probe is not None:
            assert panel.gpu_probe.wait(5000)
        app.processEvents()

        started = threading.Event()
        release = threading.Event()

        def slow_progress(report):
            started.set()
            for step in range(1, 40):
                report(step * 1024 * 1024, 40 * 1024 * 1024)
            release.wait(5)
            return [entry], "EMA indirildi ve hazır."

        mgr = panel.voice_model_manager
        assert mgr._start_task(
            "download", "İndiriliyor…", lambda: ([entry], "ok"), progress_work=slow_progress
        )
        assert started.wait(3)
        running_thread = mgr._thread
        assert running_thread is not None and running_thread.isRunning()

        # Ayarlardan çıkıp geri girme + runtime yeniden kurulumunda çağrılan panel.refresh().
        for _ in range(3):
            panel.begin_session()
            panel.refresh()
            app.processEvents()
            assert mgr._thread is running_thread
            assert running_thread.isRunning()

        release.set()
        assert running_thread.wait(3000)
        app.processEvents()
        assert "hazır" in mgr.status_label.text().lower()
    finally:
        panel.finish_inventory()
        panel.deleteLater()
        app.processEvents()


def test_settings_panel_github_and_stt_threads_survive_destroy_without_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`GitHubSync`, `SttDownload` ve `UpdateCheckThread` ebeveyn yıkımında 0xc0000409 üretmez."""
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop import voice_model_manager as vmm_mod
    from artemis.channels.desktop.settings_panel import SettingsPanel
    from artemis.channels.desktop.update_section import UpdateSection
    from artemis.channels.voice import stt_catalog
    from artemis.tools.github_repos import SyncReport
    from artemis.update_check import UpdateResult

    app = QApplication.instance() or QApplication([])
    entry = _missing_ema_entry()
    monkeypatch.setattr(stt_catalog, "installed_path", lambda _n: None)
    monkeypatch.setattr(vmm_mod, "inventory_voice_models", lambda _p: [entry])
    cfg = _write_config(tmp_path)

    # 1) GitHubSync + SttDownload çalışırken SettingsPanel close() olmadan yıkılır.
    gh_started = threading.Event()
    stt_started = threading.Event()
    release = threading.Event()

    def slow_sync(*_args: object) -> SyncReport:
        gh_started.set()
        release.wait(5)
        return SyncReport()

    def slow_stt(_name: str) -> Path:
        stt_started.set()
        release.wait(5)
        return tmp_path

    monkeypatch.setattr(stt_catalog, "download", slow_stt)
    panel = SettingsPanel(cfg, github_sync=slow_sync)
    if panel.voice_model_manager._thread is not None:
        assert panel.voice_model_manager._thread.wait(5000)
    if panel.gpu_probe is not None:
        assert panel.gpu_probe.wait(5000)
    app.processEvents()

    panel.github_owner.setText("octocat")
    panel.repos_dir.setText(str(tmp_path / "repos"))
    panel.run_github_sync(auto=False)
    panel._stt_installed = {c.name: None for c in stt_catalog.CATALOG}
    panel._populate_stt_choices(stt_catalog.CATALOG[0].name)
    panel._download_stt()

    assert gh_started.wait(3)
    assert stt_started.wait(3)
    gh_thread = panel.github
    stt_thread = panel.stt_download_thread
    assert gh_thread is not None and gh_thread.parent() is None
    assert stt_thread is not None and stt_thread.parent() is None

    panel.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    release.set()
    assert gh_thread.wait(3000)
    assert stt_thread.wait(3000)
    app.processEvents()

    # 2) UpdateCheckThread çalışırken UpdateSection close() olmadan yıkılır.
    upd_started = threading.Event()
    upd_release = threading.Event()

    def slow_check() -> UpdateResult:
        upd_started.set()
        upd_release.wait(5)
        return UpdateResult(status="current", latest="", url="", message="Güncel.")

    section = UpdateSection(check=slow_check)
    section.check_button.click()
    assert upd_started.wait(3)
    upd_thread = section._thread
    assert upd_thread is not None and upd_thread.parent() is None
    section.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    upd_release.set()
    assert upd_thread.wait(3000)
    app.processEvents()


def test_atexit_drains_detached_cooperative_thread_without_abort(tmp_path: Path) -> None:
    """Süreç çıkarken ayrılmış ama kesintiye uyan QThread 0xc0000409 ile çökmez."""
    repo_root = Path(__file__).resolve().parent.parent
    script = tmp_path / "exit_drain_probe.py"
    script.write_text(
        "import os, time\n"
        "os.environ['QT_QPA_PLATFORM'] = 'offscreen'\n"
        "# QApplication'dan önce içe aktar: LIFO atexit yeniden kaydını da sınar.\n"
        "from artemis.channels.desktop import thread_shutdown as ts\n"
        "from PySide6.QtCore import QThread\n"
        "from PySide6.QtWidgets import QApplication\n"
        "app = QApplication([])\n"
        "class Coop(QThread):\n"
        "    def run(self):\n"
        "        for _ in range(200):\n"
        "            if self.isInterruptionRequested():\n"
        "                return\n"
        "            time.sleep(0.01)\n"
        "t = Coop()\n"
        "ts.start_unparented(t)\n"
        "t2 = Coop()\n"
        "t2.start()\n"
        "time.sleep(0.02)\n"
        "ts.shutdown_thread(t2, wait_ms=0)\n"
        "time.sleep(0.03)\n",
        encoding="utf-8",
    )
    existing_pp = os.environ.get("PYTHONPATH", "")
    py_path = f"{repo_root}{os.pathsep}{existing_pp}" if existing_pp else str(repo_root)
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": py_path}
    proc = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        env=env,
        timeout=20,
    )
    assert proc.returncode == 0, f"returncode={proc.returncode}, stderr={proc.stderr}"


def test_window_close_during_slow_inventory_exits_cleanly(tmp_path: Path) -> None:
    """Yavaş envanter taraması sürerken pencere kapanıp süreç çıkınca 0xc0000409 olmaz."""
    repo_root = Path(__file__).resolve().parent.parent
    script = tmp_path / "window_slow_inventory_probe.py"
    cfg = _write_config(tmp_path)
    script.write_text(
        "import os, time\n"
        "from pathlib import Path\n"
        "os.environ['QT_QPA_PLATFORM'] = 'offscreen'\n"
        "# Özellikle QApplication'dan ÖNCE içe aktar: test_ux_narrow ile aynı sıralama.\n"
        "from artemis.channels.desktop.app import build_window\n"
        "from artemis.channels.desktop import voice_model_manager as vmm\n"
        "from PySide6.QtCore import QThread\n"
        "from PySide6.QtWidgets import QApplication\n"
        "def slow_inventory(_cfg, *, cancelled=None):\n"
        "    for _ in range(400):\n"
        "        cur = QThread.currentThread()\n"
        "        if (cancelled and cancelled()) or (cur and cur.isInterruptionRequested()):\n"
        "            return []\n"
        "        time.sleep(0.01)\n"
        "    return []\n"
        "vmm.inventory_voice_models = slow_inventory\n"
        "app = QApplication([])\n"
        f"window = build_window(Path({str(cfg)!r}), demo=True, app=app)\n"
        "time.sleep(0.05)\n"
        "window._request_exit()\n"
        "for _ in range(400):\n"
        "    if window.bridge.stopped:\n"
        "        break\n"
        "    app.processEvents()\n",
        encoding="utf-8",
    )
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": str(repo_root)}
    proc = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        env=env,
        timeout=20,
    )
    assert proc.returncode == 0, f"returncode={proc.returncode}, stderr={proc.stderr}"


def test_ema_size_cache_avoids_repeated_walk_and_honors_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EMA boyut önbelleği tekrarlı ağaç taramasını atlar; kesme isteğinde hızla durur."""
    from artemis.channels.voice import ema_addon, model_inventory
    from artemis.config.paths import ema_addon_size_file, ema_sidecar_executable
    from artemis.config.settings import Settings

    ema_dir = tmp_path / "engines" / "ema"
    ema_dir.mkdir(parents=True)
    exe = ema_sidecar_executable(ema_dir)
    exe.write_bytes(b"E" * 2048)
    (ema_dir / "weights.bin").write_bytes(b"W" * 4096)

    walk_calls = 0
    real_compute = ema_addon.compute_dir_size_bytes

    def counting_compute(path: Path, *, cancelled=None) -> int:
        nonlocal walk_calls
        walk_calls += 1
        return real_compute(path, cancelled=cancelled)

    monkeypatch.setattr(model_inventory, "compute_dir_size_bytes", counting_compute)

    first = model_inventory._ema_entry(Settings(), ema_dir)
    assert first.size_bytes == 2048 + 4096
    assert walk_calls == 1
    assert ema_addon_size_file(ema_dir).is_file()

    # İkinci envanter ağaç yürüyüşü yapmadan önbellekten döner.
    second = model_inventory._ema_entry(Settings(), ema_dir)
    assert second.size_bytes == 2048 + 4096
    assert walk_calls == 1

    # Yürütülebilir dosya değişince önbellek geçersiz kalır ve yeniden hesaplanır.
    exe.write_bytes(b"E" * 3072)
    third = model_inventory._ema_entry(Settings(), ema_dir)
    assert third.size_bytes == 3072 + 4096
    assert walk_calls == 2

    # Kesme isteği varsa hesaplama erken durur ve 0 döner.
    assert real_compute(ema_dir, cancelled=lambda: True) == 0


def test_github_sync_and_cloud_fetch_run_twice_after_delete_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`start_unparented` bitince C++ QThread silinse bile GitHub eşitleme ve bulut STT 2. kez çalışır."""
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop import (
        provider_section,
        voice_model_manager as vmm_mod,
    )
    from artemis.channels.desktop.settings_panel import SettingsPanel
    from artemis.channels.voice import stt_catalog
    from artemis.tools.github_repos import SyncReport

    app = QApplication.instance() or QApplication([])
    entry = _missing_ema_entry()
    monkeypatch.setattr(stt_catalog, "installed_path", lambda _n: None)
    monkeypatch.setattr(vmm_mod, "inventory_voice_models", lambda _p: [entry])

    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        yaml.safe_dump(
            {
                "workspace": str(tmp_path),
                "endpoints": {
                    "bulut": {
                        "base_url": "https://api.example.com/v1",
                        "api_key": False,
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    gh_calls: list[str] = []
    probe_calls: list[str] = []

    def fake_sync(owner: str, *_args: object) -> SyncReport:
        gh_calls.append(owner)
        return SyncReport(cloned=["repo-a"])

    def fake_probe(url: str, _key: str | None) -> tuple[str, list[str]]:
        probe_calls.append(url)
        return "Bağlantı tamam, 1 model bulundu.", ["whisper-1"]

    monkeypatch.setattr(provider_section, "probe_models", fake_probe)

    panel = SettingsPanel(cfg, github_sync=fake_sync)
    try:
        if panel.voice_model_manager._thread is not None:
            assert panel.voice_model_manager._thread.wait(5000)
        if panel.gpu_probe is not None:
            assert panel.gpu_probe.wait(5000)
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
        assert panel.gpu_probe is None

        # 1) GitHubSync iki kez art arda; arada DeferredDelete C++ nesnesini gerçekten siler.
        panel.github_owner.setText("octocat")
        panel.repos_dir.setText(str(tmp_path / "repos"))
        for expected in (1, 2):
            panel.run_github_sync(auto=False)
            assert panel.github is not None
            assert panel.github.wait(3000)
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
            assert panel.github is None
            assert len(gh_calls) == expected

        # 2) Bulut STT model listesi getirme iki kez art arda; arada DeferredDelete çalışır.
        idx = panel.cloud_server.findData("bulut")
        assert idx > 0
        panel.cloud_server.setCurrentIndex(idx)
        for expected in (1, 2):
            panel._fetch_cloud_models()
            assert panel._cloud_fetch is not None
            assert panel._cloud_fetch.wait(3000)
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
            assert panel._cloud_fetch is None
            assert len(probe_calls) == expected
    finally:
        panel.finish_inventory()
        panel.deleteLater()
        app.processEvents()


def test_pet_creator_and_telegram_jobs_routed_through_thread_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`TelegramJob` ve pet `ImageCall` `thread_shutdown` üzerinden ebeveynsiz çalışır ve boşaltılır."""
    import time

    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop import thread_shutdown as ts
    from artemis.channels.desktop.pet_creator_panel import CreatorPanel
    from artemis.channels.desktop.telegram_section import TelegramSection

    app = QApplication.instance() or QApplication([])
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        yaml.safe_dump(
            {
                "workspace": str(tmp_path),
                "primary_model": "chat-m",
                "endpoints": {
                    "local": {"base_url": "http://127.0.0.1:1234/v1", "api_key": False}
                },
                "models": {
                    "chat-m": {
                        "provider": "openai_compatible",
                        "endpoint": "local",
                        "model": "m-chat",
                        "input_per_million": "0",
                        "output_per_million": "0",
                    },
                    "img-m": {
                        "provider": "openai_compatible",
                        "endpoint": "local",
                        "model": "m-img",
                        "kind": "image",
                        "input_per_million": "0",
                        "output_per_million": "0",
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    # 1) TelegramSection: iki ardışık iş + yavaş işte finish() sınırlı bütçede ayrılır.
    section = TelegramSection(cfg)
    try:
        results: list[object] = []
        for idx in (1, 2):
            section._start(lambda _t, val=idx: val, results.append)
            job = section._job
            assert job is not None and job.parent() is None
            assert job.wait(3000)
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
            assert section._job is None
        assert results == [1, 2]

        started = threading.Event()
        release = threading.Event()

        def slow_tg(_t) -> object:
            started.set()
            release.wait(5)
            return "ok"

        monkeypatch.setattr(ts, "CLOSE_BUDGET_MS", 40)
        section._start(slow_tg, lambda _r: None)
        assert started.wait(3)
        slow_job = section._job
        assert slow_job is not None and slow_job in ts._UNPARENTED
        t0 = time.monotonic()
        section.finish()
        elapsed = time.monotonic() - t0
        assert elapsed < 2.0
        assert section._job is None
        assert slow_job in ts.DETACHED
        release.set()
        ts.drain_threads(3000)
        assert not slow_job.isRunning()
        app.processEvents()
    finally:
        section.deleteLater()
        app.processEvents()

    # 2) Pet CreatorPanel: ImageCall start_unparented + drain_threads ile kapsanır.
    pet_started = threading.Event()
    pet_panel = CreatorPanel(cfg, tmp_path / "pets")
    try:
        def coop_work(call, _generate):
            pet_started.set()
            for _ in range(300):
                if call.cancel_requested or call.isInterruptionRequested():
                    return None
                time.sleep(0.01)
            return None

        assert pet_panel._start_image("img-m", 1, coop_work, pet_panel._on_base)
        assert pet_started.wait(3)
        img_thread = pet_panel._image_call
        assert img_thread is not None and img_thread.parent() is None
        assert img_thread in ts._UNPARENTED
        ts.drain_threads(3000)
        assert not img_thread.isRunning()
        app.processEvents()
    finally:
        pet_panel.shutdown()
        pet_panel.deleteLater()
        app.processEvents()


def test_trigger_verify_all_checks_interruption_and_uses_run_inventory(tmp_path: Path) -> None:
    """`trigger_verify_all` modeller arasında kesme isteğini kontrol eder ve `_run_inventory` kullanır."""
    from dataclasses import replace

    from PySide6.QtWidgets import QApplication

    from artemis.channels.desktop.voice_model_manager import VoiceModelManagerWidget

    app = QApplication.instance() or QApplication([])
    cfg = _write_config(tmp_path)
    base = _missing_ema_entry()
    e1 = replace(base, id="whisper:small", family="whisper", name="small", status="ok")
    e2 = replace(base, id="piper:tr", family="piper", name="tr", status="ok")
    e3 = replace(base, id="ema:addon", status="ok")

    inv_received_cancel: list[bool] = []

    def inv_fn(_cfg: Path, *, cancelled=None):
        inv_received_cancel.append(callable(cancelled))
        return [e1, e2, e3]

    # 1) Normal yol: _run_inventory() üzerinden cancelled geri çağrısı geçirilir.
    verified_ok: list[str] = []
    widget = VoiceModelManagerWidget(
        cfg,
        inventory_fn=inv_fn,
        verify_fn=lambda eid, _cfg: (verified_ok.append(eid) or e1),
    )
    try:
        assert widget._thread is None or widget._thread.wait(3000)
        app.processEvents()
        inv_received_cancel.clear()
        assert widget.trigger_verify_all()
        assert widget._thread is not None and widget._thread.wait(3000)
        app.processEvents()
        assert verified_ok == ["whisper:small", "piper:tr", "ema:addon"]
        assert inv_received_cancel == [True]
    finally:
        widget.finish()
        widget.deleteLater()
        app.processEvents()

    # 2) Kesme yolu: ilk model sırasında kesme istenince kalan modeller doğrulanmaz.
    first_entered = threading.Event()
    proceed = threading.Event()
    verified_cut: list[str] = []

    def slow_verify(eid: str, _cfg: Path):
        verified_cut.append(eid)
        if eid == "whisper:small":
            first_entered.set()
            proceed.wait(5)
        return e1

    widget2 = VoiceModelManagerWidget(
        cfg,
        inventory_fn=inv_fn,
        verify_fn=slow_verify,
    )
    try:
        assert widget2._thread is None or widget2._thread.wait(3000)
        app.processEvents()
        inv_received_cancel.clear()
        assert widget2.trigger_verify_all()
        assert first_entered.wait(3)
        widget2.request_cancel()
        proceed.set()
        assert widget2._thread is not None and widget2._thread.wait(3000)
        app.processEvents()
        assert verified_cut == ["whisper:small"]
        assert inv_received_cancel == []
    finally:
        widget2.finish()
        widget2.deleteLater()
        app.processEvents()
