# Local Send: Design Document

## 1. Goal

A very simple, fast program that lets two computers on the same local network chat and share files. It combines two project ideas:

1. **A chat application** where a client connects to a server, sends messages and receives replies.
2. **Peer-to-peer file sharing** where users send files directly to each other.

Every copy of Local Send is both: it listens for connections (server) and can start one (client). Data goes straight between the two computers.

### In scope

- Discovery of other computers on the same network, plus connecting by IP address
- One-to-one text chat
- Sending one file at a time, with approval, progress and an integrity check
- Windows and Fedora Linux

### Out of scope (version 1)

Encryption, group chat, saved history, folders or multiple files at once, resuming transfers, and use over the internet.

## 2. Key decisions

| Topic | Choice | Why | Trade-off / alternative not chosen |
|---|---|---|---|
| Language | Python, standard library only | Short code, same program on both systems, nothing extra to install through pip | Compiled languages are faster, but on a home network the network is usually the limit |
| Window | Tkinter | Part of Python; small | Plain look. Fedora needs one system package. PySide6 would be a large install |
| Roles | Every copy is client and server | Nothing separate to start or configure | A central server would add a third program and a single point of failure |
| Discovery | UDP broadcast | A few dozen lines, stays on the local network | mDNS needs a third-party library; scanning every address is slow and noisy |
| Transport | TCP | Delivery and ordering are handled by the operating system | UDP would need our own retransmission |
| Connections | One TCP connection for chat and files | One port, one thing to secure and close; chat continues during transfers | A second connection per file could use zero-copy sending, but needs more code to match connections |
| Messages | Length-prefixed frames with JSON | Easy to read and debug; file bytes stay raw | A binary format would save a few bytes that do not matter here |
| Concurrency | Threads and a queue | Fits Tkinter's single-threaded window | `asyncio` would have to be combined with Tkinter's own event loop |
| Integrity | SHA-256 computed while streaming | Catches damaged or changed data without reading the file twice | Uses some processor time |
| Security | Approve each connection and file | Simple and visible to the user | No encryption or identity check (see section 8) |
| Ports | Fixed (UDP 45454, TCP 45455) | Connecting by IP needs only the address; firewall rules are predictable | If the TCP port is busy, another is chosen and must be typed when connecting by IP |

## 3. Architecture

```mermaid
flowchart LR
    subgraph A["Computer A"]
        GUI["gui.py<br>window"]
        SES["session.py<br>chat and files"]
        DIS["discovery.py<br>peer list"]
        GUI -->|calls| SES
        SES -->|events queue| GUI
        GUI -->|reads peers| DIS
    end
    subgraph B["Computer B"]
        APP["Same program"]
    end
    DIS <-->|"UDP 45454: hello / reply"| APP
    SES <-->|"TCP 45455: chat and files"| APP
```

| Module | Responsibility |
|---|---|
| `gui.py` | Window, user actions, one current session |
| `session.py` | `Listener` (incoming connections), `Session` (one connection), `Transfer` (one file) |
| `discovery.py` | Announcing this computer and keeping the list of others |
| `protocol.py` | Constants, frame encoding and decoding, input cleaning |
| `files.py` | Safe file names, no-overwrite saving, size formatting |

Only `gui.py` imports Tkinter, so the networking can be tested without a window.

## 4. Threads

| Thread | Job |
|---|---|
| Main | Runs the window and checks the event queue every 50 ms |
| Listener | Accepts incoming TCP connections |
| Discovery listen | Receives discovery packets and replies |
| Discovery announce | Broadcasts every 2 seconds |
| Session reader (per connection) | Receives frames and writes incoming files |
| Session writer (per connection) | The only sender: messages, pings and outgoing file chunks |

Background threads never touch the window. They put `(event, session, details)` on a queue. The window ignores events from sessions it is no longer using.

The writer sends any waiting message before the next file chunk, which is why chat keeps working during a large transfer.

## 5. Discovery

Every 2 seconds each copy broadcasts a UDP packet to `255.255.255.255:45454`, on the default network adapter and again from each local address it can find (useful on computers with VPN or virtual adapters).

```json
{"app": "local-send", "v": 1, "kind": "hello", "id": "random-per-run", "name": "My-PC", "port": 45455}
```

