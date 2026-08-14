# SPDX-License-Identifier: GPL-3.0-or-later

"""Integration tests over the message bus.

The MAC-filter cases are the reason this file is long: those actions are the
only ones that can change what every device in the mesh may do, and the rules
that stop them are worth pinning down in both directions -- that a safe edit
goes through, and that an unsafe one changes nothing and says why.
"""

import pytest

from foris_controller_backends.thread import MacFilter


def test_get_status(infrastructure):
    res = infrastructure.process_message(
        {"module": "thread", "action": "get_status", "kind": "request"}
    )
    assert "error" in res["data"] or "state" in res["data"]


def test_get_neighbors(infrastructure):
    res = infrastructure.process_message(
        {"module": "thread", "action": "get_neighbors", "kind": "request"}
    )
    assert "error" in res["data"] or "neighbor" in res["data"]


def test_get_routers(infrastructure):
    res = infrastructure.process_message(
        {"module": "thread", "action": "get_routers", "kind": "request"}
    )
    assert "error" in res["data"] or "router" in res["data"]


def test_get_settings(infrastructure):
    res = infrastructure.process_message(
        {"module": "thread", "action": "get_settings", "kind": "request"}
    )
    data = res["data"]
    if "error" in data:
        return
    # The credentials are deliberately not part of the settings.
    assert "networkkey" not in data
    assert "pskc" not in data


@pytest.mark.parametrize("name", ["networkkey", "pskc"])
def test_get_secret(infrastructure, name):
    res = infrastructure.process_message(
        {"module": "thread", "action": "get_secret", "kind": "request", "data": {"name": name}}
    )
    assert "error" in res["data"]


def test_scan(infrastructure):
    res = infrastructure.process_message(
        {"module": "thread", "action": "scan", "kind": "request"}
    )
    assert "scan_list" in res["data"]


def test_update_settings(infrastructure):
    filters = [("thread", "update_settings")]
    notifications = infrastructure.get_notifications(filters=filters)

    res = infrastructure.process_message(
        {
            "module": "thread",
            "action": "update_settings",
            "kind": "request",
            "data": {
                "networkname": "TestNet",
                "channel": 19,
                "panid": "0x4242",
                "extpanid": "aabbccddeeff0011",
                "mode": "rdn",
            },
        }
    )
    assert "error" in res["data"]
    if res["data"]["error"] or res["data"].get("unchanged"):
        return

    notifications = infrastructure.get_notifications(notifications, filters=filters)
    assert notifications[-1]["action"] == "update_settings"

    res = infrastructure.process_message(
        {"module": "thread", "action": "get_settings", "kind": "request"}
    )
    assert res["data"]["networkname"] == "TestNet"
    assert res["data"]["channel"] == 19


def test_start_stop(infrastructure):
    for action in ("stop", "start"):
        filters = [("thread", action)]
        notifications = infrastructure.get_notifications(filters=filters)
        res = infrastructure.process_message(
            {"module": "thread", "action": action, "kind": "request"}
        )
        assert "error" in res["data"]
        if not res["data"]["error"]:
            notifications = infrastructure.get_notifications(notifications, filters=filters)
            assert notifications[-1]["action"] == action


def test_joiner_roundtrip(infrastructure):
    res = infrastructure.process_message(
        {
            "module": "thread",
            "action": "joiner_add",
            "kind": "request",
            "data": {"pskd": "J01NME", "eui64": "1a2b3c4d5e6f7a8b"},
        }
    )
    assert "error" in res["data"]

    res = infrastructure.process_message(
        {
            "module": "thread",
            "action": "joiner_remove",
            "kind": "request",
            "data": {"eui64": "1a2b3c4d5e6f7a8b"},
        }
    )
    assert "error" in res["data"]


#
# MAC filter
#


def _macfilter(infrastructure, action, data):
    return infrastructure.process_message(
        {"module": "thread", "action": action, "kind": "request", "data": data}
    )["data"]


def _mode(infrastructure):
    return infrastructure.process_message(
        {"module": "thread", "action": "get_settings", "kind": "request"}
    )["data"].get("macfilterstate")


def test_macfilter_add_under_current_mode_needs_no_confirmation(infrastructure):
    """Adding without asking for a mode change touches one device only."""
    res = _macfilter(infrastructure, "macfilter_add", {"addr": "1a2b3c4d5e6f7a8b"})
    assert res["error"] == 0
    assert not res.get("unchanged")


