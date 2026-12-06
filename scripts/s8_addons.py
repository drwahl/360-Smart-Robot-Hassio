"""mitmproxy script that wires the S8 proxy addon modules into cn360-proxy.

Generated into <proxy>/python/ by scripts/apply-proxy-patches.sh. Load it with an extra
`--scripts python/s8_addons.py` next to mitm.py. Every module listed in S8_ADDONS.txt
(one name per line, written by the apply script from proxy-patches/*.py) whose
request/response/error hooks are not already called from HttpHandler.py is called here,
so new addon files need no further wiring.
"""
import importlib
import logging
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

_LOGGER = logging.getLogger("s8_addons")


def _already_wired(name):
    try:
        with open(os.path.join(HERE, "HttpHandler.py")) as f:
            return re.search(rf"^\s*{re.escape(name)}\.(request|response)\(", f.read(), re.M) is not None
    except OSError:
        return False


def _modules():
    try:
        with open(os.path.join(HERE, "S8_ADDONS.txt")) as f:
            names = [n.strip() for n in f if n.strip() and not n.startswith("#")]
    except OSError:
        names = []
    mods = []
    for name in names:
        if _already_wired(name):
            _LOGGER.info(f"addon {name}: wired in HttpHandler, skipping")
            continue
        try:
            mods.append(importlib.import_module(name))
            _LOGGER.info(f"addon {name}: loaded")
        except Exception as e:  # never take the proxy down for an optional addon
            _LOGGER.error(f"addon {name}: import failed: {e}")
    return mods


class S8Addons:
    def __init__(self):
        self.mods = _modules()

    def _call(self, hook, flow):
        for m in self.mods:
            fn = getattr(m, hook, None)
            if not fn:
                continue
            try:
                if fn(flow) and hook == "request":
                    return  # addon answered the request
            except Exception as e:
                _LOGGER.error(f"addon {m.__name__}.{hook} failed: {e}")

    def request(self, flow):
        self._call("request", flow)

    def response(self, flow):
        self._call("response", flow)

    def error(self, flow):
        self._call("error", flow)


addons = [S8Addons()]
