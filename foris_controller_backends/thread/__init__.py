# SPDX-License-Identifier: GPL-3.0-or-later

"""Backend for the Thread border router.

Everything here talks to otbr-agent's ``otbr`` ubus object, which is the same
interface the LuCI application uses through its rpcd ucode backend. The
mutating calls carry the MAC-filter safety rules with them: the filter list is
shared between the two modes, so an edit that is harmless under one meaning
locks every device out under the other, and the decision cannot be made without
reading the mode and the list first.
"""

import logging
import re
import typing

from foris_controller.exceptions import FailedToParseCommandOutput
from foris_controller_backends.cmdline import BaseCmdLine
from foris_controller_backends.ubus import UbusBackend

logger = logging.getLogger(__name__)

#: otbr-agent reports its otError code in an ``Error`` field; 255 is what we
#: synthesize when the daemon cannot be reached at all, matching the LuCI
#: backend so both frontends render the same failure.
ERROR_UNREACHABLE = 255
#: OT_ERROR_INVALID_ARGS
ERROR_INVALID_ARGS = 7
#: OT_ERROR_ALREADY -- the entry was already on the filter list.
ERROR_ALREADY = 24

#: An unprovisioned device reads as the broadcast PAN id.
PANID_BROADCAST = 0xFFFF

#: SRP registrations change on the order of minutes while a watching frontend
#: polls every couple of seconds; cache the ot-ctl reads in between.
SRP_CACHE_SECONDS = 30


class OtbrUbus(BaseCmdLine):
    """Thin wrapper over the ``otbr`` ubus object."""

    OBJECT = "otbr"

    @staticmethod
    def call(method: str, data: typing.Optional[dict] = None) -> dict:
        """Call an otbr method and normalize its error reporting.

        Returns a dict in every case: an unreachable daemon becomes
        ``{"error": ERROR_UNREACHABLE}`` rather than ``None``, so callers never
        have to distinguish "no reply" from "error reply".
        """
        reply = UbusBackend.call_ubus(OtbrUbus.OBJECT, method, data)
        if reply is None:
            return {"error": ERROR_UNREACHABLE}
        # The daemon spells it "Error" (AppendResult() in otubus.cpp); the rest
        # of this module uses the lowercase form.
        if "error" not in reply and "Error" in reply:
            reply["error"] = reply["Error"]
        return reply

    @staticmethod
    def failed(reply: dict) -> bool:
        return bool(reply.get("error", 0))


class OtCtl(BaseCmdLine):
    """The few readings that are not exposed over ubus.

    SRP server registrations are the only source of a friendly name for a mesh
    device, and they are CLI-only. Root context, same as the LuCI backend.
    """

    OT_CTL = "/usr/sbin/ot-ctl"

    @staticmethod
    def _lines(args: str) -> typing.List[str]:
        retval, stdout, _ = BaseCmdLine._run_command(OtCtl.OT_CTL, *args.split())
        if retval != 0:
            return []
        try:
            return [line.strip() for line in stdout.decode("utf-8").splitlines()]
        except UnicodeDecodeError as exc:
            raise FailedToParseCommandOutput(("ot-ctl", args), stdout) from exc

    @staticmethod
    def srp_hostnames() -> typing.Dict[str, str]:
        """Lowercased mesh address -> registered SRP host name."""
        result: typing.Dict[str, str] = {}
        host = None
        for line in OtCtl._lines("srp server host"):
            match = re.match(r"^([^.\s]+)\.default\.service\.arpa\.$", line)
            if match:
                host = match.group(1)
                continue
            match = re.match(r"^addresses: \[(.+)\]$", line)
            if match and host:
                for address in match.group(1).split(", "):
                    result[address.strip().lower()] = host
        return result

    @staticmethod
    def child_addresses() -> typing.Dict[str, typing.List[str]]:
        """Child RLOC16 (lowercase hex, no 0x) -> registered addresses."""
        result: typing.Dict[str, typing.List[str]] = {}
        for line in OtCtl._lines("childip"):
            match = re.match(r"^([0-9a-fA-F]{4}): (.+)$", line)
            if match:
                result.setdefault(match.group(1).lower(), []).append(match.group(2).strip().lower())
        return result


class SrpCache:
    """Process-local cache of the two ot-ctl readings."""

    def __init__(self):
        self.at = 0.0
        self.hosts: typing.Dict[str, str] = {}
        self.children: typing.Dict[str, typing.List[str]] = {}

    def lookup(self, now: float) -> typing.Tuple[dict, dict]:
        if self.at == 0.0 or now < self.at or now - self.at > SRP_CACHE_SECONDS:
            self.hosts = OtCtl.srp_hostnames()
            # Children are matched through their registered addresses, so the
            # second read is pointless when nothing registered a name.
            self.children = OtCtl.child_addresses() if self.hosts else {}
            self.at = now
        return self.hosts, self.children


