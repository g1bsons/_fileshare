"""Connections between two computers: the handshake, chat and file transfer.

Every Session uses two background threads:

* the reader handles everything that arrives, and
* the writer is the only thread that sends, so two messages can never get
  mixed together on the connection.

A Session never touches the window. It reports what happens by putting
(event, session, details) tuples on the `events` queue, which the window reads.

A Session moves through these states:

    outgoing:  connecting -> waiting -> connected -> closed
    incoming:  new -> pending -> connected -> closed
"""

import hashlib
import os
import queue
import shutil
import socket
import threading
import time
from pathlib import Path

from .files import create_unique, safe_filename
from .protocol import (
    CHAT_PORT,
    CHUNK_SIZE,
    FRAME_FILE_DATA,
    MAX_CHAT_LENGTH,
    MAX_NAME_LENGTH,
    PROTOCOL_VERSION,
    ProtocolError,
    clean_text,
    encode_file_data,
    encode_message,
    read_frame,
)

PING_SECONDS = 3  # send a "ping" after this long with nothing else to send
IDLE_TIMEOUT = 15  # give up if nothing arrives for this long
CONNECT_TIMEOUT = 5
PROGRESS_SECONDS = 0.1  # how often to report transfer progress

_WAKE = object()  # tells the writer to look for work
_FINISH = object()  # tells the writer to close once earlier messages are sent


class Listener:
    """Wait for other computers to connect and report each one as an event."""

    def __init__(self, events, port=CHAT_PORT):
        try:
            self._sock = socket.create_server(("", port))
        except OSError:
            self._sock = socket.create_server(("", 0))  # port busy: use any free one
        self.port = self._sock.getsockname()[1]
        self._sock.settimeout(0.5)
        self._events = events
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stopped.is_set():
            try:
                sock, address = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                self._stopped.wait(0.1)
                continue
            self._events.put(("incoming", None, {"sock": sock, "ip": address[0]}))

    def stop(self):
        self._stopped.set()
        self._thread.join(1)
        self._sock.close()


class Transfer:
    """The one file being sent or received."""

    def __init__(self, direction, name, size, path=None):
        self.direction = direction  # "send" or "receive"
        self.name = name
        self.size = size
        self.path = path  # the file being sent, or the ".part" file being received
        self.file = None
        self.done = 0
        self.digest = hashlib.sha256()
        self.state = "offered"  # offered -> active -> finishing
        self.error = None  # first disk error while receiving
        self.started = 0.0
        self.reported = 0.0

    def start(self):
        self.started = time.monotonic()
        self.state = "active"

    def close(self):
        if self.file is not None:
            try:
                self.file.close()
            except OSError:
                pass

    def save(self):
        """Give a finished download its real name without replacing any file."""
        self.file.close()
        final = create_unique(self.path.parent, self.name)
        try:
            os.replace(self.path, final)
        except OSError:
            final.unlink()
            raise
        return final

    def discard(self):
        """Close the file and, for a download, delete what was received."""
        self.close()
        if self.direction == "receive" and self.path is not None:
            try:
                self.path.unlink()
            except OSError:
                pass


