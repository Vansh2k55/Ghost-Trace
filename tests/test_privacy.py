import pytest

from config.settings import Settings, SettingsStore
from core.privacy import REDACTED, Verdict, check_window, luhn_valid, redact_lines, redact_text

# Fake values assembled at runtime so that secret scanners do not flag this file.
SECRETS = [
    ("sk-" + "proj-" + "A1b2C3d4E5f6G7h8I9j0", "key is {}"),
    ("ghp_" + "a" * 36, "token {}"),
    ("AKIA" + "ABCDEFGHIJKLMNOP", "aws_access_key_id {}"),
    ("eyJ" + "hbGciOiJI.eyJzdWIiOiIx.c2lnbmF0dXJl", "cookie={}"),
    ("hunter2secret", 'password = "{}"'),
    ("S3cr3t-P@ss", "DB_PASSWORD={}"),
    ("abc123def456ghi7", "Authorization: Bearer {}"),
    ("pa55w0rd", "postgres://admin:{}@db.local:5432/app"),
    ("4111 1111 1111 1111", "card {}"),
    ("tok_9f8e7d6c5b4a", '{{"api_key": "{}"}}'),
]


@pytest.mark.parametrize(("secret", "template"), SECRETS)
def test_secrets_are_redacted(secret, template):
    result = redact_text(template.format(secret))
    assert secret not in result and REDACTED in result


@pytest.mark.parametrize(
    "line",
    [
        "password = request.form.password",
        "def check_password(password: str) -> bool:",
        'token = input("Enter token: ")',
        "X_train, X_test = train_test_split(X, y, test_size=0.2)",
        "order number 1234567890123456",
        "timestamp 1700000000000",
        "api_key = os.environ['API_KEY']",
    ],
)
def test_ordinary_code_is_not_redacted(line):
    assert redact_text(line) == line


def test_private_key_block_is_removed():
    lines = ["before", "-----BEGIN RSA PRIVATE KEY-----", "MIIEowIBAAKCAQEA",
             "-----END RSA PRIVATE KEY-----", "after"]
    result = redact_lines(lines)
    assert result.lines == ["before", REDACTED, REDACTED, REDACTED, "after"]
    assert result.flagged == [1, 2, 3]


def test_luhn():
    assert luhn_valid("4111111111111111") and not luhn_valid("4111111111111112")


@pytest.mark.parametrize(
    ("process", "title", "verdict"),
    [
        ("chrome.exe", "Docs - Google Chrome", Verdict.ALLOWED),
        ("Code.exe", "main.py - Visual Studio Code", Verdict.ALLOWED),
        ("notepad.exe", "notes", Verdict.NOT_ALLOWED),
        ("explorer.exe", "", Verdict.NOT_ALLOWED),
        ("KeePass.exe", "vault", Verdict.BLOCKED),
        ("LockApp.exe", "", Verdict.BLOCKED),
        ("chrome.exe", "Sign in - Google Accounts", Verdict.SENSITIVE_TITLE),
        ("chrome.exe", "New Incognito Tab", Verdict.SENSITIVE_TITLE),
        ("code.exe", ".env - project", Verdict.SENSITIVE_TITLE),
    ],
)
def test_window_rules(process, title, verdict):
    assert check_window(process, title, Settings()) is verdict


def test_exclusions_override_the_allowlist():
    settings = Settings(excluded_apps=["Chrome.exe"]).validate()
    assert check_window("chrome.exe", "page", settings) is Verdict.EXCLUDED
    settings = Settings(allowed_apps={"keepass.exe": "KeePass"}).validate()
    assert check_window("keepass.exe", "vault", settings) is Verdict.BLOCKED


def test_private_defaults():
    settings = Settings()
    assert not settings.auto_start_recording and not settings.consent_given
    assert settings.redact_sensitive
    assert set(settings.allowed_apps) == {"chrome.exe", "code.exe"}


def test_settings_persist_and_reset(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    store.current.capture_interval_seconds = 1  # clamped
    store.current.consent_given = True
    store.current.excluded_apps = [" Slack.EXE ", ""]
    store.save()
    loaded = SettingsStore(tmp_path / "s.json").current
    assert loaded.capture_interval_seconds == 3 and loaded.excluded_apps == ["slack.exe"]
    reset = store.reset()
    assert reset.excluded_apps == [] and reset.consent_given


def test_damaged_settings_fall_back_to_defaults(tmp_path):
    path = tmp_path / "s.json"
    path.write_text("{ broken", encoding="utf-8")
    assert SettingsStore(path).current == Settings()
    path.write_text('{"capture_interval_seconds": "fast", "unknown": 1}', encoding="utf-8")
    assert SettingsStore(path).current.capture_interval_seconds == 15
