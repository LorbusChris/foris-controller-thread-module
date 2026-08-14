# SPDX-License-Identifier: GPL-3.0-or-later

import logging

from foris_controller.handler_base import BaseMockHandler
from foris_controller.utils import logger_wrapper

from foris_controller_backends.thread import ERROR_INVALID_ARGS, MacFilter

from .. import Handler

logger = logging.getLogger(__name__)


class MockThreadHandler(Handler, BaseMockHandler):
    """In-memory border router.

    The guard rules are imported from the backend rather than restated here:
    a mock that answers differently from the router is worse than no mock,
    because the frontend is developed against it.
    """

    state = "leader"
    networkname = "OpenThreadDemo"
    interfacename = "wpan0"
    panid = "0x1234"
    extpanid = "1111111122222222"
    channel = 15
    mode = "rdn"
    partitionid = 1
    rloc16 = "0x4000"
    networkkey = "00112233445566778899aabbccddeeff"
    pskc = "aabbccddeeff00112233445566778899"

    macfilterstate = "disable"
    addrlist: list = []

    neighbors: list = [
        {
            "ExtAddress": "1a2b3c4d5e6f7a8b",
            "Rloc16": "0x4401",
            "Role": "child",
            "AvgRssi": -52,
            "LastRssi": -50,
            "LinkQualityIn": 3,
            "Age": 12,
        },
        {
            "ExtAddress": "9c8d7e6f5a4b3c2d",
            "Rloc16": "0x8800",
            "Role": "router",
            "AvgRssi": -68,
            "LastRssi": -71,
            "LinkQualityIn": 2,
            "Age": 4,
        },
    ]
    hostnames = {"1a2b3c4d5e6f7a8b": "demo-sensor"}

    routers: list = [
        {"Rloc16": "0x4000", "RouterId": 16, "Allocated": True, "LinkEstablished": False,
         "PathCost": 0, "LinkQualityIn": 0, "LinkQualityOut": 0, "Age": 0, "NextHop": 63},
        {"Rloc16": "0x8800", "RouterId": 34, "Allocated": True, "LinkEstablished": True,
         "PathCost": 1, "LinkQualityIn": 2, "LinkQualityOut": 2, "Age": 3, "NextHop": 34},
    ]

    joiners: list = []

    @logger_wrapper(logger)
    def get_status(self):
        result = {
            "state": self.state,
            "configured": self.state != "disabled" or self.panid != "0xffff",
            "interfacename": self.interfacename,
        }
        if result["configured"]:
            result.update(
                {
                    "networkname": self.networkname,
                    "panid": self.panid,
                    "channel": self.channel,
                }
            )
        if self.state != "disabled":
            result["rloc16"] = self.rloc16
            result["leaderdata"] = {
                "LeaderRouterId": 16,
                "PartitionId": self.partitionid,
                "Weighting": 64,
                "DataVersion": 21,
                "StableDataVersion": 19,
            }
        return result

    @logger_wrapper(logger)
    def get_neighbors(self):
        result = {
            "state": self.state,
            "neighbor": [],
            "joinernum": len(self.joiners),
            "joinerlist": list(self.joiners),
        }
        if self.state == "disabled":
            return {"state": self.state, "neighbor": [], "joinernum": 0, "joinerlist": []}

        for neighbor in self.neighbors:
            entry = dict(neighbor)
            if entry["ExtAddress"] in self.hostnames:
                entry["Hostname"] = self.hostnames[entry["ExtAddress"]]
            entry["Filtered"] = entry["ExtAddress"].lower() in self.addrlist
            result["neighbor"].append(entry)
        result["macfilter"] = self.macfilterstate
        return result

    @logger_wrapper(logger)
    def get_routers(self):
        result = {"state": self.state, "router": [], "linked": 0}
        if self.state not in ("router", "leader"):
            return result
        for router in self.routers:
            entry = dict(router)
            if entry["Rloc16"] == self.rloc16:
                entry["Self"] = True
            elif entry["LinkEstablished"]:
                result["linked"] += 1
            result["router"].append(entry)
        return result

    @logger_wrapper(logger)
    def get_settings(self):
        return {
            "networkname": self.networkname,
            "interfacename": self.interfacename,
            "panid": self.panid,
            "channel": self.channel,
            "extpanid": self.extpanid,
            "mode": self.mode,
            "partitionid": self.partitionid,
            "macfilterstate": self.macfilterstate,
            "addrlist": list(self.addrlist),
            "state": self.state,
        }

    @logger_wrapper(logger)
    def get_secret(self, name):
        if name == "networkkey":
            return {"error": 0, "value": self.networkkey}
        if name == "pskc":
            return {"error": 0, "value": self.pskc}
        return {"error": ERROR_INVALID_ARGS}

    @logger_wrapper(logger)
    def scan(self):
        return {
            "error": 0,
            "scan_list": [
                {
                    "NetworkName": "NeighbourNet",
                    "ExtPanId": "3333333344444444",
                    "PanId": "0x5678",
                    "Channel": 20,
                    "Rssi": -61,
                    "Lqi": 3,
                    "ExtAddress": "aabbccddeeff0011",
                    "JoinerUdpPort": 49152,
                }
            ],
        }

    @logger_wrapper(logger)
    def update_settings(self, data):
        want = MacFilter.wanted(data.get("macfilter"))
        if want is not None and want != MockThreadHandler.macfilterstate:
            hazard = MacFilter.hazard(want, self.macfilterstate, self.addrlist)
            if hazard is not None and not data.get("macfilter_confirmed"):
                return {"error": 0, "unchanged": True, "reason": hazard}
            MockThreadHandler.macfilterstate = want

        for field in ("networkname", "panid", "extpanid", "mode", "channel"):
            if data.get(field) is not None:
                setattr(MockThreadHandler, field, data[field])
        # An empty secret means "leave it as it is".
        if data.get("networkkey"):
            MockThreadHandler.networkkey = data["networkkey"]
        if data.get("pskc"):
            MockThreadHandler.pskc = data["pskc"]
        MockThreadHandler.state = "leader"
        return {"error": 0}

    @logger_wrapper(logger)
    def attach(self, panid, channel, networkkey):
        MockThreadHandler.panid = panid
        MockThreadHandler.channel = channel
        MockThreadHandler.networkkey = networkkey
        MockThreadHandler.state = "child"
        return {"error": 0}

    @logger_wrapper(logger)
    def start(self):
        MockThreadHandler.state = "leader"
        return {"error": 0}

    @logger_wrapper(logger)
    def stop(self):
        MockThreadHandler.state = "disabled"
        return {"error": 0}

    @logger_wrapper(logger)
    def leave(self):
        MockThreadHandler.state = "disabled"
        MockThreadHandler.panid = "0xffff"
        MockThreadHandler.addrlist = []
        return {"error": 0}

    @logger_wrapper(logger)
    def restart_radio(self):
        return {"error": 0, "interface": "thread"}

    @logger_wrapper(logger)
    def commissioner_start(self):
        return {"error": 0}

    @logger_wrapper(logger)
    def joiner_add(self, pskd, eui64):
        MockThreadHandler.joiners = [j for j in self.joiners if j.get("eui64") != eui64]
        MockThreadHandler.joiners.append({"pskd": pskd, "eui64": eui64})
        return {"error": 0}

    @logger_wrapper(logger)
    def joiner_remove(self, eui64):
        MockThreadHandler.joiners = [j for j in self.joiners if j.get("eui64") != eui64]
        return {"error": 0}

    @logger_wrapper(logger)
    def macfilter_add(self, addr, state, confirmed):
        if not addr:
            return {"error": ERROR_INVALID_ARGS}
        address = addr.lower()
        want = MacFilter.wanted(state)
        others = [entry for entry in self.addrlist if entry != address]

        hazard = MacFilter.hazard(want, self.macfilterstate, others)
        if hazard == "empties_allowlist":
            hazard = None
        if hazard is not None:
            return {"error": 0, "unchanged": True, "reason": hazard}
        if want is not None and want != self.macfilterstate and not confirmed:
            return {"error": 0, "unchanged": True, "reason": "unconfirmed_mode"}

        if address not in self.addrlist:
            MockThreadHandler.addrlist = self.addrlist + [address]
        if want is not None:
            MockThreadHandler.macfilterstate = want
        return {"error": 0}

    @logger_wrapper(logger)
    def macfilter_remove(self, addr, state, confirmed):
        if not addr:
            return {"error": ERROR_INVALID_ARGS}
        address = addr.lower()
        want = MacFilter.wanted(state)
        remaining = [entry for entry in self.addrlist if entry != address]

        hazard = MacFilter.hazard(want, self.macfilterstate, remaining)
        if hazard is not None:
            return {"error": 0, "unchanged": True, "reason": hazard}
        if (want or self.macfilterstate) == "allowlist" and not remaining and self.addrlist:
            return {"error": 0, "unchanged": True, "reason": "empties_allowlist"}
        if want is not None and want != self.macfilterstate and not confirmed:
            return {"error": 0, "unchanged": True, "reason": "unconfirmed_mode"}

        MockThreadHandler.addrlist = remaining
        if want is not None:
            MockThreadHandler.macfilterstate = want
        return {"error": 0}

    @logger_wrapper(logger)
    def macfilter_clear(self, confirmed):
        if self.macfilterstate == "allowlist" and self.addrlist and not confirmed:
            return {"error": 0, "unchanged": True, "reason": "empties_allowlist"}
        MockThreadHandler.addrlist = []
        return {"error": 0}
