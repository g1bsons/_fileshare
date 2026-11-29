"""Find other copies of Local Send on the same network using UDP broadcast.

Every 2 seconds each copy broadcasts a small "hello" packet. A copy that hears
it adds the sender to its list and answers with a "reply" sent straight back,
so two computers can still find each other if broadcast only works one way.
"""

import json
import socket
import threading
import time
import uuid
from dataclasses import dataclass

from .protocol import APP_ID, DISCOVERY_PORT, MAX_NAME_LENGTH, PROTOCOL_VERSION, clean_text

ANNOUNCE_SECONDS = 2
EXPIRE_SECONDS = 7  # forget a computer after this long without hearing from it
BROADCAST = "255.255.255.255"


@dataclass
class Peer:
    id: str
    name: str
    ip: str
    port: int
    last_seen: float


def primary_address():
    """The IP address this computer uses on the network, or None. Sends no data."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))  # only asks the system which route it would use
            return sock.getsockname()[0]
    except OSError:
        return None


def local_addresses():
    """Every IP address we can find for this computer, excluding loopback."""
    try:
        addresses = set(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        addresses = set()
    primary = primary_address()
    if primary:
        addresses.add(primary)
    return [ip for ip in addresses if not ip.startswith("127.")]


class Discovery:
    def __init__(self, name, chat_port, port=DISCOVERY_PORT):
        self.name = name  # may be changed while running
        self.chat_port = chat_port
        self.port = port
        self.id = uuid.uuid4().hex  # tells our own packets apart from other computers'
        self._peers = {}
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._sock = None
        self._threads = []

    def start(self):
        """Start announcing and listening. Raises OSError if the port is unavailable."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("", self.port))
        except OSError:
            sock.close()
            raise
        sock.settimeout(0.5)
        self._sock = sock
        self.port = sock.getsockname()[1]
        for target in (self._listen, self._announce):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self):
        self._stopped.set()
        for thread in self._threads:
            thread.join(1)
        if self._sock is not None:
            self._sock.close()

    def peers(self):
        """The computers heard from recently, sorted by name."""
        oldest = time.monotonic() - EXPIRE_SECONDS
        with self._lock:
            self._peers = {key: p for key, p in self._peers.items() if p.last_seen >= oldest}
            return sorted(self._peers.values(), key=lambda p: (p.name.lower(), p.ip, p.id))

    def handle_packet(self, data, ip):
        """Record the sender of a packet. Returns True if we should reply."""
        try:
            info = json.loads(data)
        except (ValueError, RecursionError):
            return False
        if not isinstance(info, dict):
            return False
        if info.get("app") != APP_ID or info.get("v") != PROTOCOL_VERSION:
            return False
        peer_id = info.get("id")
        port = info.get("port")
        if not isinstance(peer_id, str) or peer_id == self.id:
            return False
        if type(port) is not int or not 0 < port < 65536:
            return False

        name = clean_text(info.get("name"), MAX_NAME_LENGTH) or ip
        with self._lock:
            self._peers[peer_id] = Peer(peer_id, name, ip, port, time.monotonic())
        return info.get("kind") == "hello"

    def _packet(self, kind):
        info = {
            "app": APP_ID,
            "v": PROTOCOL_VERSION,
            "kind": kind,
            "id": self.id,
            "name": self.name,
            "port": self.chat_port,
        }
        return json.dumps(info).encode("utf-8")

    def _listen(self):
        while not self._stopped.is_set():
            try:
                data, address = self._sock.recvfrom(2048)
                if self.handle_packet(data, address[0]):
                    self._sock.sendto(self._packet("reply"), (address[0], self.port))
            except socket.timeout:
                continue
            except OSError:
                # Windows reports an error here if a reply reached a closed app.
                self._stopped.wait(0.1)

    def _announce(self):
        while not self._stopped.is_set():
            packet = self._packet("hello")
            # Send on the default network adapter...
            try:
                self._sock.sendto(packet, (BROADCAST, self.port))
            except OSError:
                pass
            # ...and on each adapter by itself, for computers that have several.
            for ip in local_addresses():
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                        sock.bind((ip, 0))
                        sock.sendto(packet, (BROADCAST, self.port))
                except OSError:
                    pass
            self._stopped.wait(ANNOUNCE_SECONDS)
