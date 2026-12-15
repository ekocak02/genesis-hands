"""A fixed order projection with two local execution providers."""

import csv
from io import StringIO
import re
import sqlite3

from ._contract import parameters, payload, require


INPUT = ("sku", "şehir", "fiyat", "adet", "durum", "not")
OUTPUT = ("sku", "şehir", "birim_kuruş", "adet", "toplam_kuruş", "not")
NULL = r"\N"
MAX_ROWS = 100_000


def _options(params):
    parameters(params, ("delimiter", "status"))
    delimiter, status = params.get("delimiter", ";"), params.get("status", "onaylı")
    require(type(delimiter) is str and delimiter in (";", ",", "\t"), "Invalid CSV delimiter")
    require(type(status) is str and 0 < len(status) <= 100 and status.isprintable(), "Invalid order status")
    return delimiter, status


def _rows(raw, delimiter):
    seen = set()
    try:
        reader = csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), delimiter=delimiter, strict=True)
        require(tuple(next(reader, ())) == INPUT, "Order CSV header does not match")
        for row in reader:
            require(len(row) == len(INPUT) and len(seen) < MAX_ROWS, "Invalid order row or row budget exceeded")
            sku, city, price, quantity, status, note = row
            require(bool(re.fullmatch(r"[0-9]{1,32}", sku)) and sku not in seen, "Invalid or duplicate SKU")
            require(bool(re.fullmatch(r"[0-9]{1,9},[0-9]{2}", price)), "Invalid decimal price")
            require(bool(re.fullmatch(r"[0-9]{1,5}", quantity)) and int(quantity) > 0, "Invalid quantity")
            require(bool(city) and bool(status) and "\0" not in city + status + note, "Invalid order text")
            seen.add(sku)
            yield sku, city, int(price.replace(",", "")), int(quantity), status, None if note == NULL else note
    except (UnicodeError, csv.Error) as error:
        raise ValueError("Unreadable UTF-8 order CSV") from error


def _project(rows, status):
    for sku, city, cents, quantity, state, note in rows:
        if status == state:
            yield sku, city, cents, quantity, cents * quantity, note


def _write(rows):
    buffer = StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(OUTPUT)
    count, total = 0, 0
    for sku, city, price, quantity, subtotal, note in rows:
        writer.writerow((sku, city, price, quantity, subtotal, NULL if note is None else note))
        count += 1
        total += subtotal
    raw = buffer.getvalue().encode()
    payload({"table.csv": raw}, "table.csv")
    return raw, {"rows": count, "total_cents": total}


class CsvOrders:
    name = "csv-orders"
    version = "1"

    def render(self, inputs, params):
        delimiter, status = _options(params)
        raw, _ = _write(_project(_rows(payload(inputs, "orders"), delimiter), status))
        return {"table.csv": raw}

    def verify(self, inputs, params, outputs):
        delimiter, status = _options(params)
        expected, result = _write(_project(_rows(payload(inputs, "orders"), delimiter), status))
        require(payload(outputs, "table.csv") == expected, "Table order, type, value or total differs")
        return {"ok": True, **result}


class SqliteOrders(CsvOrders):
    name = "sqlite-orders"
    version = f"1+sqlite.{sqlite3.sqlite_version}"

    def __init__(self):
        require(sqlite3.sqlite_version_info >= (3, 37), "SQLite STRICT tables require version 3.37 or later")

    def render(self, inputs, params):
        delimiter, status = _options(params)
        rows = _rows(payload(inputs, "orders"), delimiter)
        connection = sqlite3.connect(":memory:")
        try:
            with connection:
                connection.execute("""CREATE TABLE orders (
                    sequence INTEGER PRIMARY KEY, sku TEXT NOT NULL UNIQUE, city TEXT NOT NULL,
                    cents INTEGER NOT NULL CHECK(cents >= 0), quantity INTEGER NOT NULL CHECK(quantity > 0),
                    status TEXT NOT NULL, note TEXT) STRICT""")
                connection.executemany(
                    "INSERT INTO orders (sku, city, cents, quantity, status, note) VALUES (?, ?, ?, ?, ?, ?)", rows)
                selected = connection.execute("""SELECT sku, city, cents, quantity, cents * quantity, note
                                                 FROM orders WHERE status = ? ORDER BY sequence""", (status,))
                raw, _ = _write(selected)
        except sqlite3.Error as error:
            raise ValueError("SQLite order projection failed") from error
        finally:
            connection.close()
        return {"table.csv": raw}
