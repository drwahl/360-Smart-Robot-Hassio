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


import setup_helpers  # noqa: E402


class ConfigFlowHelperTests(unittest.TestCase):
    def test_base_url(self):
        self.assertEqual(setup_helpers.base_url('127.0.0.1'), 'http://127.0.0.1:8787')
        self.assertEqual(setup_helpers.base_url(' 192.0.2.10 ', 18787), 'http://192.0.2.10:18787')
        self.assertEqual(setup_helpers.base_url('::1', '8787'), 'http://[::1]:8787')

    def test_entry_port_defaults_for_old_entries(self):
        self.assertEqual(setup_helpers.entry_port({'host': '127.0.0.1', 'token': 'x'}), 8787)
        self.assertEqual(setup_helpers.entry_port({'port': '9000'}), 9000)

    def test_discovery_data(self):
        self.assertEqual(setup_helpers.discovery_data(
            {'host': '127.0.0.1', 'port': 8787, 'token': 'tok', 'addon': '360 S8 Local'}),
            {'host': '127.0.0.1', 'port': 8787, 'token': 'tok'})
        self.assertEqual(setup_helpers.discovery_data({'host': '127.0.0.1', 'token': 't'})['port'], 8787)
        for bad in (None, {}, {'host': '127.0.0.1'}, {'token': 't'}, {'host': 'h', 'token': 't', 'port': 0},
                    {'host': 'h', 'token': 't', 'port': 'x'}):
            with self.assertRaises((ValueError, TypeError)):
                setup_helpers.discovery_data(bad)

    def test_matching_entry(self):
        d = {'host': '127.0.0.1', 'port': 8787, 'token': 'new'}
        self.assertIsNone(setup_helpers.matching_entry([], d))
        # add-on entry wins regardless of host
        entries = [('192.0.2.10', {'host': '192.0.2.10', 'token': 'a'}),
                   (setup_helpers.ADDON_UNIQUE_ID, {'host': '198.51.100.1', 'port': 1, 'token': 'b'})]
        self.assertEqual(setup_helpers.matching_entry(entries, d), 1)
        # manual loopback entry without port (pre-port entries) is taken over
        self.assertEqual(setup_helpers.matching_entry([('localhost', {'host': 'localhost', 'token': 'a'})], d), 0)
        self.assertEqual(setup_helpers.matching_entry([('127.0.0.1', {'host': '127.0.0.1', 'token': 'a'})], d), 0)
        # different bridge stays separate
        self.assertIsNone(setup_helpers.matching_entry([('192.0.2.10', {'host': '192.0.2.10', 'token': 'a'})], d))
        self.assertIsNone(setup_helpers.matching_entry(
            [('127.0.0.1:9000', {'host': '127.0.0.1', 'port': 9000, 'token': 'a'})], d))


if __name__ == '__main__': unittest.main()
