"""Loopback-only human viewer for two isolated HANDS rooms."""

from base64 import b64encode
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from secrets import token_urlsafe
from threading import Event, RLock, Thread
from time import monotonic

from genesis_hands.rooms import RoomError


_PAGE = """<!doctype html>
<html lang="tr"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>HANDS odaları</title>
<style>
:root{color-scheme:dark;font:15px system-ui;background:#171a20;color:#eff1f5}
body{max-width:1500px;margin:0 auto;padding:28px}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(420px,100%),1fr));gap:22px}
section{background:#20252e;border:1px solid #3f495b;padding:16px;border-radius:12px}
h1,h2{margin:0 0 12px} h2{font-size:18px}
.bar,.input{display:flex;align-items:center;gap:10px;margin:12px 0;flex-wrap:wrap}
img{display:block;width:100%;height:auto;background:#101318;border:1px solid #485468;border-radius:7px}
img:focus{outline:3px solid #a7cbff}
button,input{font:inherit;padding:8px 11px;border:1px solid #7987a1;border-radius:7px}
button{background:#263c60;color:white}
button:disabled,input:disabled{opacity:.5}
input{min-width:12ch;flex:1;background:#161b23;color:white}
.error{color:#ffbac0;min-height:1.2em}
</style>
<h1>HANDS odaları</h1>
<main>
<section data-room="a"><h2>A · Belge</h2><div class="bar"><span class="status">Bağlanıyor</span>
<button data-action="take">Devral</button><button data-action="release" disabled>Geri ver</button>
<button data-action="save" disabled>Kaydet</button></div>
<img width="800" height="600" tabindex="0" alt="A odasının ekranı">
<form class="input"><input aria-label="A odasına yazılacak metin" maxlength="128" placeholder="Odaya yaz" disabled><button disabled>Yaz</button></form>
<div class="error" role="status"></div></section>
<section data-room="b"><h2>B · Yerel taslak</h2><div class="bar"><span class="status">Bağlanıyor</span>
<button data-action="take">Devral</button><button data-action="release" disabled>Geri ver</button>
<button data-action="save" disabled>Kaydet</button></div>
<img width="800" height="600" tabindex="0" alt="B odasının ekranı">
<form class="input"><input aria-label="B odasına yazılacak metin" maxlength="128" placeholder="Odaya yaz" disabled><button disabled>Yaz</button></form>
<div class="error" role="status"></div></section>
</main>
<script>
const token=location.hash.slice(1);
const authorization={Authorization:"Bearer "+token};
const active=new Map();
const keys=new Set(["Home","End","Left","Right","Up","Down","Backspace","Delete","Enter"]);
const aliases={ArrowLeft:"Left",ArrowRight:"Right",ArrowUp:"Up",ArrowDown:"Down"};
async function request(path, data) {
  const options={headers:authorization,cache:"no-store"};
  if (data) Object.assign(options,{method:"POST",body:JSON.stringify(data),
    headers:{...authorization,"Content-Type":"application/json"}});
  const response=await fetch(path,options);
  const result=await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}
for (const panel of document.querySelectorAll("section")) {
  const room=panel.dataset.room,img=panel.querySelector("img"),form=panel.querySelector("form");
  const field=form.querySelector("input"), error=panel.querySelector(".error");
  const take=panel.querySelector('[data-action="take"]'),release=panel.querySelector('[data-action="release"]');
  const local={frame:null,waiting:0,chain:Promise.resolve()}; active.set(room,local);
  function render(frame) {
    local.frame=frame;
    img.src="data:image/png;base64,"+frame.png;
    img.dataset.revision=frame.revision;
    panel.querySelector(".status").textContent={agent:"İzleme",human:"İnsan kontrolünde",suspended:"Beklemede"}[frame.control];
    take.disabled=frame.control!=="agent"; release.disabled=frame.control==="agent";
    field.disabled=form.querySelector("button").disabled=frame.control!=="human";
    panel.querySelector('[data-action="save"]').disabled=frame.control!=="human";
  }
  function enqueue(work) {
    local.waiting++;
    const next = local.chain.then(work).catch(e=>{ error.textContent=e.message; return false; })
      .finally(()=>{ local.waiting--; });
    local.chain=next;
    return next;
  }
  function refresh() {
    if(!local.waiting) enqueue(async()=>render(await request("/frame/"+room)));
  }
  function action(verb, fields={}) {
    if(!local.frame) return Promise.resolve(false);
    return enqueue(async()=>{
      error.textContent="";
      await request("/control/"+room,{action:verb,revision:local.frame.revision,...fields});
      render(await request("/frame/"+room));
      return true;
    });
  }
  take.addEventListener("click",()=>action("take"));
  release.addEventListener("click",()=>action("release"));
  panel.querySelector('[data-action="save"]').addEventListener("click",()=>action("save"));
  form.addEventListener("submit",event=>{
    event.preventDefault();
    if (!field.value) return;
    const text=field.value;
    action("text",{text}).then(ok=>{ if(ok && field.value===text) field.value=""; });
  });
  img.addEventListener("click",event=>{
    if(local.frame?.control!=="human") return;
    const rect=img.getBoundingClientRect();
    const x=Math.min(799,Math.max(0,Math.floor((event.clientX-rect.left)*800/rect.width)));
    const y=Math.min(599,Math.max(0,Math.floor((event.clientY-rect.top)*600/rect.height)));
    img.focus(); action("click",{x,y});
  });
  img.addEventListener("keydown",event=>{
    if(local.frame?.control!=="human" || event.ctrlKey || event.altKey || event.metaKey) return;
    const key=aliases[event.key] || event.key;
    if(keys.has(key)) { event.preventDefault(); action("key",{key}); }
    else if(key.length===1) { event.preventDefault(); action("text",{text:key}); }
  });
  setInterval(refresh,700); refresh();
}
addEventListener("pagehide",()=>{
  for(const [room,local] of active) if(local.frame?.control==="human") {
    fetch("/control/"+room,{method:"POST",keepalive:true,headers:{...authorization,"Content-Type":"application/json"},
      body:JSON.stringify({action:"disconnect",revision:local.frame.revision})}).catch(()=>{});
  }
});
</script></html>""".encode()
_ROUTE = re.compile(r"/(frame|control)/([ab])")


