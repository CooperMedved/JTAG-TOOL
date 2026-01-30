import threading
import queue
import tkinter as tk
from tkinter import ttk, messagebox

from transport.openocd_telnet import OpenOcdTelnet, OpenOcdError


class JtagToolApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("JTAG Tool (OpenOCD + Tkinter)")
        self.geometry("900x600")

        self._client = None  # type: OpenOcdTelnet | None
        self._connected = False

        # Thread-safe queue for UI log updates
        self._uiq: queue.Queue[tuple[str, str]] = queue.Queue()

        self._build_ui()
        self._poll_ui_queue()

    # ---------------- UI ----------------
    def _build_ui(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        # Top connection bar
        top = ttk.Frame(self, padding=10)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(7, weight=1)

        ttk.Label(top, text="Host:").grid(row=0, column=0, sticky="w")
        self.host_var = tk.StringVar(value="127.0.0.1")
        ttk.Entry(top, textvariable=self.host_var, width=18).grid(row=0, column=1, padx=(5, 10))

        ttk.Label(top, text="Port:").grid(row=0, column=2, sticky="w")
        self.port_var = tk.StringVar(value="4444")
        ttk.Entry(top, textvariable=self.port_var, width=8).grid(row=0, column=3, padx=(5, 10))

        self.connect_btn = ttk.Button(top, text="Connect", command=self.on_connect)
        self.connect_btn.grid(row=0, column=4, padx=(0, 8))

        self.disconnect_btn = ttk.Button(top, text="Disconnect", command=self.on_disconnect, state="disabled")
        self.disconnect_btn.grid(row=0, column=5, padx=(0, 8))

        ttk.Separator(top, orient="vertical").grid(row=0, column=6, sticky="ns", padx=8)

        self.scan_btn = ttk.Button(top, text="Scan Chain", command=self.on_scan_chain, state="disabled")
        self.scan_btn.grid(row=0, column=7, sticky="w")

        # Notebook with tabs
        nb = ttk.Notebook(self)
        nb.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))

        # Log tab
        self.log_tab = ttk.Frame(nb, padding=10)
        nb.add(self.log_tab, text="Log")

        self.log_text = tk.Text(self.log_tab, wrap="word", height=20)
        self.log_text.pack(fill="both", expand=True)

        # Console tab (raw OpenOCD commands)
        self.console_tab = ttk.Frame(nb, padding=10)
        nb.add(self.console_tab, text="Console")

        console_top = ttk.Frame(self.console_tab)
        console_top.pack(fill="x")

        ttk.Label(console_top, text="OpenOCD command:").pack(side="left")
        self.cmd_var = tk.StringVar()
        self.cmd_entry = ttk.Entry(console_top, textvariable=self.cmd_var)
        self.cmd_entry.pack(side="left", fill="x", expand=True, padx=8)
        self.cmd_entry.bind("<Return>", lambda e: self.on_send_cmd())

        self.send_btn = ttk.Button(console_top, text="Send", command=self.on_send_cmd, state="disabled")
        self.send_btn.pack(side="left")

        self.console_out = tk.Text(self.console_tab, wrap="word", height=18)
        self.console_out.pack(fill="both", expand=True, pady=(10, 0))

    def _set_connected_ui(self, connected: bool):
        self._connected = connected
        self.connect_btn.config(state=("disabled" if connected else "normal"))
        self.disconnect_btn.config(state=("normal" if connected else "disabled"))
        self.scan_btn.config(state=("normal" if connected else "disabled"))
        self.send_btn.config(state=("normal" if connected else "disabled"))

    # ---------------- Logging helpers ----------------
    def log(self, msg: str):
        self._uiq.put(("log", msg))

    def console_print(self, msg: str):
        self._uiq.put(("console", msg))

    def _poll_ui_queue(self):
        try:
            while True:
                kind, msg = self._uiq.get_nowait()
                if kind == "log":
                    self.log_text.insert("end", msg + "\n")
                    self.log_text.see("end")
                elif kind == "console":
                    self.console_out.insert("end", msg + "\n")
                    self.console_out.see("end")
        except queue.Empty:
            pass
        self.after(50, self._poll_ui_queue)

    # ---------------- Thread runner ----------------
    def _run_bg(self, fn, on_error_title="Error"):
        def wrapper():
            try:
                fn()
            except OpenOcdError as e:
                self.log(f"[ERROR] {e}")
                self._uiq.put(("__msgbox__", f"{on_error_title}:{e}"))
            except Exception as e:
                self.log(f"[ERROR] Unexpected: {e}")
                self._uiq.put(("__msgbox__", f"{on_error_title}:{e}"))

        t = threading.Thread(target=wrapper, daemon=True)
        t.start()

        # Handle messageboxes from background safely
        self.after(100, self._drain_msgboxes)

    def _drain_msgboxes(self):
        # Look for special msgbox events
        drained_any = False
        try:
            items = []
            while True:
                kind, msg = self._uiq.get_nowait()
                if kind == "__msgbox__":
                    drained_any = True
                    messagebox.showerror("OpenOCD", msg)
                else:
                    items.append((kind, msg))
        except queue.Empty:
            pass

        # Put back non-msgbox items
        for it in items:
            self._uiq.put(it)

        if drained_any:
            return
        # keep polling occasionally
        self.after(150, self._drain_msgboxes)

    # ---------------- Actions ----------------
    def on_connect(self):
        host = self.host_var.get().strip()
        port_s = self.port_var.get().strip()
        if not host:
            messagebox.showwarning("Input", "Host is required.")
            return
        try:
            port = int(port_s)
        except ValueError:
            messagebox.showwarning("Input", "Port must be an integer.")
            return

        def do_connect():
            self.log(f"[INFO] Connecting to OpenOCD at {host}:{port} ...")
            c = OpenOcdTelnet(host=host, port=port, persistent=True)
            c.connect()
            self._client = c
            self.log("[OK] Connected.")
            self._uiq.put(("ui_connected", "1"))

        self._run_bg(do_connect, on_error_title="Connect failed")

        # update UI on main thread
        self.after(60, self._apply_ui_events)

    def on_disconnect(self):
        def do_disc():
            self.log("[INFO] Disconnecting ...")
            if self._client:
                self._client.close()
            self._client = None
            self.log("[OK] Disconnected.")
            self._uiq.put(("ui_connected", "0"))

        self._run_bg(do_disc, on_error_title="Disconnect failed")
        self.after(60, self._apply_ui_events)

    def on_scan_chain(self):
        def do_scan():
            if not self._client:
                raise OpenOcdError("Not connected.")
            self.log("[INFO] scan_chain ...")
            out = self._client.scan_chain()
            self.log(out if out else "[WARN] Empty response.")
            self.console_print("scan_chain\n" + (out if out else "(empty)"))
        self._run_bg(do_scan, on_error_title="scan_chain failed")

    def on_send_cmd(self):
        cmd = self.cmd_var.get().strip()
        if not cmd:
            return

        def do_cmd():
            if not self._client:
                raise OpenOcdError("Not connected.")
            self.console_print(f"> {cmd}")
            out = self._client.cmd(cmd)
            self.console_print(out if out else "(empty)")
            self.log(f"[CMD] {cmd}")
        self._run_bg(do_cmd, on_error_title="Command failed")

    def _apply_ui_events(self):
        """
        Apply connection state events that were queued by background threads.
        """
        changed = False
        try:
            items = []
            while True:
                kind, msg = self._uiq.get_nowait()
                if kind == "ui_connected":
                    changed = True
                    self._set_connected_ui(msg == "1")
                else:
                    items.append((kind, msg))
        except queue.Empty:
            pass

        for it in items:
            self._uiq.put(it)

        # keep checking for a short time after connect/disconnect
        if changed:
            self.after(100, self._apply_ui_events)