- A receiver adds the sender to its list, using the packet's source address as the IP.
- It answers a `hello` with the same packet marked `reply`, sent directly to the sender. If broadcast works in only one direction, both sides still find each other.
- A computer's own packets are ignored by comparing `id`.
- Entries not heard from for 7 seconds are removed.

## 6. Connection protocol

### Frame format

```
+--------+------------------+------------------+
| type   | length           | payload          |
| 1 byte | 4 bytes, big-end.| `length` bytes   |
+--------+------------------+------------------+
```

Type 1 is a JSON message and type 2 is file data. Each payload is at most 64 KB. Larger or unknown frames close the connection before the payload is read.

### Messages

| `type` | Sent by | Fields | Meaning |
|---|---|---|---|
| `hello` | Requester | `v`, `name` | First message: asks to chat |
| `accept` | Receiver | `name` | Request approved |
| `decline` | Receiver | `reason`: `declined`, `busy`, `version` | Request refused |
| `chat` | Either | `text` (up to 4000 characters) | A chat message |
| `file_offer` | File sender | `name`, `size` | Asks to send a file |
| `file_accept` | File receiver | | Start sending |
| `file_decline` | File receiver | `reason`: `declined`, `busy`, `error` | Do not send |
| `file_end` | File sender | `sha256` | All data has been sent |
| `file_result` | File receiver | `ok` | Whether the file was saved and verified |
| `file_abort` | File sender | | The source file could not be read |
| `ping` | Either | | Keeps a quiet connection alive |

### Sequence

```mermaid
sequenceDiagram
    participant A as Computer A
    participant B as Computer B
    A->>B: TCP connect
    A->>B: hello
    Note over B: User clicks Accept
    B->>A: accept
    A->>B: chat
    B->>A: chat
    A->>B: file_offer (name, size)
    Note over B: User clicks Accept
    B->>A: file_accept
    loop 64 KB at a time
        A->>B: file data
    end
    A->>B: file_end (sha256)
    Note over B: Verify, then rename the .part file
    B->>A: file_result (ok)
    A--xB: Either side closes the connection
```

### Session states

```
outgoing:  connecting -> waiting -> connected -> closed
incoming:  new -> pending -> connected -> closed
                       \--> declining -> closed
```

Each message type is allowed only in specific states. Anything else closes the connection, so a computer you have not accepted cannot send chat or files.

### Timeouts

| Setting | Value |
|---|---|
| Connecting | 5 seconds |
| Ping when idle | every 3 seconds |
| Connection considered lost | 15 seconds with nothing received |

Pings run while a request waits for an answer, so the person can take their time.

## 7. File transfer

1. The sender offers the name and size.
2. On Accept, the receiver checks free disk space and creates `name.part` in `Downloads/Local Send`.
3. Data arrives in 64 KB frames. Both sides update a SHA-256 hash.
4. After `file_end`, the receiver compares size and hash.
5. If they match, the `.part` file is renamed. A taken name becomes `name (1).ext`.

| Situation | Result |
|---|---|
| Receiver declines | Nothing is created |
| Both offer a file at the same moment | Both offers are refused as busy; try again |
| Source file deleted or shrunk | Sender sends `file_abort`; the connection stays open |
| Receiver cannot write (for example, disk fills) | Data is discarded and `file_result` reports failure |
| Either side disconnects | The `.part` file is deleted |
| Program or computer stops suddenly | A `.part` file may remain; it is safe to delete |

## 8. Security

| Protected against | How |
|---|---|
| Unwanted connections or files | User approval, enforced by session states |
| Writing outside the download folder | Folder parts and unsafe characters are removed from names |
| Replacing existing files | Files are created exclusively; names are numbered |
| Memory exhaustion from huge frames | Sizes are checked before reading |
| More data than announced | Connection closed, partial file deleted |
| Control characters in names and messages | Removed |

**Not protected against:** eavesdropping, someone using another person's name, an attacker altering traffic (the hash detects accidents, not attackers), or deliberate flooding. Use Local Send only on a trusted network.

## 9. Known limitations

- One conversation and one file at a time
- No resuming; an interrupted file starts again
- IPv4 only
- Discovery does not cross routers or separate subnets
- The display name returns to the computer name after a restart
- Files go to `Downloads/Local Send` under the home folder, even if the system's Downloads folder has been moved

## 10. Possible next steps

1. Encryption with a short pairing code to confirm who you are talking to
2. Send several files or a folder
3. Remember the display name
4. Package standalone programs so Python is not required
