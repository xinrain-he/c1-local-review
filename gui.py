#!/usr/bin/env python3
"""Control panel for the local review server (tkinter, no extra dependencies)."""
import json
import os
import queue
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import urllib.request
import webbrowser
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import autodetect
import server as review_server
from version import __version__

BASE = os.path.dirname(os.path.abspath(__file__))
FROZEN = getattr(sys, "frozen", False)
IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"
FONT_UI = "Segoe UI" if IS_WIN else ("SF Pro Text" if IS_MAC else "DejaVu Sans")
FONT_MONO = "Consolas" if IS_WIN else ("Menlo" if IS_MAC else "DejaVu Sans Mono")
# In a onefile build __file__ lives in the unpacked _MEI temp dir, so the
# exclusion list must use the real folder the exe was started from.
APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else BASE


def config_dir():
    if IS_WIN:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif IS_MAC:
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "C1LocalReview")


CONFIG_DIR = config_dir()
CONFIG_FILE = os.path.join(CONFIG_DIR, "settings.json")

BG = "#0d0f12"
PANEL = "#161a20"
LINE = "#262c36"
FG = "#e8ecf2"
MUTED = "#8b93a1"
ACCENT = "#4da3ff"
GREEN = "#3ddc84"
RED = "#ff4d4d"

DEFAULTS = {"folder": "", "port": 6866, "quality": 90, "interval2": 0.5,
            "autostart": False, "follow3": False, "raw_only": True,
            "preview_source2": "embedded", "write_xmp": False, "geometry": ""}


def lan_ips():
    ips = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


def no_window_flags():
    if os.name == "nt":
        return subprocess.CREATE_NO_WINDOW
    return 0


def app_dirs():
    """Candidate writable directories for settings and logs, per platform."""
    if IS_WIN:
        return [os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA"),
                tempfile.gettempdir()]
    if IS_MAC:
        home = os.path.expanduser("~")
        return [os.path.join(home, "Library", "Logs"),
                os.path.join(home, "Library", "Application Support"),
                tempfile.gettempdir()]
    return [os.environ.get("XDG_STATE_HOME"), os.path.join(os.path.expanduser("~"), ".local", "state"),
            tempfile.gettempdir()]


def pick_log_path():
    for base in app_dirs():
        if not base:
            continue
        path = os.path.join(base, "C1LocalReview", "app.log")
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8"):
                pass
            return path
        except Exception:
            continue
    return None


def open_path(path):
    """Open a file with the platform's default application."""
    try:
        if IS_WIN:
            os.startfile(path)
        elif IS_MAC:
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass


def is_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


FIREWALL_RULE = "CL Review (TCP %d)"
LEGACY_FIREWALL_RULE = "C1 Local Review (TCP %d)"


def firewall_rule_exists(port):
    """True when an inbound allow rule for this port already exists."""
    if not IS_WIN:
        return True
    names = ",".join("'%s'" % n.replace("'", "''")
                     for n in (FIREWALL_RULE % port, LEGACY_FIREWALL_RULE % port))
    ps = ("if (Get-NetFirewallRule -DisplayName @(%s) -ErrorAction SilentlyContinue) "
          "{ exit 0 } else { exit 1 }" % names)
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=8, creationflags=no_window_flags())
        return result.returncode == 0
    except Exception:
        return False


def open_firewall_once(port):
    """Ask Windows (via one UAC prompt) to allow this port once and for all.

    A straight port rule survives app updates, unlike the per-executable rule
    Windows creates when you click "allow" in its own dialog.
    """
    if not IS_WIN:
        return False
    name = FIREWALL_RULE % port
    script = (
        "New-NetFirewallRule -DisplayName '{name}' -Direction Inbound -Action Allow "
        "-Protocol TCP -LocalPort {port} -Profile Private,Domain | Out-Null"
    ).format(name=name.replace("'", "''"), port=int(port))
    path = os.path.join(tempfile.gettempdir(), "c1_firewall_rule.ps1")
    try:
        with open(path, "w", encoding="utf-8-sig") as fh:
            fh.write(script + "\n")
        subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Start-Process powershell -Verb RunAs -ArgumentList "
             "'-NoProfile','-ExecutionPolicy','Bypass','-File','%s'" % path],
            timeout=10, creationflags=no_window_flags())
    except Exception:
        return False
    # Give the elevated window time to finish before we re-check the rule.
    for _ in range(20):
        time.sleep(0.5)
        if firewall_rule_exists(port):
            return True
    return firewall_rule_exists(port)


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "C1LocalReview"


