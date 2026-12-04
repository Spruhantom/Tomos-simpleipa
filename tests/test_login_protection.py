import os
import tempfile
import unittest
from unittest.mock import patch

from simpleipa.login_protection import (
    clear_login_failures, is_rate_limited, record_login_failure,
)


class LoginProtectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env = patch.dict(os.environ, {
            "SIMPLEIPA_SESSION_DB": os.path.join(self.temp.name, "sessions.sqlite3"),
            "SIMPLEIPA_LOGIN_ACCOUNT_FAILURES": "3",
            "SIMPLEIPA_LOGIN_IP_FAILURES": "4",
            "SIMPLEIPA_LOGIN_WINDOW_SECONDS": "300",
            "SIMPLEIPA_LOGIN_LOCK_SECONDS": "120",
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_account_bucket_temporarily_locks_after_threshold(self):
        for _ in range(2):
            record_login_failure("Admin", "192.0.2.10", now=1000)
        self.assertFalse(is_rate_limited("admin", "192.0.2.10", now=1000))
        record_login_failure("ADMIN", "192.0.2.10", now=1000)
        self.assertTrue(is_rate_limited("admin", "192.0.2.10", now=1001))
        self.assertFalse(is_rate_limited("admin", "192.0.2.10", now=1120))

    def test_ip_bucket_limits_multiple_usernames(self):
        record_login_failure("one", "192.0.2.20", now=2000)
        record_login_failure("two", "192.0.2.20", now=2000)
        record_login_failure("three", "192.0.2.20", now=2000)
        record_login_failure("four", "192.0.2.20", now=2000)
        self.assertTrue(is_rate_limited("fresh-user", "192.0.2.20", now=2001))
        self.assertFalse(is_rate_limited("fresh-user", "192.0.2.21", now=2001))

    def test_success_clears_account_and_ip_buckets(self):
        for _ in range(2):
            record_login_failure("admin", "192.0.2.30", now=3000)
        clear_login_failures("admin", "192.0.2.30")
        self.assertFalse(is_rate_limited("admin", "192.0.2.30", now=3001))

    def test_window_resets_old_failures(self):
        for _ in range(2):
            record_login_failure("admin", "192.0.2.40", now=4000)
        record_login_failure("admin", "192.0.2.40", now=4300)
        self.assertFalse(is_rate_limited("admin", "192.0.2.40", now=4301))

    def test_configuration_rejects_unbounded_values(self):
        with patch.dict(os.environ, {"SIMPLEIPA_LOGIN_ACCOUNT_FAILURES": "0"}):
            with self.assertRaises(RuntimeError):
                record_login_failure("admin", "192.0.2.50", now=5000)


if __name__ == "__main__":
    unittest.main()
