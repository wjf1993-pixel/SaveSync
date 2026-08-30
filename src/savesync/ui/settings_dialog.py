"""设置对话框:WebDAV 连接、同步选项、数据管理"""

import shutil

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from .. import paths
from ..config import Settings
from ..webdav_client import make_client


class TestConnThread(QThread):
    result = Signal(bool, str)

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self._settings = settings

    def run(self):
        try:
            client = make_client(self._settings)
            client.info("/")  # 探测 WebDAV 根(webdav4 会正确拼到 /dav 下),验证认证与连通
            self.result.emit(True, "连接成功:WebDAV 服务器可访问")
        except Exception as e:
            from ..webdav_client import classify_error

            self.result.emit(False, str(classify_error(e)))


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self._settings = settings
        self.setWindowTitle("设置")
        self.setMinimumWidth(520)
        self._build()

    def _build(self):
        layout = QVBoxLayout(self)

        webdav_group = QVBoxLayout()
        webdav_group.addWidget(QLabel("WebDAV(NAS)"))
        form = QFormLayout()
        self.url_edit = QLineEdit(self._settings.webdav_url)
        self.url_edit.setPlaceholderText("https://192.168.1.100:5006/")
        form.addRow("地址", self.url_edit)
        self.user_edit = QLineEdit(self._settings.webdav_username)
        form.addRow("用户名", self.user_edit)
        pw_row = QHBoxLayout()
        self.pw_edit = QLineEdit(self._settings.get_password())
        self.pw_edit.setEchoMode(QLineEdit.Password)
        btn_show = QPushButton("👁")
        btn_show.setFixedWidth(32)
        btn_show.setCheckable(True)
        btn_show.toggled.connect(
            lambda on: self.pw_edit.setEchoMode(
                QLineEdit.Normal if on else QLineEdit.Password
            )
        )
        pw_row.addWidget(self.pw_edit, 1)
        pw_row.addWidget(btn_show)
        form.addRow("密码", pw_row)
        self.ignore_cert = QCheckBox("忽略证书错误(自签名证书时开启)")
        self.ignore_cert.setChecked(self._settings.ignore_cert)
        form.addRow("", self.ignore_cert)
        self.test_btn = QPushButton("测试连接")
        self.test_btn.clicked.connect(self._test_connection)
        self.test_label = QLabel("")
        form.addRow(self.test_btn, self.test_label)
        webdav_group.addLayout(form)
        layout.addLayout(webdav_group)

        sync_group = QVBoxLayout()
        sync_group.addWidget(QLabel("同步选项"))
        sync_form = QFormLayout()
        self.history_spin = QSpinBox()
        self.history_spin.setRange(0, 99)
        self.history_spin.setValue(self._settings.history_keep)
        sync_form.addRow("历史版本保留份数", self.history_spin)
        self.conflict_check = QCheckBox("恢复前确认冲突(本地存档比 NAS 新时提醒)")
        self.conflict_check.setChecked(self._settings.confirm_conflict)
        sync_form.addRow("", self.conflict_check)
        self.zip_spin = QSpinBox()
        self.zip_spin.setRange(0, 9)
        self.zip_spin.setValue(self._settings.zip_level)
        sync_form.addRow("压缩级别(0-9)", self.zip_spin)
        sync_group.addLayout(sync_form)
        layout.addLayout(sync_group)

        data_group = QVBoxLayout()
        data_group.addWidget(QLabel("数据"))
        data_form = QFormLayout()
        self.backup_spin = QSpinBox()
        self.backup_spin.setRange(0, 99)
        self.backup_spin.setValue(self._settings.backup_keep)
        data_form.addRow("本地备份保留份数", self.backup_spin)
        btn_open = QPushButton("打开配置目录")
        btn_open.clicked.connect(lambda: self._open_dir(paths.data_dir()))
        btn_clear = QPushButton("清空本地备份")
        btn_clear.clicked.connect(self._clear_backup)
        row = QHBoxLayout()
        row.addWidget(btn_open)
        row.addWidget(btn_clear)
        data_form.addRow("", row)
        data_group.addLayout(data_form)
        layout.addLayout(data_group)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_ok = QPushButton("保存")
        btn_ok.clicked.connect(self._save)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_ok)
        btns.addWidget(btn_cancel)
        layout.addLayout(btns)

    def _test_connection(self):
        probe = Settings(
            {
                "webdav": {
                    "url": self.url_edit.text(),
                    "username": self.user_edit.text(),
                    "password_enc": "",
                    "ignore_cert": self.ignore_cert.isChecked(),
                }
            }
        )
        probe.set_password(self.pw_edit.text())
        self.test_btn.setEnabled(False)
        self.test_label.setText("测试中…")
        self._thread = TestConnThread(probe, self)
        self._thread.result.connect(self._on_test_result)
        self._thread.finished.connect(lambda: self.test_btn.setEnabled(True))
        self._thread.start()

    def _on_test_result(self, ok: bool, msg: str):
        self.test_label.setText(msg)
        if not ok:
            QMessageBox.warning(self, "连接测试", msg)

    @staticmethod
    def _open_dir(path):
        import os

        os.startfile(str(path))

    def _clear_backup(self):
        backup = paths.backup_dir()
        if not backup.exists():
            QMessageBox.information(self, "备份", "本地备份目录为空")
            return
        if QMessageBox.question(
            self, "清空本地备份", f"确定删除 {backup} 下的所有回滚备份?此操作不可恢复。"
        ) == QMessageBox.Yes:
            shutil.rmtree(backup, ignore_errors=True)
            QMessageBox.information(self, "备份", "已清空")

    def _save(self):
        s = self._settings
        s.data["webdav"]["url"] = self.url_edit.text().strip()
        s.data["webdav"]["username"] = self.user_edit.text().strip()
        s.set_password(self.pw_edit.text())
        s.data["webdav"]["ignore_cert"] = self.ignore_cert.isChecked()
        s.data["sync"]["history_keep"] = self.history_spin.value()
        s.data["sync"]["confirm_conflict"] = self.conflict_check.isChecked()
        s.data["sync"]["zip_level"] = self.zip_spin.value()
        s.data["sync"]["backup_keep"] = self.backup_spin.value()
        s.save()
        self.accept()
