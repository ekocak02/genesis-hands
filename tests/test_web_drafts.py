from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from runpy import run_path
import unittest

from genesis_hands.web import ApiDraftProvider, PlaywrightDraftProvider
shop_fixture = run_path(str(Path(__file__).resolve().parents[1] / "examples" / "web_fixture.py"))["shop_fixture"]


PAGE = b'<!doctype html><p id="price">18 USD</p>'
PARAMS = {"expected_revision": "r0", "price": 21}


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def comparison(page=PAGE):
    initial = sha256(page).hexdigest()
    static = {"status": "located", "revision": initial, "observations": [
        {"kind": "extraction", "value": "18 USD", "location": {"id": "price", "view": "static", "line": 1, "column": 15}},
    ]}
    browser = deepcopy(static)
    browser["revision"] = sha256(b"browser fixture").hexdigest()
    browser["observations"][0]["location"]["view"] = "browser"
    return {"status": "complete", "source_revision": initial, "fields": {
        "price": {"status": "same", "source_revision": initial, "static": static, "browser": browser},
    }}


def inputs(result=None, page=PAGE):
    return {"page": page, "evidence": encoded(result if result is not None else comparison())}


class ApiTests(unittest.TestCase):
    def test_draft_is_deterministic_and_read_only(self):
        with shop_fixture() as (origin, shop):
            provider = ApiDraftProvider(origin)
            draft = provider.render(inputs(), PARAMS)
            self.assertEqual(draft, provider.render(inputs(), PARAMS))
            self.assertEqual(draft.keys(), {"draft"})
            body = json.loads(draft["draft"])
            self.assertEqual((body["before"], body["after"], body["unit"]), (20, 21, "USD"))
            self.assertEqual(body["source_revision"], sha256(PAGE).hexdigest())
            self.assertEqual(provider.verify(inputs(), PARAMS, draft)["status"], "verified")
            self.assertEqual((shop.effects, shop.posts), (0, 0))

    def test_updated_target_invalidates_draft_and_authorization(self):
        with shop_fixture() as (origin, shop):
            provider = ApiDraftProvider(origin, allow_fixture_write=True)
            draft = provider.render(inputs(), PARAMS)
            shop.advance(22)
            with self.assertRaises(ValueError):
                provider.verify(inputs(), PARAMS, draft)
            with self.assertRaises(ValueError):
                provider.apply_fixture(draft["draft"], operation_id="test", approval_digest=sha256(draft["draft"]).hexdigest())
            self.assertEqual(shop.posts, 0)

    def test_changed_or_unlocated_evidence_and_mismatched_bytes_stop(self):
        with shop_fixture() as (origin, shop):
            provider = ApiDraftProvider(origin)
            for field_status in ("different", "no_evidence", "observed", "incomplete"):
                with self.subTest(status=field_status):
                    outcome = comparison()
                    outcome["fields"]["price"]["status"] = field_status
                    with self.assertRaises(ValueError):
                        provider.render(inputs(outcome), PARAMS)
            with self.assertRaises(ValueError):
                provider.render(inputs(page=PAGE + b" "), PARAMS)
            outcome = comparison()
            outcome["fields"]["price"]["browser"]["observations"][0]["value"] = "18 EUR"
            with self.assertRaises(ValueError):
                provider.render(inputs(outcome), PARAMS)
            with self.assertRaises(ValueError):
                provider.verify(inputs(), PARAMS, {"draft": b"{}"})
            self.assertEqual(shop.posts, 0)

    def test_non_loopback_and_authorization_in_data_are_rejected(self):
        for origin in ["https://fixture.invalid", "http://localhost:80",
                       "http://127.0.0.1:80/", "http://127.0.0.1:80?allow=true",
                       "http://127.0.0.1:80@fixture.invalid"]:
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                ApiDraftProvider(origin)
        with shop_fixture() as (origin, shop):
            provider = ApiDraftProvider(origin)
            with self.assertRaises(ValueError):
                provider.render(inputs(), PARAMS | {"allow_fixture_write": True})
            draft = provider.render(inputs(), PARAMS)["draft"]
            with self.assertRaises(ValueError):
                provider.apply_fixture(draft, operation_id="test", approval_digest=sha256(draft).hexdigest())
            self.assertEqual(shop.posts, 0)

    def test_lost_response_recovery_uses_receipt_and_current_state(self):
        with shop_fixture(drop_response=True) as (origin, shop):
            provider = ApiDraftProvider(origin, allow_fixture_write=True)
            draft = provider.render(inputs(), PARAMS)["draft"]
            approval = sha256(draft).hexdigest()
            result = provider.apply_fixture(draft, operation_id="once", approval_digest=approval)
            self.assertEqual(result["status"], "verified")
            self.assertEqual((shop.effects, shop.posts), (1, 1))
            self.assertEqual(provider.recover_fixture(draft, operation_id="once"), result)
            self.assertEqual(provider.apply_fixture(draft, operation_id="once", approval_digest=approval), result)
            self.assertEqual((shop.effects, shop.posts), (1, 1))
            recreated = ApiDraftProvider(origin, allow_fixture_write=True)
            self.assertEqual(recreated.apply_fixture(draft, operation_id="once", approval_digest=approval), result)
            self.assertEqual((shop.effects, shop.posts), (1, 1))
            shop.advance(23)
            self.assertEqual(provider.recover_fixture(draft, operation_id="once"), {"status": "uncertain"})

    def test_unobservable_external_effect_stays_uncertain_without_retry(self):
        with shop_fixture(drop_response=True, expose_receipt=False) as (origin, shop):
            provider = ApiDraftProvider(origin, allow_fixture_write=True)
            draft = provider.render(inputs(), PARAMS)["draft"]
            approval = sha256(draft).hexdigest()
            self.assertEqual(provider.apply_fixture(draft, operation_id="once", approval_digest=approval), {"status": "uncertain"})
            self.assertEqual(provider.recover_fixture(draft, operation_id="once"), {"status": "uncertain"})
            self.assertEqual(provider.apply_fixture(draft, operation_id="once", approval_digest=approval), {"status": "uncertain"})
            self.assertEqual((shop.effects, shop.posts), (1, 1))

    def test_approval_and_precondition_are_checked_before_mutation(self):
        with shop_fixture(advance_before_post=True) as (origin, shop):
            provider = ApiDraftProvider(origin, allow_fixture_write=True)
            draft = provider.render(inputs(), PARAMS)["draft"]
            with self.assertRaises(ValueError):
                provider.apply_fixture(draft, operation_id="once", approval_digest="0" * 64)
            self.assertEqual(shop.posts, 0)
            with self.assertRaises(ValueError):
                provider.apply_fixture(draft, operation_id="once", approval_digest=sha256(draft).hexdigest())
            self.assertEqual((shop.effects, shop.posts), (0, 1))

    def test_same_amount_draft_creates_no_synthetic_mutation(self):
        with shop_fixture() as (origin, shop):
            provider = ApiDraftProvider(origin, allow_fixture_write=True)
            draft = provider.render(inputs(), PARAMS | {"price": 20})["draft"]
            with self.assertRaises(ValueError):
                provider.apply_fixture(draft, operation_id="no-change", approval_digest=sha256(draft).hexdigest())
            self.assertEqual((shop.effects, shop.posts), (0, 0))

    def test_verify_requires_canonical_immutable_bytes(self):
        with shop_fixture() as (origin, _):
            provider = ApiDraftProvider(origin)
            draft = provider.render(inputs(), PARAMS)
            with self.assertRaises(ValueError):
                provider.verify(inputs(), PARAMS, {"draft": bytearray(draft["draft"])})

    def test_same_key_different_approved_plan_fails(self):
        with shop_fixture() as (origin, shop):
            provider = ApiDraftProvider(origin, allow_fixture_write=True)
            draft = provider.render(inputs(), PARAMS)["draft"]
            provider.apply_fixture(draft, operation_id="once", approval_digest=sha256(draft).hexdigest())
            other = provider.render(inputs(), {"expected_revision": "r1", "price": 22})["draft"]
            with self.assertRaises(ValueError):
                provider.apply_fixture(other, operation_id="once", approval_digest=sha256(other).hexdigest())
            self.assertEqual((shop.effects, shop.posts), (1, 1))