class MacFilter:
    """The filter's mode, its list, and the rules that keep edits honest."""

    @staticmethod
    def mode() -> typing.Optional[str]:
        """Current mode, or None when it could not be read.

        A read that failed is not a disabled filter: the daemon reports an
        unreadable mode as the literal string "error", and no edit is safe
        against a mode nobody knows.
        """
        mode = OtbrUbus.call("macfilterstate").get("state")
        if mode is None or str(mode).lower() == "error":
            return None
        return str(mode).lower()

    @staticmethod
    def addresses() -> typing.Optional[typing.List[str]]:
        """Current filter list, or None when it could not be read."""
        addrlist = OtbrUbus.call("macfilteraddr").get("addrlist")
        if not isinstance(addrlist, list):
            return None
        return [str(address).lower() for address in addrlist]

    @staticmethod
    def snapshot() -> typing.Optional[dict]:
        mode = MacFilter.mode()
        addresses = MacFilter.addresses()
        if mode is None or addresses is None:
            return None
        return {"mode": mode, "list": addresses}

    @staticmethod
    def wanted(state: typing.Optional[str]) -> typing.Optional[str]:
        """An absent or empty state argument means "leave the mode alone"."""
        return state.lower() if state else None

    @staticmethod
    def hazard(
        want: typing.Optional[str], mode: str, addresses: typing.List[str]
    ) -> typing.Optional[str]:
        """What makes a mode change unsafe, given the list it reinterprets.

        None when the change is safe, or is not a change at all.
        """
        if want is None or want == mode:
            return None
        if addresses:
            # Entries written for the previous meaning flip to the opposite.
            return "leftovers"
        if want == "allowlist":
            # An allowlist that admits nobody filters every device.
            return "empties_allowlist"
        return None


