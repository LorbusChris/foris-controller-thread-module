# SPDX-License-Identifier: GPL-3.0-or-later

import logging
import time

from foris_controller.handler_base import BaseOpenwrtHandler
from foris_controller.utils import logger_wrapper

from foris_controller_backends.thread import ThreadCmds, ThreadState

from .. import Handler

logger = logging.getLogger(__name__)


class OpenwrtThreadHandler(Handler, BaseOpenwrtHandler):
    state = ThreadState()
    cmds = ThreadCmds()

    @logger_wrapper(logger)
    def get_status(self):
        return self.state.get_status()

    @logger_wrapper(logger)
    def get_neighbors(self):
        # The SRP cache is keyed on wall-clock time; passing it in keeps the
        # backend free of its own clock reads and testable without patching.
        return self.state.get_neighbors(time.time())

    @logger_wrapper(logger)
    def get_routers(self):
        return self.state.get_routers()

    @logger_wrapper(logger)
    def get_settings(self):
        return self.state.get_settings()

    @logger_wrapper(logger)
    def get_secret(self, name):
        return self.state.get_secret(name)

    @logger_wrapper(logger)
    def scan(self):
        return self.state.scan()

    @logger_wrapper(logger)
    def update_settings(self, data):
        return self.cmds.update_settings(data)

    @logger_wrapper(logger)
    def attach(self, panid, channel, networkkey):
        return self.cmds.attach(panid, channel, networkkey)

    @logger_wrapper(logger)
    def start(self):
        return self.cmds.simple("threadstart")

    @logger_wrapper(logger)
    def stop(self):
        return self.cmds.simple("threadstop")

    @logger_wrapper(logger)
    def leave(self):
        return self.cmds.simple("leave")

    @logger_wrapper(logger)
    def restart_radio(self):
        return self.cmds.restart_radio()

    @logger_wrapper(logger)
    def commissioner_start(self):
        return self.cmds.simple("commissionerstart")

    @logger_wrapper(logger)
    def joiner_add(self, pskd, eui64):
        return self.cmds.joiner_add(pskd, eui64)

    @logger_wrapper(logger)
    def joiner_remove(self, eui64):
        return self.cmds.joiner_remove(eui64)

    @logger_wrapper(logger)
    def macfilter_add(self, addr, state, confirmed):
        return self.cmds.macfilter_add(addr, state, confirmed)

    @logger_wrapper(logger)
    def macfilter_remove(self, addr, state, confirmed):
        return self.cmds.macfilter_remove(addr, state, confirmed)

    @logger_wrapper(logger)
    def macfilter_clear(self, confirmed):
        return self.cmds.macfilter_clear(confirmed)
