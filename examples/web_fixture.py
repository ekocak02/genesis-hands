"""An in-memory loopback fixture for the price draft example."""

from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
import json
import socket
import uuid


class Shop:
    def __init__(self, *, drop_response=False, expose_receipt=True, browser_autosave=False,
                 advance_before_post=False):
        self.instance = uuid.uuid4().hex
        self.receipts = {}
        self.revision = 0
        self.price = 20
        self.posts = self.effects = 0
        self.drop_response = drop_response
        self.expose_receipt = expose_receipt
        self.browser_autosave = browser_autosave
        self.advance_before_post = advance_before_post
        self.lock = Lock()

    def advance(self, price):
        with self.lock:
            self.price = price
            self.revision += 1

    def state(self):
        return {"fixture": "hands-price-v1", "instance": self.instance, "revision": f"r{self.revision}",
                "price": self.price, "unit": "USD"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, body, *, etag=None):
        html = isinstance(body, str)
        content = body.encode() if html else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8" if html else "application/json")
        self.send_header("Content-Length", str(len(content)))
        if etag is not None:
            self.send_header("ETag", f'"{etag}"')
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        shop = self.server.shop
        with shop.lock:
            data = shop.state()
            if self.path == "/genesis-hands-fixture/v1/state":
                self.reply(200, data, etag=data["revision"])
                return
            if self.path == "/genesis-hands-fixture/v1/ui":
                script = ""
                if shop.browser_autosave:
                    script = """<script>document.getElementById('price').oninput = () =>
                        fetch('/genesis-hands-fixture/v1/change',{method:'POST',body:'{}'}).catch(() => {});
                        </script>"""
                self.reply(200, f"""<!doctype html><main id="offer"
                    data-fixture="{data['fixture']}" data-instance="{data['instance']}"
                    data-revision="{data['revision']}" data-unit="USD">
                    <label for="price">Price (USD)</label>
                    <input id="price" type="number" value="{data['price']}"></main>{script}""")
                return
            if self.path.startswith("/genesis-hands-fixture/v1/receipts/"):
                key = self.path.removeprefix("/genesis-hands-fixture/v1/receipts/")
                if not shop.expose_receipt:
                    self.reply(501, {})
                    return
                if key in shop.receipts:
                    self.reply(200, shop.receipts[key])
                    return
        self.reply(404, {})

    def do_POST(self):
        shop = self.server.shop
        with shop.lock:
            shop.posts += 1
            if self.path != "/genesis-hands-fixture/v1/change":
                self.reply(404, {})
                return
            key = self.headers.get("Idempotency-Key")
            length = int(self.headers.get("Content-Length", "0"))
            if not key or not 0 < length <= 8192:
                self.reply(400, {})
                return
            content = self.rfile.read(length)
            digest = sha256(content).hexdigest()
            if self.headers.get("X-Draft-SHA256") != digest:
                self.reply(403, {})
                return
            if key in shop.receipts:
                previous = shop.receipts[key]
                if previous["draft_sha256"] != digest:
                    self.reply(409, {})
                else:
                    self.reply(200, previous)
                return
            if shop.advance_before_post:
                shop.advance_before_post = False
                shop.revision += 1
            state = shop.state()
            if self.headers.get("If-Match") != f'"{state["revision"]}"':
                self.reply(412, {})
                return
            draft = json.loads(content)
            if (draft.get("instance") != shop.instance or draft.get("before") != shop.price
                    or draft.get("target_revision") != state["revision"] or type(draft.get("after")) is not int):
                self.reply(409, {})
                return
            shop.price = draft["after"]
            shop.revision += 1
            shop.effects += 1
            receipt = {"operation_id": key, "draft_sha256": digest, "instance": shop.instance,
                       "revision": f"r{shop.revision}", "price": shop.price, "unit": "USD"}
            shop.receipts[key] = receipt
            if shop.drop_response:
                shop.drop_response = False
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
            else:
                self.reply(201, receipt)


@contextmanager
def shop_fixture(**options):
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.shop = Shop(**options)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", server.shop
        finally:
            server.shutdown()
            thread.join()
