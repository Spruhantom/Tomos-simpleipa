import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from simpleipa.audit import emit_administrator_event, emit_api_event, list_audit_events, verify_audit_chain


class AuditIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.env = patch.dict(os.environ, {
            "SIMPLEIPA_SESSION_DB": os.path.join(self.directory.name, "audit.sqlite3")
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_events_form_a_valid_hash_chain(self):
        emit_api_event(request_id="request-1", actor="admin", method="GET",
                       route="/api/v1/users", status_code=200)
        emit_administrator_event(
            actor="admin", action="created", target="dns-operator",
            after={"username": "dns-operator", "role": "dns_manager", "enabled": True},
        )
        result = verify_audit_chain()
        self.assertTrue(result["valid"])
        self.assertEqual(result["events_checked"], 2)
        self.assertEqual(len(list_audit_events(10)), 2)

    def test_modified_event_is_detected(self):
        emit_api_event(request_id="request-1", actor="admin", method="GET",
                       route="/api/v1/users", status_code=200)
        database = os.environ["SIMPLEIPA_SESSION_DB"]
        with sqlite3.connect(database) as connection:
            connection.execute(
                "UPDATE audit_events SET event_json=? WHERE sequence=1",
                ('{"event":"tampered"}',),
            )
        result = verify_audit_chain()
        self.assertFalse(result["valid"])
        self.assertEqual(result["failed_sequence"], 1)

    def test_deleted_middle_event_is_detected(self):
        for index in range(3):
            emit_api_event(request_id=f"request-{index}", actor="admin", method="GET",
                           route="/api/v1/users", status_code=200)
        database = os.environ["SIMPLEIPA_SESSION_DB"]
        with sqlite3.connect(database) as connection:
            connection.execute("DELETE FROM audit_events WHERE sequence=2")
        self.assertFalse(verify_audit_chain()["valid"])


if __name__ == "__main__":
    unittest.main()
