import base64
from pathlib import Path


def _load_embedded_app() -> str:
    source_dir = Path(__file__).resolve().parent / "app_source"
    payload = "".join(
        part.read_text(encoding="utf-8")
        for part in sorted(source_dir.glob("part_*"))
    )
    return base64.b64decode(payload.encode("ascii")).decode("utf-8")


compiled_app = compile(_load_embedded_app(), "app_embedded.py", "exec")
exec(compiled_app, globals())
