"""Download the public OEM preset PDFs into data/public_oem_presets/ and check their SHA-256.

    python scripts/fetch_oem_presets.py            # download what is missing, verify all
    python scripts/fetch_oem_presets.py --update   # also write new checksums to the manifest

The PDFs stay out of git (see .gitignore). bmwgroup.com blocks scripted downloads: save
the BMW PDF by hand under the file name the script prints, then run it again to verify.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from contract_auditor.presets import PRESET_DIR, download, load_manifest  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--update", action="store_true", help="write new checksums to the manifest")
    args = parser.parse_args()

    manifest_path = PRESET_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    by_id = {p["id"]: p for p in manifest["presets"]}
    failed = 0
    for preset in load_manifest():
        target = PRESET_DIR / preset.filename
        if not target.is_file():
            try:
                body = download(preset.url)
                if not body.startswith(b"%PDF-"):
                    raise ValueError("response is not a PDF")
                target.write_bytes(body)
            except Exception as exc:  # one blocked site must not stop the others
                failed += 1
                print(f"MISSING  {preset.id}: {exc}")
                print(f"         save {preset.url}\n         as {target}")
                continue
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        if digest == preset.sha256:
            print(f"OK       {preset.id}")
        elif args.update:
            by_id[preset.id]["sha256"] = digest
            print(f"UPDATED  {preset.id}: {digest}")
        else:
            failed += 1
            print(f"CHANGED  {preset.id}: the publisher's PDF differs from the manifest")
    if args.update:
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
