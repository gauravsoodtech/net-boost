"""Unit tests for initial watched-process detection."""

from core.process_watcher import ProcessWatcher


def test_already_running_game_emits_launch_when_watcher_starts():
    watcher = ProcessWatcher(["cs2.exe"], poll_interval_ms=0)
    launched = []
    calls = 0

    def current_running():
        nonlocal calls
        calls += 1
        if calls > 1:
            watcher._running = False
        return {"cs2.exe"}

    watcher._current_watched_running = current_running
    watcher.game_launched.connect(launched.append)

    watcher.run()

    assert launched == ["cs2.exe"]
