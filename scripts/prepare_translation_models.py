"""Download and verify the two pinned, redistributable offline models."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def prepare(cache=None):
    cache = Path(cache or ROOT / "build/translation-models")
    cache.mkdir(parents=True, exist_ok=True)
    output = cache / "models"
    output.mkdir(exist_ok=True)
    manifest = json.loads((ROOT / "packaging/translation-models.json").read_text())
    for name, info in manifest.items():
        archive = cache / (name + ".argosmodel")
        def digest():
            with archive.open("rb") as source:
                return hashlib.file_digest(source, "sha256").hexdigest()
        if not archive.exists() or digest() != info["sha256"]:
            temporary = archive.with_suffix(".part")
            subprocess.run(["curl", "--fail", "--location", "--retry", "2", "--max-time", "300",
                            "--output", str(temporary), info["url"]], check=True)
            temporary.replace(archive)
        if digest() != info["sha256"]:
            raise RuntimeError(f"Model checksum mismatch: {name}")
        destination = output / name
        destination.mkdir(exist_ok=True)
        with zipfile.ZipFile(archive) as source:
            for entry in source.infolist():
                parts = PurePosixPath(entry.filename).parts
                if not parts or parts[0] != info["folder"] or ".." in parts or entry.is_dir():
                    continue
                relative = Path(*parts[1:])
                if relative.parts[0] not in {"model", "sentencepiece.model", "README.md", "metadata.json"}:
                    continue
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.open(entry) as incoming, target.open("wb") as outgoing:
                    shutil.copyfileobj(incoming, outgoing)
        for required in ["model/model.bin", "sentencepiece.model", "README.md"]:
            if not (destination / required).is_file():
                raise RuntimeError(f"Model resource missing: {name}/{required}")
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return output


if __name__ == "__main__":
    print(prepare())