class LocalViewer:
    """One trusted operator starts in read-only mode with independent room leases."""

    def __init__(self, rooms, *, lease_seconds=8):
        self._rooms = rooms
        self._humans = {}
        self._expires = {}
        self._lock = RLock()
        self._stop = Event()
        self._lease_seconds = lease_seconds
        self.token = token_urlsafe(32)
        viewer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def setup(self):
                super().setup()
                self.connection.settimeout(3)

            def _respond(self, code, body, kind="application/json"):
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", kind)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.send_header("Content-Security-Policy",
                                     "default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    return

            def _json(self, code, value):
                self._respond(code, json.dumps(value, ensure_ascii=False).encode())

            def _accepted(self, *, write=False):
                origin = self.headers.get("Origin")
                if self.headers.get("Host") != viewer.host or write and origin != viewer.origin:
                    self._json(403, {"error":"Bu istek yerel görüntüleyiciye ait değil."})
                    return False
                if self.path == "/" and not write:
                    return True
                received = self.headers.get("Authorization", "")
                if not received.isascii() or not compare_digest(received, "Bearer " + viewer.token):
                    self._json(401, {"error":"Yerel oturum anahtarı eksik veya geçersiz."})
                    return False
                return True

            def do_GET(self):
                if not self._accepted():
                    return
                if self.path == "/":
                    self._respond(200, _PAGE, "text/html; charset=utf-8")
                    return
                route = _ROUTE.fullmatch(self.path)
                if route is None or route[1] != "frame":
                    self._json(404, {"error":"Oda bulunamadı."})
                    return
                try:
                    self._json(200, viewer.frame(route[2]))
                except RoomError as error:
                    self._json(409, {"error":str(error)})

            def do_POST(self):
                if not self._accepted(write=True):
                    return
                route = _ROUTE.fullmatch(self.path)
                if route is None or route[1] != "control":
                    self._json(404, {"error":"Oda bulunamadı."})
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 2048 or self.headers.get_content_type() != "application/json":
                        raise ValueError()
                    viewer.action(route[2], json.loads(self.rfile.read(size)))
                except (UnicodeError, ValueError, TypeError, KeyError):
                    self._json(400, {"error":"Geçersiz oda komutu."})
                except RoomError as error:
                    self._json(409, {"error":str(error)})
                else:
                    self._json(200, {"ok":True})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.host = f"127.0.0.1:{self.server.server_port}"
        self.origin = f"http://{self.host}"
        self._thread = Thread(target=self.server.serve_forever, daemon=True)
        self._watch = Thread(target=self._watchdog, daemon=True)

    @property
    def url(self):
        return f"{self.origin}/#{self.token}"

    def _renew(self, name):
        if name in self._humans:
            self._expires[name] = monotonic() + self._lease_seconds

    def frame(self, name):
        with self._lock:
            shot = self._rooms[name].viewer.observe()
            self._renew(name)
            return {"revision":shot.revision, "control":shot.control, "png":b64encode(shot.screen).decode("ascii")}

    def _disconnect(self, name):
        controller = self._humans.pop(name, None)
        self._expires.pop(name, None)
        if controller is not None:
            try:
                controller.disconnect()
            except RoomError:
                pass

    def action(self, name, data):
        with self._lock:
            if type(data) is not dict or type(data.get("action")) is not str:
                raise ValueError()
            action = data["action"]
            room = self._rooms[name]
            if action == "take":
                self._humans[name] = room.take_control()
                self._renew(name)
                return
            if action == "disconnect":
                self._disconnect(name)
                return
            if action == "release":
                room.release_control()
                self._humans.pop(name, None)
                self._expires.pop(name, None)
                return
            controller = self._humans.get(name)
            if controller is None:
                raise RoomError("Devralmadan giriş gönderilemez.")
            revision = data["revision"]
            if action == "text":
                controller.input_text(data["text"], expected_revision=revision)
            elif action == "click":
                controller.click(data["x"], data["y"], expected_revision=revision)
            elif action == "key":
                controller.key(data["key"], expected_revision=revision)
            elif action == "save":
                controller.save_draft(expected_revision=revision)
            else:
                raise ValueError()
            self._renew(name)

    def _watchdog(self):
        while not self._stop.wait(.25):
            with self._lock:
                now = monotonic()
                for name, deadline in tuple(self._expires.items()):
                    if now >= deadline:
                        self._disconnect(name)

    def __enter__(self):
        self._thread.start()
        self._watch.start()
        return self

    def __exit__(self, *_unused):
        self._stop.set()
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=2)
        self._watch.join(timeout=2)
        with self._lock:
            for name in tuple(self._humans):
                self._disconnect(name)