@unittest.skipUnless(os.environ.get("HANDS_TEST_CHROMIUM"), "requires explicitly selected local Chromium")
class BrowserTests(unittest.TestCase):
    def test_real_browser_draft_blocks_autosave(self):
        with shop_fixture(browser_autosave=True) as (origin, shop):
            provider = PlaywrightDraftProvider(origin, chromium=os.environ["HANDS_TEST_CHROMIUM"])
            result = provider.render(inputs(), PARAMS)
            self.assertEqual(json.loads(result["draft"])["after"], 21)
            self.assertEqual(provider.verify(inputs(), PARAMS, result)["status"], "verified")
            self.assertEqual((shop.effects, shop.posts), (0, 0))
            shop.advance(22)
            with self.assertRaises(ValueError):
                provider.verify(inputs(), PARAMS, result)

    def test_real_senses_evidence_agreement_change_and_browser_unavailable(self):
        from genesis_senses.web import compare_page

        settings = {"chromium": os.environ["HANDS_TEST_CHROMIUM"]}
        selectors = {"price": {"id": "price"}}
        static = compare_page(PAGE, selectors=selectors, browser=True, settings=settings)
        self.assertEqual(static["fields"]["price"]["status"], "same")
        changed_page = PAGE + b'<script>document.getElementById("price").textContent="20 USD"</script>'
        changed = compare_page(changed_page, selectors=selectors, browser=True, settings=settings)
        self.assertEqual(changed["fields"]["price"]["status"], "different")
        partial = compare_page(PAGE, selectors=selectors)
        self.assertEqual(partial["status"], "incomplete")
        with shop_fixture() as (origin, shop):
            provider = ApiDraftProvider(origin)
            provider.render(inputs(static), PARAMS)
            for evidence, page in ((changed, changed_page), (partial, PAGE)):
                with self.assertRaises(ValueError):
                    provider.render(inputs(evidence, page), PARAMS)
            self.assertEqual((shop.effects, shop.posts), (0, 0))


if __name__ == "__main__":
    unittest.main()
