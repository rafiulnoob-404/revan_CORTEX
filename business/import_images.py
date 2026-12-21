"""Downloads the picture URLs listed in products.csv (column `image`) into products/images/<code>.<ext>, so products are
sent from the image folder by their code.   python -m business.import_images [--force]"""
import argparse
import sys
from pathlib import Path

from business import catalog, netfetch
from business.tools.fb_common import IMAGES_DIR

EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


def main(force: bool = False) -> int:
    done = failed = 0
    for _, row in catalog.iter_rows():
        url = row.get("image", "")
        if not url.lower().startswith(("http://", "https://")):
            continue
        if catalog.image_path(row["code"]) and not force:
            print(f"{row['code']}: already has a picture")
            continue
        try:
            data, ctype = netfetch.download(url)
            dest = Path(IMAGES_DIR) / f"{row['code']}{EXT.get(ctype, '.jpg')}"
            dest.write_bytes(data)
            print(f"{row['code']}: saved {dest.name} ({len(data) // 1024} KB)")
            done += 1
        except Exception as e:
            print(f"{row['code']}: FAILED {e}")
            failed += 1
    print(f"{done} saved, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="download again even when a picture exists")
    sys.exit(main(ap.parse_args().force))
