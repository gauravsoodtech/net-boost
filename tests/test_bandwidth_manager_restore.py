"""Mock-only tests for DSCP cleanup confirmation."""

from unittest.mock import patch

from core import bandwidth_manager


def test_remove_dscp_policy_confirms_deleted_key():
    with patch.object(bandwidth_manager.winreg, "DeleteKey") as delete_key:
        assert bandwidth_manager.remove_dscp_policy("NetBoost_test") is True

    delete_key.assert_called_once()


def test_remove_dscp_policy_treats_missing_key_as_clean():
    with patch.object(
        bandwidth_manager.winreg,
        "DeleteKey",
        side_effect=FileNotFoundError,
    ):
        assert bandwidth_manager.remove_dscp_policy("NetBoost_missing") is True


def test_remove_dscp_policy_reports_access_failure():
    with patch.object(
        bandwidth_manager.winreg,
        "DeleteKey",
        side_effect=PermissionError("access denied"),
    ):
        assert bandwidth_manager.remove_dscp_policy("NetBoost_locked") is False


def test_remove_policy_and_class_wrappers_propagate_result():
    manager = bandwidth_manager.BandwidthManager()
    with patch(
        "core.bandwidth_manager.remove_dscp_policy",
        return_value=False,
    ):
        assert bandwidth_manager.remove_policy("NetBoost_locked") is False
        assert manager.remove_policy("NetBoost_locked") is False
        assert manager.remove_dscp_policy("NetBoost_locked") is False


def test_restore_reports_failed_policy_cleanup():
    with patch(
        "core.bandwidth_manager.remove_dscp_policy",
        side_effect=[True, False],
    ):
        result = bandwidth_manager.restore({
            "dscp_policies": ["NetBoost_one", "NetBoost_two"],
        })

    assert result is False
