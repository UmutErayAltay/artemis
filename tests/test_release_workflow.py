"""Windows sürüm CI iş akışı ve Inno Setup hizalama testleri (ADR 0088)."""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "release-windows.yml"
EMA_WORKFLOW_PATH = ROOT / ".github" / "workflows" / "release-ema-addon.yml"
EMA_PIN_MANIFEST_PATH = ROOT / "packaging" / "ema_addon_pin.json"
ISS_PATH = ROOT / "packaging" / "artemis.iss"
PRIVACY_TXT_PATH = ROOT / "packaging" / "PRIVACY.txt"
PYPROJECT_PATH = ROOT / "pyproject.toml"


def test_release_windows_workflow_structure_and_signing_fallback() -> None:
    assert WORKFLOW_PATH.is_file()
    raw = WORKFLOW_PATH.read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    assert isinstance(data, dict)

    # PyYAML 'on' anahtarını True veya 'on' olarak çözebilir
    triggers = data.get("on") if "on" in data else data.get(True)
    assert isinstance(triggers, dict)
    assert "workflow_dispatch" in triggers
    assert "push" in triggers
    assert "v*" in triggers["push"]["tags"]

    jobs = data["jobs"]
    build_job = jobs["build"]
    assert build_job["runs-on"] == "windows-latest"

    steps = build_job["steps"]
    step_names = [step.get("name", "") for step in steps]
    joined_runs = "\n".join(str(step.get("run", "")) for step in steps)

    # Python 3.12 + PyInstaller + Inno Setup
    py_steps = [
        step for step in steps if str(step.get("uses", "")).startswith("actions/setup-python")
    ]
    assert py_steps and py_steps[0]["with"]["python-version"] == "3.12"
    assert "packaging/artemis.spec" in joined_runs
    assert "packaging\\artemis.iss" in joined_runs or "packaging/artemis.iss" in joined_runs
    assert "/DMyAppVersion=" in joined_runs

    # Sürüm adımı kabuk enjeksiyonunu önlemek için ref/ref_name değerlerini env üzerinden almalı
    version_steps = [s for s in steps if s.get("id") == "version"]
    assert version_steps
    version_env = version_steps[0].get("env", {})
    version_run = str(version_steps[0].get("run", ""))
    assert isinstance(version_env, dict)
    assert version_env.get("GITHUB_REF_NAME") == "${{ github.ref_name }}"
    assert "${{ github.ref_name }}" not in version_run
    assert "$env:GITHUB_REF_NAME" in version_run

    # SignPath kancası (`Resolve signing mode` çıktıları; `secrets.` yok)
    signing_steps = [s for s in steps if s.get("id") == "signing"]
    assert signing_steps
    signing_env = signing_steps[0].get("env", {})
    signing_run = str(signing_steps[0].get("run", ""))
    assert isinstance(signing_env, dict)
    for secret_name in (
        "SIGNPATH_API_TOKEN",
        "SIGNPATH_ORGANIZATION_ID",
        "SIGNPATH_PROJECT_SLUG",
        "SIGNPATH_SIGNING_POLICY_SLUG",
    ):
        assert secret_name in signing_env
    assert "GITHUB_OUTPUT" in signing_run
    assert "signpath" in signing_run
    # ADR 0088: tek imza yolu SignPath; yerel PFX imzalama yolu kaldırıldı (doğrulama serbest)
    assert "WINDOWS_CERT_PFX" not in raw
    lowered = raw.casefold()
    for tool in ("set-authenticodesignature", "signtool", "osslsigncode", "jsign"):
        assert tool not in lowered
    # Authenticode'a yalnız doğrulama için dokunulur.
    assert set(re.findall(r"[\w-]*authenticode\w*", lowered)) <= {"get-authenticodesignature"}
    assert not re.search(r"pfx|importpfxcertificate|new-selfsignedcertificate", lowered)
    assert not re.search(r"secrets\.\w*(pfx|cert|codesign)", lowered)

    # SignPath imzalama: imzasız kurucu yükleme adımı SignPath adımından önce gelmeli
    upload_unsigned_idx = next(i for i, s in enumerate(steps) if s.get("id") == "upload_unsigned")
    upload_unsigned_step = steps[upload_unsigned_idx]
    assert str(upload_unsigned_step.get("uses", "")).startswith("actions/upload-artifact")
    assert "steps.signing.outputs.signpath == 'true'" in str(upload_unsigned_step.get("if", ""))
    assert upload_unsigned_step["with"]["retention-days"] == 1
    assert "Artemis-Setup-${{ env.APP_VERSION }}.exe" in str(upload_unsigned_step["with"]["path"])

    signpath_idx = next(
        i
        for i, s in enumerate(steps)
        if str(s.get("uses", "")).startswith("signpath/github-action-submit-signing-request")
        and s["with"]["output-artifact-directory"] == "dist/installer"
    )
    assert upload_unsigned_idx < signpath_idx
    signpath_step = steps[signpath_idx]
    signpath_if = str(signpath_step.get("if", ""))
    assert "steps.signing.outputs.signpath == 'true'" in signpath_if
    signpath_with = signpath_step["with"]
    assert signpath_with["connector-url"] == "https://githubactions.signpath.io"
    assert "steps.upload_unsigned.outputs.artifact-id" in str(signpath_with["github-artifact-id"])
    assert signpath_with["output-artifact-directory"] == "dist/installer"
    assert signpath_with["wait-for-completion"] is True
    assert "input-artifact-directory" not in signpath_with

    signing_idx = next(i for i, s in enumerate(steps) if s.get("id") == "signing")
    iscc_indices = [
        i for i, s in enumerate(steps) if "packaging\\artemis.iss" in str(s.get("run", ""))
    ]
    assert iscc_indices and all(signing_idx < i for i in iscc_indices)

    fallback_steps = [s for s in steps if "Unsigned" in s.get("name", "")]
    assert fallback_steps
    fallback_if = str(fallback_steps[0].get("if", ""))
    assert "steps.signing.outputs.signpath != 'true'" in fallback_if

    for job in jobs.values():
        for step in job.get("steps", []):
            assert "secrets." not in str(step.get("if", ""))

    assert any("SHA256SUMS.txt" in name for name in step_names)
    assert "SHA256SUMS.txt" in joined_runs
    assert any(str(s.get("uses", "")).startswith("actions/upload-artifact") for s in steps)

    release_job = jobs["release"]
    assert "refs/tags/v" in str(release_job.get("if", ""))
    assert release_job["permissions"]["contents"] == "write"
    gh_release_steps = [
        s
        for s in release_job["steps"]
        if str(s.get("uses", "")).startswith("softprops/action-gh-release")
    ]
    assert gh_release_steps
    release_body = str(gh_release_steps[0]["with"].get("body", ""))
    assert "docs/CODE_SIGNING_POLICY.md" in release_body
    assert "docs/PRIVACY.md" in release_body
    assert "CHANGELOG.md" in release_body
    assert "blob/v${{ needs.build.outputs.version }}/" in release_body
    assert "imzasız" in release_body and "Get-FileHash" in release_body


