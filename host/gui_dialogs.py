#!/usr/bin/env python3
"""配网弹窗（WifiDialog）：支持 USB 串口配网，以及已配对状态下通过 Wi-Fi 无线修改板子 Wi-Fi 配置。"""
from __future__ import annotations

from gui_helpers import (
    PASS_MAX_BYTES,
    SSID_MAX_BYTES,
    center_over,
    cmd_error_text,
    current_pc_wifi_ssid,
    format_wifi_status,
    signal_text,
)

SCAN_TIMEOUT_S = 10.0   # 板子扫描 WiFi 约 2–4 秒


def build_tray_note_window(app, tray_title: str):
    """一次性托盘提示窗（还没 grab / 显示）-> (Toplevel, 「不再提示」变量, 确定按钮)。"""
    tk, ttk, S = app.tk, app.ttk, app.S
    top = tk.Toplevel(app.root)
    top.title(tray_title)
    top.transient(app.root)
    top.resizable(False, False)
    outer = ttk.Frame(top, padding=S(16))
    outer.pack(fill="both", expand=True)
    ttk.Label(outer, text="已收进托盘", style="Status.TLabel").pack(anchor="w")
    ttk.Label(outer, wraplength=S(340), justify="left",
              text="窗口关了，但上位机还在托盘里运行，继续给屏幕推送。\n"
                   "点托盘图标可以再打开窗口；右键托盘图标选「退出」才会真正退出。"
              ).pack(anchor="w", pady=(S(6), S(10)))
    dont = tk.BooleanVar(value=False)
    ttk.Checkbutton(outer, text="不再提示", variable=dont).pack(anchor="w")
    ok = ttk.Button(outer, text="知道了", command=top.destroy)
    ok.pack(anchor="e", pady=(S(10), 0))
    top.bind("<Return>", lambda _e: top.destroy())
    top.bind("<Escape>", lambda _e: top.destroy())
    return top, dont, ok


