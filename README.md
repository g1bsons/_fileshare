# Local Send

Chat and send files between two computers on the same network. There is no server to set up, no account, and no internet connection needed.

Local Send is written in Python using only the standard library, with a Tkinter window.

> This is a personal project. It is not affiliated with, or compatible with, the [LocalSend](https://github.com/localsend/localsend) app.

## Features

- **Automatic discovery:** computers running the app appear in a list.
- **Connect by IP address:** a backup for when discovery is blocked.
- **One-to-one chat:** you approve each connection before anything is exchanged.
- **File sharing:** send a file of any size; the other person accepts or declines it.
- **Progress and checking:** a progress bar with speed, and a SHA-256 check on every file.
- **Safe saving:** existing files are never overwritten, and unfinished downloads are deleted.

## Requirements

- Python 3.9 or newer, with Tkinter, on both computers
- Both computers on the same local network (for example, the same home router)

## Setup

Copy this project folder to both computers.

### Windows

1. Install Python from [python.org](https://www.python.org/downloads/) (the Python install manager).
2. Open a terminal and check that Tkinter works. A small test window should open:

   ```
   py -m tkinter
   ```

3. In the project folder, start the app:

   ```
   py main.py
   ```

4. If Windows Firewall asks, allow Python on **Private** networks.
5. Make sure your network is set to **Private**: Settings > Network & internet > your connection > Network profile type.

### Fedora Linux

1. Install Tkinter:

   ```
   sudo dnf install python3-tkinter
   ```

2. In the project folder, start the app:

   ```
   python3 main.py
   ```

Fedora Workstation's default firewall zone already allows the ports Local Send uses. If your setup is stricter, see [Troubleshooting](#troubleshooting).

## Using it

1. Start the app on both computers. Within a few seconds, each should list the other.
2. Select the other computer and click **Connect** (or double-click it).
3. On the other computer, click **Accept**.
4. Type a message and press **Enter**.
5. To share a file, click **Send file...** and choose it. The other person clicks **Accept**.
6. Click **Disconnect** when you are done. Disconnecting also cancels a file in progress.

Received files are saved in `Downloads/Local Send` inside your home folder. The first line in the app shows the exact location.

**If the other computer is not listed**, type its address under *Or connect by IP address* and click **Go**. Each window shows its own address at the top right. If its port is not `45455`, type both, such as `192.168.1.20:50123`.

**To try it on one computer**, start the app twice. The second copy uses a different port. If the two copies do not list each other, connect to `127.0.0.1:PORT`, using the port shown in the other window.

## Troubleshooting

| Problem | What to try |
|---|---|
| The other computer is not listed | Check that both use the same router and neither is on a guest network. Turn off any VPN. Then try connecting by IP address. |
| Connecting by IP also fails | Check the address and port, and the firewall steps below. Make sure the router's "AP isolation" or "client isolation" setting is off. |
| Windows firewall prompt was dismissed | Windows Security > Firewall & network protection > Allow an app through firewall. Allow Python on Private networks. |
| Fedora firewall is blocking | Run the commands below. |
| `Tkinter is not installed` | Fedora: `sudo dnf install python3-tkinter`. Windows: reinstall Python with Tcl/Tk included. |
| "Connection lost: no response" | The other computer went to sleep or lost the network. Connect again. |
| "That computer is busy" | It is already connected to someone, or you both clicked Connect at once. Try again. |

Fedora firewall commands:

```
sudo firewall-cmd --permanent --add-port=45454/udp --add-port=45455/tcp
sudo firewall-cmd --reload
```

## Security

Local Send is meant for a **network you trust**, such as your home network.

- No messages or files get through until you accept a connection, and every file needs its own approval.
- While the app is open, your display name and address are visible to others on the network.
- Traffic is **not encrypted**. Someone able to watch your network could read messages and files.
- Names are **not verified**. Check the IP address in the request if you are unsure who is asking.
- Treat received files like any download: open them only if you trust the sender.

## Running the tests

From the project folder:

```
python3 -m unittest          # Fedora
py -m unittest               # Windows
```

## Project layout

```
main.py                 starts the app
local_send/
    gui.py              the window
    session.py          connections, chat and file transfer
    discovery.py        finding other computers
    protocol.py         settings and message format
    files.py            safe file saving
tests/                  automated tests
docs/DESIGN.md          how it works and why
docs/TEST_PLAN.md       automated and manual tests
```
