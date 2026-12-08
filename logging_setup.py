"""Server logging bootstrap: rotating file log plus a console tee."""

import logging
import logging.handlers
import os
import re
import sys
import threading
from typing import Any

LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 4


class ConsoleTee:
    """Mirror stdout/stderr into the rotating log file, keep console output.

    The server normally runs in a console window, and that window is the only
    log sink: running it hidden or from another shell loses every traceback.
    Each write still goes to the original stream, and the same text is also
    recorded through the ``console`` logger.
    """

    _local = threading.local()
    _ansi = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

    def __init__(self, stream: Any, logger_name: str = "console") -> None:
        self._stream = stream
        self._logger = logging.getLogger(logger_name)

    def write(self, data: Any) -> int:
        raw = data
        if isinstance(data, (bytes, bytearray)):
            text = bytes(data).decode("utf-8", "replace")
        else:
            text = str(data)
        if not getattr(self._local, "writing", False) and text.strip():
            self._local.writing = True
            try:
                for line in self._ansi.sub("", text).splitlines():
                    if line.strip():
                        self._logger.info(line.rstrip("\r\n"))
            except Exception:
                pass
            finally:
                self._local.writing = False
        try:
            # Kirim objek aslinya: click/colorama menulis bytes ke stream.
            self._stream.write(raw)
        except Exception:
            pass
        return len(raw) if isinstance(raw, (bytes, bytearray)) else len(text)

    def writelines(self, lines: Any) -> None:
        for line in lines:
            self.write(line)

    def flush(self) -> None:
        try:
            self._stream.flush()
        except Exception:
            pass

    def isatty(self) -> bool:
        return False

    def fileno(self) -> int:
        return self._stream.fileno()

    @property
    def encoding(self) -> str:
        return "utf-8"


def setup_server_logging(flask_app: Any, base_dir: str) -> str:
    """Attach a rotating file log so restarts stop losing server output."""
    if getattr(flask_app, "_tbh_file_logging", False):
        return os.path.join(base_dir, "logs", "app.log")
    log_dir = os.path.join(base_dir, "logs")
    log_file = os.path.join(log_dir, "app.log")
    os.makedirs(log_dir, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        log_file,
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    # Tee pertama, agar stream handler yang dibuat setelah ini menulis ke tee
    # dan setiap baris tercatat tepat sekali di file.
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and not isinstance(stream, ConsoleTee):
            setattr(sys, stream_name, ConsoleTee(stream))
    # Werkzeug/Flask menulis ke konsol sendiri; tee yang menyalinnya ke file.
    # Propagate dimatikan supaya baris yang sama tidak masuk dua kali.
    for logger in (logging.getLogger("werkzeug"), flask_app.logger):
        logger.setLevel(logging.INFO)
        logger.propagate = False
        if not logger.handlers:
            logger.addHandler(logging.StreamHandler())
    flask_app._tbh_file_logging = True
    return log_file