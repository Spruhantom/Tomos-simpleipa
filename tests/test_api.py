import json
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from pwdlib import PasswordHash

from simpleipa.api import MemoryDirectory, create_app
from simpleipa.freeipa import FreeIPADirectory


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.directory = MemoryDirectory()
        self.app = create_app(self.directory)
        self.client = TestClient(self.app)
        self.session_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.session_dir.cleanup)
        self.env = patch.dict(os.environ, {
            "SIMPLEIPA_SESSION_DB": os.path.join(self.session_dir.name, "sessions.sqlite3"),
            "SIMPLEIPA_ADMIN_USERNAME": "admin",
            "SIMPLEIPA_ADMIN_PASSWORD_HASH": PasswordHash.recommended().hash("correct horse battery staple"),
            "SIMPLEIPA_JWT_SECRET": "test-secret-material-at-least-32-characters",
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def login(self):
        return self.client.post("/api/v1/auth/login", json={
            "username": "admin", "password": "correct horse battery staple"
        })

    def test_health_is_public(self):
        self.assertEqual(self.client.get("/health").status_code, 200)

    def test_login_and_authenticated_user_create(self):
        response = self.login()
        self.assertEqual(response.status_code, 200)
        token = response.json()["access_token"]
        created = self.client.post("/api/v1/users", headers={"Authorization": f"Bearer {token}"}, json={
            "username": "alex", "given_name": "Alex", "family_name": "Example"
        })
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["username"], "alex")

    def login_as(self, username, password):
        return self.client.post("/api/v1/auth/login", json={
            "username": username, "password": password
        })

    def configured_accounts(self):
        return {
            "root-admin": {
                "password_hash": PasswordHash.recommended().hash("root-admin-password"),
                "role": "super_admin",
            },
            "user-admin": {
                "password_hash": PasswordHash.recommended().hash("user-admin-password"),
                "role": "administrator",
            },
            "dns-operator": {
                "password_hash": PasswordHash.recommended().hash("dns-operator-password"),
                "role": "dns_manager",
            },
            "auditor": {
                "password_hash": PasswordHash.recommended().hash("auditor-password"),
                "role": "read_only",
            },
        }

    def token_for(self, username, password):
        response = self.login_as(username, password)
        self.assertEqual(response.status_code, 200)
        return response.json()["access_token"]

    def test_multiple_configured_admin_accounts_can_log_in(self):
        accounts = self.configured_accounts()
        with patch.dict(os.environ, {"SIMPLEIPA_ADMIN_ACCOUNTS": json.dumps(accounts)}):
            for username, password in (
                ("root-admin", "root-admin-password"),
                ("user-admin", "user-admin-password"),
                ("dns-operator", "dns-operator-password"),
                ("auditor", "auditor-password"),
            ):
                self.assertEqual(self.login_as(username, password).status_code, 200)

    def test_read_only_role_can_read_but_cannot_change_users(self):
        accounts = self.configured_accounts()
        with patch.dict(os.environ, {"SIMPLEIPA_ADMIN_ACCOUNTS": json.dumps(accounts)}):
            token = self.token_for("auditor", "auditor-password")
            headers = {"Authorization": f"Bearer {token}"}
            self.assertEqual(self.client.get("/api/v1/users", headers=headers).status_code, 200)
            response = self.client.post("/api/v1/users", headers=headers, json={
                "username": "blocked", "given_name": "Blocked", "family_name": "User"
            })
            self.assertEqual(response.status_code, 403)

    def test_dns_manager_cannot_manage_users_or_certificates(self):
        accounts = self.configured_accounts()
        with patch.dict(os.environ, {"SIMPLEIPA_ADMIN_ACCOUNTS": json.dumps(accounts)}):
            token = self.token_for("dns-operator", "dns-operator-password")
            headers = {"Authorization": f"Bearer {token}"}
            self.assertEqual(self.client.get("/api/v1/dns/zones", headers=headers).status_code, 200)
            self.assertEqual(self.client.get("/api/v1/users", headers=headers).status_code, 403)
            self.assertEqual(self.client.get("/api/v1/certificates", headers=headers).status_code, 403)

    def test_administrator_role_can_manage_users_but_not_change_admin_roles(self):
        accounts = self.configured_accounts()
        with patch.dict(os.environ, {"SIMPLEIPA_ADMIN_ACCOUNTS": json.dumps(accounts)}):
            token = self.token_for("user-admin", "user-admin-password")
            headers = {"Authorization": f"Bearer {token}"}
            response = self.client.post("/api/v1/users", headers=headers, json={
                "username": "managed", "given_name": "Managed", "family_name": "User"
            })
            self.assertEqual(response.status_code, 201)

    def test_role_changes_revoke_existing_sessions(self):
        accounts = self.configured_accounts()
        with patch.dict(os.environ, {"SIMPLEIPA_ADMIN_ACCOUNTS": json.dumps(accounts)}):
            token = self.token_for("user-admin", "user-admin-password")
            root_token = self.token_for("root-admin", "root-admin-password")
        changed = self.client.patch(
            "/api/v1/admins/user-admin",
            headers={"Authorization": f"Bearer {root_token}"},
            json={"role": "read_only"},
        )
        self.assertEqual(changed.status_code, 200)
        response = self.client.get("/api/v1/users", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 401)

    def test_super_admin_can_create_and_list_administrators(self):
        token = self.login().json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        created = self.client.post("/api/v1/admins", headers=headers, json={
            "username": "dns-helper", "password": "a-long-secure-password", "role": "dns_manager"
        })
        self.assertEqual(created.status_code, 201)
        self.assertNotIn("password_hash", created.json())
        listed = self.client.get("/api/v1/admins", headers=headers)
        self.assertEqual(listed.status_code, 200)
        self.assertIn("dns-helper", [account["username"] for account in listed.json()])
        self.assertEqual(self.login_as("dns-helper", "a-long-secure-password").status_code, 200)
        events = self.client.get("/api/v1/audit/events", headers=headers).json()
        self.assertTrue(any(item["event"].get("event") == "administrator.change"
                            and item["event"].get("target") == "dns-helper" for item in events))

    def test_non_super_admin_cannot_manage_administrators(self):
        accounts = self.configured_accounts()
        with patch.dict(os.environ, {"SIMPLEIPA_ADMIN_ACCOUNTS": json.dumps(accounts)}):
            token = self.token_for("user-admin", "user-admin-password")
        response = self.client.get("/api/v1/admins", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 403)

    def test_disabling_admin_invalidates_existing_session(self):
        token = self.login().json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        self.assertEqual(self.client.patch("/api/v1/admins/admin", headers=headers,
                                           json={"enabled": False}).status_code, 400)
        created = self.client.post("/api/v1/admins", headers=headers, json={
            "username": "temporary", "password": "a-long-secure-password", "role": "read_only"
        })
        self.assertEqual(created.status_code, 201)
        temporary = self.login_as("temporary", "a-long-secure-password").json()["access_token"]
        disabled = self.client.patch("/api/v1/admins/temporary", headers=headers, json={"enabled": False})
        self.assertEqual(disabled.status_code, 200)
        self.assertEqual(self.client.get("/api/v1/users", headers={"Authorization": f"Bearer {temporary}"}).status_code, 401)

    def test_password_change_invalidates_existing_session(self):
        token = self.login().json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        changed = self.client.patch("/api/v1/admins/admin", headers=headers,
                                    json={"password": "a-new-secure-password"})
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(self.client.get("/api/v1/users", headers=headers).status_code, 401)
        self.assertEqual(self.login_as("admin", "a-new-secure-password").status_code, 200)

    def test_super_admin_cannot_demote_own_account(self):
        token = self.login().json()["access_token"]
        response = self.client.patch("/api/v1/admins/admin", headers={"Authorization": f"Bearer {token}"},
                                     json={"role": "administrator"})
        self.assertEqual(response.status_code, 400)

    def test_invalid_role_configuration_fails_closed(self):
        accounts = {"operator": {"password_hash": "not-empty", "role": "owner"}}
        with patch.dict(os.environ, {"SIMPLEIPA_ADMIN_ACCOUNTS": json.dumps(accounts)}):
            response = self.login_as("operator", "password")
            self.assertEqual(response.status_code, 503)

    def test_super_admin_can_read_and_verify_audit_events(self):
        token = self.login().json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        verification = self.client.get("/api/v1/audit/verify", headers=headers)
        self.assertEqual(verification.status_code, 200)
        self.assertTrue(verification.json()["valid"])
        events = self.client.get("/api/v1/audit/events?limit=20", headers=headers)
        self.assertEqual(events.status_code, 200)
        self.assertTrue(any(item["event"]["event"] == "api.request" for item in events.json()))

    def test_non_super_admin_cannot_read_audit_events(self):
        accounts = self.configured_accounts()
        with patch.dict(os.environ, {"SIMPLEIPA_ADMIN_ACCOUNTS": json.dumps(accounts)}):
            token = self.token_for("user-admin", "user-admin-password")
        response = self.client.get("/api/v1/audit/events",
                                   headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 403)

    def test_logout_revokes_current_token_immediately(self):
        token = self.login().json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        self.assertEqual(self.client.get("/api/v1/users", headers=headers).status_code, 200)
        response = self.client.post("/api/v1/auth/logout", headers=headers)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.client.get("/api/v1/users", headers=headers).status_code, 401)

    def test_logout_revocation_is_shared_across_app_instances(self):
        token = self.login().json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        self.assertEqual(self.client.post("/api/v1/auth/logout", headers=headers).status_code, 204)
        second_client = TestClient(create_app(MemoryDirectory()))
        self.assertEqual(second_client.get("/api/v1/users", headers=headers).status_code, 401)

    def test_wrong_password_rejected(self):
        response = self.client.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong"})
        self.assertEqual(response.status_code, 401)

    def test_repeated_failures_temporarily_throttle_valid_account_login(self):
        with patch.dict(os.environ, {
            "SIMPLEIPA_LOGIN_ACCOUNT_FAILURES": "2",
            "SIMPLEIPA_LOGIN_IP_FAILURES": "20",
            "SIMPLEIPA_LOGIN_WINDOW_SECONDS": "300",
            "SIMPLEIPA_LOGIN_LOCK_SECONDS": "120",
        }):
            first = self.login_as("admin", "wrong-one")
            second = self.login_as("admin", "wrong-two")
            blocked_valid = self.login()
        self.assertEqual(first.status_code, 401)
        self.assertEqual(second.status_code, 401)
        self.assertEqual(blocked_valid.status_code, 401)
        self.assertEqual(first.json()["detail"], blocked_valid.json()["detail"])

    def test_requests_during_active_cooldown_do_not_add_more_failures(self):
        with patch("simpleipa.api.is_rate_limited", return_value=True), \
             patch("simpleipa.api.record_login_failure") as record_failure:
            response = self.login()
        self.assertEqual(response.status_code, 401)
        record_failure.assert_not_called()

    def test_management_requires_bearer_token(self):
        self.assertEqual(self.client.get("/api/v1/users").status_code, 401)

    def test_api_request_audit_records_verified_actor_and_route_only(self):
        token = self.login().json()["access_token"]
        with self.assertLogs("simpleipa.audit", level="INFO") as captured:
            response = self.client.get(
                "/api/v1/users", headers={"Authorization": f"Bearer {token}"}
            )
        event = json.loads(captured.records[0].getMessage())
        self.assertEqual(event["event"], "api.request")
        self.assertEqual(event["actor"], "admin")
        self.assertEqual(event["method"], "GET")
        self.assertEqual(event["route"], "/api/v1/users")
        self.assertEqual(event["status_code"], 200)
        self.assertEqual(response.headers["X-Request-ID"], event["request_id"])
        self.assertNotIn(token, captured.output[0])
        self.assertNotIn("correct horse battery staple", captured.output[0])

    def test_failed_authentication_is_audited_as_anonymous(self):
        with self.assertLogs("simpleipa.audit", level="INFO") as captured:
            response = self.client.get("/api/v1/users")
        event = json.loads(captured.records[0].getMessage())
        self.assertEqual(response.status_code, 401)
        self.assertEqual(event["actor"], "anonymous")
        self.assertEqual(event["status_code"], 401)

    def test_expired_or_invalid_token_rejected(self):
        self.assertEqual(self.client.get("/api/v1/users", headers={"Authorization": "Bearer invalid"}).status_code, 401)

    def test_duplicate_user_returns_conflict(self):
        token = self.login().json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        payload = {"username": "alex", "given_name": "Alex", "family_name": "Example"}
        self.client.post("/api/v1/users", headers=headers, json=payload)
        self.assertEqual(self.client.post("/api/v1/users", headers=headers, json=payload).status_code, 409)

    def test_group_creation(self):
        token = self.login().json()["access_token"]
        response = self.client.post("/api/v1/groups", headers={"Authorization": f"Bearer {token}"}, json={"name": "engineering"})
        self.assertEqual(response.status_code, 201)

    def test_invalid_username_rejected(self):
        token = self.login().json()["access_token"]
        response = self.client.post("/api/v1/users", headers={"Authorization": f"Bearer {token}"}, json={
            "username": "not a username", "given_name": "A", "family_name": "B"
        })
        self.assertEqual(response.status_code, 422)

    def test_unconfigured_directory_fails_closed(self):
        app = create_app()
        client = TestClient(app)
        token = self.login().json()["access_token"]
        response = client.get("/api/v1/users", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 503)


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        return None

    def json(self):
        return self.body


