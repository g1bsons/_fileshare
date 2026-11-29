"""The Local Send window.

Only this module touches widgets, and only on the main thread. Network threads
put events on a queue, and the window checks that queue many times a second.
"""

import queue
import socket
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from .discovery import Discovery, primary_address
from .files import format_size
from .protocol import (
    APP_NAME,
    CHAT_PORT,
    DISCOVERY_PORT,
    MAX_CHAT_LENGTH,
    MAX_NAME_LENGTH,
    clean_text,
    parse_address,
)
from .session import Listener, Session

DOWNLOAD_DIR = Path.home() / "Downloads" / APP_NAME
EVENT_CHECK_MS = 50
PEER_REFRESH_MS = 1000


class App:
    def __init__(
        self,
        root,
        name=None,
        download_dir=DOWNLOAD_DIR,
        discovery_port=DISCOVERY_PORT,
        chat_port=CHAT_PORT,
    ):
        self.root = root
        self.download_dir = download_dir
        self.events = queue.Queue()
        self.session = None  # the one connection in use or being set up
        self.file_name = None  # the file being offered or transferred
        self.peers = []  # same order as the rows in the list

        self.default_name = clean_text(socket.gethostname(), MAX_NAME_LENGTH) or "Computer"
        self.name_var = tk.StringVar(root, value=name or self.default_name)
        self.ip_var = tk.StringVar(root)
        self.message_var = tk.StringVar(root)
        self.status_var = tk.StringVar(root, value="Not connected")
        self.transfer_var = tk.StringVar(root)
        self._build_window()

        self.listener = Listener(self.events, chat_port)
        self.discovery = Discovery(self.my_name(), self.listener.port, discovery_port)
        self.log(f"Received files are saved to {self.download_dir}")
        try:
            self.discovery.start()
        except OSError as error:
            self.log(f"Automatic discovery is unavailable ({error}). Connect by IP address.")

        self.name_var.trace_add("write", self._name_changed)
        root.protocol("WM_DELETE_WINDOW", self.quit)
        self._update_controls()
        self._check_events()
        self._refresh_peers()

    # ----- building the window -----

    def _build_window(self):
        root = self.root
        root.title(APP_NAME)
        style = ttk.Style(root)
        if style.theme_use() == "default":  # the plain Linux theme looks dated
            style.theme_use("clam")

        outer = ttk.Frame(root, padding=10)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(1, weight=1)
        outer.rowconfigure(1, weight=1)

        top = ttk.Frame(outer)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        ttk.Label(top, text="Your name:").pack(side="left")
        ttk.Entry(top, textvariable=self.name_var, width=24).pack(side="left", padx=6)
        self.address_label = ttk.Label(top)
        self.address_label.pack(side="right")

        self._build_peer_panel(outer)
        self._build_chat_panel(outer)

        scale = root.winfo_fpixels("1i") / 96  # for high-resolution screens
        root.minsize(int(680 * scale), int(420 * scale))

    def _build_peer_panel(self, outer):
        panel = ttk.Frame(outer)
        panel.grid(row=1, column=0, sticky="ns", padx=(0, 10))
        panel.rowconfigure(1, weight=1)
        panel.columnconfigure(0, weight=1)

        ttk.Label(panel, text="Computers on this network").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        self.peer_list = tk.Listbox(panel, width=30, exportselection=False, activestyle="none")
        self.peer_list.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=4)
        self.peer_list.bind("<Double-Button-1>", self.connect_selected)
        self.connect_button = ttk.Button(panel, text="Connect", command=self.connect_selected)
        self.connect_button.grid(row=2, column=0, columnspan=2, sticky="ew")

        ttk.Label(panel, text="Or connect by IP address").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(14, 4)
        )
        ip_entry = ttk.Entry(panel, textvariable=self.ip_var)
        ip_entry.grid(row=4, column=0, sticky="ew")
        ip_entry.bind("<Return>", self.connect_by_ip)
        self.ip_button = ttk.Button(panel, text="Go", width=4, command=self.connect_by_ip)
        self.ip_button.grid(row=4, column=1, padx=(4, 0))

    def _build_chat_panel(self, outer):
        panel = ttk.Frame(outer)
        panel.grid(row=1, column=1, sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)

        header = ttk.Frame(panel)
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, textvariable=self.status_var).pack(side="left")
        self.disconnect_button = ttk.Button(header, text="Disconnect", command=self.disconnect)
        self.disconnect_button.pack(side="right")

        # The Accept / Decline bar, hidden until someone asks for something.
        self.prompt = ttk.Frame(panel, relief="solid", borderwidth=1, padding=8)
        self.prompt.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        # The question goes on its own line, so long file names never squeeze the buttons.
        self.prompt_label = ttk.Label(self.prompt, wraplength=360)
        self.prompt_label.pack(anchor="w", fill="x")
        buttons = ttk.Frame(self.prompt)
        buttons.pack(anchor="e", pady=(6, 0))
        self.accept_button = ttk.Button(buttons, text="Accept")
        self.accept_button.pack(side="left", padx=(0, 6))
        self.decline_button = ttk.Button(buttons, text="Decline")
        self.decline_button.pack(side="left")
        self.prompt.grid_remove()

        log_frame = ttk.Frame(panel)
        log_frame.grid(row=2, column=0, sticky="nsew", pady=6)
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log_box = tk.Text(
            log_frame, width=60, height=18, wrap="word", state="disabled", font="TkDefaultFont"
        )
        self.log_box.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, command=self.log_box.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log_box.configure(yscrollcommand=scrollbar.set)
        self.log_box.tag_configure("info", foreground="#666666")
        self.log_box.tag_configure("me", foreground="#1a5fb4")
        self.log_box.bind("<Button-1>", lambda event: self.log_box.focus_set())  # allow copy

        self.progress = ttk.Progressbar(panel, maximum=100)
        self.progress.grid(row=3, column=0, sticky="ew")
        ttk.Label(panel, textvariable=self.transfer_var).grid(row=4, column=0, sticky="w")

        entry_row = ttk.Frame(panel)
        entry_row.grid(row=5, column=0, sticky="ew", pady=(6, 0))
        entry_row.columnconfigure(0, weight=1)
        self.message_entry = ttk.Entry(entry_row, textvariable=self.message_var)
        self.message_entry.grid(row=0, column=0, sticky="ew")
        self.message_entry.bind("<Return>", self.send_message)
        self.send_button = ttk.Button(entry_row, text="Send", command=self.send_message)
        self.send_button.grid(row=0, column=1, padx=6)
        self.file_button = ttk.Button(entry_row, text="Send file...", command=self.choose_file)
        self.file_button.grid(row=0, column=2)

    # ----- actions -----

    def my_name(self):
        return clean_text(self.name_var.get(), MAX_NAME_LENGTH).strip() or self.default_name

    def connect_selected(self, event=None):
        selection = self.peer_list.curselection()
        if self.session is not None:
            return
        if not selection:
            self.log("Select a computer in the list first.")
            return
        peer = self.peers[selection[0]]
        self._connect(peer.ip, peer.port, peer.name)

    def connect_by_ip(self, event=None):
        if self.session is not None:
            return
        try:
            host, port = parse_address(self.ip_var.get())
        except ValueError:
            self.log("Enter an address such as 192.168.1.20")
            return
        self._connect(host, port, host)

    def _connect(self, host, port, label):
        self.session = Session.connect(
            host, port, self.my_name(), self.events, self.download_dir
        )
        self.status_var.set(f"Waiting for {label} to accept...")
        self.log(f"Asking {label} to chat...")
        self._update_controls()

    def disconnect(self):
        if self.session is None:
            return
        if self.session.state == "connected":
            self.session.close("You disconnected")
        else:
            self.session.close("You canceled the request")

    def send_message(self, event=None):
        if self.session is None:
            return
        if len(self.message_var.get()) > MAX_CHAT_LENGTH:
            self.log(f"That message is longer than {MAX_CHAT_LENGTH} characters.")
            return
        text = self.session.send_chat(self.message_var.get())
        if text is not None:
            self.log(f"Me: {text}", "me")
            self.message_var.set("")

    def choose_file(self):
        session = self.session
        path = filedialog.askopenfilename(parent=self.root, title="Choose a file to send")
        if not path:
            return
        if session is not self.session:
            self.log("The connection changed, so the file was not sent.")
            return
        self.send_file(path)

    def send_file(self, path):
        if self.session is None:
            return
        name = Path(path).name
        try:
            offered = self.session.send_file(path)
            size = Path(path).stat().st_size
        except OSError as error:
            self.log(f"Could not open {name}: {error}")
            return
        if not offered:
            self.log("Wait for the current file to finish, then try again.")
            return
        self.file_name = name
        self.progress["value"] = 0
        self.transfer_var.set(f"Waiting for {self.session.peer_name} to accept {name}...")
        self.log(f"Offered {name} ({format_size(size)})")
        self._update_controls()

    def quit(self):
        if self.session is not None:
            self.session.close()
            self.session.wait(2)  # lets an unfinished download be deleted
        self.discovery.stop()
        self.listener.stop()
        self.root.destroy()

    # ----- Accept / Decline bar -----

    def _ask(self, question, on_accept, on_decline):
        def answer(action):
            self.prompt.grid_remove()
            action()
            self._update_controls()

        self.prompt_label.configure(text=question)
        self.accept_button.configure(command=lambda: answer(on_accept))
        self.decline_button.configure(command=lambda: answer(on_decline))
        self.prompt.grid()
        self.root.bell()

    # ----- events from the network -----

    def _check_events(self):
        self.root.after(EVENT_CHECK_MS, self._check_events)
        for _ in range(200):  # a limit, so the window can still redraw
            try:
                event, session, details = self.events.get_nowait()
            except queue.Empty:
                return
            if event == "incoming":
                Session.from_incoming(
                    details["sock"], details["ip"], self.my_name(), self.events, self.download_dir
                )
            elif event == "request":
                self._on_request(session)
            elif session is self.session:  # ignore news about old connections
                getattr(self, f"_on_{event}")(**details)
                self._update_controls()

    def _on_request(self, session):
        if self.session is not None:
            session.decline("busy")
            self.log(f"{session.peer_name} tried to connect while you were busy.")
            return
        self.session = session
        self.status_var.set(f"{session.peer_name} wants to chat")

        def decline():
            session.decline()
            self.log(f"You declined {session.peer_name}.")
            self._reset()

        question = f"{session.peer_name} ({session.peer_ip}) wants to chat with you."
        self._ask(question, session.accept, decline)
        self._update_controls()

    def _on_connected(self):
        name = self.session.peer_name
        self.status_var.set(f"Connected to {name} ({self.session.peer_ip})")
        self.log(f"Connected to {name}.")
        self.message_entry.focus_set()

    def _on_chat(self, text):
        self.log(f"{self.session.peer_name}: {text}", "peer")

    def _on_offer(self, name, size):
        session = self.session
        self.file_name = name
        self.progress["value"] = 0
        self.transfer_var.set("")

        def accept():
            self.transfer_var.set(f"Starting {name}...")
            session.accept_file()

        def decline():
            session.decline_file()
            self.file_name = None
            self.log(f"You declined {name}.")

        question = f"{session.peer_name} wants to send you {name} ({format_size(size)})."
        self._ask(question, accept, decline)

    def _on_progress(self, direction, name, done, total, seconds):
        verb = "Sending" if direction == "send" else "Receiving"
        percent = 100 * done // total if total else 100
        speed = format_size(done / seconds) if seconds > 0 else "--"
        self.progress["value"] = percent
        self.transfer_var.set(
            f"{verb} {name}: {percent}% "
            f"({format_size(done)} of {format_size(total)}, {speed}/s)"
        )

    def _on_file_finished(self, ok, text):
        self.file_name = None
        self.progress["value"] = 100 if ok else 0
        self.transfer_var.set("File transfer complete" if ok else "")
        self.log(text)

    def _on_closed(self, reason):
        self.log(reason)
        if self.file_name:
            self.log(f"The transfer of {self.file_name} was canceled.")
        self._reset()

    # ----- keeping the window up to date -----

    def log(self, text, tag="info"):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", f"[{time.strftime('%H:%M')}] {text}\n", tag)
        self.log_box.configure(state="disabled")
        self.log_box.see("end")

    def _reset(self):
        self.session = None
        self.file_name = None
        self.prompt.grid_remove()
        self.progress["value"] = 0
        self.transfer_var.set("")
        self.status_var.set("Not connected")
        self._update_controls()

    def _update_controls(self):
        idle = self.session is None
        connected = not idle and self.session.state == "connected"
        enabled = {
            self.connect_button: idle,
            self.ip_button: idle,
            self.disconnect_button: not idle,
            self.message_entry: connected,
            self.send_button: connected,
            self.file_button: connected and not self.session.busy,
        }
        for widget, on in enabled.items():
            widget.state(["!disabled" if on else "disabled"])

    def _name_changed(self, *args):
        self.discovery.name = self.my_name()

    def _refresh_peers(self):
        self.root.after(PEER_REFRESH_MS, self._refresh_peers)
        selection = self.peer_list.curselection()
        selected_id = self.peers[selection[0]].id if selection else None

        self.peers = self.discovery.peers()
        rows = [f"{peer.name}  ({peer.ip})" for peer in self.peers]
        if rows != list(self.peer_list.get(0, "end")):
            self.peer_list.delete(0, "end")
            for row, peer in zip(rows, self.peers):
                self.peer_list.insert("end", row)
                if peer.id == selected_id:
                    self.peer_list.selection_set("end")

        address = primary_address()
        if address:
            self.address_label.configure(
                text=f"Your address: {address}   port {self.listener.port}"
            )
        else:
            self.address_label.configure(text="No network connection found")


def run():
    if sys.platform == "win32":
        try:  # sharp text on high-resolution Windows screens
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()
