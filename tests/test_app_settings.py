from core import app_settings


def test_load_returns_defaults_when_file_is_missing(tmp_path):
    assert app_settings.load(str(tmp_path / "nope.json")) == app_settings.DEFAULTS


def test_load_returns_defaults_when_file_is_corrupt(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{broken", encoding="utf-8")
    assert app_settings.load(str(path)) == app_settings.DEFAULTS


def test_load_replaces_an_unsafe_ping_host(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"ping_host": "-t"}', encoding="utf-8")
    assert app_settings.load(str(path))["ping_host"] == "1.1.1.1"


def test_save_then_load_round_trip(tmp_path):
    path = str(tmp_path / "sub" / "settings.json")
    app_settings.save({"ping_host": "8.8.8.8"}, path)
    assert app_settings.load(path)["ping_host"] == "8.8.8.8"


def test_is_valid_host():
    for good in ("1.1.1.1", "dns.google", "2606:4700:4700::1111"):
        assert app_settings.is_valid_host(good)
    for bad in ("", "-t", "a b", "1.1.1.1 -t", "x;y"):
        assert not app_settings.is_valid_host(bad)
