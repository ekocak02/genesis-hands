"""Create the public synthetic WORKBENCH or Turkish offer example in a fresh directory."""

import argparse
import json
from pathlib import Path

from genesis_hands.office import OfferProvider, WorkbenchProvider, fixture, offer_fixture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path, help='new directory for the synthetic example')
    parser.add_argument('--offer', action='store_true', help='create the reusable Turkish quotation instead')
    args = parser.parse_args()
    if args.offer:
        inputs, params = offer_fixture()
        provider = OfferProvider(approved_currency='TRY', approved_unit_prices={'probe': '21.75', 'setup': '102.50'})
    else:
        inputs, params = fixture()
        provider = WorkbenchProvider(approved_unit_price_usd=21)
    outputs = provider.render(inputs, params)
    evidence = provider.verify(inputs, params, outputs)
    args.destination.mkdir()
    for directory, values in (('inputs', inputs), ('outputs', outputs)):
        path = args.destination / directory
        path.mkdir()
        for name, body in values.items():
            (path / name).write_bytes(body)
    for name, body in (('parameters.json', params), ('verification.json', evidence)):
        (args.destination / name).write_text(json.dumps(body, ensure_ascii=False, sort_keys=True, indent=2) + '\n',
                                             encoding='utf-8')


if __name__ == '__main__':
    main()
