"""Entry point for clenova.exe (terminal: commands + `clenova ui`)."""
import sys

from clenova.core.admin import worker_main

if __name__ == "__main__":
    if not worker_main(sys.argv[1:]):    # True = we were the short-lived admin helper
        from clenova.cli import app
        if sys.stdout and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")  # emoji/box characters in old consoles
        app(prog_name="clenova")
