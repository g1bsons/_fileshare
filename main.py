"""Start Local Send.

    Windows:  py main.py
    Linux:    python3 main.py
"""

import sys


def main():
    try:
        import tkinter  # noqa: F401  (only checking that it is installed)
    except ImportError:
        sys.exit(
            "Tkinter is not installed.\n"
            "Fedora:  sudo dnf install python3-tkinter\n"
            "Windows: reinstall Python and include Tcl/Tk."
        )

    from local_send.gui import run

    run()


if __name__ == "__main__":
    main()