class Session:
    def __init__(self, events, my_name, download_dir, peer_ip):
        self.events = events
        self.my_name = my_name
        self.download_dir = Path(download_dir)
        self.peer_ip = peer_ip
        self.peer_name = peer_ip
        self.state = "new"
        self._sock = None
        self._outbox = queue.Queue()
        self._lock = threading.RLock()
        self._transfer = None
        self._closed = threading.Event()
        self._reader = None

    # ----- creating a session -----

    @classmethod
    def connect(cls, host, port, my_name, events, download_dir):
        """Ask another computer to chat."""
        session = cls(events, my_name, download_dir, host)
        session.state = "connecting"
        session._start_reader(session._run_outgoing, host, port)
        return session

    @classmethod
    def from_incoming(cls, sock, ip, my_name, events, download_dir):
        """Handle a computer that connected to us."""
        session = cls(events, my_name, download_dir, ip)
        session._start_reader(session._run_incoming, sock)
        return session

    # ----- used by the window -----

    @property
    def busy(self):
        """True while a file is offered or moving."""
        return self._transfer is not None

    def accept(self):
        with self._lock:
            if self.state != "pending":
                return
            self.state = "connected"
        self._send({"type": "accept", "name": self.my_name})
        self._emit("connected")

    def decline(self, reason="declined"):
        with self._lock:
            if self.state != "pending":
                return
            self.state = "declining"
        self._send({"type": "decline", "reason": reason})
        self._send(_FINISH)

    def send_chat(self, text):
        """Send a message. Returns the text that was sent, or None."""
        text = clean_text(" ".join(text.splitlines()), MAX_CHAT_LENGTH)
        if self.state != "connected" or not text.strip():
            return None
        self._send({"type": "chat", "text": text})
        return text

    def send_file(self, path):
        """Offer a file. Returns False if not possible now; raises OSError if unreadable."""
        path = Path(path)
        with open(path, "rb"):
            size = path.stat().st_size
        with self._lock:
            if self.state != "connected" or self._transfer is not None:
                return False
            self._transfer = Transfer("send", path.name, size, path)
        self._send({"type": "file_offer", "name": path.name, "size": size})
        return True

    def accept_file(self):
        with self._lock:
            transfer = self._pending_offer()
            if transfer is None:
                return
            try:
                self.download_dir.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(self.download_dir).free < transfer.size:
                    raise OSError("not enough free disk space")
                transfer.path = create_unique(self.download_dir, transfer.name + ".part")
                transfer.file = open(transfer.path, "wb")
            except OSError as error:
                transfer.discard()
                self._transfer = None
                self._send({"type": "file_decline", "reason": "error"})
                self._file_finished(False, f"Could not save {transfer.name}: {error}")
                return
            transfer.start()
        self._send({"type": "file_accept"})

    def decline_file(self):
        with self._lock:
            if self._pending_offer() is None:
                return
            self._transfer = None
        self._send({"type": "file_decline", "reason": "declined"})

    def close(self, reason="Disconnected"):
        """End the connection. Safe to call more than once, from any thread."""
        with self._lock:
            if self._closed.is_set():
                return
            self._closed.set()
            self.state = "closed"
            sock = self._sock
        self._outbox.put(_WAKE)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()
        self._emit("closed", reason=reason)

    def wait(self, timeout=None):
        """Wait until the reader has finished cleaning up."""
        self._reader.join(timeout)

    # ----- reader thread -----

    def _start_reader(self, target, *args):
        self._reader = threading.Thread(target=target, args=args, daemon=True)
        self._reader.start()

    def _run_outgoing(self, host, port):
        try:
            sock = socket.create_connection((host, port), CONNECT_TIMEOUT)
        except (OSError, UnicodeError) as error:
            self.close(f"Could not connect to {host}: {error}")
            return
        if self._attach(sock):
            with self._lock:
                if self._closed.is_set():
                    return
                self.state = "waiting"
            self._send({"type": "hello", "v": PROTOCOL_VERSION, "name": self.my_name})
            self._read_loop()

    def _run_incoming(self, sock):
        if self._attach(sock):
            self._read_loop()

    def _attach(self, sock):
        """Start using a connected socket. Returns False if that is not possible."""
        with self._lock:
            if self._closed.is_set():
                sock.close()
                return False
            self._sock = sock
        try:
            sock.settimeout(IDLE_TIMEOUT)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # no delay for chat
        except OSError:
            self.close("Connection lost")
            return False
        threading.Thread(target=self._write_loop, daemon=True).start()
        return True

    def _read_loop(self):
        reason = "Connection lost"
        try:
            while not self._closed.is_set():
                frame_type, payload = read_frame(self._sock)
                if frame_type == FRAME_FILE_DATA:
                    self._on_file_data(payload)
                else:
                    self._on_message(payload)
        except ProtocolError as error:
            reason = f"Closed the connection because of invalid data ({error})"
        except socket.timeout:
            reason = f"Connection lost: no response for {IDLE_TIMEOUT} seconds"
        except ConnectionError:
            reason = f"{self.peer_name} disconnected"
        except OSError as error:
            reason = f"Connection lost: {error}"
        finally:
            self.close(reason)
            self._discard_download()

    def _on_message(self, message):
        kind = message["type"]
        if kind == "ping":
            return
        # Each message is only allowed in the right state. In particular, nothing
        # but "hello" is accepted from a computer we have not approved.
        handlers = {
            ("new", "hello"): self._on_hello,
            ("waiting", "accept"): self._on_accept,
            ("waiting", "decline"): self._on_decline,
            ("connected", "chat"): self._on_chat,
            ("connected", "file_offer"): self._on_file_offer,
            ("connected", "file_accept"): self._on_file_accept,
            ("connected", "file_decline"): self._on_file_decline,
            ("connected", "file_end"): self._on_file_end,
            ("connected", "file_result"): self._on_file_result,
            ("connected", "file_abort"): self._on_file_abort,
        }
        handler = handlers.get((self.state, kind))
        if handler is None:
            raise ProtocolError("unexpected message")
        handler(message)

    def _on_hello(self, message):
        self.peer_name = clean_text(message.get("name"), MAX_NAME_LENGTH) or self.peer_ip
        with self._lock:
            self.state = "pending"
        if message.get("v") != PROTOCOL_VERSION:
            self.decline("version")
        else:
            self._emit("request")

    def _on_accept(self, message):
        self.peer_name = clean_text(message.get("name"), MAX_NAME_LENGTH) or self.peer_ip
        with self._lock:
            if self._closed.is_set():
                return
            self.state = "connected"
        self._emit("connected")

    def _on_decline(self, message):
        reason = message.get("reason")
        if reason == "busy":
            self.close("That computer is busy with another connection")
        elif reason == "version":
            self.close("That computer runs a different version of the app")
        else:
            self.close("Your request was declined")

    def _on_chat(self, message):
        text = clean_text(message.get("text"), MAX_CHAT_LENGTH)
        if text:
            self._emit("chat", text=text)

    def _on_file_offer(self, message):
        name = message.get("name")
        size = message.get("size")
        if not isinstance(name, str) or type(size) is not int or not 0 <= size < 2**63:
            raise ProtocolError("bad file offer")
        with self._lock:
            if self._transfer is not None:  # one file at a time
                self._send({"type": "file_decline", "reason": "busy"})
                return
            self._transfer = Transfer("receive", safe_filename(name), size)
        self._emit("offer", name=self._transfer.name, size=size)

    def _on_file_accept(self, message):
        self._expect("send", "offered").start()
        self._send(_WAKE)

    def _on_file_decline(self, message):
        transfer = self._expect("send", "offered")
        self._transfer = None
        reason = message.get("reason")
        if reason == "busy":
            text = f"{self.peer_name} is busy with another file. Try again."
        elif reason == "error":
            text = f"{self.peer_name} could not save {transfer.name}"
        else:
            text = f"{self.peer_name} declined {transfer.name}"
        self._file_finished(False, text)

    def _on_file_data(self, data):
        transfer = self._expect("receive", "active")
        if transfer.done + len(data) > transfer.size:
            raise ProtocolError("more file data than announced")
        if transfer.error is None:
            try:
                transfer.file.write(data)
            except OSError as error:
                transfer.error = str(error)  # keep reading, report at the end
        transfer.digest.update(data)
        transfer.done += len(data)
        self._report_progress(transfer)

    def _on_file_end(self, message):
        transfer = self._expect("receive", "active")
        problem = transfer.error
        if problem is None:
            complete = transfer.done == transfer.size
            if not complete or message.get("sha256") != transfer.digest.hexdigest():
                problem = "the file arrived damaged"
        if problem is None:
            try:
                final = transfer.save()
            except OSError as error:
                problem = str(error)
        if problem is not None:
            transfer.discard()
        self._transfer = None
        self._send({"type": "file_result", "ok": problem is None})
        if problem is None:
            self._file_finished(True, f"Received {final.name}. Saved to {final}")
        else:
            self._file_finished(False, f"Could not receive {transfer.name}: {problem}")

    def _on_file_result(self, message):
        transfer = self._expect("send", "finishing")
        self._transfer = None
        if message.get("ok") is True:
            self._file_finished(True, f"{self.peer_name} received {transfer.name}")
        else:
            self._file_finished(False, f"{self.peer_name} could not save {transfer.name}")

    def _on_file_abort(self, message):
        transfer = self._expect("receive", "active")
        transfer.discard()
        self._transfer = None
        self._file_finished(False, f"{self.peer_name} could not finish sending {transfer.name}")

    def _expect(self, direction, state):
        transfer = self._transfer
        if transfer is None or transfer.direction != direction or transfer.state != state:
            raise ProtocolError("unexpected file message")
        return transfer

    def _discard_download(self):
        with self._lock:
            transfer = self._transfer
            if transfer is not None and transfer.direction == "receive":
                transfer.discard()
                self._transfer = None

    # ----- writer thread -----

    def _write_loop(self):
        try:
            while not self._closed.is_set():
                transfer = self._transfer
                sending = (
                    transfer is not None
                    and transfer.direction == "send"
                    and transfer.state == "active"
                )
                try:
                    # While sending a file, only pause for messages already waiting.
                    # This lets chat keep working during a large transfer.
                    if sending:
                        item = self._outbox.get_nowait()
                    else:
                        item = self._outbox.get(timeout=PING_SECONDS)
                except queue.Empty:
                    if sending:
                        self._send_next_chunk(transfer)
                        continue
                    item = {"type": "ping"}

                if item is _FINISH:
                    self._sock.shutdown(socket.SHUT_WR)
                    self._closed.wait(2)  # give the other side time to read and hang up
                    break
                if item is not _WAKE:
                    self._sock.sendall(encode_message(item))
        except OSError:
            pass
        finally:
            transfer = self._transfer
            if transfer is not None and transfer.direction == "send":
                transfer.close()
            self._closed.wait(1)  # let the reader report a more exact reason first
            self.close("Connection lost")

    def _send_next_chunk(self, transfer):
        try:
            if transfer.file is None:
                transfer.file = open(transfer.path, "rb")
            data = transfer.file.read(min(CHUNK_SIZE, transfer.size - transfer.done))
            if not data and transfer.done < transfer.size:
                raise OSError("the file got smaller while it was being sent")
        except OSError as error:
            transfer.close()
            self._transfer = None
            self._sock.sendall(encode_message({"type": "file_abort"}))
            self._file_finished(False, f"Could not send {transfer.name}: {error}")
            return

        if data:
            self._sock.sendall(encode_file_data(data))
            transfer.digest.update(data)
            transfer.done += len(data)
            self._report_progress(transfer)
        if transfer.done == transfer.size:
            transfer.close()
            transfer.state = "finishing"
            end = {"type": "file_end", "sha256": transfer.digest.hexdigest()}
            self._sock.sendall(encode_message(end))

    # ----- shared helpers -----

    def _pending_offer(self):
        """The incoming file offer waiting for an answer, or None."""
        transfer = self._transfer
        if self.state != "connected" or transfer is None:
            return None
        if transfer.direction != "receive" or transfer.state != "offered":
            return None
        return transfer

    def _send(self, message):
        self._outbox.put(message)

    def _emit(self, event, **details):
        self.events.put((event, self, details))

    def _file_finished(self, ok, text):
        self._emit("file_finished", ok=ok, text=text)

    def _report_progress(self, transfer):
        now = time.monotonic()
        if transfer.done == transfer.size or now - transfer.reported >= PROGRESS_SECONDS:
            transfer.reported = now
            self._emit(
                "progress",
                direction=transfer.direction,
                name=transfer.name,
                done=transfer.done,
                total=transfer.size,
                seconds=now - transfer.started,
            )