class ThreadState:
    """Read-only summaries: status, neighbours, router table, settings."""

    def __init__(self):
        self.srp = SrpCache()

    def get_status(self) -> dict:
        state_reply = OtbrUbus.call("state")
        # Telling "otbr-agent is unreachable" apart from "Thread is disabled"
        # matters: without it both render as a disabled network.
        if OtbrUbus.failed(state_reply):
            return {"error": state_reply["error"]}

        state = state_reply.get("State", "disabled")
        result: dict = {"state": state, "configured": False}

        if state != "disabled":
            result["configured"] = True
            result["networkname"] = OtbrUbus.call("networkname").get("NetworkName")
            result["panid"] = OtbrUbus.call("panid").get("PanId")
            result["channel"] = OtbrUbus.call("channel").get("Channel")
            result["rloc16"] = OtbrUbus.call("rloc16").get("rloc16")
            leaderdata = OtbrUbus.call("leaderdata").get("leaderdata")
            if leaderdata:
                result["leaderdata"] = leaderdata
        else:
            # A stopped network keeps its committed dataset, so report it and
            # let the frontend offer to enable the network rather than create
            # one. Parse the PAN id rather than compare its spelling: the stock
            # ubus formats it "0x%04x", but a bare hex string or a plain number
            # must not make a factory-fresh device read as provisioned.
            raw = OtbrUbus.call("panid").get("PanId")
            panid = _as_int(raw)
            result["configured"] = panid is not None and panid != PANID_BROADCAST
            if result["configured"]:
                result["networkname"] = OtbrUbus.call("networkname").get("NetworkName")
                result["panid"] = raw
                result["channel"] = OtbrUbus.call("channel").get("Channel")

        result["interfacename"] = OtbrUbus.call("interfacename").get("InterfaceName")
        return result

    def get_neighbors(self, now: float) -> dict:
        state_reply = OtbrUbus.call("state")
        if OtbrUbus.failed(state_reply):
            return {"error": state_reply["error"]}

        state = state_reply.get("State")
        result: dict = {"state": state, "neighbor": [], "joinernum": 0, "joinerlist": []}
        if state == "disabled":
            return result

        # A child has one peer that matters -- its parent -- and reports it
        # through a different method than a router's neighbour table.
        if state == "child":
            neighbors = OtbrUbus.call("parent").get("parent_list") or []
        else:
            neighbors = OtbrUbus.call("neighbor").get("neighbor_list") or []
        result["neighbor"] = list(neighbors)

        self._add_hostnames(result["neighbor"], now)
        self._add_filter_standing(result)

        joiners = OtbrUbus.call("joinernum")
        result["joinernum"] = joiners.get("joinernum") or 0
        if result["joinernum"] and joiners.get("joinerList"):
            result["joinerlist"] = list(joiners["joinerList"])

        return result

    def _add_hostnames(self, neighbors: typing.List[dict], now: float) -> None:
        """Attach the SRP-registered name to each neighbour that has one.

        A Thread device announces itself to the mesh by registering a host with
        this border router's SRP server; that name is the closest thing to a
        hostname the mesh has. (Matter devices register their extended MAC by
        design, so for them this adds no friendly name.)
        """
        if not neighbors:
            return
        hosts, child_addresses = self.srp.lookup(now)
        if not hosts:
            return
        for neighbor in neighbors:
            key = str(neighbor.get("Rloc16", "")).lower().replace("0x", "")
            for address in child_addresses.get(key, []):
                if address in hosts:
                    neighbor["Hostname"] = hosts[address]
                    break

    def _add_filter_standing(self, result: dict) -> None:
        """The mode and each neighbour's own standing on the filter list.

        Both are left unset when unreadable, so the frontend can tell "not
        filtered" apart from "unknown" and withhold the per-device actions
        rather than offer one whose meaning it cannot predict.
        """
        mode = MacFilter.mode()
        if mode is not None:
            result["macfilter"] = mode
        addresses = MacFilter.addresses()
        if addresses is not None:
            for neighbor in result["neighbor"]:
                neighbor["Filtered"] = str(neighbor.get("ExtAddress", "")).lower() in addresses

    def get_routers(self) -> dict:
        state_reply = OtbrUbus.call("state")
        if OtbrUbus.failed(state_reply):
            return {"error": state_reply["error"]}

        state = state_reply.get("State")
        result: dict = {"state": state, "router": [], "linked": 0}
        # Only a router or a leader keeps a router table: a child has none and a
        # disabled interface has no mesh. An empty list lets the frontend leave
        # the section out instead of showing an empty one.
        if state not in ("router", "leader"):
            return result

        table = OtbrUbus.call("routertable")
        if OtbrUbus.failed(table):
            return {"error": table["error"]}

        # This device appears in its own router table with a zero path cost,
        # link quality and age that would otherwise read as a dead router.
        # Identify it by RLOC16, not by NextHop == 63: that is the
        # invalid-router-id sentinel and also means "no route to this one".
        own_rloc = _rloc_hex(OtbrUbus.call("rloc16").get("rloc16"))

        for router in table.get("router_list") or []:
            # An unallocated router id is a free slot, not a device.
            if not router.get("Allocated"):
                continue
            router["Rloc16"] = _rloc_hex(router.get("Rloc16"))
            if own_rloc is not None and router["Rloc16"] == own_rloc:
                router["Self"] = True
            elif router.get("LinkEstablished"):
                result["linked"] += 1
            result["router"].append(router)

        return result

    def get_settings(self) -> dict:
        state_reply = OtbrUbus.call("state")
        # Otherwise every field comes back null and the frontend renders blank
        # inputs that an operator can submit against a dead daemon.
        if OtbrUbus.failed(state_reply):
            return {"error": state_reply["error"]}

        return {
            "networkname": OtbrUbus.call("networkname").get("NetworkName"),
            "interfacename": OtbrUbus.call("interfacename").get("InterfaceName"),
            "panid": OtbrUbus.call("panid").get("PanId"),
            "channel": OtbrUbus.call("channel").get("Channel"),
            "extpanid": OtbrUbus.call("extpanid").get("ExtPanId"),
            "mode": OtbrUbus.call("mode").get("Mode"),
            "partitionid": OtbrUbus.call("partitionid").get("Partitionid"),
            "macfilterstate": MacFilter.mode(),
            "addrlist": MacFilter.addresses(),
            "state": state_reply.get("State"),
        }

    @staticmethod
    def get_secret(name: str) -> dict:
        """Hand out one credential, named explicitly.

        The network key and the commissioner credential are deliberately kept
        out of get_settings: a page that only displays the configuration has no
        use for them, and reading one this way is a request that can be logged
        and reasoned about on its own.
        """
        if name == "networkkey":
            reply = OtbrUbus.call("networkkey")
            return {"error": reply.get("error", 0), "value": reply.get("Networkkey")}
        if name == "pskc":
            reply = OtbrUbus.call("pskc")
            return {"error": reply.get("error", 0), "value": reply.get("pskc")}
        return {"error": ERROR_INVALID_ARGS}

    @staticmethod
    def scan() -> dict:
        reply = OtbrUbus.call("scan")
        return {"scan_list": reply.get("scan_list") or [], "error": reply.get("error", 0)}


