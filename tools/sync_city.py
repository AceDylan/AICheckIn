"""Run on the Hermes host. Send only the allowlisted numeric rollup via the fleet controller."""
import base64
import json
import subprocess
import sys
from pathlib import Path

from city_summary import summarize


def main(source, controller, target, receipt):
    data = json.dumps(summarize(json.loads(Path(source).read_text())["items"]), sort_keys=True)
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
    saved.write_text(data)


if __name__ == "__main__":
    main(*sys.argv[1:])