def test_iss_metadata_alignment_and_invariants() -> None:
    iss_text = ISS_PATH.read_text(encoding="utf-8")
    _, _, after_setup = iss_text.partition("[Setup]")
    setup_section, _, _ = after_setup.partition("[Languages]")
    _, _, uninstall_section = iss_text.partition("[UninstallDelete]")

    pyproject_data = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    pyproject_version = pyproject_data["project"]["version"]
    assert f'#define MyAppVersion "{pyproject_version}"' in iss_text
    assert PRIVACY_TXT_PATH.is_file()
    assert PRIVACY_TXT_PATH.read_text(encoding="utf-8").strip()
    assert "uninstallable=no" not in iss_text.casefold()
    for expected in (
        "AppName=Artemis",
        "AppPublisher=Artemis",
        "AppPublisherURL=https://github.com/UmutErayAltay/artemis",
        "AppSupportURL=https://github.com/UmutErayAltay/artemis/issues",
        "AppUpdatesURL=https://github.com/UmutErayAltay/artemis/releases",
        "VersionInfoVersion={#MyAppVersion}",
        "VersionInfoProductName=Artemis",
        "VersionInfoCompany=Artemis",
        "InfoBeforeFile=PRIVACY.txt",
        "DisableDirPage=yes",
        "PrivilegesRequired=lowest",
        "OutputDir=..\\dist\\installer",
        "OutputBaseFilename=Artemis-Setup-{#MyAppVersion}",
    ):
        assert expected in setup_section, expected
    assert "{userappdata}" not in uninstall_section.casefold()


