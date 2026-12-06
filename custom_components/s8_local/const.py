"""Constants for the 360 S8 Local integration."""
from __future__ import annotations

import logging
from typing import Final

DOMAIN: Final = 's8_local'
LOGGER = logging.getLogger(__package__)

CONF_TOKEN: Final = 'token'
CONF_AUTO_WAKE: Final = 'auto_wake'
DEFAULT_DEVICE_NAME: Final = '360 S8 robot vacuum'
# One robot per bridge; the device identifier predates multi-entry support and must not change
# (entity_ids, dashboards and blueprints hang off it).
DEVICE_IDENTIFIER: Final = '360_s8'

EVENT_ALERT: Final = f'{DOMAIN}_alert'
PROBLEM_CATEGORIES: Final = frozenset({'stuck', 'brush', 'dustbin', 'sensor', 'lost'})
