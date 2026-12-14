"""The settings: what they are by default, how they are read, what they refuse."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from portev.api.settings import LOCAL_HOSTS, Settings, default_state_dir, hostname_of
from portev.persistence.config import DEFAULT_DATABASE_URL
from tests.support.api import UNREACHABLE_DATABASE, settings, settings_from_file


def test_by_default_only_the_machine_itself_reaches_the_api(state_dir: Path) -> None:
    read = settings()

    assert read.database_url == DEFAULT_DATABASE_URL
    assert read.allowed_hosts == LOCAL_HOSTS
    assert read.proxy_key is None
    assert read.allowed_origins == ()
    assert read.max_body_bytes == 64 * 1024
    assert read.session_ttl_s == 24 * 60 * 60
    assert read.max_sessions == 1000
    assert read.secure_cookies is False
    assert read.admin_code is None
    assert read.state_dir == state_dir


def test_a_list_in_the_environment_is_written_with_commas(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PORTEV_ALLOWED_HOSTS", " 192.168.1.20 , LOCALHOST,,Host.Example ")
    monkeypatch.setenv("PORTEV_ALLOWED_ORIGINS", "")

    read = settings()

    assert read.allowed_hosts == ("192.168.1.20", "localhost", "host.example")
    assert read.allowed_origins == ()


def test_the_proxy_the_cookie_and_the_administrator_code_are_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PORTEV_PROXY_KEY", "through-the-proxy")
    monkeypatch.setenv("PORTEV_SECURE_COOKIES", "true")
    monkeypatch.setenv("PORTEV_ADMIN_CODE", "s3cret")
    monkeypatch.setenv("PORTEV_MAX_WORKERS", "2")
    monkeypatch.setenv("PORTEV_WORKER_IDLE_TTL_S", "45.5")
    monkeypatch.setenv("PORTEV_WORKER_HEARTBEAT_TIMEOUT_S", "12.5")
    monkeypatch.setenv("PORTEV_WS_CLIENT_QUEUE_SIZE", "64")
    monkeypatch.setenv("PORTEV_WS_POLL_INTERVAL_S", "0.5")
    monkeypatch.setenv("PORTEV_WS_BATCH_LIMIT", "50")

    read = settings()

    assert read.proxy_key == "through-the-proxy"
    assert read.secure_cookies is True
    assert read.admin_code == "s3cret"
    assert read.max_workers == 2
    assert read.worker_idle_ttl_s == 45.5
    assert read.worker_heartbeat_timeout_s == 12.5
    assert read.ws_client_queue_size == 64
    assert read.ws_poll_interval_s == 0.5
    assert read.ws_batch_limit == 50


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PORTEV_MAX_BODY_BYTES", "0"),
        ("PORTEV_MAX_BODY_BYTES", "-1"),
        ("PORTEV_MAX_BODY_BYTES", "many"),
        ("PORTEV_SESSION_TTL_S", "0"),
        ("PORTEV_MAX_SESSIONS", "0"),
        ("PORTEV_SECURE_COOKIES", "maybe"),
        ("PORTEV_MAX_WORKERS", "0"),
        ("PORTEV_WORKER_IDLE_TTL_S", "0"),
        ("PORTEV_WORKER_FIRST_REPLY_TIMEOUT_S", "-1"),
        ("PORTEV_WORKER_HEARTBEAT_TIMEOUT_S", "0"),
        ("PORTEV_DEFAULT_JOB_TIME_LIMIT_S", "-5"),
        ("PORTEV_JOB_POLL_INTERVAL_S", "0"),
        ("PORTEV_WS_CLIENT_QUEUE_SIZE", "0"),
        ("PORTEV_WS_POLL_INTERVAL_S", "0"),
        ("PORTEV_WS_BATCH_LIMIT", "-1"),
    ],
)
def test_a_value_that_makes_no_sense_is_refused(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


def test_variables_that_are_not_settings_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    # The file of the container stack holds variables of its own.
    monkeypatch.setenv("PORTEV_HTTP_PORT", "8080")
    monkeypatch.setenv("PORTEV_DB_PASSWORD", "not-a-setting")

    assert settings().max_body_bytes == 64 * 1024


def test_a_variable_set_to_nothing_is_as_if_it_were_not_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The container stack names every setting; an empty one leaves the default in charge.
    for name in (
        "PORTEV_ALLOWED_HOSTS",
        "PORTEV_ALLOWED_ORIGINS",
        "PORTEV_PROXY_KEY",
        "PORTEV_ADMIN_CODE",
        "PORTEV_SECURE_COOKIES",
    ):
        monkeypatch.setenv(name, "")

    read = settings()

    assert read.allowed_hosts == LOCAL_HOSTS
    assert read.allowed_origins == ()
    assert read.proxy_key is None
    assert read.admin_code is None
    assert read.secure_cookies is False


def test_a_file_of_settings_is_read_and_the_environment_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text(
        "PORTEV_ADMIN_CODE=from-the-file\nPORTEV_MAX_SESSIONS=5\n", encoding="utf-8"
    )
    monkeypatch.setenv("PORTEV_ADMIN_CODE", "from-the-environment")

    from_file = settings_from_file(tmp_path / ".env")

    assert from_file.admin_code == "from-the-environment"
    assert from_file.max_sessions == 5


def test_what_the_api_keeps_for_itself_is_outside_the_repository(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = Path.home()
    monkeypatch.setenv("XDG_STATE_HOME", str(home / "elsewhere"))
    assert default_state_dir() == home / "elsewhere" / "portev"

    monkeypatch.delenv("XDG_STATE_HOME")
    state = default_state_dir()
    assert state == home / ".local" / "state" / "portev"
    assert not state.is_relative_to(Path(__file__).resolve().parents[3])


def test_the_address_of_the_database_can_be_given_to_the_application() -> None:
    assert settings(database_url=UNREACHABLE_DATABASE).database_url == UNREACHABLE_DATABASE


@pytest.mark.parametrize(
    ("host", "name"),
    [
        ("localhost:5173", "localhost"),
        ("127.0.0.1:8000", "127.0.0.1"),
        ("127.0.0.1", "127.0.0.1"),
        ("LOCALHOST", "localhost"),
        (" 127.0.0.1:8080 ", "127.0.0.1"),
        ("[::1]:8000", "::1"),
        ("[::1]", "::1"),
        ("[::1", "::1"),
        ("", ""),
    ],
)
def test_the_name_in_a_host_header_is_taken_without_the_port(host: str, name: str) -> None:
    assert hostname_of(host) == name