def test_release_smoke_tests_packaged_desktop_imports() -> None:
    # v0.2.5 açılmama hatası: paketli exe derlendikten sonra, kurucudan önce içe aktarma denenir.
    wf = (ROOT / ".github/workflows/release-windows.yml").read_text(encoding="utf-8")
    smoke = wf.index("Smoke test packaged desktop imports")
    assert wf.index("Build PyInstaller bundle") < smoke < wf.index("Build Inno Setup installer")
    assert "artemis-cli.exe" in wf[smoke:] and "artemis.channels.desktop.app" in wf[smoke:]


def test_installer_has_no_second_signing_hook_and_body_follows_signpath() -> None:
    # Karne 8: imza yalnız SignPath üzerinden; release notu imza durumuna göre yazılır.
    iss = (ROOT / "packaging/artemis.iss").read_text(encoding="utf-8")
    assert "SignTool" not in iss
    wf = (ROOT / ".github/workflows/release-windows.yml").read_text(encoding="utf-8")
    assert "signed: ${{ steps.signing.outputs.signpath }}" in wf
    assert "needs.build.outputs.signed == 'true'" in wf


def test_installer_removes_stale_internal_files_before_install() -> None:
    # 0.2.6 üstüne kurulumda eski dist-info'lar kaldığı için Hakkında 0.1.0 gösteriyordu.
    iss = (ROOT / "packaging/artemis.iss").read_text(encoding="utf-8")
    section = iss[iss.index("[InstallDelete]") : iss.index("[Files]")]
    assert r'Type: filesandordirs; Name: "{app}\_internal"' in section
    assert "DisableDirPage=yes" in iss  # {app} kullanıcı seçimi değil; silme güvenli


def test_release_windows_applies_ema_pin_manifest_and_omits_ema_build() -> None:
    raw = WORKFLOW_PATH.read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    steps = data["jobs"]["build"]["steps"]
    names = [s.get("name", "") for s in steps]

    pin_idx = names.index("Apply pinned EMA add-on manifest")
    app_idx = names.index("Build PyInstaller bundle")
    verify_idx = names.index("Verify EMA digest embedded in app")
    sha_idx = names.index("Generate SHA256SUMS.txt manifest")

    assert pin_idx < app_idx < verify_idx
    pin_run = str(steps[pin_idx]["run"])
    assert (
        "scripts/package_ema_addon.py --apply-pin packaging/ema_addon_pin.json "
        "artemis/channels/voice/ema_pin.py"
    ) in pin_run
    assert "artemis.channels.voice.ema_pin" in str(steps[verify_idx]["run"])

    # EMA derleme ve dağıtımı bağımsız iş akışına taşındı.
    assert ".venv-ema" not in raw
    assert "packaging/ema_sidecar.spec" not in raw
    assert "Artemis-EMA-" not in str(steps[sha_idx]["run"])

    upload_all = steps[names.index("Upload installer artifacts")]
    assert "Artemis-EMA-" not in str(upload_all["with"]["path"])

    release_steps = data["jobs"]["release"]["steps"]
    gh_release = next(
        s for s in release_steps if str(s.get("uses", "")).startswith("softprops/action-gh-release")
    )
    assert "Artemis-EMA-" not in str(gh_release["with"]["files"])


