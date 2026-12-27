"""Prepare the offline builder's unsigned APK before signing with the official key.

Only the generated assets/config.json is changed. Preserve the APK's entries,
compression methods and attributes; the signing workflow zipaligns afterwards.
"""
import argparse
import json
from pathlib import Path
import zipfile

CONFIG = "assets/config.json"


def prepare(source: Path, target: Path) -> None:
    if source.resolve() == target.resolve():
        raise ValueError("source and target must differ")
    staging = target.with_name(target.name + ".tmp")
    try:
        with zipfile.ZipFile(source) as src:
            names = src.namelist()
            if len(names) != len(set(names)) or CONFIG not in names:
                raise ValueError("APK must contain exactly one config entry")
            if any(n.upper().startswith("META-INF/") and n.upper().endswith((".SF", ".RSA", ".DSA", ".EC"))
                   for n in names):
                raise ValueError("Use the unsigned APK, not a signed release")
            config = json.loads(src.read(CONFIG))
            if not isinstance(config, dict) or config.keys() != {"backend_url", "app_name", "server_group", "key_passphrase"}:
                raise ValueError("Unexpected full APK config schema")
            if not config["backend_url"] or not config["key_passphrase"]:
                raise ValueError("Full APK configuration is incomplete")
            template = {"backend_url": "", "app_name": config["app_name"],
                        "server_group": config["server_group"]}
            serial = json.dumps(template, ensure_ascii=False, separators=(",", ":")).encode()
            with zipfile.ZipFile(staging, "w") as dst:
                dst.comment = src.comment
                for info in src.infolist():
                    dst.writestr(info, serial if info.filename == CONFIG else src.read(info))
        with zipfile.ZipFile(staging) as check:
            if check.testzip() is not None or json.loads(check.read(CONFIG)) != template:
                raise ValueError("Template verification failed")
        staging.replace(target)
    finally:
        staging.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    prepare(args.source, args.target)
    print("Unsigned template prepared; config contains no backend URL or key passphrase.")
