"""配网 / OTA 对话框（Qt）。"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from .theme import Theme

log = logging.getLogger("epaper_host.qt.dialogs")

SCAN_TIMEOUT_S = 10.0


class WifiDialog(QDialog):
    """USB 串口或已配对 Wi-Fi 下修改板子 Wi-Fi；密码不落盘、不进日志。"""

    def __init__(self, theme: Theme, controller, main, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._ctl = controller
        self._main = main
        self._busy = False
        self._expect = False
        self._connected = bool(main.can_provision())
        self._pending_ssid = ""
        self.setWindowTitle("推送 / 配置板子 Wi-Fi")
        self.setMinimumSize(520, 520)
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(8)
        tip = QLabel("板子只支持 2.4 GHz Wi-Fi。访客网络 / AP 隔离会挡住连接。", self)
        tip.setObjectName("Muted")
        tip.setWordWrap(True)
        v.addWidget(tip)
        if controller.session.link_info[0] == "tcp":
            tip2 = QLabel("当前通过 Wi-Fi 修改：写入后板子会切网，连接短暂断开，请切到新网络后点「搜索」重连。", self)
            tip2.setObjectName("Warn")
            tip2.setWordWrap(True)
            v.addWidget(tip2)
        bar = QHBoxLayout()
        self.scan_btn = QPushButton("扫描", self)
        self.scan_btn.clicked.connect(self.scan)
        self.pc_btn = QPushButton("填入本机 Wi-Fi", self)
        self.pc_btn.clicked.connect(self.fill_pc_ssid)
        self.status_btn = QPushButton("刷新状态", self)
        self.status_btn.clicked.connect(self.query_status)
        bar.addWidget(self.scan_btn)
        bar.addWidget(self.pc_btn)
        bar.addWidget(self.status_btn)
        bar.addStretch(1)
        v.addLayout(bar)
        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["名称", "信号", "加密"])
        self.tree.setColumnWidth(0, 250)
        self.tree.setRootIsDecorated(False)
        self.tree.itemClicked.connect(self._on_select)
        v.addWidget(self.tree, 1)
        form = QFormLayout()
        form.setSpacing(6)
        self.ssid = QLineEdit(self)
        self.password = QLineEdit(self)
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("名称 SSID", self.ssid)
        form.addRow("密码", self.password)
        v.addLayout(form)
        self.show_pass = QCheckBox("显示密码", self)
        self.show_pass.toggled.connect(lambda on: self.password.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        v.addWidget(self.show_pass)
        btns = QHBoxLayout()
        self.write_btn = QPushButton("推送 Wi-Fi", self)
        self.write_btn.setObjectName("Primary")
        self.write_btn.clicked.connect(self.write)
        self.clear_btn = QPushButton("清除 Wi-Fi", self)
        self.clear_btn.clicked.connect(self.clear)
        self.reset_btn = QPushButton("恢复出厂", self)
        self.reset_btn.clicked.connect(self.reset)
        btns.addWidget(self.write_btn)
        btns.addWidget(self.clear_btn)
        btns.addWidget(self.reset_btn)
        btns.addStretch(1)
        self.close_btn = QPushButton("关闭", self)
        self.close_btn.clicked.connect(self.close)
        btns.addWidget(self.close_btn)
        v.addLayout(btns)
        self.status = QLabel("板子 Wi-Fi：" + main.wifi_text(), self)
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.hint = QLabel("", self)
        self.hint.setObjectName("Ok")
        self.hint.setWordWrap(True)
        v.addWidget(self.hint)
        self._buttons = (self.scan_btn, self.status_btn, self.write_btn, self.clear_btn, self.reset_btn)
        self._set_busy(False)

    def _via_tcp(self) -> bool:
        return self._ctl.session.link_info[0] == "tcp"

    def _with_token(self, msg: dict) -> dict:
        if self._via_tcp():
            tok = self._ctl.session.cfg.get("ota_token")
            if tok:
                return {**msg, "token": tok}
        return msg

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for b in self._buttons:
            b.setEnabled(not busy and self._connected)

    def set_connected(self, connected: bool) -> None:
        """连接状态变化：断开时禁用全部写入按钮并提示，重连后恢复。"""
        self._connected = bool(connected)
        if not self._connected:
            if self._expect and self._via_tcp():
                self.status.setText(f"已发送新 Wi-Fi（{self._pending_ssid}），板子正在切换网络…")
            else:
                self.status.setText("连接已断开，无法继续配网")
        self._set_busy(self._busy)

    def _send(self, tag: str, msg: dict, timeout: float, doing: str) -> None:
        if self._busy:
            return
        if not self._connected:
            self.status.setText("还没有连上板子")
            return
        if not self._ctl.send_command(tag, self._with_token(msg), timeout):
            self.status.setText("还没有连上板子")
            return
        self._set_busy(True)
        self.status.setText(doing)

    def fill_pc_ssid(self) -> None:
        from core.helpers import current_pc_wifi_ssid
        ssid = current_pc_wifi_ssid()
        if not ssid:
            self.status.setText("未检测到本机正在连接的 Wi-Fi，可扫描或手动输入")
            return
        self.ssid.setText(ssid)
        self.password.setFocus()
        self.status.setText(f"已填入本机当前 Wi-Fi：{ssid}")

    def query_status(self) -> None:
        self._send("status", {"v": 2, "type": "wifi_status"}, 5.0, "正在查询板子 Wi-Fi 状态…")

    def scan(self) -> None:
        self._send("scan", {"v": 2, "type": "wifi_scan"}, SCAN_TIMEOUT_S, "扫描中…（最多约 10 秒）")

    def write(self) -> None:
        from core.helpers import PASS_MAX_BYTES, SSID_MAX_BYTES
        ssid, password = self.ssid.text().strip("\r\n"), self.password.text()
        if not ssid:
            self.status.setText("请先选一个网络或填写名称")
            return
        if len(ssid.encode("utf-8")) > SSID_MAX_BYTES:
            self.status.setText(f"名称太长（最多 {SSID_MAX_BYTES} 字节）")
            return
        if len(password.encode("utf-8")) > PASS_MAX_BYTES:
            self.status.setText(f"密码太长（最多 {PASS_MAX_BYTES} 字节）")
            return
        self._pending_ssid = ssid
        self._expect = True
        self.hint.setText("")
        self._send("set", {"v": 2, "type": "wifi_set", "ssid": ssid, "pass": password}, 5.0, "写入中…")

    def clear(self) -> None:
        self.hint.setText("")
        self._send("clear", {"v": 2, "type": "wifi_clear"}, 5.0, "清除中…")

    def reset(self) -> None:
        if QMessageBox.question(self, "恢复出厂", "清掉板子上保存的 Wi-Fi 和最后一屏内容？\n此操作不能撤销。") \
                != QMessageBox.StandardButton.Yes:
            return
        self.hint.setText("")
        self._send("reset", {"v": 2, "type": "reset_settings"}, 5.0, "恢复出厂中…")

    def fill_networks(self, nets: list) -> None:
        from core.helpers import signal_text
        self.tree.clear()
        for n in nets:
            item = QTreeWidgetItem([n.get("ssid", ""), signal_text(n.get("rssi")),
                                    "是" if n.get("sec") else "否（开放）"])
            self.tree.addTopLevelItem(item)

    def _on_select(self, item: QTreeWidgetItem, _col: int) -> None:
        self.ssid.setText(item.text(0))

    def handle_event(self, ev: tuple) -> None:
        from core.helpers import cmd_error_text, format_wifi_status
        if ev[0] == "wifi" and ev[1] == "status":
            st = ev[2] or {}
            self.status.setText("板子 Wi-Fi：" + format_wifi_status(st))
            if self._expect and st.get("ssid") not in (None, "", self._pending_ssid):
                return
            if self._expect and st.get("st") == "connected":
                self._expect = False
                self._main.on_board_connected(st.get("ip"), st.get("port"))
                self.hint.setText("已连上 Wi-Fi；可以关掉本窗口，断开 USB 后把连接方式切到 Wi-Fi。")
            elif self._expect and st.get("st") == "failed":
                self._expect = False
                self.hint.setText("连接失败：检查密码，确认是 2.4 GHz 网络、不是访客网络。")
            return
        if ev[0] != "cmd" or ev[1] not in ("scan", "status", "set", "clear", "reset"):
            return
        tag, res = ev[1], ev[2] or {}
        self._set_busy(False)
        if not res.get("ok"):
            self.status.setText(cmd_error_text(res.get("err", "")))
            return
        if tag == "scan":
            nets = res.get("scan") or []
            self.fill_networks(nets)
            self.status.setText(f"找到 {len(nets)} 个网络" if nets else "没扫到网络（附近没有 2.4 GHz Wi-Fi？）")
        elif tag == "status":
            st = res.get("status")
            if st:
                self.status.setText("板子 Wi-Fi：" + format_wifi_status(st))
        elif tag == "set":
            self.status.setText(f"已写入，板子正在连接 {self._pending_ssid}…")
        elif tag == "clear":
            self.status.setText("已清除板子上保存的 Wi-Fi")
        elif tag == "reset":
            self.status.setText("已恢复出厂")

    def closeEvent(self, event) -> None:  # noqa: N802
        self.password.setText("")
        if getattr(self._main, "_wifi_dialog", None) is self:
            self._main._wifi_dialog = None
        self._busy = False
        self.deleteLater()
        super().closeEvent(event)


def ask_ota_file(theme: Theme, parent=None) -> str:
    build = Path(__file__).resolve().parents[2] / "firmware" / ".pio" / "build" / "waveshare_esp32_42tri"
    start = str(build) if build.is_dir() else ""
    path, _ = QFileDialog.getOpenFileName(parent, "选择固件文件", start, "固件 (*.bin);;所有文件 (*.*)")
    return path or ""