def test_release_ema_addon_workflow_builds_smoke_tests_signs_and_writes_manifest() -> None:
    assert EMA_WORKFLOW_PATH.is_file()
    raw = EMA_WORKFLOW_PATH.read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    triggers = data.get("on") if "on" in data else data.get(True)
    assert isinstance(triggers, dict)
    assert "workflow_dispatch" in triggers
    assert "ema_version" in triggers["workflow_dispatch"]["inputs"]
    assert "ema-v*" in triggers["push"]["tags"]

    steps = data["jobs"]["build"]["steps"]
    names = [s.get("name", "") for s in steps]

    build_idx = names.index("Build EMA sidecar add-on")
    dl_idx = names.index("Pre-download EMA model files and verify licenses")
    smoke_idx = names.index("Smoke test EMA sidecar")
    upload_ema_idx = names.index("Upload unsigned EMA sidecar for SignPath")
    sign_ema_idx = names.index("Sign EMA sidecar via SignPath")
    signed_smoke_idx = names.index("Smoke test signed EMA sidecar")
    pkg_idx = names.index("Package EMA sidecar archive")
    sha_idx = names.index("Generate SHA256SUMS.txt manifest")

    assert (
        build_idx
        < dl_idx
        < smoke_idx
        < upload_ema_idx
        < sign_ema_idx
        < signed_smoke_idx
        < pkg_idx
        < sha_idx
    )
    assert "steps.signing.outputs.signpath == 'true'" in str(steps[signed_smoke_idx]["if"])
    signed_run = str(steps[signed_smoke_idx]["run"])
    assert signed_run.index("Get-AuthenticodeSignature") < signed_run.index("smoke_test_ema")

    build_run = str(steps[build_idx]["run"])
    assert "https://download.pytorch.org/whl/cpu" in build_run
    assert "torch==" in build_run
    assert "ema-lightning==1.1.2" in build_run
    assert "packaging/ema_sidecar.spec" in build_run

    dl_run = str(steps[dl_idx]["run"])
    assert re.search(r'\$pinnedRevision = "[0-9a-f]{40}"', dl_run)
    assert "refs/main" in dl_run
    assert "dist/artemis-ema/hf" in str(steps[dl_idx].get("env", {}).get("HF_HOME", ""))
    for fname in ("config.json", "ema.pt", "decoder.pt"):
        assert fname in dl_run

    assert "scripts/smoke_test_ema_sidecar.py" in str(steps[smoke_idx]["run"])
    assert "dist/artemis-ema/artemis-ema.exe" in str(steps[smoke_idx]["run"])

    sign_ema = steps[sign_ema_idx]
    assert "steps.signing.outputs.signpath == 'true'" in str(sign_ema.get("if", ""))
    assert sign_ema["with"]["output-artifact-directory"] == "dist/artemis-ema"
    assert "steps.upload_unsigned_ema.outputs.artifact-id" in str(
        sign_ema["with"]["github-artifact-id"]
    )
    assert names.index("Resolve signing mode") < sign_ema_idx

    pkg_run = str(steps[pkg_idx]["run"])
    assert "scripts/package_ema_addon.py" in pkg_run
    assert "--release-tag" in pkg_run
    assert "--write-manifest dist/installer/ema_addon_pin.json" in pkg_run
    assert "Artemis-EMA-" in str(steps[sha_idx]["run"])

    upload_all = steps[names.index("Upload EMA artifacts")]
    assert "Artemis-EMA-*.zip" in str(upload_all["with"]["path"])
    assert "ema_addon_pin.json" in str(upload_all["with"]["path"])

    release_job = data["jobs"]["release"]
    assert "refs/tags/ema-v" in str(release_job.get("if", ""))
    gh_release = next(
        s
        for s in release_job["steps"]
        if str(s.get("uses", "")).startswith("softprops/action-gh-release")
    )
    assert "release-assets/Artemis-EMA-*.zip" in str(gh_release["with"]["files"])
    assert "release-assets/ema_addon_pin.json" in str(gh_release["with"]["files"])


