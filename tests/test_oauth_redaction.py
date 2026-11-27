"""Direct test: short OAuth values are not globally redacted as common strings."""
import json
import unittest
from unittest.mock import patch

from floydbot import mcp_oauth, redact


class OAuthRedactionTest(unittest.TestCase):
    def test_short_scheme_like_values_are_not_registered_but_real_tokens_are(self):
        long_token = 'test-token-value' * 2
        data = {'tokens': {'access_token': 'https:', 'refresh_token': long_token},
                'client': {'client_secret': 'short'}}
        with patch('floydbot.providers.secret_get', return_value=json.dumps(data)):
            mcp_oauth.Storage('connection')
        self.assertEqual(redact.scrub('use the https: scheme'), 'use the https: scheme')
        self.assertEqual(redact.scrub('token ' + long_token), 'token [redacted]')


if __name__ == '__main__':
    unittest.main()
