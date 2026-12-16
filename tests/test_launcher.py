"""Local launcher safety checks."""

import subprocess
from urllib.error import URLError

import pytest

import run_dashboard


def test_launcher_preserves_legacy_project_and_parent_vaults(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    parent_vault = tmp_path / ".computeflow"
    parent_vault.mkdir()
    sentinel = parent_vault / "sentinel"
    sentinel.write_text("unrelated-folder-fixture")
    own_vault = project / ".computeflow"
    own_vault.mkdir()
    own_key = own_vault / "provider.key"
    own_key.write_text("unit-fixture-not-a-real-credential")
    monkeypatch.setattr(run_dashboard, "ROOT", project)

    paths = run_dashboard.data_environment(None, {})
    assert paths["COMPUTEFLOW_VAULT_PATH"] == str(own_key)
    assert sentinel.read_text() == "unrelated-folder-fixture"
    assert own_key.read_text() == "unit-fixture-not-a-real-credential"


def test_launcher_rejects_occupied_port_before_starting_processes(monkeypatch, capsys):
    monkeypatch.setattr(run_dashboard, "is_port_open", lambda *_: True)
    monkeypatch.setattr(
        subprocess, "Popen", lambda *_args, **_kwargs: pytest.fail("started process")
    )
    assert run_dashboard.main(["--no-browser"]) == 1
    assert "Port 3000 is in use" in capsys.readouterr().err


def test_launcher_locks_a_data_directory_across_ports(tmp_path):
    paths = run_dashboard.data_environment(tmp_path / "My OpenFlow", {})
    url = paths["COMPUTEFLOW_DATABASE_URL"]
    with (
        run_dashboard.lock_local_database(url),
        pytest.raises(ValueError, match="already using this database"),
    ):
        run_dashboard.lock_local_database(url)
    with run_dashboard.lock_local_database(url):
        assert (tmp_path / "My OpenFlow").stat().st_mode & 0o777 == 0o700


def test_api_readiness_returns_false_on_connection_failure(monkeypatch):
    class Opener:
        def open(self, *_args, **_kwargs):
            raise URLError("offline unit fixture")

    monkeypatch.setattr(run_dashboard.urllib.request, "build_opener", lambda *_: Opener())
    assert run_dashboard.is_computeflow_api("http://127.0.0.1:8000") is False


def test_api_readiness_does_not_swallow_programming_errors(monkeypatch):
    class Opener:
        def open(self, *_args, **_kwargs):
            raise TypeError("unit programming error")

    monkeypatch.setattr(run_dashboard.urllib.request, "build_opener", lambda *_: Opener())
    with pytest.raises(TypeError):
        run_dashboard.is_computeflow_api("http://127.0.0.1:8000")


def test_launcher_waits_through_a_slow_first_start(monkeypatch, capsys):
    clock = iter([0.0, 20.0, 60.0, 90.0])
    ready = iter([False, False, True])
    monkeypatch.setattr(run_dashboard.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(run_dashboard.time, "sleep", lambda _: None)
    monkeypatch.setattr(run_dashboard, "is_computeflow_api", lambda *_: next(ready))

    class Process:
        def poll(self):
            return None

    run_dashboard.wait_ready("http://127.0.0.1:3000", Process(), "", label="Dashboard")
    assert capsys.readouterr().out.count("still starting") == 1
