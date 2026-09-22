"""Public secret loading uses the same policy as deployment settings."""

import pytest

from cpdi_config import REDACTED, read_secret_file, redact


def test_external_secret_policy_and_redaction(tmp_path):
    path = tmp_path / "credential"
    value = "random-looking-isolated-fixture-value"
    path.write_text(value)
    path.chmod(0o600)
    secret = read_secret_file(path, production=True)
    assert secret.get_secret_value() == value
    assert value not in repr(secret)
    assert redact({"message": value})["message"] == REDACTED
    path.chmod(0o644)
    with pytest.raises(ValueError, match="PERMISSIONS"):
        read_secret_file(path, production=True)
    path.chmod(0o600)
    path.write_text("change-me-before-deployment")
    with pytest.raises(ValueError, match="SECRET_VALUE"):
        read_secret_file(path, production=True)


def test_secret_files_are_absolute_regular_nonempty_and_bounded(tmp_path):
    with pytest.raises(ValueError, match="ABSOLUTE"):
        read_secret_file("relative", production=False)
    with pytest.raises(ValueError, match="UNREADABLE"):
        read_secret_file(tmp_path, production=False)
    path = tmp_path / "credential"
    path.write_text("")
    with pytest.raises(ValueError, match="INVALID"):
        read_secret_file(path, production=False)
    path.write_text("x" * 16_385)
    with pytest.raises(ValueError, match="TOO_LARGE"):
        read_secret_file(path, production=False)