def test_smoke_test_ema_sidecar_passes_and_rejects_zero_pcm(tmp_path: Path) -> None:
    from scripts.smoke_test_ema_sidecar import run_smoke_test

    ok_script = tmp_path / "ok_sidecar.py"
    ok_script.write_text(
        "import json, struct, sys\n"
        "for raw in sys.stdin.buffer:\n"
        "    req = json.loads(raw.decode('utf-8'))\n"
        "    if req.get('cmd') == 'quit':\n"
        "        raise SystemExit(0)\n"
        "    sys.stdout.buffer.write(struct.pack('<I', 4) + b'\\x01\\x00\\x02\\x00')\n"
        "    sys.stdout.buffer.write(struct.pack('<I', 0))\n"
        "    sys.stdout.buffer.flush()\n",
        encoding="utf-8",
    )
    assert run_smoke_test([sys.executable, str(ok_script)], timeout=10.0) == 4

    empty_script = tmp_path / "empty_sidecar.py"
    empty_script.write_text(
        "import json, struct, sys\n"
        "for raw in sys.stdin.buffer:\n"
        "    req = json.loads(raw.decode('utf-8'))\n"
        "    if req.get('cmd') == 'quit':\n"
        "        raise SystemExit(0)\n"
        "    sys.stdout.buffer.write(struct.pack('<I', 0))\n"
        "    sys.stdout.buffer.flush()\n",
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="0 bayt"):
        run_smoke_test([sys.executable, str(empty_script)], timeout=10.0)


def test_pwsh_steps_have_no_escaped_quotes_in_inline_python() -> None:
    # pwsh, `python -c "...\"..."` içindeki \" kaçışını bölüyor (Karne 9 K9-1: sürüm düştü).
    for path in (WORKFLOW_PATH, EMA_WORKFLOW_PATH):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job in data["jobs"].values():
            for step in job.get("steps", []):
                run = str(step.get("run", ""))
                if step.get("shell") == "pwsh" and "python -c" in run:
                    assert '\\"' not in run, f"{path.name}: {step.get('name')}"


def test_package_ema_addon_zips_tree_with_versioned_name(tmp_path: Path) -> None:
    import zipfile

    from scripts.package_ema_addon import package

    src = tmp_path / "artemis-ema"
    (src / "_internal").mkdir(parents=True)
    (src / "artemis-ema.exe").write_bytes(b"MZ")
    (src / "_internal" / "lib.dll").write_bytes(b"x")
    out = package(src, tmp_path / "installer", "0.3.0")
    assert out.name == "Artemis-EMA-0.3.0.zip"
    with zipfile.ZipFile(out) as zf:
        assert sorted(zf.namelist()) == ["_internal/lib.dll", "artemis-ema.exe"]
    with pytest.raises(ValueError):
        package(tmp_path / "bos", tmp_path / "installer", "0.3.0")
    with pytest.raises(ValueError):
        package(src, tmp_path / "installer", "")


