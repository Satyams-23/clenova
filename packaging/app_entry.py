"""Entry point for ClenovaApp.exe (desktop window)."""
import sys

from clenova.core.admin import worker_main

if __name__ == "__main__":
    if not worker_main(sys.argv[1:]):    # True = we were the short-lived admin helper
        from clenova.desktop.app import main
        main()
