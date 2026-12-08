"""In-memory background task state shared by the server and its workers."""

from datetime import datetime
from threading import Lock
from typing import Any, Dict, List, Optional


class BackgroundTaskManager:
    def __init__(self) -> None:
        self._lock = Lock()
        self.running: bool = False
        self.task_type: str = "idle"
        self.message: str = "Ready"
        self.current: int = 0
        self.total: int = 0
        self.logs: List[str] = []

    def start(self, task_type: str, message: str, total: int = 0) -> bool:
        with self._lock:
            if self.running:
                return False
            self.running = True
            self.task_type = task_type
            self.message = message
            self.current = 0
            self.total = total
            self.logs = [f"[{datetime.now().strftime('%H:%M:%S')}] {message}"]
            return True

    def update(
        self,
        current: Optional[int] = None,
        total: Optional[int] = None,
        message: Optional[str] = None,
        log_line: Optional[str] = None,
    ) -> None:
        with self._lock:
            if current is not None:
                self.current = current
            if total is not None:
                self.total = total
            if message is not None:
                self.message = message
            if log_line:
                self.logs.append(f"[{datetime.now().strftime('%H:%M:%S')}] {log_line}")
                if len(self.logs) > 80:
                    self.logs = self.logs[-80:]

    def finish(self, message: str) -> None:
        with self._lock:
            self.running = False
            self.message = message
            self.logs.append(f"[{datetime.now().strftime('%H:%M:%S')}] {message}")
            if len(self.logs) > 80:
                self.logs = self.logs[-80:]

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "task_type": self.task_type,
                "message": self.message,
                "current": self.current,
                "total": self.total,
                "logs": list(self.logs),
            }


TASK_MGR = BackgroundTaskManager()