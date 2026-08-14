# SPDX-License-Identifier: GPL-3.0-or-later

import logging

from foris_controller.handler_base import wrap_required_functions
from foris_controller.module_base import BaseModule

logger = logging.getLogger(__name__)


class ThreadModule(BaseModule):
    """Thread border router management.

    Actions split three ways: reads that a frontend may poll, writes that
    change one device's standing, and writes that change what the whole mesh
    may do. The last group answers ``{"unchanged": True, "reason": ...}``
    instead of acting when the change cannot be made safely -- see the
    MAC-filter rules in the backend.
    """

    logger = logging.getLogger(__name__)

    # Reads

    def action_get_status(self, data):
        """Current network state, and the committed dataset of a stopped one
        :param data: supposed to be {}
        :type data: dict
        :returns: state summary
        :rtype: dict
        """
        return self.handler.get_status()

    def action_get_neighbors(self, data):
        """Mesh peers, their filter standing, and the pending joiners
        :param data: supposed to be {}
        :type data: dict
        :returns: neighbour summary
        :rtype: dict
        """
        return self.handler.get_neighbors()

    def action_get_routers(self, data):
        """Router table; empty unless this device is a router or the leader
        :param data: supposed to be {}
        :type data: dict
        :returns: router summary
        :rtype: dict
        """
        return self.handler.get_routers()

    def action_get_settings(self, data):
        """Current settings, without the credentials
        :param data: supposed to be {}
        :type data: dict
        :returns: current settings
        :rtype: dict
        """
        return self.handler.get_settings()

    def action_get_secret(self, data):
        """Read one named credential (networkkey or pskc)
        :param data: {"name": "networkkey"|"pskc"}
        :type data: dict
        :returns: {"error": ..., "value": ...}
        :rtype: dict
        """
        return self.handler.get_secret(data["name"])

    def action_scan(self, data):
        """Active scan for nearby Thread networks
        :param data: supposed to be {}
        :type data: dict
        :returns: {"scan_list": [...], "error": ...}
        :rtype: dict
        """
        return self.handler.scan()

    # Writes

    def action_update_settings(self, data):
        """Update the network settings, forming or updating the network
        :param data: new settings
        :type data: dict
        :returns: {"error": ...} or {"unchanged": True, "reason": ...}
        :rtype: dict
        """
        res = self.handler.update_settings(data)
        if not res.get("error") and not res.get("unchanged"):
            self.notify("update_settings", data)
        return res

    def action_attach(self, data):
        """Join an existing network with credentials from a scan
        :param data: {"panid": ..., "channel": ..., "networkkey": ...}
        :type data: dict
        :returns: {"error": ...}
        :rtype: dict
        """
        res = self.handler.attach(data["panid"], data["channel"], data["networkkey"])
        if not res.get("error"):
            self.notify("attach", {"panid": data["panid"], "channel": data["channel"]})
        return res

    def action_start(self, data):
        """Bring the Thread network up
        :param data: supposed to be {}
        :type data: dict
        :returns: {"error": ...}
        :rtype: dict
        """
        res = self.handler.start()
        if not res.get("error"):
            self.notify("start")
        return res

    def action_stop(self, data):
        """Take the Thread network down, keeping the dataset
        :param data: supposed to be {}
        :type data: dict
        :returns: {"error": ...}
        :rtype: dict
        """
        res = self.handler.stop()
        if not res.get("error"):
            self.notify("stop")
        return res

    def action_leave(self, data):
        """Leave the network and erase the committed dataset
        :param data: supposed to be {}
        :type data: dict
        :returns: {"error": ...}
        :rtype: dict
        """
        res = self.handler.leave()
        if not res.get("error"):
            self.notify("leave")
        return res

    def action_restart_radio(self, data):
        """Respawn otbr-agent by bouncing its netifd interface
        :param data: supposed to be {}
        :type data: dict
        :returns: {"error": ..., "interface": ...}
        :rtype: dict
        """
        return self.handler.restart_radio()

    def action_commissioner_start(self, data):
        """Start the commissioner, so joiners can be admitted
        :param data: supposed to be {}
        :type data: dict
        :returns: {"error": ...}
        :rtype: dict
        """
        return self.handler.commissioner_start()

    def action_joiner_add(self, data):
        """Admit a device by its join passphrase
        :param data: {"pskd": ..., "eui64": ...}
        :type data: dict
        :returns: {"error": ...}
        :rtype: dict
        """
        return self.handler.joiner_add(data["pskd"], data["eui64"])

    def action_joiner_remove(self, data):
        """Withdraw a pending joiner
        :param data: {"eui64": ...}
        :type data: dict
        :returns: {"error": ...}
        :rtype: dict
        """
        return self.handler.joiner_remove(data["eui64"])

    def action_macfilter_add(self, data):
        """Add an address to the MAC filter list
        :param data: {"addr": ..., "state": ..., "confirmed": ...}
        :type data: dict
        :returns: {"error": ...} or {"unchanged": True, "reason": ...}
        :rtype: dict
        """
        return self.handler.macfilter_add(
            data["addr"], data.get("state"), data.get("confirmed", False)
        )

    def action_macfilter_remove(self, data):
        """Remove an address from the MAC filter list
        :param data: {"addr": ..., "state": ..., "confirmed": ...}
        :type data: dict
        :returns: {"error": ...} or {"unchanged": True, "reason": ...}
        :rtype: dict
        """
        return self.handler.macfilter_remove(
            data["addr"], data.get("state"), data.get("confirmed", False)
        )

    def action_macfilter_clear(self, data):
        """Empty the MAC filter list
        :param data: {"confirmed": ...}
        :type data: dict
        :returns: {"error": ...} or {"unchanged": True, "reason": ...}
        :rtype: dict
        """
        return self.handler.macfilter_clear(data.get("confirmed", False))


@wrap_required_functions(
    [
        "get_status",
        "get_neighbors",
        "get_routers",
        "get_settings",
        "get_secret",
        "scan",
        "update_settings",
        "attach",
        "start",
        "stop",
        "leave",
        "restart_radio",
        "commissioner_start",
        "joiner_add",
        "joiner_remove",
        "macfilter_add",
        "macfilter_remove",
        "macfilter_clear",
    ]
)
class Handler(object):
    pass
