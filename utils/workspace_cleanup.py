import shutil
import time
from pathlib import Path

from utils.application_logger import get_logger

logger = get_logger(__name__)


def _age_in_days(path: Path, now: float) -> float:
    return (now - path.stat().st_mtime) / 86400


def purge_expired(directories: list[Path], retention_days: int) -> int:
    """Delete run artefacts older than the retention window.

    Every analysis writes a fresh directory of page images, crops and uploads
    that nothing ever removes, so the workspace grows without bound. Entries
    are removed by age rather than by count, which keeps a document that is
    still being worked on while clearing what has gone cold.
    """
    if retention_days <= 0:
        return 0

    now = time.time()
    removed = 0

    for directory in directories:
        if not directory.is_dir():
            continue

        for entry in directory.iterdir():
            try:
                if _age_in_days(entry, now) <= retention_days:
                    continue

                if entry.is_dir():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()

                removed += 1
            except OSError:
                # A file held open by another run is not worth failing over;
                # the next cleanup will get it.
                logger.warning("Could not remove %s", entry, exc_info=True)

    if removed:
        logger.info(
            "Removed %d workspace entr%s older than %d day(s)",
            removed,
            "y" if removed == 1 else "ies",
            retention_days,
        )

    return removed
