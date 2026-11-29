import json
import unittest
from unittest.mock import patch
from backend.gigachat import SafeAPIError, GigaChatClient, AUTH_URL
from backend.gigachat_diagnostics import safe_failure, DiagnosticGigaChatClient, probe

class GigaChatDiagnosticTests(unittest.TestCase):
    def test_http_body_and_credentials_never_exported(self):
        canary="SYNTHETIC_DO_NOT_EXPORT_12345"
        for message,stage,code in [("OAuth HTTP 401; "+canary,"oauth",401),("GigaChat HTTP 403: "+canary,"models",403)]:
            out=safe_failure(SafeAPIError(message),stage)
            self.assertEqual(out["http_status"],code)
            self.assertEqual(out["category"],"http")
            self.assertNotIn(canary,json.dumps(out))
            self.assertEqual(set(out),{"stage","error_type","category","http_status"})

    def test_nested_oauth_error_keeps_oauth_stage(self):
        client=DiagnosticGigaChatClient.__new__(DiagnosticGigaChatClient)
        client.base_url="https://api.giga.chat/v1";client.failure=None
        def original(obj,url,payload=None,oauth=False):
            if oauth:raise SafeAPIError("OAuth HTTP 401; synthetic body discarded")
            return obj._request(AUTH_URL,oauth=True)
        with patch.object(GigaChatClient,"_request",original):
            with self.assertRaises(SafeAPIError):client._request(client.base_url+"/models")
        self.assertEqual(client.failure["stage"],"oauth")
        self.assertEqual(client.failure["http_status"],401)

    def test_connection_details_discarded_and_cause_not_guessed(self):
        out=safe_failure(SafeAPIError("GigaChat connection failed: PRIVATE_DETAIL"),"models")
        self.assertEqual(out["category"],"connection")
        self.assertIsNone(out["http_status"])
        self.assertNotIn("PRIVATE_DETAIL",json.dumps(out))

    def test_unknown_exception_is_not_stringified(self):
        class UntrustedError(Exception):
            def __str__(self):raise AssertionError("must not stringify")
        out=safe_failure(UntrustedError(),"untrusted stage")
        self.assertEqual(out["error_type"],"Exception")
        self.assertEqual(out["stage"],"other")

    def test_budget_refuses_network_before_client_creation(self):
        with patch("backend.gigachat_diagnostics.DiagnosticGigaChatClient") as client:
            with self.assertRaises(ValueError):probe(244)
            client.assert_not_called()

    def test_probe_no_retries_and_changed_model_stops(self):
        with patch("backend.gigachat_diagnostics.DiagnosticGigaChatClient") as factory:
            factory.return_value.failure=None
            factory.return_value.models.side_effect=SafeAPIError("GigaChat HTTP 503: synthetic")
            failed=probe(300)
            self.assertFalse(failed["ok"]);self.assertEqual(failed["generation_calls"],0)
            self.assertEqual(failed["stage"],"models")
            factory.return_value.models.assert_called_once()
        with patch("backend.gigachat_diagnostics.DiagnosticGigaChatClient") as factory:
            factory.return_value.models.return_value={"selected_model":"GigaChat-2"}
            changed=probe(300)
            self.assertFalse(changed["ok"])
            self.assertEqual(changed["category"],"model_selection_changed")
            factory.return_value.models.assert_called_once()
