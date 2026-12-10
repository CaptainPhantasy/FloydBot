"""The server rotates the service logs where launchd writes them."""
import sys
import unittest
from unittest.mock import patch

from floydbot import server


class Stop(Exception):
    pass


class ServerLogRotationTest(unittest.TestCase):
    def run_main(self, argv):
        with patch.object(sys, 'argv', ['floydbot.server', *argv]), \
             patch.object(server, 'rotate_logs') as rotate, \
             patch.object(server, 'make_platform_server', side_effect=Stop):
            with self.assertRaises(Stop):
                server.main()
        return rotate

    def test_rotates_the_log_directory_when_given(self):
        rotate = self.run_main(['--data-dir', '/data', '--log-dir', '/logs'])
        rotate.assert_called_once_with('/logs')

    def test_rotates_the_data_directory_by_default(self):
        rotate = self.run_main(['--data-dir', '/data'])
        rotate.assert_called_once_with('/data')


if __name__ == '__main__':
    unittest.main()
