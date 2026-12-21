#!/usr/bin/env python3
"""
eptran — scripts/notify.py

İş akışlarından bildirim göndermek için küçük komut satırı arayüzü (bkz. lib/notify.py).
Her zaman 0 ile çıkar: bildirim gitmese de iş akışı başarısız olmaz.

  python scripts/notify.py --title "..." --message "..." [--url URL] [--tags warning] [--priority 4]
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib import notify  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", required=True)
    ap.add_argument("--message", default="")
    ap.add_argument("--url", default=None)
    ap.add_argument("--tags", default=None, help="virgülle ayrılmış ntfy etiketleri (emoji kısa adları)")
    ap.add_argument("--priority", type=int, default=None)
    args = ap.parse_args(argv)
    tags = [t for t in (args.tags or "").split(",") if t] or None
    notify.send(args.title, args.message, url=args.url, tags=tags, priority=args.priority)
    return 0


if __name__ == "__main__":
    sys.exit(main())