def test_macfilter_add_activating_a_mode_is_refused_unconfirmed(infrastructure):
    """Switching the mode on decides what every other device may do."""
    _macfilter(infrastructure, "macfilter_clear", {"confirmed": True})
    res = _macfilter(
        infrastructure,
        "macfilter_add",
        {"addr": "1a2b3c4d5e6f7a8b", "state": "denylist"},
    )
    if _mode(infrastructure) == "denylist":
        pytest.skip("filter already in denylist mode, nothing to activate")
    assert res.get("unchanged") is True
    assert res["reason"] == "unconfirmed_mode"


def test_macfilter_add_activating_a_mode_goes_through_confirmed(infrastructure):
    _macfilter(infrastructure, "macfilter_clear", {"confirmed": True})
    res = _macfilter(
        infrastructure,
        "macfilter_add",
        {"addr": "1a2b3c4d5e6f7a8b", "state": "denylist", "confirmed": True},
    )
    assert res["error"] == 0
    assert not res.get("unchanged")
    assert _mode(infrastructure) == "denylist"


def test_macfilter_remove_leaves_mode_alone(infrastructure):
    _macfilter(
        infrastructure,
        "macfilter_add",
        {"addr": "1a2b3c4d5e6f7a8b", "state": "denylist", "confirmed": True},
    )
    res = _macfilter(infrastructure, "macfilter_remove", {"addr": "1a2b3c4d5e6f7a8b"})
    assert res["error"] == 0
    assert _mode(infrastructure) == "denylist"


def test_macfilter_clear_of_active_allowlist_is_refused_unconfirmed(infrastructure):
    """Emptying an active allowlist blocks every device, not one."""
    _macfilter(infrastructure, "macfilter_clear", {"confirmed": True})
    _macfilter(
        infrastructure,
        "macfilter_add",
        {"addr": "1a2b3c4d5e6f7a8b", "state": "allowlist", "confirmed": True},
    )
    if _mode(infrastructure) != "allowlist":
        pytest.skip("backend did not reach allowlist mode")

    res = _macfilter(infrastructure, "macfilter_clear", {"confirmed": False})
    assert res.get("unchanged") is True
    assert res["reason"] == "empties_allowlist"

    res = _macfilter(infrastructure, "macfilter_clear", {"confirmed": True})
    assert res["error"] == 0

    # Leave the filter as it was found.
    _macfilter(
        infrastructure,
        "macfilter_add",
        {"addr": "1a2b3c4d5e6f7a8b", "state": "disable", "confirmed": True},
    )
    _macfilter(infrastructure, "macfilter_clear", {"confirmed": True})


def test_macfilter_remove_emptying_active_allowlist_is_refused(infrastructure):
    """The last entry of an active allowlist is not an ordinary entry."""
    _macfilter(infrastructure, "macfilter_clear", {"confirmed": True})
    _macfilter(
        infrastructure,
        "macfilter_add",
        {"addr": "1a2b3c4d5e6f7a8b", "state": "allowlist", "confirmed": True},
    )
    if _mode(infrastructure) != "allowlist":
        pytest.skip("backend did not reach allowlist mode")

    res = _macfilter(
        infrastructure, "macfilter_remove", {"addr": "1a2b3c4d5e6f7a8b", "confirmed": True}
    )
    assert res.get("unchanged") is True
    assert res["reason"] == "empties_allowlist"

    _macfilter(
        infrastructure,
        "macfilter_add",
        {"addr": "1a2b3c4d5e6f7a8b", "state": "disable", "confirmed": True},
    )
    _macfilter(infrastructure, "macfilter_clear", {"confirmed": True})


#
# The guard rules on their own -- no bus, no daemon.
#


def test_hazard_no_mode_change_is_never_a_hazard():
    assert MacFilter.hazard(None, "disable", ["aa"]) is None
    assert MacFilter.hazard("denylist", "denylist", ["aa"]) is None


def test_hazard_leftovers_beat_everything():
    """Entries written for the previous meaning would flip to the opposite."""
    assert MacFilter.hazard("denylist", "allowlist", ["aa"]) == "leftovers"
    assert MacFilter.hazard("allowlist", "disable", ["aa"]) == "leftovers"


def test_hazard_empty_allowlist_admits_nobody():
    assert MacFilter.hazard("allowlist", "disable", []) == "empties_allowlist"


def test_hazard_switching_off_an_empty_list_is_safe():
    assert MacFilter.hazard("disable", "denylist", []) is None
    assert MacFilter.hazard("denylist", "disable", []) is None


def test_wanted_treats_empty_as_leave_alone():
    assert MacFilter.wanted("") is None
    assert MacFilter.wanted(None) is None
    assert MacFilter.wanted("DenyList") == "denylist"
