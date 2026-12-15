"""Run both providers against a temporary local fixture with real Senses evidence."""

from argparse import ArgumentParser
from hashlib import sha256
import json

from genesis_hands.web import ApiDraftProvider, PlaywrightDraftProvider
from examples.web_fixture import shop_fixture


def main():
    from genesis_senses.web import compare_page

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", required=True, help="Path to the trusted local executable")
    parser.add_argument("--demonstrate-recovery", action="store_true", help="Allow one in-memory fixture effect")
    args = parser.parse_args()

    page = b'<!doctype html><p id="price">18 USD</p>'
    evidence = compare_page(page, selectors={"price": {"id": "price"}},
                            browser=True, settings={"chromium": args.chromium})
    inputs = {"page": page, "evidence": json.dumps(evidence).encode("utf-8")}
    params = {"expected_revision": "r0", "price": 21}
    with shop_fixture(drop_response=args.demonstrate_recovery, browser_autosave=True) as (origin, shop):
        api = ApiDraftProvider(origin, allow_fixture_write=args.demonstrate_recovery)
        browser = PlaywrightDraftProvider(origin, chromium=args.chromium)
        draft = api.render(inputs, params)
        output = {"api": api.verify(inputs, params, draft),
                  "browser": browser.verify(inputs, params, browser.render(inputs, params)),
                  "draft_posts": shop.posts}
        if args.demonstrate_recovery:
            raw = draft["draft"]
            result = api.apply_fixture(raw, operation_id="demo-local", approval_digest=sha256(raw).hexdigest())
            output["recovery"] = result["status"]
            output["effects"] = shop.effects
        print(json.dumps(output, sort_keys=True))


if __name__ == "__main__":
    main()
