"""Run on the Hermes host. Send only the allowlisted numeric rollup via the fleet controller."""
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from city_summary import collect, rollup, waiting


def write(path, text):
    """Replace *path* in one step: a run cut short must not leave half a ledger."""
    handle, name = tempfile.mkstemp(dir=Path(path).parent, prefix=".hub-city-")
    with os.fdopen(handle, "w") as out:
        out.write(text)
    os.replace(name, path)


def main(source, controller, target, receipt, ledger):
    items = json.loads(Path(source).read_text())["items"]
    book = Path(ledger)
    # A damaged ledger stops the run (the page keeps its last snapshot): starting over from
    # the source would shrink the city to the last 14 days.
    old = json.loads(book.read_text()) if book.exists() else {}
    new = collect(old, items)
    if new != old:
        write(book, json.dumps(new, sort_keys=True))
    data = json.dumps(rollup(new, pending=waiting(items)), sort_keys=True)
    saved = Path(receipt)
    if saved.exists() and saved.read_text() == data:
        return
    payload = base64.b64encode(data.encode()).decode()
    # The volume belongs to the service user. Write and rename on the same filesystem.
    command = (
        "docker exec -u 1000 aicheckin python -c '"
        'import base64, os, tempfile; '
        'f=tempfile.NamedTemporaryFile(dir="/app/data",delete=False); '
        f'f.write(base64.b64decode("{payload}")); f.close(); '
        'os.replace(f.name,"/app/data/city.json")' + "'"
    )
    subprocess.run([sys.executable, controller, "run", target, command],
                   check=True, stdout=subprocess.DEVNULL, timeout=75)
    write(saved, data)


if __name__ == "__main__":
    main(*sys.argv[1:])
