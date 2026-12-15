"""Run the two local order providers with a fresh preview for each provider."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from genesis_hands.core import Engine
from genesis_hands.media import CsvOrders, SqliteOrders


def main():
    providers = CsvOrders(), SqliteOrders()
    with TemporaryDirectory(prefix="hands-media-") as directory:
        root = Path(directory)
        (root / "source.csv").write_text(
            "sku;şehir;fiyat;adet;durum;not\n000002;Iğdır;24,55;2;onaylı;Sentetik\n",
            encoding="utf-8",
        )
        host = Engine(root, providers=providers, allow_new=True)
        reports = []
        for provider in providers:
            request = {"key": provider.name, "provider": provider.name, "target": provider.name,
                       "inputs": {"orders": "source.csv"}, "params": {"delimiter": ";", "status": "onaylı"}}
            plan = host.preview(request)
            receipt = host.apply(plan)
            reports.append({"provider": provider.name, "version": provider.version, "status": receipt["status"],
                            "verification": receipt["verification"]})
        first, second = ((root / provider.name / "table.csv").read_bytes() for provider in providers)
        if first != second:
            raise ValueError("Order providers disagree")
        print(json.dumps(reports, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