def launch_command():
    """Command line used when starting with Windows."""
    if FROZEN:
        return '"%s"' % sys.executable
    exe = sys.executable
    pyw = exe.replace("python.exe", "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    return '"%s" "%s"' % (exe, os.path.join(BASE, "gui.py"))


def startup_enabled():
    if not IS_WIN:
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_NAME)
        return True
    except Exception:
        return False


def set_startup(enabled):
    if not IS_WIN:
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, launch_command())
            else:
                try:
                    winreg.DeleteValue(key, RUN_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


def same_or_nested(a, b):
    """True when a and b are the same folder or one contains the other."""
    na = os.path.normcase(os.path.abspath(a))
    nb = os.path.normcase(os.path.abspath(b))
    return na == nb or na.startswith(nb + os.sep) or nb.startswith(na + os.sep)


def is_better_target(current, new):
    """Decide whether to switch from the current folder to a newly detected one.

    - same folder            -> no
    - new is a parent of it  -> no (the current one is more specific)
    - new is a child of it   -> yes (a capture folder moved into a subfolder)
    - anything else          -> yes
    """
    if not current:
        return True
    nc = os.path.normcase(os.path.abspath(current))
    nn = os.path.normcase(os.path.abspath(new))
    if nc == nn:
        return False
    if nc.startswith(nn + os.sep):
        return False
    return True


class App:
    def __init__(self, root):
        self.root = root
        self.proc = None
        self.events = queue.Queue()
        self.settings = self.load_settings()
        self.urls = []
        self.running = False
        self.log_path = None
        self.log_pos = 0
        self.httpd = None
        self._last_auto = 0.0
        self._running_folder = None
        self.app_log = pick_log_path()
        self.trace("start v%s frozen=%s admin=%s exe=%s"
                   % (__version__, FROZEN, is_admin(), sys.executable))

        root.title("CL Review v%s" % __version__)
        root.configure(bg=BG)
        root.geometry("880x640")
        root.minsize(720, 520)
        geo = self.settings.get("geometry")
        if isinstance(geo, str) and re.match(r"^\d+x\d+([+-]-?\d+[+-]-?\d+)?$", geo):
            try:
                root.geometry(geo)
            except Exception:
                pass
        ico = os.path.join(BASE, "asset", "icon.ico")
        png = os.path.join(BASE, "asset", "icon.png")
        try:
            if IS_WIN and os.path.exists(ico):
                root.iconbitmap(ico)
            elif os.path.exists(png):
                self._icon = tk.PhotoImage(file=png)
                root.iconphoto(True, self._icon)
        except Exception:
            pass

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", background=BG, foreground=FG, fieldbackground=PANEL,
                        bordercolor=LINE, lightcolor=LINE, darkcolor=LINE)
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("Muted.TLabel", background=BG, foreground=MUTED)
        style.configure("TButton", background=PANEL, foreground=FG, padding=(12, 6))
        style.map("TButton", background=[("active", LINE)])
        style.configure("Accent.TButton", background=ACCENT, foreground="#001018",
                        font=(FONT_UI, 10, "bold"))
        style.map("Accent.TButton", background=[("active", "#7cc0ff")])
        style.configure("TCheckbutton", background=BG, foreground=FG)
        style.configure("TSpinbox", fieldbackground=PANEL, foreground=FG, arrowcolor=FG)
        style.configure("TEntry", fieldbackground=PANEL, foreground=FG, insertcolor=FG)
        style.configure("TCombobox", fieldbackground=PANEL, background=PANEL,
                        foreground=FG, arrowcolor=FG, selectbackground=PANEL,
                        selectforeground=FG)
        style.map("TCombobox",
                  fieldbackground=[("readonly", PANEL), ("active", PANEL)],
                  foreground=[("readonly", FG), ("active", FG)])
        root.option_add("*TCombobox*Listbox.background", PANEL)
        root.option_add("*TCombobox*Listbox.foreground", FG)
        root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        root.option_add("*TCombobox*Listbox.selectForeground", "#001018")

        self.build()
        self.poll()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        if self.settings.get("autostart") and self.settings.get("folder") \
                and os.path.isdir(self.settings["folder"]):
            self.root.after(400, self.start)
        elif not self.settings.get("folder"):
            self.root.after(600, self.detect_now)

    # ------------------------------------------------------------- settings
    def load_settings(self):
        data = dict(DEFAULTS)
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                # Old defaults/keys: JPEG quality is now fixed at 90, the scan
                # interval moved to the new default 0.5s key ("interval2") and
                # the session-follow option starts off ("follow3").
                saved.pop("quality", None)
                saved.pop("interval", None)
                saved.pop("follow2", None)
                saved.pop("autofollow", None)
                data.update(saved)
        except Exception:
            pass
        data["quality"] = 90
        data["follow3"] = bool(data.get("follow3", False))
        try:
            data["interval2"] = float(data.get("interval2", 0.5))
        except (TypeError, ValueError):
            data["interval2"] = 0.5
        return data

    def save_settings(self):
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ------------------------------------------------------------- app log
    def trace(self, message):
        if not self.app_log:
            return
        try:
            with open(self.app_log, "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message))
        except Exception:
            pass

    def open_log(self):
        if self.app_log and os.path.exists(self.app_log):
            open_path(self.app_log)
            return
        messagebox.showinfo("日志", "日志文件：%s" % (self.app_log or "不可用"))

    def toggle_startup(self):
        want = bool(self.startup_var.get())
        if not set_startup(want):
            self.startup_var.set(not want)
            messagebox.showwarning(
                "开机自启",
                "写入注册表失败，可能被安全软件拦截。\n"
                "可以手动把本程序的快捷方式放进启动文件夹。")
            return
        self.trace("startup -> %s" % want)

    def allow_firewall(self):
        port = self.port_var.get()
        self.append_log("请求管理员权限放行 TCP %d …" % port)
        self.root.update_idletasks()
        if open_firewall_once(port):
            self.append_log("已放行 TCP %d；其它设备现在可以访问，以后普通运行即可。" % port)
            messagebox.showinfo(
                "防火墙",
                "已为 TCP %d 添加放行规则（专用/域网络）。\n"
                "以后直接双击运行就行，不用再以管理员身份启动。" % port)
        else:
            self.append_log("放行未完成（可能取消了 UAC 授权）")
            messagebox.showwarning(
                "防火墙",
                "没有检测到规则。\n\n"
                "可以：\n"
                "1. 再点一次并同意 UAC 弹窗\n"
                "2. 以管理员身份运行一次本程序，在系统弹窗里点“允许访问”\n"
                "3. 手动运行 tools\\add-firewall-rule.ps1")

    # ------------------------------------------------------------------ ui
    def build(self):
        top = ttk.Frame(self.root)
        top.pack(fill="x", padx=14, pady=6)

        ttk.Label(top, text="拍摄文件夹").grid(row=0, column=0, sticky="w")
        self.folder_var = tk.StringVar(value=self.settings["folder"])
        self.folder_entry = ttk.Entry(top, textvariable=self.folder_var)
        self.folder_entry.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        self.folder_entry.bind("<Return>", lambda _e: self.apply_folder_change())
        self.folder_entry.bind("<FocusOut>", lambda _e: self.apply_folder_change())
        ttk.Button(top, text="浏览…", command=self.pick_folder).grid(
            row=1, column=2, padx=(8, 0), pady=(2, 0))
        ttk.Button(top, text="自动检测", command=self.detect_now).grid(
            row=1, column=3, padx=(6, 0), pady=(2, 0))
        top.columnconfigure(0, weight=1)

        opts = ttk.Frame(self.root)
        opts.pack(fill="x", padx=14, pady=(6, 0))
        self.port_var = tk.IntVar(value=self.settings["port"])
        self.interval_var = tk.DoubleVar(value=self.settings.get("interval2", 0.5))

        ttk.Label(opts, text="端口").pack(side="left")
        ttk.Spinbox(opts, from_=1024, to=65535, width=7, textvariable=self.port_var).pack(
            side="left", padx=(6, 18))
        ttk.Label(opts, text="扫描间隔").pack(side="left")
        ttk.Spinbox(opts, from_=0.3, to=3.0, increment=0.1, width=5,
                    textvariable=self.interval_var).pack(side="left", padx=(6, 4))
        ttk.Label(opts, text="秒", style="Muted.TLabel").pack(side="left")

        self.autostart_var = tk.BooleanVar(value=self.settings.get("autostart", False))
        ttk.Checkbutton(opts, text="自动开服务", variable=self.autostart_var).pack(side="right")
        self.autofollow_var = tk.BooleanVar(value=self.settings.get("follow3", False))
        ttk.Checkbutton(opts, text="跟随会话", variable=self.autofollow_var).pack(
            side="right", padx=(0, 14))
        self.raw_only_var = tk.BooleanVar(value=self.settings.get("raw_only", True))
        ttk.Checkbutton(opts, text="只显示 RAW", variable=self.raw_only_var).pack(
            side="right", padx=(0, 14))
        self.write_xmp_var = tk.BooleanVar(value=self.settings.get("write_xmp", False))
        ttk.Checkbutton(opts, text="同步评价到 Capture One (XMP)",
                        variable=self.write_xmp_var).pack(side="right", padx=(0, 14))
        self.startup_var = tk.BooleanVar(value=startup_enabled())
        if IS_WIN:
            ttk.Checkbutton(opts, text="开机自启", variable=self.startup_var,
                            command=self.toggle_startup).pack(side="right", padx=(0, 14))


        actions = ttk.Frame(self.root)
        actions.pack(fill="x", padx=14, pady=12)
        self.start_btn = ttk.Button(actions, text="▶  启动", style="Accent.TButton",
                                    command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(actions, text="■  停止", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=8)
        ttk.Button(actions, text="打开浏览器", command=self.open_browser).pack(side="left", padx=8)
        ttk.Button(actions, text="复制地址", command=self.copy_url).pack(side="left")
        ttk.Button(actions, text="打开日志", command=self.open_log).pack(side="left", padx=8)
        ttk.Button(actions, text="清空缓存", command=self.clear_cache).pack(side="left", padx=8)
        if IS_WIN:
            ttk.Button(actions, text="放行防火墙", command=self.allow_firewall).pack(side="left")

        status = ttk.Frame(self.root, style="Panel.TFrame")
        status.pack(fill="x", padx=14, pady=(0, 10))
        self.dot = tk.Label(status, text="●", bg=PANEL, fg=RED, font=(FONT_UI, 14))
        self.dot.grid(row=0, column=0, padx=(12, 6), pady=(8, 2))
        self.state_lbl = tk.Label(status, text="已停止", bg=PANEL, fg=FG,
                                  font=(FONT_UI, 10, "bold"))
        self.state_lbl.grid(row=0, column=1, sticky="w", pady=(8, 2))
        self.count_lbl = tk.Label(status, text="", bg=PANEL, fg=MUTED, font=(FONT_UI, 9))
        self.count_lbl.grid(row=0, column=2, sticky="w", padx=12, pady=(8, 2))
        self.url_lbl = tk.Label(status, text="等待启动…", bg=PANEL, fg=MUTED,
                                font=(FONT_MONO, 10), anchor="w", justify="left")
        self.url_lbl.grid(row=1, column=0, columnspan=3, sticky="ew", padx=12, pady=(0, 10))
        status.columnconfigure(2, weight=1)

        ttk.Label(self.root, text="日志", style="Muted.TLabel").pack(anchor="w", padx=14)
        self.log = ScrolledText(self.root, height=12, bg="#0a0c0f", fg="#cfd6df",
                                insertbackground=FG, relief="flat",
                                font=(FONT_MONO, 9), wrap="word")
        self.log.pack(fill="both", expand=True, padx=14, pady=(2, 8))
        self.log.configure(state="disabled")

        ttk.Label(self.root,
                  text="手机与电脑接同一 Wi-Fi，用手机浏览器打开上面的地址；安卓 Chrome 可“添加到主屏幕”当 App 用。",
                  style="Muted.TLabel").pack(anchor="w", padx=14, pady=(0, 10))

    # -------------------------------------------------------------- actions
    def pick_folder(self):
        path = filedialog.askdirectory(title="选择拍摄文件夹（Capture One Session 的 Capture 目录）")
        if path:
            self.folder_var.set(os.path.normpath(path))
            self.apply_folder_change()

    def apply_folder_change(self):
        """Restart the server when the folder is edited during a run."""
        if not self.running:
            return
        new = self.folder_var.get().strip()
        if not new or not os.path.isdir(new):
            return
        current = getattr(self, "_running_folder", None)
        if current and os.path.normcase(os.path.abspath(current)) == \
                os.path.normcase(os.path.abspath(new)):
            return
        self.append_log("文件夹已更改，重启服务: " + new)
        self.stop()
        self.root.after(200, self.start)

    # ------------------------------------------------------- auto detection
    def detect_now(self):
        self.append_log("正在查找最新的 Capture One 会话…")
        self._start_detect(announce=True)

    def _start_detect(self, announce=False):
        folder = self.folder_var.get().strip()
        roots = list(autodetect.default_roots())
        if folder:
            parent = os.path.dirname(os.path.abspath(folder))
            if parent and parent not in roots:
                roots.insert(0, parent)
        threading.Thread(target=self._detect_worker, args=(roots, announce),
                         daemon=True).start()

    def _detect_worker(self, roots, announce):
        try:
            path, reason = autodetect.detect_ex(roots, exclude=[BASE, APP_DIR])
        except Exception:
            path, reason = None, "检测失败"
        self.events.put(("detected", (path, reason, announce)))

    def _on_detected(self, path, reason, announce):
        if not path:
            if announce:
                self.append_log("没有找到会话：请确认会话里存在 *.cosessiondb，或手动选文件夹。")
            return
        current = self.folder_var.get().strip()
        if current and not is_better_target(current, path):
            if announce:
                self.append_log("当前会话: %s（%s）" % (path, reason))
            return
        if self.running and self.autofollow_var.get():
            self.stop()
            self.folder_var.set(path)
            self.append_log("检测到新会话，切换: %s（%s）" % (path, reason))
            self.root.after(250, self.start)
        else:
            self.folder_var.set(path)
            if announce:
                self.append_log("自动检测: %s（%s）" % (path, reason))
            if self.autostart_var.get() and not self.running:
                self.root.after(250, self.start)

    def command(self):
        """Kept for reference: no longer used now that the server runs in-process."""
        if FROZEN:
            cmd = [sys.executable, "--serve"]
        else:
            cmd = [sys.executable, os.path.join(BASE, "server.py")]
        cmd += ["--folder", self.folder_var.get().strip(), "--port", str(self.port_var.get())]
        return cmd

    def start(self):
        if self.running:
            return
        folder = self.folder_var.get().strip()
        if not folder or not os.path.isdir(folder):
            messagebox.showerror("文件夹无效", "请选择一个存在的拍摄文件夹。")
            return
        try:
            with os.scandir(folder):
                pass
        except PermissionError as exc:
            self.trace("permission denied reading %s: %s" % (folder, exc))
            messagebox.showerror(
                "无权读取文件夹",
                "当前用户无法读取：\n%s\n\n这会同时导致：服务起不来、新照片不刷新。\n\n"
                "解决办法（任选其一）：\n"
                "1. 在文件夹属性 → 安全 里给当前用户读取权限\n"
                "2. 右键程序 → 以管理员身份运行\n"
                "3. 把照片放到当前用户可读的目录" % folder)
            self.append_log("无权读取: " + folder)
            return
        except OSError as exc:
            messagebox.showerror("文件夹不可用", "读取 %s 失败：%s" % (folder, exc))
            return

        self.trace("start server folder=%s port=%s admin=%s"
                   % (folder, self.port_var.get(), is_admin()))
        self.settings.update(folder=folder, port=self.port_var.get(),
                             quality=90,
                             interval2=float(self.interval_var.get()),
                             autostart=bool(self.autostart_var.get()),
                             follow3=bool(self.autofollow_var.get()),
                             raw_only=bool(self.raw_only_var.get()),
                             write_xmp=bool(self.write_xmp_var.get()))
        self.save_settings()
        self.clear_log()
        self.append_log("启动服务…")
        self.log_path = os.path.join(tempfile.gettempdir(), "C1LocalReview",
                                     "server-%d.log" % self.port_var.get())
        try:
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        except Exception:
            self.log_path = None
        self.log_pos = 0
        try:
            self.httpd = review_server.start_background(
                folder,
                port=self.port_var.get(),
                interval=float(self.interval_var.get()),
                quality=90,
                log_path=self.log_path,
                all_images=not bool(self.raw_only_var.get()),
                preview_source="embedded",
                write_xmp=bool(self.write_xmp_var.get()),
            )
        except OSError as exc:
            self.trace("bind failed: %s" % exc)
            messagebox.showerror(
                "启动失败",
                "端口 %d 无法监听：%s\n\n可能已有另一个实例在运行，或端口被占用。"
                % (self.port_var.get(), exc))
            self.append_log("启动失败: %s" % exc)
            return
        except Exception as exc:  # noqa: BLE001 - surface anything to the user
            self.trace("start failed: %r" % exc)
            messagebox.showerror("启动失败", "%s\n\n日志：%s" % (exc, self.app_log))
            return
        self._running_folder = folder
        self.trace("server started on %s" % self.port_var.get())
        self.set_running(True)
        self.urls = ["http://%s:%d/" % (ip, self.port_var.get()) for ip in lan_ips()]
        self.urls.append("http://127.0.0.1:%d/" % self.port_var.get())
        self.url_lbl.configure(text="\n".join(self.urls), fg=ACCENT)
        threading.Thread(target=self.health_loop, daemon=True).start()
        if IS_WIN:
            threading.Thread(target=self._check_firewall, daemon=True).start()

    def _check_firewall(self):
        try:
            if not firewall_rule_exists(self.port_var.get()):
                self.events.put(("firewall", self.port_var.get()))
        except Exception:
            pass

    def stop(self):
        if self.httpd is not None:
            self.append_log("停止服务…")
            try:
                review_server.stop_background(self.httpd)
            except Exception:
                pass
            self.httpd = None
            self._running_folder = None
            self.trace("server stopped")
        self.set_running(False)
        self.url_lbl.configure(text="等待启动…", fg=MUTED)
        self.count_lbl.configure(text="")

    def open_browser(self):
        if self.urls:
            webbrowser.open(self.urls[0])
        elif self.running:
            webbrowser.open("http://127.0.0.1:%d/" % self.port_var.get())

    def copy_url(self):
        if not self.urls:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.urls[0])
        self.append_log("已复制: " + self.urls[0])

    def clear_cache(self):
        if not messagebox.askyesno(
                "清空缓存",
                "清空缩略图和大图的硬盘缓存？\n下次查看会重新生成。",
                parent=self.root):
            return
        try:
            review_server.clear_image_cache()
            self.append_log("图片缓存已清空")
            self.trace("disk/memory image cache cleared manually")
        except Exception as exc:
            self.append_log("清空缓存失败: %s" % exc)

    def on_close(self):
        try:
            self.settings["geometry"] = self.root.geometry()
            self.save_settings()
        except Exception:
            pass
        choice = messagebox.askyesnocancel(
            "退出 CL Review",
            "退出前是否清空图片缓存？\n\n"
            "是：清空缩略图和大图硬盘缓存（下次重新生成）\n"
            "否：保留缓存（下次启动直接使用）\n"
            "取消：不退出",
            parent=self.root)
        if choice is None:
            return
        self.stop()
        if choice:
            try:
                review_server.clear_disk_cache()
                self.trace("disk image cache cleared on exit")
            except Exception as exc:
                self.trace("clear disk cache failed: %r" % exc)
        self.root.destroy()

    # ---------------------------------------------------------------- state
    def set_running(self, running):
        self.running = running
        self.dot.configure(fg=GREEN if running else RED)
        self.state_lbl.configure(text="运行中" if running else "已停止")
        self.start_btn.configure(state="disabled" if running else "normal")
        self.stop_btn.configure(state="normal" if running else "disabled")

    def append_log(self, line):
        self.log.configure(state="normal")
        self.log.insert("end", line.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def tail_log(self):
        if not self.log_path:
            return
        try:
            with open(self.log_path, "r", encoding="utf-8", errors="replace") as f:
                f.seek(self.log_pos)
                data = f.read()
                self.log_pos = f.tell()
        except FileNotFoundError:
            return
        except Exception:
            return
        for line in data.splitlines():
            self.append_log(line)

    def health_loop(self):
        port = self.port_var.get()
        while self.running:
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port,
                                            timeout=1.2) as r:
                    data = json.loads(r.read().decode("utf-8"))
                self.events.put(("health", data))
            except Exception:
                pass
            time.sleep(1.0)

    def poll(self):
        if self.running:
            self.tail_log()
            if self.autofollow_var.get() and time.time() - self._last_auto > 2.5:
                self._last_auto = time.time()
                self._start_detect()
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "health":
                    if payload.get("error"):
                        self.count_lbl.configure(text="⚠ " + str(payload["error"]), fg=RED)
                    else:
                        unit = "张 RAW" if self.raw_only_var.get() else "张图片"
                        self.count_lbl.configure(text=("%d " % payload.get("items", 0)) + unit,
                                                 fg=MUTED)
                elif kind == "detected":
                    self._on_detected(payload[0], payload[1], payload[2])
                elif kind == "firewall" and not getattr(self, "_fw_hinted", False):
                    self._fw_hinted = True
                    self.append_log(
                        "提示：其它设备打不开时，点『放行防火墙』授权一次即可"
                        "（只需一次，以后不用管理员运行）。")
        except queue.Empty:
            pass
        self.root.after(150, self.poll)


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
