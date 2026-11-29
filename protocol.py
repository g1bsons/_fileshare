"""Settings and the wire format shared by the rest of Local Send.

Everything sent over a TCP connection is a "frame":

    1 byte   frame type (1 = JSON message, 2 = file data)
    4 bytes  payload length, big-endian
    N bytes  payload
"""

import json
import struct
import unicodedata

APP_NAME = "Local Send"
APP_ID = "local-send"  # marks our discovery packets
PROTOCOL_VERSION = 1

DISCOVERY_PORT = 45454  # UDP
CHAT_PORT = 45455  # TCP

FRAME_MESSAGE = 1
FRAME_FILE_DATA = 2
HEADER = struct.Struct("!BI")

CHUNK_SIZE = 64 * 1024
MAX_MESSAGE_SIZE = 64 * 1024
MAX_CHAT_LENGTH = 4000
MAX_NAME_LENGTH = 40


class ProtocolError(Exception):
    """The other computer sent something that breaks the protocol."""


def encode_message(message):
    payload = json.dumps(message).encode("utf-8")
    return HEADER.pack(FRAME_MESSAGE, len(payload)) + payload


def encode_file_data(data):
    return HEADER.pack(FRAME_FILE_DATA, len(data)) + data


def read_exactly(sock, count):
    """Read exactly `count` bytes. TCP may deliver them in several pieces."""
    buffer = bytearray(count)
    view = memoryview(buffer)
    received = 0
    while received < count:
        size = sock.recv_into(view[received:])
        if size == 0:
            raise ConnectionError("the connection was closed")
        received += size
    return buffer


def read_frame(sock):
    """Return (frame_type, payload). Message payloads are returned as a dict."""
    frame_type, length = HEADER.unpack(read_exactly(sock, HEADER.size))

    # Check the size before reading, so a bad peer cannot make us use lots of memory.
    if frame_type == FRAME_MESSAGE:
        limit = MAX_MESSAGE_SIZE
    elif frame_type == FRAME_FILE_DATA:
        limit = CHUNK_SIZE
    else:
        raise ProtocolError("unknown frame type")
    if length > limit:
        raise ProtocolError("frame is too large")

    payload = read_exactly(sock, length)
    if frame_type == FRAME_FILE_DATA:
        return frame_type, payload

    try:
        message = json.loads(payload)
    except (ValueError, RecursionError):
        raise ProtocolError("message is not valid JSON") from None
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise ProtocolError("message has no type")
    return frame_type, message


def clean_text(value, limit):
    """Make text from the network safe to show: no control characters, limited length."""
    if not isinstance(value, str):
        return ""
    kept = [c for c in value if unicodedata.category(c) not in ("Cc", "Cs")]
    return "".join(kept)[:limit]


def parse_address(text, default_port=CHAT_PORT):
    """Turn '192.168.1.20' or '192.168.1.20:45455' into (host, port)."""
    host, colon, port_text = text.strip().partition(":")
    port = default_port
    if colon:
        port = int(port_text)  # raises ValueError if it is not a number
    if not host or "/" in host or any(c.isspace() for c in host):
        raise ValueError("not a valid address")
    if not 0 < port < 65536:
        raise ValueError("not a valid port")
    return host, port
