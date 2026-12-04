"""S6 Android-derived command payloads; S8 write behavior NOT verified.

These pure builders never send a command. Movement/editing must remain disabled until
someone is physically present and backups/rollback have been exercised.
"""
from dataclasses import dataclass

@dataclass(frozen=True)
class Command:
    infoType: str
    data: dict
    category: str  # settings, movement, destructive
    verified_on_s8: bool = False


def settings(name, value):
    """Build an Android-app setting command (no transport)."""
    boolean = {'led':'setledswitch', 'auto_boost':'setAutoBoost',
               'carpet_depth_clean':'setCarpetDepthClean',
               'carpet_auto_recognize':'carpetAutoRecognize',
               'kitchen_last':'kitchenToiletLastSweep',
               'hallway_double':'hallwaySweepTwoCount'}
    if name in boolean:
        if type(value) is not bool: raise ValueError('setting requires boolean')
        return Command('21024', {'cmd':boolean[name], 'value':int(value)}, 'settings')
    if name == 'volume':
        if type(value) is not int or not 0 <= value <= 100: raise ValueError('invalid volume')
        return Command('21024',{'cmd':'setVolume','value':value},'settings')
    if name == 'water_pump':
        if type(value) is not int or not 0 <= value <= 3: raise ValueError('invalid water pump')
        return Command('21024',{'cmd':'setWaterPump','value':value},'settings')
    if name == 'suction':
        # S6 app uses SweepMode.getMode(index); exact S8 enum requires validation.
        raise ValueError('suction enum not verified on S8; no command generated')
    raise ValueError('unknown setting')


def movement(action, room_ids=None):
    if action == 'start': return Command('21005',{'mode':'totalClean'},'movement')
    if action == 'pause': return Command('21017',{'cmd':'pause'},'movement')
    if action == 'resume': return Command('21017',{'cmd':'continue'},'movement')
    if action == 'dock': return Command('21012',{'cmd':'start'},'movement')
    # Room cleaning is a 21023 + 21005 pair with robot-specific payload; don't guess.
    raise ValueError('unknown or unsupported movement command')