class FakeSession:
    def __init__(self, body):
        self.body = body
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse(self.body)


class FreeIPATests(unittest.TestCase):
    def test_rejects_plain_http(self):
        with self.assertRaises(ValueError):
            FreeIPADirectory("http://ipa.example.test")

    def test_rejects_disabled_tls_verification(self):
        with self.assertRaises(ValueError):
            FreeIPADirectory("https://ipa.example.test", ca_bundle=False)

    def test_json_rpc_uses_tls_verification_and_finite_timeout(self):
        session = FakeSession({"result": {"result": []}})
        adapter = FreeIPADirectory("https://ipa.example.test", session=session)
        self.assertEqual(adapter.list_users(), [])
        url, kwargs = session.calls[0]
        self.assertEqual(url, "https://ipa.example.test/ipa/session/json")
        self.assertIs(kwargs["verify"], True)
        self.assertEqual(kwargs["timeout"], 10.0)
        self.assertEqual(kwargs["json"]["method"], "user_find")

    def test_user_results_are_mapped(self):
        session = FakeSession({"result": {"result": [{
            "uid": ["alex"], "givenname": ["Alex"], "sn": ["Example"],
            "mail": ["alex@example.test"],
        }]}})
        adapter = FreeIPADirectory("https://ipa.example.test", session=session)
        users = adapter.list_users()
        self.assertEqual(users[0].username, "alex")
        self.assertEqual(users[0].email, "alex@example.test")


if __name__ == "__main__":
    unittest.main()
