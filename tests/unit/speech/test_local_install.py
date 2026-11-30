"""The install result must explain why a local provider is not usable."""

import asyncio
import threading
from types import SimpleNamespace

import pytest

from dodaios.speech import local_install
from dodaios.speech.local_models import LocalModelStatus


def test_install_reports_the_specific_model_readiness_issue(monkeypatch):
    detail = "The engine is installed, but large-v3 is not ready: missing model.bin."
    status = LocalModelStatus(
        runtime="faster-whisper",
        engine_installed=True,
        model_present=False,
        model_label="large-v3",
        detail=detail,
    )
    run = local_install._InstallRun()
    monkeypatch.setattr(local_install, "_run_for", lambda provider_id: run)
    monkeypatch.setattr(local_install, "local_status", lambda provider_id, **kwargs: status)
    monkeypatch.setattr(local_install, "_download_model", lambda entry, progress: None)
    monkeypatch.setattr(local_install, "_verify_engine", lambda entry: None)

    local_install._run_install(local_install.get_local_provider("faster-whisper"))

    assert run.state == "error"
    assert run.message == detail
    assert "download may have been interrupted" not in run.message


def _status(*, engine: bool, model: bool = True) -> LocalModelStatus:
    return LocalModelStatus(
        runtime="sherpa-onnx",
        engine_installed=engine,
        model_present=model,
        model_label="Piper voices",
        detail="Ready." if engine and model else "Not ready.",
    )


def test_install_fails_when_the_runtime_is_there_but_does_not_load(monkeypatch):
    """The package being on disk is not enough: the install loads it once.

    This is the state of issue #1698: the card said "ready", the first real
    use failed. The install now ends in an error that names the reason, and
    does not go on to download voices for a runtime that cannot speak.
    """
    run = local_install._InstallRun()
    downloads: list[str] = []
    monkeypatch.setattr(local_install, "_run_for", lambda provider_id: run)
    monkeypatch.setattr(
        local_install, "local_status", lambda provider_id, **kwargs: _status(engine=True)
    )
    monkeypatch.setattr(
        local_install, "_verify_engine", lambda entry: "DLL load failed while importing _native"
    )
    monkeypatch.setattr(
        local_install,
        "_download_model",
        lambda entry, progress: downloads.append(entry.provider_id),
    )

    local_install._run_install(local_install.get_local_provider("piper-local"))

    assert run.state == "error"
    assert "could not be loaded" in run.message
    assert "DLL load failed" in run.message
    assert downloads == []


def test_a_runtime_that_did_not_load_is_replaced_not_just_installed(monkeypatch):
    """pip finds a broken runtime "already satisfied": the repair must replace it."""
    from dodaios.speech import local_models

    run = local_install._InstallRun()
    calls: list[bool] = []
    monkeypatch.setattr(local_models, "_LOAD_FAILURES", {"sherpa-onnx": "OSError: broken"})
    monkeypatch.setattr(local_install, "_run_for", lambda provider_id: run)

    def _probe(provider_id, **kwargs):
        return _status(engine=local_models.runtime_load_failure("sherpa-onnx") is None)

    monkeypatch.setattr(local_install, "local_status", _probe)

    def _install(entry, *, repair=False):
        calls.append(repair)
        return True, "installed"

    monkeypatch.setattr(local_install, "_install_engine", _install)
    monkeypatch.setattr(local_install, "_verify_engine", lambda entry: None)
    monkeypatch.setattr(local_install, "_download_model", lambda entry, progress: None)

    local_install._run_install(local_install.get_local_provider("piper-local"))

    assert calls == [True]
    assert local_models.runtime_load_failure("sherpa-onnx") is None
    assert run.state == "done"


def test_verify_engine_reports_the_real_load_error(monkeypatch):
    from dodaios.speech import local_models

    def _refuse(runtime, **_kwargs):
        raise ImportError("sherpa_onnx could not be loaded: missing library")

    monkeypatch.setattr(local_models, "import_runtime", _refuse)
    entry = local_models.get_local_provider("piper-local")

    assert local_install._verify_engine(entry) == "sherpa_onnx could not be loaded: missing library"


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["large-v3", "small"])
async def test_whisper_install_retries_an_incomplete_snapshot(tmp_path, monkeypatch, model):
    """Exercise the install button, its status poll and the setup report."""
    import huggingface_hub
    from huggingface_hub import constants

    from dodaios.setup import model_report
    from dodaios.ui.web import provider_routes

    pytest.importorskip("faster_whisper")
    cfg = SimpleNamespace(stt=SimpleNamespace(provider="faster-whisper", model=model))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=cfg)))
    repo = f"Systran/faster-whisper-{model}"
    ref = "a" * 40
    root = tmp_path / f"models--Systran--faster-whisper-{model}"
    snapshot = root / "snapshots" / ref
    calls = []
    local_snapshot = huggingface_hub.snapshot_download
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
    monkeypatch.setattr(local_install, "_runs", {})

    def download(repo_id, **kwargs):
        if kwargs.get("local_files_only"):
            return local_snapshot(repo_id, **kwargs)
        assert repo_id == repo
        calls.append(repo_id)
        if len(calls) == 1:
            snapshot.mkdir(parents=True)
            (root / "refs").mkdir()
            (root / "refs" / "main").write_text(ref, encoding="utf-8")
            for name in ("config.json", "tokenizer.json", "vocabulary.json"):
                (snapshot / name).write_bytes(b"fixture")
            # A downloader can return a partial snapshot after a network failure.
        else:
            (snapshot / "model.bin").write_bytes(b"completed weights")
        return str(snapshot)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", download)
    provider = "faster-whisper"
    finished = threading.Event()
    run_install = local_install._run_install

    def run_and_notify(*args):
        try:
            run_install(*args)
        finally:
            finished.set()

    monkeypatch.setattr(local_install, "_run_install", run_and_notify)

    async def install():
        finished.clear()
        assert (await provider_routes.start_local_install(provider, request))["state"] == "running"
        assert await asyncio.to_thread(finished.wait, 10)
        return await provider_routes.get_local_install_status(provider, request)

    assert not (await provider_routes.get_local_install_status(provider, request))["ready"]
    first = await install()
    assert first["state"] == "error" and not first["ready"]
    assert "model.bin" in first["message"]
    assert not model_report._whisper_cached(model)
    second = await install()
    assert second["state"] == "done" and second["ready"]
    assert model_report._whisper_cached(model)
    assert (await provider_routes.start_local_install(provider, request))["already"]
    assert calls == [repo, repo]
