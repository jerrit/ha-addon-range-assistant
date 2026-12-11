"""One lock around database and photo-file changes.

A restore replaces the database file. Reads and writes wait so they cannot
observe a half-swapped backup.
"""

import threading

data_lock = threading.RLock()
