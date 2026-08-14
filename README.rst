foris-controller-thread-module
==============================

Thread border router module for foris-controller. It exposes otbr-agent's
``otbr`` ubus object to foris-controller clients, so a web frontend such as
reForis can manage the border router without ubus access of its own.

The module is the backend half of the reForis Thread/Matter plugin; the Matter
side lives in ``foris-controller-matter-module``.

Requirements
------------

* python3
* foris-controller
* openthread-br (providing otbr-agent and its ``otbr`` ubus object)

Installation
------------

::

    pip install .

Actions
-------

Reads
~~~~~

``get_status``
    Current network state. Reports ``configured`` separately from ``state``, so
    a stopped network that still holds a dataset is told apart from a
    factory-fresh device, and an unreachable daemon is told apart from a
    disabled network.

``get_neighbors``
    Mesh peers with their MAC-filter standing, plus the pending joiners. Names
    come from the SRP server registrations, which are the closest thing the
    mesh has to hostnames.

``get_routers``
    Router table. Empty unless this device is a router or the leader, since
    nothing else keeps one.

``get_settings``
    Current settings, without the credentials.

``get_secret``
    One named credential (``networkkey`` or ``pskc``), requested explicitly so
    the read can be logged and reasoned about on its own.

``scan``
    Active scan for nearby Thread networks.

Writes
~~~~~~

``update_settings``, ``attach``, ``start``, ``stop``, ``leave``,
``restart_radio``, ``commissioner_start``, ``joiner_add``, ``joiner_remove``,
``macfilter_add``, ``macfilter_remove``, ``macfilter_clear``.

The MAC filter
--------------

One address list serves both filter modes, so an edit that is harmless under
one meaning locks every device out under the other. Every mutation is therefore
evaluated against the current mode and the current contents, and answers
``{"error": 0, "unchanged": true, "reason": ...}`` rather than acting when it
cannot be made safely:

``unreadable``
    The mode or the list could not be read. A failed read is not an empty list.

``leftovers``
    A mode change would give entries written for the previous meaning the
    opposite one.

``empties_allowlist``
    An active allowlist with no entries admits nobody, so it filters every
    device rather than the one being edited.

``unconfirmed_mode``
    The change would also switch the mode on, which decides what every other
    device may do -- an allowlist of one blocks the rest of the mesh. Callers
    pass ``confirmed`` only when the operator was actually shown that.

Testing
-------

::

    pip install -e .[tests]
    pytest -vv tests
