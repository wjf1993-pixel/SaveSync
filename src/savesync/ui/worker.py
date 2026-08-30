"""后台任务线程:备份/恢复在子线程执行,进度与结果经信号回主线程"""

from PySide6.QtCore import QThread, Signal

from ..backup import BackupAborted, NoChangeDetected
from ..restore import RestoreConflict
from ..webdav_client import DavError


class TaskWorker(QThread):
    progress = Signal(str, float)   # (阶段文字, 0~1)
    done = Signal(object)           # 摘要 dict
    failed = Signal(str, str)       # (类型: warning|conflict|error, 消息)

    def __init__(self, fn, args: tuple = (), parent=None):
        super().__init__(parent)
        self._fn = fn
        self._args = args

    def run(self):
        try:
            result = self._fn(*self._args, progress=self._emit_progress)
            self.done.emit(result)
        except NoChangeDetected as e:
            self.failed.emit("nochange", str(e))
        except BackupAborted as e:
            self.failed.emit("warning", str(e))
        except RestoreConflict as e:
            self.failed.emit("conflict", str(e))
        except DavError as e:
            self.failed.emit("error", str(e))
        except Exception as e:  # noqa: BLE001
            self.failed.emit("error", f"未预期错误: {e}")

    def _emit_progress(self, stage: str, frac: float):
        self.progress.emit(stage, frac)
