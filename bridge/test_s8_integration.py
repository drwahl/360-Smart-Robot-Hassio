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


if __name__ == '__main__': unittest.main()
