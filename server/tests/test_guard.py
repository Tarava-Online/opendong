import pytest

from tests.conftest import destructive_guard_error

SAFE = [
    "postgresql://u:p@127.0.0.1:5432/opendong_test",
    "postgresql://u:p@localhost/x_test",
    "postgresql://u:p@[::1]:5432/x_test",
    "postgresql://u:p@/x_test?host=/var/run/postgresql",
    "postgresql://u@/x_test",
]
UNSAFE = [
    "postgresql://u:p@db.example.org:5432/opendong_test",
    "postgresql://u:p@127.0.0.1:5432/opendong",
    "postgresql://u:p@db.example.org/opendong",
    "postgresql://u:p@127.0.0.1:5432/",
]


@pytest.mark.parametrize("url", SAFE)
def test_guard_allows_local_test_databases(url: str) -> None:
    assert destructive_guard_error(url, False) is None


@pytest.mark.parametrize("url", UNSAFE)
def test_guard_refuses_others_without_password_leak(url: str) -> None:
    message = destructive_guard_error(url, False)
    assert message is not None
    assert "OPENDONG_TEST_ALLOW_DESTRUCTIVE" in message
    assert ":p@" not in message


@pytest.mark.parametrize("url", UNSAFE)
def test_guard_override(url: str) -> None:
    assert destructive_guard_error(url, True) is None
