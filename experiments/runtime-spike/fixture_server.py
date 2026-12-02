"""Isolated SeedReflections fixture for the runtime connection proof."""
import os
import sys
import tempfile
import threading
from http.server import HTTPServer
from pathlib import Path

root = Path(__file__).resolve().parent
repo = root.parents[1]
sys.path.insert(0, str(repo))

with tempfile.TemporaryDirectory() as data_dir:
    os.environ["SEED_REFLECTIONS_DATA_DIR"] = data_dir
    import archive_store
    import server

    server.DATA_FILE = str(Path(data_dir) / "seeds.json")
    server.CONFIG_FILE = str(Path(data_dir) / "config.json")

    archive_store.initialize()
    archive_store.import_text(
        "We decided to rehearse a restore before launch. The checklist should show "
        "how to recover the archive and who confirms the result.",
        title="Hosting and backups",
    )
    httpd = HTTPServer(("127.0.0.1", 0), server.SeedReflectionAPIHandler)
    print(httpd.server_port, flush=True)
    worker = threading.Thread(target=httpd.serve_forever)
    worker.start()
    try:
        sys.stdin.read()
    finally:
        httpd.shutdown()
        worker.join()
        httpd.server_close()
