"""Trusted graphical worker. It runs only inside the room namespace."""

from base64 import b64encode
import ctypes
import json
import os
import re
from pathlib import Path
from secrets import token_hex
import socket
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
gi.require_version("Vte", "2.91")


_DRAFT = Path("/work/draft")
_TERMINAL = Path("/work/terminal")
_SAVE = Path("/work/saved")


def atomic_text(path, text):
    temporary = path.with_suffix(".staged")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def write_reply(value):
    sys.stdout.write(json.dumps(value, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def x_server():
    for name in ("home", "run", "config", "data", "cache"):
        Path("/tmp", name).mkdir(mode=0o700)
    display = ":88"
    auth = "/tmp/room.xauthority"
    subprocess.run(["/usr/bin/xauth", "-q", "-f", auth, "add", display, "MIT-MAGIC-COOKIE-1", token_hex(16)],
                   check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    os.environ.update(DISPLAY=display, XAUTHORITY=auth)
    x = subprocess.Popen(["/native/Xvfb", display, "-auth", auth, "-noreset", "-nolisten", "tcp",
                          "-extension", "GLX", "-screen", "0", "800x600x24", "-fp", "/usr/share/fonts/X11/misc"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    try:
        deadline = monotonic() + 8
        while monotonic() < deadline and x.poll() is None:
            if Path("/tmp/.X11-unix/X88").is_socket() and subprocess.run(
                    ["/usr/bin/xdpyinfo"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            ).returncode == 0:
                config = Path("/tmp/twmrc")
                config.write_text("RandomPlacement\nNoGrabServer\n")
                wm = subprocess.Popen(["/native/twm", "-f", str(config)], stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL)
                return x, wm
            sleep(.04)
        raise RuntimeError("The private X server did not become ready")
    except BaseException:
        x.terminate()
        x.wait(timeout=3)
        raise


class Keyboard:
    def __init__(self):
        self.x11 = ctypes.CDLL("libX11.so.6")
        self.xtest = ctypes.CDLL("libXtst.so.6")
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x11.XKeysymToKeycode.restype = ctypes.c_uint
        self.x11.XSetInputFocus.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        self.x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.xtest.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.xtest.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
        self.xtest.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.display = self.x11.XOpenDisplay(None)
        if not self.display:
            raise RuntimeError("Could not open the private input display")

    def _key(self, symbol, state):
        code = self.x11.XKeysymToKeycode(self.display, symbol)
        if not code or not self.xtest.XTestFakeKeyEvent(self.display, code, state, 0):
            raise RuntimeError("The private display rejected a key")

    def type_text(self, window, text):
        self.x11.XSetInputFocus(self.display, window, 2, 0)
        shifted = {"_": "-", "!": "1", "?": "/"}
        for letter in text:
            use_shift = letter in shifted or "A" <= letter <= "Z"
            key = ord(shifted.get(letter, letter.lower()))
            if use_shift:
                self._key(0xffe1, True)
            self._key(key, True)
            self._key(key, False)
            if use_shift:
                self._key(0xffe1, False)
        self.x11.XSync(self.display, False)

    def click(self, x, y):
        if not self.xtest.XTestFakeMotionEvent(self.display, -1, x, y, 0):
            raise RuntimeError("The private display rejected pointer motion")
        for state in (True, False):
            if not self.xtest.XTestFakeButtonEvent(self.display, 1, state, 0):
                raise RuntimeError("The private display rejected a pointer button")
        self.x11.XSync(self.display, False)

    def control(self, symbol):
        self._key(0xffe3, True)
        self.key(symbol)
        self._key(0xffe3, False)
        self.x11.XSync(self.display, False)

    def key(self, symbol):
        self._key(symbol, True)
        self._key(symbol, False)
        self.x11.XSync(self.display, False)

    def save(self, window, shortcut):
        self.x11.XSetInputFocus(self.display, window, 2, 0)
        key = ord("s") if shortcut == "ctrl+s" else 0xff0d
        self.control(key)

    def close(self):
        self.x11.XCloseDisplay(self.display)


class Desktop:
    def __init__(self, app, preferences, started):
        self.started = started
        self.terminal_seconds = None
        self.app = app
        self.preferences = preferences
        self.ready = False
        self.window = Gtk.Window(title="HANDS Room")
        self.window.set_default_size(800, 600)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        header = Gtk.Label(label=f"HANDS Room · {preferences['prompt']}", xalign=0)
        header.set_name("hands-header")
        css = Gtk.CssProvider()
        css.load_from_data((
            f"#hands-header {{ background: {preferences['accent']}; color: white; padding: 9px; }}"
            "#hands-editor { font-family: monospace; font-size: 16px; padding: 5px; }"
        ).encode())
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        content.pack_start(header, False, False, 0)
        orientation = Gtk.Orientation.HORIZONTAL if preferences["layout"] == "side" else Gtk.Orientation.VERTICAL
        panes = Gtk.Paned(orientation=orientation)
        self.terminal = Vte.Terminal()
        self.terminal.set_scrollback_lines(200)
        env = [f"{key}={value}" for key, value in os.environ.items()]
        ok, _ = self.terminal.spawn_sync(Vte.PtyFlags.DEFAULT, "/work",
                                        ["/usr/bin/python3", "-IB", "/terminal.py", preferences["prompt"]], env,
                                        GLib.SpawnFlags.DEFAULT, None, None, None)
        if not ok:
            raise RuntimeError("The private terminal could not start")
        panes.pack1(self.terminal, True, False)
        self.editor = self._native_editor() if app == "editor" else self._local_browser()
        panes.pack2(self.editor, True, False)
        panes.set_position(280 if preferences["layout"] == "side" else 180)
        content.pack_start(panes, True, True, 0)
        self.window.add(content)
        self.window.connect("key-press-event", self._shortcut)
        self.window.show_all()
        self.keyboard = Keyboard()
        GLib.timeout_add(30, self._initial_ready)

    def _native_editor(self):
        editor = Gtk.TextView()
        editor.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        editor.set_monospace(True)
        editor.set_name("hands-editor")
        editor.get_buffer().connect("changed", self._gtk_changed)
        self.app_loaded = True
        return editor

    def _gtk_changed(self, buffer):
        start, end = buffer.get_bounds()
        atomic_text(_DRAFT, buffer.get_text(start, end, True))

    def _local_browser(self):
        gi.require_version("WebKit2", "4.1")
        from gi.repository import WebKit2

        context = WebKit2.WebContext.new_ephemeral()
        # Nested user namespaces are disabled. This fixed HTML runs within the
        # outer room, which has no host data mounts or network route.
        context.set_sandbox_enabled(False)
        manager = WebKit2.UserContentManager()
        manager.register_script_message_handler("draft")
        manager.connect("script-message-received::draft", self._browser_changed)
        browser = WebKit2.WebView(web_context=context, user_content_manager=manager)
        browser.get_settings().set_enable_page_cache(False)
        browser.connect("decide-policy", self._navigation)
        browser.connect("load-changed", self._browser_loaded)
        self.app_loaded = False
        browser.load_html("""<!doctype html><meta charset=utf-8><title>Room draft</title>
<style>
body { margin: 0; padding: 12px; background: #ffffff; color: #19232c; font: 16px sans-serif; }
textarea { box-sizing: border-box; width: 100%; min-height: 180px; padding: 12px; font: 17px system-ui; }
</style>
<label for="draft">Yerel taslak</label><textarea id="draft" autofocus></textarea>
<script>
const draft = document.getElementById('draft');
draft.addEventListener('input', () => window.webkit.messageHandlers.draft.postMessage(draft.value));
draft.focus();
</script>""", "about:blank")
        return browser

    @staticmethod
    def _navigation(_browser, decision, kind):
        from gi.repository import WebKit2

        if kind == WebKit2.PolicyDecisionType.RESPONSE:
            return False
        if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            if decision.get_navigation_action().get_request().get_uri() == "about:blank":
                return False
        decision.ignore()
        return True

    def _browser_loaded(self, _browser, event):
        from gi.repository import WebKit2

        if event == WebKit2.LoadEvent.FINISHED:
            self.app_loaded = True

    @staticmethod
    def _browser_changed(_manager, message):
        text = message.get_js_value().to_string()
        if len(text) <= 4096:
            atomic_text(_DRAFT, text)

    def _shortcut(self, _window, event):
        key = Gdk.KEY_s if self.preferences["shortcut"] == "ctrl+s" else Gdk.KEY_Return
        if event.keyval == key and event.state & Gdk.ModifierType.CONTROL_MASK:
            atomic_text(_SAVE, self.read_text())
            return True
        return False

    @staticmethod
    def read_text():
        return _DRAFT.read_text(encoding="utf-8") if _DRAFT.exists() else ""

    def run_terminal(self, action, name):
        _TERMINAL.unlink(missing_ok=True)
        self.terminal.feed_child(json.dumps({"action": action, "name": name}).encode() + b"\n")
        self._terminal_receipt()

    def _window_id(self):
        return GdkX11.X11Window.get_xid(self.window.get_window())

    def _type(self, text, *, append):
        self.editor.grab_focus()
        window = self._window_id()
        self.keyboard.x11.XSetInputFocus(self.keyboard.display, window, 2, 0)
        if append:
            self.keyboard.control(0xff57)
        if re.fullmatch(r"[a-zA-Z0-9 .,_!?-]+", text):
            self.keyboard.type_text(window, text)
            GLib.timeout_add(60, self._send_done)
            return
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        prior = clipboard.wait_for_text()
        clipboard.set_text(text, -1)
        self.keyboard.control(ord("v"))
        GLib.timeout_add(140, self._restore_clipboard, clipboard, prior)

    @staticmethod
    def _send_done():
        write_reply({"sent": True})
        return False

    @staticmethod
    def _restore_clipboard(clipboard, prior):
        if prior is None:
            clipboard.clear()
        else:
            clipboard.set_text(prior, -1)
        return Desktop._send_done()

    def _initial_ready(self):
        if self.terminal_seconds is None and _TERMINAL.is_file():
            self.terminal_seconds = monotonic() - self.started
        if self.terminal_seconds is None or not self.app_loaded or not self.window.get_mapped():
            return True
        self.editor.grab_focus()
        self.ready = True
        write_reply({"ready": True, "pid": os.getpid(), "terminal_seconds": self.terminal_seconds,
                     "namespaces": {name: os.readlink(f"/proc/self/ns/{name}")
                                    for name in ("net", "mnt", "ipc", "pid", "user")}})
        return False

    def _terminal_receipt(self, retries=0):
        if not _TERMINAL.is_file() and retries < 80:
            GLib.timeout_add(20, self._terminal_receipt, retries + 1)
            return False
        try:
            result = json.loads(_TERMINAL.read_text())
            if "error" not in result and (result.get("tty") is not True or result.get("cwd") != "/work"):
                raise RuntimeError("The private PTY did not verify")
            write_reply(result)
        except (OSError, ValueError, RuntimeError) as error:
            write_reply({"error": str(error)})
        return False

    @staticmethod
    def state():
        selected = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text()
        if selected is not None and len(selected) > 4096:
            raise RuntimeError("The room clipboard exceeds its limit")
        return {"text": Desktop.read_text(), "clipboard_text": selected}

    def _snapshot(self):
        root = Gdk.get_default_root_window()
        pixels = Gdk.pixbuf_get_from_window(root, 0, 0, root.get_width(), root.get_height())
        if pixels is None:
            raise RuntimeError("The private display has no pixels")
        ok, encoded = pixels.save_to_bufferv("png", [], [])
        if not ok:
            raise RuntimeError("Could not encode the private display")
        return self.state() | {"png": b64encode(encoded).decode("ascii")}

    def request(self, data):
        try:
            op = data["op"]
            if not self.ready:
                raise RuntimeError("The room has not initialized")
            if op == "observe":
                write_reply(self._snapshot())
            elif op == "state":
                write_reply(self.state())
            elif op in ("type", "human_text"):
                self._type(data["text"], append=op == "type")
            elif op == "click":
                self.keyboard.click(data["x"], data["y"])
                GLib.timeout_add(50, self._send_done)
            elif op == "key":
                self.editor.grab_focus()
                symbol = {"Home":0xff50, "Left":0xff51, "Up":0xff52, "Right":0xff53, "Down":0xff54,
                          "End":0xff57, "Backspace":0xff08, "Delete":0xffff, "Enter":0xff0d}[data["key"]]
                self.keyboard.key(symbol)
                GLib.timeout_add(50, self._send_done)
            elif op == "save":
                self.keyboard.save(GdkX11.X11Window.get_xid(self.window.get_window()), self.preferences["shortcut"])
                write_reply({"sent": True})
            elif op == "copy":
                Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(self.read_text(), -1)
                write_reply({"sent": True})
            elif op == "terminal":
                self.run_terminal(data["action"], data["name"])
            else:
                raise RuntimeError("Unsupported room operation")
        except (KeyError, TypeError, ValueError, RuntimeError, OSError) as error:
            write_reply({"error": str(error)})
        return False

    def listen(self):
        while line := sys.stdin.buffer.readline(2049):
            try:
                if len(line) > 2048:
                    raise ValueError("The room request exceeds its limit")
                data = json.loads(line)
                if type(data) is not dict:
                    raise ValueError("Invalid room request")
                GLib.idle_add(self.request, data)
            except (UnicodeError, ValueError) as error:
                write_reply({"error": str(error)})
        GLib.idle_add(Gtk.main_quit)


def main():
    started = monotonic()
    if set(socket.if_nameindex()) != {(1, "lo")}:
        raise RuntimeError("Unexpected room network")
    app, preferences = sys.argv[1], json.loads(sys.argv[2])
    processes = x_server()
    try:
        global Gdk, GdkX11, GLib, Gtk, Vte
        from gi.repository import Gdk, GdkX11, GLib, Gtk, Vte

        ok, _ = Gtk.init_check([])
        if not ok:
            raise RuntimeError("GTK could not initialize the private X display")
        desktop = Desktop(app, preferences, started)
        Thread(target=desktop.listen, daemon=True).start()
        try:
            Gtk.main()
        finally:
            desktop.keyboard.close()
    finally:
        for process in reversed(processes):
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)


if __name__ == "__main__":
    main()
