"""S8 command payloads, derived from the 360 Android app (S6 decompile) and tested on the S8
where marked. These builders never send anything; the bridge sends what they return.

`verified_on_s8` is True only for commands that were exercised on a real S8.
"""
from dataclasses import dataclass, field

@dataclass(frozen=True)
class Command:
    infoType: str
    data: dict
    category: str  # settings | movement | device
    verified_on_s8: bool = False
    expect_reply: bool = True


# Suction ("windPower" in status). The S8 status reports windPower 0..3; the app's
# SweepMode.getMode(i) names are not in the decompiled sources, so they are unverified.
SUCTION = {'quiet': 'quiet', 'standard': 'auto', 'strong': 'strong', 'max': 'max'}
WATER_LEVELS = {'low': 1, 'medium': 2, 'high': 3}


def settings(name, value):
    """Build an Android-app setting command (21024 unless noted)."""
    boolean = {'led':'setledswitch', 'auto_boost':'setAutoBoost',
               'carpet_depth_clean':'setCarpetDepthClean',
               'carpet_auto_recognize':'carpetAutoRecognize',
               'kitchen_last':'kitchenToiletLastSweep',
               'hallway_double':'hallwaySweepTwoCount',
               'soft_along_wall':'setSoftAlongWall'}
    if name in boolean:
        if type(value) is not bool: raise ValueError('setting requires boolean')
        return Command('21024', {'cmd':boolean[name], 'value':int(value)}, 'settings',
                       verified_on_s8=(name == 'auto_boost'))
    if name == 'volume':
        if type(value) is not int or not 0 <= value <= 10: raise ValueError('volume must be 0-10')
        return Command('21024',{'cmd':'setVolume','value':value},'settings')
    if name == 'water_level':
        if value not in WATER_LEVELS: raise ValueError(f'water level must be one of {list(WATER_LEVELS)}')
        return Command('21024',{'cmd':'setWaterPump','value':WATER_LEVELS[value]},'settings')
    if name == 'suction':
        if value not in SUCTION: raise ValueError(f'suction must be one of {list(SUCTION)}')
        return Command('21022',{'cmd':SUCTION[value]},'settings')
    raise ValueError('unknown setting')


def movement(action, room_ids=None, count=None, delay_ms=None):
    if action == 'start': return Command('21005',{'mode':'totalClean'},'movement', verified_on_s8=True)
    if action == 'pause': return Command('21017',{'cmd':'pause'},'movement', verified_on_s8=True)
    if action == 'resume': return Command('21017',{'cmd':'continue'},'movement', verified_on_s8=True)
    if action == 'dock': return Command('21012',{'cmd':'start'},'movement', verified_on_s8=True)
    if action == 'stop_charging': return Command('21012',{'cmd':'stop'},'movement')
    if action == 'edge': return Command('21005',{'mode':'edgeClean'},'movement')
    if action == 'spot':
        return Command('21005',{'mode':'pointClean','count':int(count or 1),'style':0},'movement')
    if action == 'rooms':
        ids = room_ids or []
        if not ids or not all(type(i) is int and 0 <= i < 64 for i in ids):
            raise ValueError('rooms requires a non-empty list of room ids')
        return Command('21005',{'mode':'areaClean','areaId':sorted(set(ids))},'movement')
    if action == 'find':
        # "I'm here" sound. 21020 ctrlCode 3010: used by the public S6 cloud integration
        # (T-o-n-i/ha-360-robot-vacuum async_locate); not in our S8 captures.
        return Command('21020',{'ctrlCode':3010},'device', expect_reply=False)
    if action == 'reboot':
        # SweeperPresenter.reboot(delayMilliSec): 21024 {"cmd":"reboot","value":<ms>} (S6 app decompile).
        delay = 0 if delay_ms is None else delay_ms
        if type(delay) is not int or not 0 <= delay <= 60000: raise ValueError('reboot delay must be 0-60000 ms')
        return Command('21024',{'cmd':'reboot','value':delay},'device', expect_reply=False)
    raise ValueError('unknown or unsupported movement command')


ACTIONS = ('start','pause','resume','dock','stop_charging','edge','spot','rooms','find','reboot')
SETTINGS = ('led','auto_boost','carpet_depth_clean','carpet_auto_recognize','kitchen_last',
            'hallway_double','soft_along_wall','volume','water_level','suction')