class ThreadCmds:
    """The mutating half."""

    @staticmethod
    def update_settings(data: dict) -> dict:
        state_reply = OtbrUbus.call("state")
        if OtbrUbus.failed(state_reply):
            return {"error": state_reply["error"]}
        state = state_reply.get("State")

        # The filter mode is the one setting whose meaning depends on data the
        # form does not carry. Refuse a change that would reinterpret an
        # existing list or activate an allowlist admitting nobody, unless the
        # operator confirmed it with the list in front of them.
        want = MacFilter.wanted(data.get("macfilter"))
        if want is not None:
            snapshot = MacFilter.snapshot()
            if snapshot is None:
                return {"error": 0, "unchanged": True, "reason": "unreadable"}
            if want == snapshot["mode"]:
                want = None
            else:
                hazard = MacFilter.hazard(want, snapshot["mode"], snapshot["list"])
                if hazard is not None and not data.get("macfilter_confirmed"):
                    return {"error": 0, "unchanged": True, "reason": hazard}

        if state == "disabled":
            result = ThreadCmds._apply_offline(data, want)
        else:
            result = ThreadCmds._apply_online(data, want)
        return {"error": result.get("error", 0)}

    @staticmethod
    def _apply_offline(data: dict, want: typing.Optional[str]) -> dict:
        """Set each field individually, then bring the network up."""
        steps: typing.List[typing.Tuple[str, dict]] = [
            ("setnetworkname", {"networkname": data.get("networkname")}),
            ("setchannel", {"channel": data.get("channel")}),
            ("setpanid", {"panid": data.get("panid")}),
            ("setextpanid", {"extpanid": data.get("extpanid")}),
            ("setmode", {"mode": data.get("mode")}),
        ]
        # An empty secret means "leave it as it is": the form does not carry
        # the current values, so it cannot resubmit them.
        if data.get("networkkey"):
            steps.append(("setnetworkkey", {"networkkey": data["networkkey"]}))
        if data.get("pskc"):
            steps.append(("setpskc", {"pskc": data["pskc"]}))

        for method, args in steps:
            reply = OtbrUbus.call(method, args)
            if OtbrUbus.failed(reply):
                return reply
        if want is not None:
            reply = OtbrUbus.call("macfiltersetstate", {"state": want})
            if OtbrUbus.failed(reply):
                return reply
        return OtbrUbus.call("threadstart")

    @staticmethod
    def _apply_online(data: dict, want: typing.Optional[str]) -> dict:
        """A running network takes the whole change as one management set."""
        args = {
            "networkname": data.get("networkname"),
            "extpanid": data.get("extpanid"),
            "panid": data.get("panid"),
            "channel": "%d" % data["channel"],
        }
        if data.get("networkkey"):
            args["networkkey"] = data["networkkey"]
        if data.get("pskc"):
            args["pskc"] = data["pskc"]
        result = OtbrUbus.call("mgmtset", args)
        if not OtbrUbus.failed(result) and want is not None:
            result = OtbrUbus.call("macfiltersetstate", {"state": want})
        return result

    @staticmethod
    def attach(panid: str, channel: int, networkkey: str) -> dict:
        steps = [
            ("setpanid", {"panid": panid}),
            ("setchannel", {"channel": channel}),
            ("setnetworkkey", {"networkkey": networkkey}),
        ]
        for method, args in steps:
            reply = OtbrUbus.call(method, args)
            if OtbrUbus.failed(reply):
                return {"error": reply["error"]}
        return {"error": OtbrUbus.call("threadstart").get("error", 0)}

    @staticmethod
    def simple(method: str) -> dict:
        return {"error": OtbrUbus.call(method).get("error", 0)}

    @staticmethod
    def restart_radio() -> dict:
        """Bounce the netifd interface that runs the border router.

        There is no radio-restart operation; respawning otbr-agent by taking
        its interface down and up is the closest analogue.
        """
        dump = UbusBackend.call_ubus("network.interface", "dump") or {}
        for interface in dump.get("interface") or []:
            if interface.get("proto") not in ("thread", "openthread"):
                continue
            name = interface["interface"]
            UbusBackend.call_ubus("network.interface.%s" % name, "down")
            UbusBackend.call_ubus("network.interface.%s" % name, "up")
            return {"error": 0, "interface": name}
        return {"error": ERROR_UNREACHABLE}

    @staticmethod
    def joiner_add(pskd: str, eui64: str) -> dict:
        return {"error": OtbrUbus.call("joineradd", {"pskd": pskd, "eui64": eui64}).get("error", 0)}

    @staticmethod
    def joiner_remove(eui64: str) -> dict:
        return {"error": OtbrUbus.call("joinerremove", {"eui64": eui64}).get("error", 0)}

    @staticmethod
    def macfilter_clear(confirmed: bool) -> dict:
        snapshot = MacFilter.snapshot()
        if snapshot is None:
            return {"error": 0, "unchanged": True, "reason": "unreadable"}
        # Emptying an active allowlist blocks every device, so it needs the
        # operator's explicit go-ahead with the list on screen.
        if snapshot["mode"] == "allowlist" and snapshot["list"] and not confirmed:
            return {"error": 0, "unchanged": True, "reason": "empties_allowlist"}
        return {"error": OtbrUbus.call("macfilterclear").get("error", 0)}

    @staticmethod
    def macfilter_add(addr: str, state: typing.Optional[str], confirmed: bool) -> dict:
        if not addr:
            return {"error": ERROR_INVALID_ARGS}
        snapshot = MacFilter.snapshot()
        if snapshot is None:
            return {"error": 0, "unchanged": True, "reason": "unreadable"}

        address = addr.lower()
        want = MacFilter.wanted(state)
        others = [entry for entry in snapshot["list"] if entry != address]

        # Turning a mode on next to entries from an earlier list would give
        # those entries the opposite meaning, and the address added here would
        # join a list that means the opposite of the intent. Change nothing.
        hazard = MacFilter.hazard(want, snapshot["mode"], others)
        # Only leftovers can apply to an add: the address written here is in
        # the list this produces, so it can never leave an active allowlist
        # empty, and reporting that would tell the operator the opposite of
        # what would have happened.
        if hazard == "empties_allowlist":
            hazard = None
        if hazard is not None:
            return {"error": 0, "unchanged": True, "reason": hazard}

        # Adding under the mode already in force affects this device only, but
        # switching the mode on decides what every other device may do -- an
        # allowlist of one blocks the rest of the mesh.
        if want is not None and want != snapshot["mode"] and not confirmed:
            return {"error": 0, "unchanged": True, "reason": "unconfirmed_mode"}

        reply = OtbrUbus.call("macfilteradd", {"addr": addr})
        error = reply.get("error", 0)
        # Already (24) means the entry was there; the mode may still need
        # switching on for it.
        if error not in (0, ERROR_ALREADY):
            return {"error": error}
        if want is not None and want != snapshot["mode"]:
            set_reply = OtbrUbus.call("macfiltersetstate", {"state": want})
            if OtbrUbus.failed(set_reply):
                return {"error": set_reply["error"], "reason": "mode_unchanged"}
        return {"error": error}

    @staticmethod
    def macfilter_remove(addr: str, state: typing.Optional[str], confirmed: bool) -> dict:
        if not addr:
            return {"error": ERROR_INVALID_ARGS}
        snapshot = MacFilter.snapshot()
        if snapshot is None:
            return {"error": 0, "unchanged": True, "reason": "unreadable"}

        address = addr.lower()
        want = MacFilter.wanted(state)
        remaining = [entry for entry in snapshot["list"] if entry != address]

        # A mode switch would reinterpret whatever stays behind.
        hazard = MacFilter.hazard(want, snapshot["mode"], remaining)
        if hazard is not None:
            return {"error": 0, "unchanged": True, "reason": hazard}
        # An active allowlist with no entries admits nobody, so emptying one
        # filters every neighbour rather than this single device.
        if (want or snapshot["mode"]) == "allowlist" and not remaining and snapshot["list"]:
            return {"error": 0, "unchanged": True, "reason": "empties_allowlist"}
        if want is not None and want != snapshot["mode"] and not confirmed:
            return {"error": 0, "unchanged": True, "reason": "unconfirmed_mode"}

        reply = OtbrUbus.call("macfilterremove", {"addr": addr})
        if OtbrUbus.failed(reply):
            return {"error": reply["error"]}
        if want is not None and want != snapshot["mode"]:
            set_reply = OtbrUbus.call("macfiltersetstate", {"state": want})
            if OtbrUbus.failed(set_reply):
                return {"error": set_reply["error"], "reason": "mode_unchanged"}
        return {"error": 0}


def _as_int(value) -> typing.Optional[int]:
    """Coerce "0xffff", "65535" or a plain number; None for anything else."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value), 0)
    except (TypeError, ValueError):
        return None


def _rloc_hex(value) -> typing.Optional[str]:
    """otbr reports Rloc16 as "0x%04x", but older builds emitted a bare number
    from routertable while neighbor and parent already used the string form.
    Accept either, so this works against a border router predating that.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value.lower()
    return "0x%04x" % value
