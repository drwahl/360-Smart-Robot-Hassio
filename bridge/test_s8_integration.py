"""Tests for the integration's HA-free helpers (custom_components/s8_local/rules.py)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'custom_components' / 's8_local'))
import rules  # noqa: E402


class IntegrationRulesTests(unittest.TestCase):
    def test_find_and_reboot_buttons_gated_on_unverified(self):
        for key, path in (('find', '/api/command/find'), ('reboot', '/api/command/reboot')):
            _, p, unverified, _, _ = rules.ACTION_BUTTONS[key]
            self.assertEqual(p, path)
            self.assertTrue(unverified)
            self.assertFalse(rules.command_available({}, True, unverified))
            self.assertFalse(rules.command_available({'commands_enabled': True}, True, unverified))
            self.assertFalse(rules.command_available({'unverified_enabled': True}, True, unverified))
            self.assertTrue(rules.command_available({'commands_enabled': True, 'unverified_enabled': True},
                                                    True, unverified))
        self.assertTrue(rules.ACTION_BUTTONS['reboot'][4])   # restart lives under configuration
        self.assertTrue(rules.command_available(None))       # reset buttons need nothing

    def test_auto_wake_paths(self):
        for p in ('/api/command/start', '/api/setting/led', '/api/schedule/add', '/api/rooms/3',
                  '/api/zones/add', '/api/zones/4/delete', '/api/zones/restore/2', '/api/clean_areas'):
            self.assertTrue(rules.wants_auto_wake(p), p)
        for p in ('/api/materials/filter/reset', '/api/stories/SN1-1/name', '/api/stories/pinned/restore',
                  '/api/clean_areas_x'):
            self.assertFalse(rules.wants_auto_wake(p), p)


if __name__ == '__main__': unittest.main()