class WifiDialog:
    """配网窗口（USB 串口或已配对的 Wi-Fi 连接下均可打开）。动作都经 app.send_command 交给工作线程，
    结果和板子的 `WIFI status` 行由 App 转进 handle()。密码只在本窗口的输入框里，窗口关闭时清空；
    不写日志、不写配置。"""

    def __init__(self, app):
        self.app = app
        tk, ttk = app.tk, app.ttk
        self.top = tk.Toplevel(app.root)
        self.top.title("推送 / 配置板子 Wi-Fi")
        self.top.minsize(app.S(480), app.S(460))
        self.top.transient(app.root)
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        self.top.bind("<Escape>", lambda _e: self.close())
        self.top.bind("<Return>", self._on_return)
        self.busy = False
        self.connected = True
        self.expect_connect = False       # 刚写入 WiFi，等 connected 状态
        self.pending_ssid = ""

        outer = ttk.Frame(self.top, padding=app.S(12))
        outer.pack(fill="both", expand=True)
        tip = "板子只支持 2.4 GHz Wi-Fi（电脑可以在同一路由器的 5 GHz 上）。访客网络 / AP 隔离会挡住连接。"
        if self._via_tcp():
            tip += "\n当前通过 Wi-Fi 修改：写入新网络后板子会切网重连，连接会暂时断开，请切到新网络后点「搜索」重连。"
        app._wrap(ttk.Label(outer, style="Muted.TLabel", text=tip)).pack(fill="x")

        bar = ttk.Frame(outer)
        bar.pack(fill="x", pady=(8, 4))
        self.scan_btn = ttk.Button(bar, text="扫描", width=7, command=self.scan)
        self.scan_btn.pack(side="left")
        self.pc_ssid_btn = ttk.Button(bar, text="填入本机 Wi-Fi", command=self.fill_pc_ssid)
        self.pc_ssid_btn.pack(side="left", padx=(6, 0))
        self.status_btn = ttk.Button(bar, text="刷新状态", command=self.query_status)
        self.status_btn.pack(side="left", padx=(6, 0))
        ttk.Label(bar, text="  选网络或直接填名称").pack(side="left")

        tree_frame = ttk.Frame(outer)
        tree_frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(tree_frame, columns=("ssid", "rssi", "sec"), show="headings",
                                 height=8, selectmode="browse")
        for col, text, width in (("ssid", "名称", 220), ("rssi", "信号", 120), ("sec", "加密", 60)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, anchor="w")
        sb = ttk.Scrollbar(tree_frame, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        form = ttk.Frame(outer)
        form.pack(fill="x", pady=(8, 0))
        ttk.Label(form, text="名称 SSID").grid(row=0, column=0, sticky="w")
        self.ssid_var = tk.StringVar()
        self.ssid_entry = ttk.Entry(form, textvariable=self.ssid_var, width=36)
        self.ssid_entry.grid(row=0, column=1, sticky="ew", padx=6, pady=2)
        ttk.Label(form, text="密码").grid(row=1, column=0, sticky="w")
        self.pass_var = tk.StringVar()
        self.pass_entry = ttk.Entry(form, textvariable=self.pass_var, show="*", width=36)
        self.pass_entry.grid(row=1, column=1, sticky="ew", padx=6, pady=2)
        self.show_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(form, text="显示密码", variable=self.show_var,
                        command=self._toggle_show).grid(row=2, column=1, sticky="w", padx=6)
        form.columnconfigure(1, weight=1)

        btns = ttk.Frame(outer)
        btns.pack(fill="x", pady=(8, 0))
        self.write_btn = ttk.Button(btns, text="推送 Wi-Fi", width=10, command=self.write)
        self.write_btn.pack(side="left")
        self.clear_btn = ttk.Button(btns, text="清除 Wi-Fi", command=self.clear)
        self.clear_btn.pack(side="left", padx=6)
        self.reset_btn = ttk.Button(btns, text="恢复出厂", command=self.reset)
        self.reset_btn.pack(side="left")

        self.status_var = tk.StringVar(value="板子 Wi-Fi：" + app.wifi_text())
        app._wrap(ttk.Label(outer, textvariable=self.status_var)).pack(fill="x", pady=(10, 0))
        self.hint_var = tk.StringVar()
        app._wrap(ttk.Label(outer, textvariable=self.hint_var, style="Status.TLabel")).pack(fill="x", pady=(4, 0))
        self._buttons = (self.scan_btn, self.status_btn, self.write_btn, self.clear_btn, self.reset_btn)
        center_over(self.top, app.root)
        self._grab_tries = 0
        self.top.after(0, self._grab)
        self.ssid_entry.focus_set()

    # -- 小工具 --------------------------------------------------------------
    def _via_tcp(self) -> bool:
        return self.app.link_info[0] == "tcp"

    def _with_token(self, msg: dict) -> dict:
        """Wi-Fi (TCP) 模式下附带配对码 token 鉴权；USB 串口模式保持原样。"""
        if self._via_tcp():
            tok = self.app.cfg.get("ota_token")
            if tok:
                return {**msg, "token": tok}
        return msg

    def _grab(self) -> None:
        """模态：窗口显示出来之后才能 grab_set（还没映射会报错，隔一会儿再试几次）。"""
        try:
            if self.top.winfo_exists():
                self.top.grab_set()
                self.top.focus_set()
        except self.app.tk.TclError:
            self._grab_tries += 1
            if self._grab_tries < 10:
                self.top.after(50, self._grab)

    def _on_return(self, _event=None) -> None:
        if not self.busy and self.connected:
            self.write()

    def _toggle_show(self) -> None:
        self.pass_entry.configure(show="" if self.show_var.get() else "*")

    def _on_select(self, _event=None) -> None:
        sel = self.tree.selection()
        if sel:
            self.ssid_var.set(self.tree.set(sel[0], "ssid"))

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy or not self.connected else "normal"
        for b in self._buttons:
            b.configure(state=state)

    def set_connected(self, connected: bool) -> None:
        self.connected = connected
        if not connected:
            if self.expect_connect and self._via_tcp():
                self.status_var.set(f"已发送新 Wi-Fi（{self.pending_ssid}），板子正在切换网络…")
            else:
                self.status_var.set("连接已断开，无法继续配网")
        self._set_busy(self.busy)

    def _send(self, tag: str, msg: dict, timeout: float, doing: str) -> None:
        if self.busy:
            return
        if not self.app.send_command(tag, self._with_token(msg), timeout):
            self.status_var.set("还没有连上板子")
            return
        self._set_busy(True)
        self.status_var.set(doing)

    # -- 动作 ----------------------------------------------------------------
    def fill_pc_ssid(self) -> None:
        ssid = current_pc_wifi_ssid()
        if not ssid:
            self.status_var.set("未检测到本机正在连接的 Wi-Fi，可扫描或手动输入")
            return
        self.ssid_var.set(ssid)
        self.status_var.set(f"已填入本机当前 Wi-Fi：{ssid}，请填写密码后点「推送 Wi-Fi」")
        self.pass_entry.focus_set()

    def query_status(self) -> None:
        self._send("status", {"v": 2, "type": "wifi_status"}, 5.0, "正在查询板子 Wi-Fi 状态…")

    def scan(self) -> None:
        self._send("scan", {"v": 2, "type": "wifi_scan"}, SCAN_TIMEOUT_S, "扫描中…（最多约 10 秒）")

    def write(self) -> None:
        ssid, password = self.ssid_var.get().strip("\r\n"), self.pass_var.get()
        if not ssid:
            self.status_var.set("请先选一个网络或填写名称")
            return
        if len(ssid.encode("utf-8")) > SSID_MAX_BYTES:
            self.status_var.set(f"名称太长（最多 {SSID_MAX_BYTES} 字节）")
            return
        if len(password.encode("utf-8")) > PASS_MAX_BYTES:
            self.status_var.set(f"密码太长（最多 {PASS_MAX_BYTES} 字节）")
            return
        self.pending_ssid = ssid
        self.expect_connect = True        # 板子会在 OK 之后马上发 status 行，先标记再发
        self.hint_var.set("")
        self._send("set", {"v": 2, "type": "wifi_set", "ssid": ssid, "pass": password}, 5.0, "写入中…")

    def clear(self) -> None:
        self.hint_var.set("")
        self._send("clear", {"v": 2, "type": "wifi_clear"}, 5.0, "清除中…")

    def reset(self) -> None:
        if not self.app.ask_yes_no("恢复出厂", "清掉板子上保存的 Wi-Fi 和最后一屏内容？\n此操作不能撤销。", self.top):
            return
        self.hint_var.set("")
        self._send("reset", {"v": 2, "type": "reset_settings"}, 5.0, "恢复出厂中…")

    # -- 结果 ----------------------------------------------------------------
    def fill_networks(self, nets: list) -> None:
        self.tree.delete(*self.tree.get_children())
        for n in nets:
            self.tree.insert("", "end", values=(n.get("ssid", ""), signal_text(n.get("rssi")),
                                                "是" if n.get("sec") else "否（开放）"))

    def handle(self, ev: tuple) -> None:
        """App 转进来的 ("wifi", kind, data) 和 ("cmd", tag, result) 事件。"""
        if ev[0] == "wifi" and ev[1] == "status":
            st = ev[2]
            self.status_var.set("板子 Wi-Fi：" + format_wifi_status(st))
            if self.expect_connect and st.get("ssid") not in (None, "", self.pending_ssid):
                return            # 上一个网络的旧状态，不是这次写入的结果
            if self.expect_connect and st.get("st") == "connected":
                self.expect_connect = False
                self.app.on_board_connected(st.get("ip"), st.get("port"))
                self.hint_var.set(f"已连上 Wi-Fi，板子地址 {st.get('ip', '?')}。现在可以关掉本窗口、断开 USB 后"
                                  "把「方式」切到 Wi-Fi，再点连接（地址已填好）。")
            elif self.expect_connect and st.get("st") == "failed":
                self.expect_connect = False
                self.hint_var.set("连接失败：检查密码，并确认这是 2.4 GHz 网络、不是访客网络。")
            return
        if ev[0] != "cmd" or ev[1] not in ("scan", "status", "set", "clear", "reset"):
            return
        tag, res = ev[1], ev[2]
        self._set_busy(False)
        if not res.get("ok"):
            if tag == "set":
                self.expect_connect = False
            self.status_var.set(cmd_error_text(res.get("err", "")))
            return
        if tag == "scan":
            nets = res.get("scan") or []
            self.fill_networks(nets)
            self.status_var.set(f"找到 {len(nets)} 个网络" if nets else "没扫到网络（板子附近没有 2.4 GHz Wi-Fi？）")
        elif tag == "status":
            st = res.get("status")
            if st:
                self.status_var.set("板子 Wi-Fi：" + format_wifi_status(st))
            else:
                self.status_var.set("已查询板子 Wi-Fi 状态")
        elif tag == "set":
            self.status_var.set(f"已写入，板子正在连接 {self.pending_ssid}…")
            if self._via_tcp():
                self.hint_var.set("板子正在切换 Wi-Fi，当前无线连接会断开；稍后在顶部点「搜索」即可连接新地址。")
        elif tag == "clear":
            self.status_var.set("已清除板子上保存的 Wi-Fi")
        elif tag == "reset":
            self.status_var.set("已恢复出厂（Wi-Fi 和保存的最后一屏已清除）")

    def close(self) -> None:
        self.pass_var.set("")                      # 密码不留在界面里
        self.pass_entry.delete(0, "end")
        self.app.wifi_dialog = None
        self.top.destroy()
