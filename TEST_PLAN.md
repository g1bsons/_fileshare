# Local Send: Test Plan

## 1. Purpose

Show that discovery, chat and file sharing work, that files arrive unchanged, and that bad input and lost connections are handled safely.

## 2. Automated tests

Run from the project folder:

```
python3 -m unittest -v       # Fedora
py -m unittest -v            # Windows
```

The tests make their connections over this computer's loopback address, so no second computer is needed. One discovery test also broadcasts on the network while it runs.

| Test group | Tests | What it covers |
|---|---:|---|
| `test_protocol.FrameTests` | 9 | Message format; oversized, unknown, broken and cut-off frames |
| `test_protocol.TextTests` | 3 | Text cleaning and IP address entry |
| `test_protocol.FileNameTests` | 4 | Unsafe names, long names, no overwriting, size text |
| `test_discovery.PacketTests` | 6 | Adding, ignoring and expiring computers |
| `test_discovery.SocketTests` | 1 | Receiving a real UDP packet |
| `test_session.ConnectionTests` | 11 | Accept, decline, busy, cancel, chat, disconnect, pings |
| `test_session.FileTests` | 13 | Integrity, both directions, decline, one at a time, chat during transfer, disconnects, disk and source errors |
| `test_session.HostilePeerTests` | 10 | Messages before approval, path tricks, wrong hash, extra data, oversized frames, version, silence |
| **Total** | **57** | |

## 3. Results so far

Run on 28 November 2026 in a Linux (Ubuntu 24.04) virtual environment.

| Check | Result |
|---|---|
| Automated tests on Python 3.9, 3.11, 3.12, 3.13 and 3.14 | 57 of 57 passed on each |
| Three app windows on a simulated network (Python 3.9, 3.12, 3.14), driven by a temporary script that is not part of this project | Passed: discovery, accept, chat with emoji, busy refusal, 120 MB file with matching SHA-256, chat during transfer, decline, disconnect, connect by IP, partial-file cleanup, list expiry |
| Two copies' networking on one computer | Both discovered each other; the second chose another port |
| Speed over loopback, 1 GiB file | About 400 to 500 MiB per second |
| Chat delay over loopback | Median under 1 ms |

Loopback figures show the program's own limit, not the speed of a real network.

**Not yet tested:** Windows, Fedora, a real home router or Wi-Fi, firewall prompts, and the file chooser dialog. Section 4 covers these.

## 4. Manual tests on your two computers

**Setup:** one Windows computer (W) and one Fedora computer (F) on the same home router, both with the app installed as described in the README. Fill in the Result column with Pass or Fail and a note.

To compare files, run this on each computer and check that the values match (letter case does not matter):

```
Get-FileHash "C:\path\to\file"      # Windows PowerShell
sha256sum "/path/to/file"           # Fedora
```

| ID | Steps | Expected | Result |
|---|---|---|---|
| M01 | Run the automated tests on W and on F | All pass | |
| M02 | Start the app on W and F | Window opens and shows an address and port 45455; allow the firewall prompt on W | |
| M03 | Wait 10 seconds | Each computer lists the other | |
| M04 | Change the name on W | F shows the new name within a few seconds | |
| M05 | Close the app on F, wait 10 seconds, reopen | F leaves W's list, then returns | |
| M06 | W connects to F; F clicks Decline | W says the request was declined | |
| M07 | W connects to F; F clicks Accept | Both show Connected | |
| M08 | Disconnect, then F connects to W and W accepts | Both show Connected | |
| M09 | Send messages both ways, including accented letters and an emoji | Text appears on both; neither app closes | |
| M10 | Click Send file on W, then cancel the file chooser | Nothing happens | |
| M11 | W sends a small file; F accepts | Progress completes; file is in `Downloads/Local Send`; hashes match | |
| M12 | F sends a file of at least 1 GB; W accepts. Note the speed | Hashes match | |
| M13 | Send a file and decline it | Sender is told; nothing is saved | |
| M14 | Send the same file twice | Second copy is named `name (1).ext`; first is unchanged | |
| M15 | On F, create a file named `notes: v2?.txt` and send it to W | Saved on W as `notes_ v2_.txt` | |
| M16 | Send messages while a large file transfers | Messages arrive before the file finishes | |
| M17 | Click Disconnect during a large transfer | Both stop; no `.part` file remains | |
| M18 | Close the sending app during a large transfer | Receiver reports it; no `.part` file remains | |
| M19 | While connected and idle, turn off Wi-Fi or unplug the cable on one computer | Other side reports a lost connection within about 20 seconds | |
| M20 | Disconnect. Connect by typing the other computer's IP address, in each direction | Request arrives and connects | |
| M21 | While W and F are connected, start a second copy on one computer and connect to the other computer | The second copy is told that computer is busy | |
| M22 | Click Connect on both computers at almost the same moment | Either one request appears to accept, or both report busy; trying again works | |

## 5. Done when

All automated tests pass on both computers and M02 to M20 pass. Any failure is recorded with the steps, the message shown in the app and any error printed in the terminal.
