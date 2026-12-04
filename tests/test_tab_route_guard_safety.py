"""Safety regression for game endpoint discovery during Guard sessions."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from ui.tab_route import TabRoute
from ui.tab_monitor import TabMonitor


def test_server_discovery_emits_candidate_without_auto_tracing():
    route = SimpleNamespace(
        _detected_server_ip=None,
        _server_label=MagicMock(),
        _game_led=MagicMock(),
        _manual_ip_input=MagicMock(),
        server_found=MagicMock(),
        _on_trace_clicked=MagicMock(),
    )

    TabRoute._on_server_found(route, "203.0.113.25")

    assert route._detected_server_ip == "203.0.113.25"
    route._server_label.setText.assert_called_once_with(
        "Candidate endpoint: 203.0.113.25"
    )
    route._game_led.setState.assert_called_once_with("green")
    route._manual_ip_input.setText.assert_called_once_with("203.0.113.25")
    route.server_found.emit.assert_called_once_with("203.0.113.25")
    route._on_trace_clicked.assert_not_called()


def test_monitor_tab_rejects_late_sample_from_previous_host():
    monitor = SimpleNamespace(_current_host="203.0.113.25")

    TabMonitor.add_reading(monitor, "1.1.1.1", 999.0, False)

    assert vars(monitor) == {"_current_host": "203.0.113.25"}
