import sys

from clenova.core.admin import worker_main

if not worker_main(sys.argv[1:]):    # True = we were the short-lived admin helper (see core/admin.py)
    from clenova.cli import app

    app(prog_name="clenova")
