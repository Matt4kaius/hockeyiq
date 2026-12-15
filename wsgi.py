"""Production entry point for the application server."""
from pathlib import Path
from urllib.parse import urlsplit
import os

from server import DB, ORIGIN, application, accounts

url = urlsplit(ORIGIN)
if url.scheme != 'https' or not url.hostname or url.path or url.query or url.fragment or url.username:
    raise RuntimeError('Set HOCKEYIQ_ORIGIN to the public HTTPS origin.')
if 'HOCKEYIQ_DB' not in os.environ or not Path(DB).is_absolute():
    raise RuntimeError('Set HOCKEYIQ_DB to an absolute file on persistent storage.')
accounts.setup(DB)
