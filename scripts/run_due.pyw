"""Started by Windows Task Scheduler every 5 minutes (see `uploader schedule on`), with no window.

Posts the Instagram items whose instagram.publish_at has come. Output: logs/scheduler.log."""
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root / "src"))
(root / "logs").mkdir(exist_ok=True)
log = open(root / "logs" / "scheduler.log", "a", encoding="utf-8", buffering=1)
sys.stdout = sys.stderr = log
try:
    from social_uploader.cli import main
    main(["due", "--quiet"])
finally:
    log.close()
