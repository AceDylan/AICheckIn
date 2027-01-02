"""Run on the Hermes host, every few minutes.

The city stands in HaloWebUI (星港建设, on this machine): it gets the rollup as orbit_city.json in its
data directory. The Hub draws a preview: it gets the rollup and what the player put up (`yard`), sent
via the fleet controller. Only allowlisted codes and integers in both.
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from city_summary import collect, rollup, waiting
from hub_city import yard


def write(path, text):
    """Replace *path* in one step: a run cut short must not leave half a ledger."""
    handle, name = tempfile.mkstemp(dir=Path(path).parent, prefix=".hub-city-")
    with os.fdopen(handle, "w") as out:
        out.write(text)
    os.replace(name, path)


def halo(folder, rows):
    """Give HaloWebUI the rollup, take what the player put up. None: no HaloWebUI, or nobody played."""
    if not folder.is_dir():
        return None
    path, text = folder / "orbit_city.json", json.dumps(rows, sort_keys=True)
    if not path.exists() or path.read_text() != text:
        write(path, text)
    try:
        return yard(json.loads((folder / "orbit_state.json").read_text()))
    except FileNotFoundError:
        return None


def main(source, controller, target, receipt, ledger, halo_data):
    items = json.loads(Path(source).read_text())["items"]
    book = Path(ledger)
    # A damaged ledger stops the run (the page keeps its last snapshot): starting over from
    # the source would shrink the city to the last 14 days.
    old = json.loads(book.read_text()) if book.exists() else {}
    new = collect(old, items)
    if new != old:
        write(book, json.dumps(new, sort_keys=True))
    rows = rollup(new, pending=waiting(items))
    put_up = halo(Path(halo_data), rows)
    data = json.dumps({**rows, "yard": put_up} if put_up else rows, sort_keys=True)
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
