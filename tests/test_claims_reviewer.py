"""Regression tests for the read-only claims reviewer endpoint."""
import json
import os
import unittest
from unittest.mock import patch

import ops_server


class ClaimsReviewerTests(unittest.TestCase):
    def setUp(self):
        self.client = ops_server.app.test_client()
        self.env = patch.dict(os.environ, {"ACKO_API_KEY": "test-key"})
        self.env.start()
        self.auth = patch.object(
            ops_server,
            "current_ops",
            return_value={"id": 1, "name": "Test Adjuster", "role": "ops"},
        )
        self.auth.start()

    def tearDown(self):
        self.auth.stop()
        self.env.stop()

    def eligible_snapshot(self, status="MANUAL_REVIEW"):
        claim = {
            "claim_id": "CL-TEST",
            "status": status,
            "triage_rule": "R8",
            "engine_status": "MANUAL_REVIEW",
            "flags": "[]",
            "documents_submitted": "[]",
            "declarations": "{}",
            "estimate": "[]",
            "payable_breakdown": "null",
            "policy_no": "MP-TEST",
            "claim_type": "accident",
        }
        class Conn:
            def __enter__(self): return self
            def __exit__(self, *args): return False
        original_db = ops_server.backend.db
        original_claim_row = ops_server.claim_row
        original_detail = ops_server.detail_payload
        ops_server.backend.db = lambda: Conn()
        ops_server.claim_row = lambda conn, claim_id: claim if claim_id == "CL-TEST" else None
        ops_server.detail_payload = lambda conn, row: {
            "claim": {
                "claim_id": "CL-TEST", "status": status, "policy_no": "MP-TEST",
                "triage_rule": "R8", "engine_status": "MANUAL_REVIEW",
            },
            "policy": {"policy_no": "MP-TEST"},
            "documents": [],
            "declarations": {},
            "estimate": [],
            "decision": {"rule": "R8"},
            "timeline": [],
        }
        self.addCleanup(setattr, ops_server.backend, "db", original_db)
        self.addCleanup(setattr, ops_server, "claim_row", original_claim_row)
        self.addCleanup(setattr, ops_server, "detail_payload", original_detail)

    def test_requires_model_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            response = self.client.post("/api/ops/claims/CL-TEST/review")
        self.assertEqual(response.status_code, 503)

    def test_claim_not_found(self):
        with patch.object(ops_server.backend, "db") as db:
            class Conn:
                def __enter__(self): return self
                def __exit__(self, *args): return False
            db.return_value = Conn()
            with patch.object(ops_server, "claim_row", return_value=None):
                response = self.client.post("/api/ops/claims/CL-MISSING/review")
        self.assertEqual(response.status_code, 404)

    def test_ineligible_claim_stops_before_model_call(self):
        self.eligible_snapshot(status="DOCS_PENDING")
        with patch("openai.OpenAI") as client:
            response = self.client.post("/api/ops/claims/CL-TEST/review")
        self.assertEqual(response.status_code, 409)
        client.assert_not_called()

    def test_valid_model_response_is_allowlisted_and_read_only(self):
        self.eligible_snapshot()
        valid = {
            "claim_id": "CL-TEST",
            "eligibility": "ELIGIBLE",
            "assessment": "SUPPORTED",
            "recommendation": "REQUEST_INFORMATION",
            "summary": "The handler should request the missing repair estimate before deciding.",
            "reasons": [{
                "statement": "The repair estimate is not present in the supplied document checklist.",
                "evidence_ids": ["documents.snapshot"],
                "clause_ids": [],
            }],
            "missing_information": ["Verified itemised repair estimate"],
            "conflicts": [],
            "handler_next_steps": ["Check the written garage estimate."],
            "draft_customer_message": "Please share the itemised estimate from your garage.",
        }
        completion = type("Completion", (), {
            "choices": [type("Choice", (), {
                "message": type("Message", (), {"content": json.dumps(valid)})()
            })()]
        })()
        with patch("openai.OpenAI") as client:
            client.return_value.chat.completions.create.return_value = completion
            with patch.object(ops_server.backend, "record_status_event") as record:
                response = self.client.post("/api/ops/claims/CL-TEST/review")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["recommendation"], "REQUEST_INFORMATION")
        self.assertEqual(response.json["tool_activity"][0]["tool"], "get_claim_snapshot")
        self.assertEqual(response.json["reasons"][0]["clause_ids"], [])
        record.assert_not_called()

    def test_unknown_evidence_reference_is_rejected(self):
        self.eligible_snapshot()
        invalid = {
            "claim_id": "CL-TEST", "eligibility": "ELIGIBLE",
            "assessment": "SUPPORTED", "recommendation": "CONSIDER_APPROVAL",
            "summary": "Evidence appears sufficient for handler consideration.",
            "reasons": [{
                "statement": "Invented evidence.",
                "evidence_ids": ["made-up-id"], "clause_ids": [],
            }],
            "missing_information": [], "conflicts": [],
            "handler_next_steps": [], "draft_customer_message": None,
        }
        completion = type("Completion", (), {
            "choices": [type("Choice", (), {
                "message": type("Message", (), {"content": json.dumps(invalid)})()
            })()]
        })()
        with patch("openai.OpenAI") as client:
            client.return_value.chat.completions.create.return_value = completion
            response = self.client.post("/api/ops/claims/CL-TEST/review")
        self.assertEqual(response.status_code, 502)


    def test_customer_draft_is_removed_for_non_information_recommendation(self):
        self.eligible_snapshot()
        output = {
            "claim_id": "CL-TEST",
            "eligibility": "ELIGIBLE",
            "assessment": "SUPPORTED",
            "recommendation": "CONSIDER_APPROVAL",
            "summary": "The evidence may support handler consideration.",
            "reasons": [{
                "statement": "The engine result is available for review.",
                "evidence_ids": ["engine.decision"],
                "clause_ids": [],
            }],
            "missing_information": [],
            "conflicts": [],
            "handler_next_steps": [],
            "draft_customer_message": "Your claim is approved.",
        }
        completion = type("Completion", (), {
            "choices": [type("Choice", (), {
                "message": type("Message", (), {"content": json.dumps(output)})()
            })()]
        })()
        with patch("openai.OpenAI") as client:
            client.return_value.chat.completions.create.return_value = completion
            response = self.client.post("/api/ops/claims/CL-TEST/review")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json["draft_customer_message"])

    def test_review_does_not_persist_any_review_result(self):
        self.eligible_snapshot()
        output = {
            "claim_id": "CL-TEST",
            "eligibility": "ELIGIBLE",
            "assessment": "INCOMPLETE",
            "recommendation": "NO_RECOMMENDATION",
            "summary": "Insufficient verified evidence.",
            "reasons": [{
                "statement": "The claim snapshot is incomplete.",
                "evidence_ids": ["claim.snapshot"],
                "clause_ids": [],
            }],
            "missing_information": ["Verified repair estimate"],
            "conflicts": [],
            "handler_next_steps": ["Check the original estimate."],
            "draft_customer_message": None,
        }
        completion = type("Completion", (), {
            "choices": [type("Choice", (), {
                "message": type("Message", (), {"content": json.dumps(output)})()
            })()]
        })()
        with patch("openai.OpenAI") as client:
            client.return_value.chat.completions.create.return_value = completion
            with patch.object(ops_server.backend, "record_status_event") as status_event:
                with patch.object(ops_server.backend, "refresh_decision") as refresh:
                    response = self.client.post("/api/ops/claims/CL-TEST/review")
        self.assertEqual(response.status_code, 200)
        status_event.assert_not_called()
        refresh.assert_not_called()


    def test_model_selects_and_executes_history_and_playbook_tools(self):
        self.eligible_snapshot()
        tool_call = type("ToolCall", (), {
            "id": "call-history-1",
            "function": type("Function", (), {
                "name": "get_claim_history",
                "arguments": "{}",
            })(),
        })()
        rules_call = type("ToolCall", (), {
            "id": "call-rules-2",
            "function": type("Function", (), {
                "name": "get_playbook_rules",
                "arguments": json.dumps({"rule_ids": ["R5"]}),
            })(),
        })()
        tool_response = type("Completion", (), {
            "choices": [type("Choice", (), {
                "message": type("Message", (), {
                    "content": None,
                    "tool_calls": [tool_call, rules_call],
                })(),
            })()],
        })()
        final = {
            "claim_id": "CL-TEST",
            "eligibility": "ELIGIBLE",
            "assessment": "SUPPORTED",
            "recommendation": "NO_RECOMMENDATION",
            "summary": "Related claim history was checked; the handler should verify the incident relationship.",
            "reasons": [{
                "statement": "A prior claim was returned by the policy history lookup.",
                "evidence_ids": ["claim.history", "playbook.rules"],
                "clause_ids": ["R5"],
            }],
            "missing_information": [],
            "conflicts": [],
            "handler_next_steps": ["Compare the incident details with the related claim."],
            "draft_customer_message": None,
        }
        final_response = type("Completion", (), {
            "choices": [type("Choice", (), {
                "message": type("Message", (), {
                    "content": json.dumps(final),
                    "tool_calls": None,
                })(),
            })()],
        })()
        history = {
            "policy_no": "MP-TEST",
            "current_claim_id": "CL-TEST",
            "related_claim_count": 1,
            "related_claims": [{"claim_id": "CL-OLD", "status": "SETTLED"}],
        }
        with patch("openai.OpenAI") as client:
            client.return_value.chat.completions.create.side_effect = [
                tool_response, final_response,
            ]
            with patch.object(
                ops_server, "_review_get_claim_history", return_value=history
            ) as history_tool:
                with patch.object(
                    ops_server, "_review_get_playbook_rules",
                    return_value={"rules": {"R5": "DUPLICATE_SUSPECTED -> MANUAL_REVIEW"}},
                ) as rules_tool:
                    response = self.client.post("/api/ops/claims/CL-TEST/review")
        self.assertEqual(response.status_code, 200)
        history_tool.assert_called_once_with("CL-TEST", "MP-TEST")
        self.assertEqual(
            response.json["tool_activity"][1]["tool"], "get_claim_history"
        )
        self.assertEqual(
            response.json["tool_activity"][1]["status"], "executed"
        )
        self.assertIn(
            "Returned 1 related claim records.",
            response.json["tool_activity"][1]["result"],
        )
        rules_tool.assert_called_once_with(["R5"])
        self.assertEqual(response.json["tool_activity"][2]["tool"], "get_playbook_rules")
        self.assertEqual(response.json["tool_activity"][2]["status"], "executed")
        self.assertEqual(response.json["reasons"][0]["clause_ids"], ["R5"])
        self.assertEqual(client.return_value.chat.completions.create.call_count, 2)

    def test_playbook_tool_returns_only_requested_real_rule_ids(self):
        result = ops_server._review_get_playbook_rules(["R5", "M-7"])
        self.assertEqual(set(result["rules"]), {"R5", "M-7"})
        self.assertIn("DUPLICATE_SUSPECTED", result["rules"]["R5"])
        self.assertIn("incident date", result["rules"]["M-7"])
        with self.assertRaises(ValueError):
            ops_server._review_get_playbook_rules(["R999"])


if __name__ == "__main__":
    unittest.main()