def test_package_ema_addon_pin_writes_digests(tmp_path: Path) -> None:
    import hashlib
    import importlib.util
    import shutil

    spec = importlib.util.spec_from_file_location(
        "package_ema_addon", ROOT / "scripts" / "package_ema_addon.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    src = tmp_path / "artemis-ema"
    src.mkdir()
    (src / "artemis-ema.exe").write_bytes(b"exe")
    pin = tmp_path / "ema_pin.py"
    shutil.copy(ROOT / "artemis" / "channels" / "voice" / "ema_pin.py", pin)

    assert module.main([str(src), str(tmp_path / "out"), "1.2.3", "--pin", str(pin)]) == 0
    zip_sha = hashlib.sha256((tmp_path / "out" / "Artemis-EMA-1.2.3.zip").read_bytes())
    text = pin.read_text(encoding="utf-8")
    assert 'EMA_ADDON_VERSION: str = "1.2.3"' in text
    assert 'EMA_RELEASE_TAG: str = "v1.2.3"' in text
    assert f'EMA_ZIP_SHA256: str | None = "{zip_sha.hexdigest()}"' in text
    assert f'EMA_EXE_SHA256: str | None = "{hashlib.sha256(b"exe").hexdigest()}"' in text
    from artemis.channels.voice import ema_pin

    assert f'EMA_TREE_SHA256: str | None = "{ema_pin.tree_digest(src)}"' in text


def test_release_windows_verifies_signer_thumbprint_when_configured() -> None:
    """İmzalayan parmak izi tanımlıysa denetlenir; vars kullanılır (sır değil), boşsa atlanır."""
    text = Path(".github/workflows/release-windows.yml").read_text(encoding="utf-8")
    assert "vars.SIGNING_CERT_THUMBPRINT" in text
    assert "SignerCertificate.Thumbprint" in text
    assert "IsNullOrEmpty($env:EXPECTED_THUMBPRINT)" in text


def test_package_ema_addon_write_manifest_and_apply_pin(tmp_path: Path) -> None:
    import hashlib
    import importlib.util
    import json
    import shutil
    import subprocess

    spec = importlib.util.spec_from_file_location(
        "package_ema_addon", ROOT / "scripts" / "package_ema_addon.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    src = tmp_path / "artemis-ema"
    src.mkdir()
    (src / "artemis-ema.exe").write_bytes(b"exe")
    manifest_path = tmp_path / "out" / "ema_addon_pin.json"
    assert (
        module.main(
            [
                str(src),
                str(tmp_path / "out"),
                "0.3.0",
                "--release-tag",
                "ema-v0.3.0",
                "--write-manifest",
                str(manifest_path),
            ]
        )
        == 0
    )
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert payload["addon_version"] == "0.3.0"
    assert payload["release_tag"] == "ema-v0.3.0"
    assert (
        payload["zip_sha256"]
        == hashlib.sha256((tmp_path / "out" / "Artemis-EMA-0.3.0.zip").read_bytes()).hexdigest()
    )
    assert payload["exe_sha256"] == hashlib.sha256(b"exe").hexdigest()

    # Gerçek repo manifesti geçici ema_pin.py kopyasına uygulandığında betik çıkışı 0 olmalı.
    assert EMA_PIN_MANIFEST_PATH.is_file()
    pin = tmp_path / "ema_pin.py"
    shutil.copy(ROOT / "artemis" / "channels" / "voice" / "ema_pin.py", pin)
    assert module.main(["--apply-pin", str(EMA_PIN_MANIFEST_PATH), str(pin)]) == 0
    applied_text = pin.read_text(encoding="utf-8")
    repo_manifest = json.loads(EMA_PIN_MANIFEST_PATH.read_text(encoding="utf-8"))
    assert f'EMA_ADDON_VERSION: str = "{repo_manifest["addon_version"]}"' in applied_text
    assert f'EMA_RELEASE_TAG: str = "{repo_manifest["release_tag"]}"' in applied_text
    assert f'EMA_ZIP_SHA256: str | None = "{repo_manifest["zip_sha256"]}"' in applied_text
    assert f'EMA_EXE_SHA256: str | None = "{repo_manifest["exe_sha256"]}"' in applied_text
    assert f'EMA_TREE_SHA256: str | None = "{repo_manifest["tree_sha256"]}"' in applied_text
    proc = subprocess.run([sys.executable, str(pin)], check=False)
    assert proc.returncode == 0

    # Geçersiz SHA-256 reddedilmeli.
    bad_manifest = tmp_path / "bad.json"
    bad_manifest.write_text(
        json.dumps({**repo_manifest, "zip_sha256": "not-a-sha"}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="SHA-256"):
        module.main(["--apply-pin", str(bad_manifest), str(pin)])


def test_release_windows_ships_updater_and_delta_assets() -> None:
    """ADR 0094: güncelleyici pakete girer; manifest ve fark paketleri SHA256SUMS ile yayımlanır."""
    text = Path(".github/workflows/release-windows.yml").read_text(encoding="utf-8")
    assert "packaging/updater.spec" in text
    assert "dist/Artemis/artemis-updater.exe" in text
    assert "scripts/make_update_assets.py" in text
    for pattern in ("Artemis-Manifest-*.json", "Artemis-Delta-*.zip"):
        assert f"dist/installer/{pattern}" in text
        assert f"release-assets/{pattern}" in text
