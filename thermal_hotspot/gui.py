"""
gui.py — Thermal Hotspot Analyzer GUI  (v9)

Single-column layout, one unified scrollable page.
All cards are equal width (fills the window).
Order: Folders → Route Order → Cover Image → Report Info → Object Params → Run → Log

Scroll moves the entire page — no split/independent panes.
Browse dialogs confirm images exist before accepting.
"""

import os, sys, re, shutil, threading, dataclasses, logging
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext


class _GuiLogHandler(logging.Handler):
    """Forward thermal_hotspot.* log records into the App's log widget.

    Tk widget calls must happen on the main thread, so emit() schedules the
    write via ``app.after(0, ...)``. That makes it safe to call from worker
    threads (the analysis runs off the GUI thread).
    """

    _LEVEL_TO_LVL = {
        logging.DEBUG:    "info",
        logging.INFO:     "info",
        logging.WARNING:  "warn",
        logging.ERROR:    "error",
        logging.CRITICAL: "error",
    }

    def __init__(self, app: "App") -> None:
        super().__init__()
        self.app = app
        self.setFormatter(logging.Formatter("%(name)s — %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            lvl = self._LEVEL_TO_LVL.get(record.levelno, "info")
            self.app.after(0, self.app._log, msg, lvl)
        except Exception:
            self.handleError(record)

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

try:
    from PIL import Image, ImageTk
    _PIL = True
except ImportError:
    _PIL = False

# Shared widgets / styling extracted to _gui_widgets — keeps this file focused
# on the App composition and analysis-thread plumbing.
from ._gui_widgets import (
    FF, FFC, C,
    _card, _row, _lbl, _btn, _folder_row, _browse_folder_confirmed,
    DateEntry, RouteWidget,
)


# ── Main App ──────────────────────────────────────────────────────────────────
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Thermal Hotspot Analyzer — NPS Industrial Service")
        self.geometry("900x860")
        self.minsize(700, 600)
        self.configure(bg=C["bg"])

        self.vThermal = tk.StringVar()
        self.vWide    = tk.StringVar()
        self.vZoom    = tk.StringVar()
        self.vOutput  = tk.StringVar(
            value=os.path.join(os.path.expanduser("~"), "thermal_output"))
        self.vCover   = tk.StringVar()
        self.vImgType = tk.StringVar(value="wide")
        self.vTitle   = tk.StringVar(value="Thermal Drone Inspection Report")
        self.vSite    = tk.StringVar()
        self.vInspect = tk.StringVar()
        self.vCompany = tk.StringVar(value="NPS Industrial Service")
        self.vEmiss   = tk.DoubleVar(value=0.95)
        self.vHumid   = tk.DoubleVar(value=70.0)
        self.vDist    = tk.DoubleVar(value=25.0)
        self.vRefl    = tk.DoubleVar(value=30.0)
        self.vAmb     = tk.DoubleVar(value=30.0)
        self.vThresh  = tk.DoubleVar(value=60.0)   # hotspot threshold (°C)
        self.vMinArea = tk.IntVar(value=20)        # min hotspot area (px)
        self.vKml     = tk.BooleanVar(value=False) # export hotspots.kml
        self._running = False
        self._thumb   = None

        self.vThermal.trace_add("write", self._on_thermal)
        self._build()
        self._install_log_handler()

    def _install_log_handler(self) -> None:
        """Pipe thermal_hotspot.* warnings/info into the GUI log."""
        self._log_handler = _GuiLogHandler(self)
        pkg_logger = logging.getLogger("thermal_hotspot")
        pkg_logger.setLevel(logging.INFO)
        # Avoid duplicate handlers if App is instantiated twice in one process.
        if not any(isinstance(h, _GuiLogHandler) for h in pkg_logger.handlers):
            pkg_logger.addHandler(self._log_handler)

    def _build(self):
        # Banner
        ban = tk.Frame(self, bg=C["navy"], height=52)
        ban.pack(fill="x"); ban.pack_propagate(False)
        tk.Label(ban, text="🌡  Thermal Hotspot Analyzer",
                 font=(FF, 14, "bold"), fg="white", bg=C["navy"]
                 ).pack(side="left", padx=18, pady=12)
        tk.Label(ban, text="DJI ZH20T / H20T  ·  NPS Industrial Service",
                 font=(FF, 9), fg="#8bafd4", bg=C["navy"]
                 ).pack(side="right", padx=18)

        # ── Single unified scrollable canvas ──────────────────────────────
        cv  = tk.Canvas(self, bg=C["bg"], highlightthickness=0)
        vsb = ttk.Scrollbar(self, orient="vertical", command=cv.yview)
        self._sf = tk.Frame(cv, bg=C["bg"])

        self._sf.bind("<Configure>",
                      lambda e: cv.configure(scrollregion=cv.bbox("all")))
        win_id = cv.create_window((0, 0), window=self._sf, anchor="nw")
        cv.configure(yscrollcommand=vsb.set)

        # Keep inner width = canvas width
        def _resize(e, c=cv, wid=win_id):
            c.itemconfig(wid, width=e.width)
        cv.bind("<Configure>", _resize)

        # Mouse wheel — only when the cursor is over our canvas, so we don't
        # hijack scroll events from other widgets (or future child windows).
        def _wheel(e, c=cv):
            c.yview_scroll(int(-1 * (e.delta / 120)), "units")
        def _bind_wheel(_e=None, c=cv): c.bind_all("<MouseWheel>", _wheel)
        def _unbind_wheel(_e=None, c=cv): c.unbind_all("<MouseWheel>")
        cv.bind("<Enter>", _bind_wheel)
        cv.bind("<Leave>", _unbind_wheel)

        vsb.pack(side="right", fill="y")
        cv.pack(side="left",  fill="both", expand=True)

        # Build all sections in order (single column)
        self._build_folders()
        self._build_route()
        self._build_cover()
        self._build_report_info()
        self._build_params()
        self._build_detection()
        self._build_run()
        self._build_log()

    # ── Folders ───────────────────────────────────────────────────────────────
    def _build_folders(self):
        p = _card(self._sf, "📁  Folders")

        _folder_row(p, "Thermal Folder  (_T.JPG) *",
                    self.vThermal, self._pick_thermal)

        rr = _row(p)
        _lbl(rr, "RGB Paired Image", bold=True).pack(side="left", padx=(0, 12))
        for txt, val in [("Wide  (_W.JPG)", "wide"), ("Zoom  (_Z.JPG)", "zoom")]:
            tk.Radiobutton(rr, text=txt, variable=self.vImgType, value=val,
                           font=(FF, 9), fg=C["text"], bg=C["panel"],
                           activebackground=C["panel"],
                           command=self._type_changed
                           ).pack(side="left", padx=(0, 14))

        self._pair_lbl  = tk.StringVar(value="Wide Folder  (_W.JPG)")
        pr = _row(p)
        tk.Label(pr, textvariable=self._pair_lbl,
                 font=(FF, 9, "bold"), fg=C["text"], bg=C["panel"], anchor="w"
                 ).pack(side="left", padx=(0, 8))
        self._pair_e = ttk.Entry(pr, textvariable=self.vWide, state="readonly")
        self._pair_e.pack(side="left", fill="x", expand=True, padx=(0, 6))
        _btn(pr, "Browse…", self._pick_paired).pack(side="left")

        _folder_row(p, "Output Folder *", self.vOutput, self._pick_output)

        tk.Label(p,
                 text="ℹ  'Wide' or 'Zoom' folders auto-detected if present beside Thermal",
                 font=(FF, 8), fg=C["dim"], bg=C["panel"]
                 ).pack(anchor="w", pady=(4, 0))

    def _type_changed(self):
        if self.vImgType.get() == "wide":
            self._pair_lbl.set("Wide Folder  (_W.JPG)")
            self._pair_e.configure(textvariable=self.vWide)
        else:
            self._pair_lbl.set("Zoom Folder  (_Z.JPG)")
            self._pair_e.configure(textvariable=self.vZoom)

    def _pick_thermal(self):
        path = _browse_folder_confirmed("Select Thermal Folder", "_T.JPG")
        if not path: return
        self.vThermal.set(path)
        parent = os.path.dirname(path)
        for name, var in [("Wide", self.vWide), ("Zoom", self.vZoom)]:
            cand = os.path.join(parent, name)
            if os.path.isdir(cand) and not var.get():
                var.set(cand); self._log(f"Auto-detected {name}: {cand}")
        if not self.vOutput.get():
            self.vOutput.set(os.path.join(parent, "output"))

    def _pick_paired(self):
        suffix = "_W.JPG" if self.vImgType.get() == "wide" else "_Z.JPG"
        var    = self.vWide if self.vImgType.get() == "wide" else self.vZoom
        path = _browse_folder_confirmed(f"Select {suffix[1:-4]} Folder", suffix)
        if path: var.set(path)

    def _pick_output(self):
        p = filedialog.askdirectory(title="Select Output Folder")
        if p: self.vOutput.set(p)

    def _on_thermal(self, *_):
        f = self.vThermal.get()
        if f and os.path.isdir(f):
            self.route.load_folder(f)

    # ── Route Order ───────────────────────────────────────────────────────────
    def _build_route(self):
        p = _card(self._sf, "🗂  Route Order — Inspection Images")
        tk.Label(p,
                 text="Drone sometimes flies non-sequential routes (e.g. 3→End→1→2).\n"
                      "Step 1: Export image list to Excel, reorder rows, save.\n"
                      "Step 2: Import saved file to apply your route order.",
                 font=(FF, 8), fg=C["dim"], bg=C["panel"], justify="left"
                 ).pack(anchor="w", pady=(0, 8))
        self.route = RouteWidget(p)
        self.route.pack(fill="both", expand=True)

    # ── Cover Image ───────────────────────────────────────────────────────────
    def _build_cover(self):
        p = _card(self._sf, "🖼  Cover Page Image  (optional)")
        tk.Label(p,
                 text="Embed a site overview or aerial photo on the report cover page.",
                 font=(FF, 8), fg=C["dim"], bg=C["panel"]
                 ).pack(anchor="w", pady=(0, 6))
        ef = _row(p)
        ttk.Entry(ef, textvariable=self.vCover, state="readonly"
                  ).pack(side="left", fill="x", expand=True, padx=(0, 6))
        _btn(ef, "Browse…", self._pick_cover).pack(side="left", padx=(0, 4))
        _btn(ef, "✕ Clear", self._clear_cover, bg=C["row"], fg=C["text"]).pack(side="left")
        self._thumb_lbl = tk.Label(p, bg=C["panel"], text="No image selected",
                                    font=(FF, 8), fg=C["dim"])
        self._thumb_lbl.pack(anchor="w", pady=(4, 0))

    def _pick_cover(self):
        path = filedialog.askopenfilename(
            title="Select Cover Image",
            filetypes=[("Images","*.jpg *.jpeg *.png *.bmp *.tiff"),("All","*.*")])
        if not path: return
        self.vCover.set(path)
        if _PIL:
            try:
                img = Image.open(path); img.thumbnail((220, 130), Image.LANCZOS)
                self._thumb = ImageTk.PhotoImage(img)
                self._thumb_lbl.configure(image=self._thumb, text="")
            except Exception as e:
                self._thumb_lbl.configure(text=f"Preview error: {e}", image="")
        else:
            self._thumb_lbl.configure(text=f"Selected: {os.path.basename(path)}")

    def _clear_cover(self):
        self.vCover.set(""); self._thumb = None
        self._thumb_lbl.configure(image="", text="No image selected")

    # ── Report Info ───────────────────────────────────────────────────────────
    def _build_report_info(self):
        p = _card(self._sf, "📋  Report Information")
        for label, var in [
            ("Report Title", self.vTitle),
            ("Site Name",    self.vSite),
            ("Inspector",    self.vInspect),
            ("Company",      self.vCompany),
        ]:
            rf = _row(p)
            _lbl(rf, label, bold=True).pack(side="left", padx=(0, 8))
            ttk.Entry(rf, textvariable=var).pack(side="left", fill="x", expand=True)
        df = _row(p)
        _lbl(df, "Inspection Date", bold=True).pack(side="left", padx=(0, 8))
        self._date = DateEntry(df); self._date.pack(side="left")

    # ── Object Parameters ─────────────────────────────────────────────────────
    def _build_params(self):
        p = _card(self._sf, "⚙  Object Parameters")
        tk.Label(p,
                 text="Override EXIF metadata — applied to every image. "
                      "Shown in each page's Object Parameters table.",
                 font=(FF, 8), fg=C["dim"], bg=C["panel"],
                 wraplength=820, justify="left"
                 ).pack(anchor="w", pady=(0, 10))
        PARAMS = [
            ("Emissivity  (0.01–1.00)", self.vEmiss,  0.01,  1.00, 2, 0.01),
            ("Humidity  (%)",            self.vHumid,   0.0, 100.0, 1,  1.0),
            ("Object Distance  (m)",     self.vDist,    1.0, 500.0, 1,  1.0),
            ("Reflected Temp  (°C)",     self.vRefl,  -40.0,  80.0, 1,  0.5),
            ("Ambient Temp  (°C)",       self.vAmb,   -40.0,  80.0, 1,  0.5),
        ]
        for label, var, mn, mx, dec, step in PARAMS:
            rf = _row(p)
            _lbl(rf, label, bold=True).pack(side="left", padx=(0, 6))
            disp = tk.StringVar()
            def _cb(n, i, m, v=var, d=dec, dv=disp):
                try: dv.set(f"{v.get():.{d}f}")
                except: pass
            var.trace_add("write", _cb); _cb(None, None, None)
            tk.Label(rf, textvariable=disp, font=(FF, 9, "bold"),
                     fg=C["blue"], bg=C["panel"], width=6, anchor="e"
                     ).pack(side="right")
            ttk.Scale(rf, from_=mn, to=mx, orient="horizontal", variable=var
                      ).pack(side="right", fill="x", expand=True, padx=4)
            ttk.Spinbox(rf, from_=mn, to=mx, increment=step,
                        textvariable=var, format=f"%.{dec}f", width=8
                        ).pack(side="right")
        _btn(p, "↺  Reset Defaults", self._reset_params,
             bg=C["row"], fg=C["text"]).pack(anchor="w", pady=(10, 0))

    def _reset_params(self):
        self.vEmiss.set(0.95); self.vHumid.set(70.0)
        self.vDist.set(25.0);  self.vRefl.set(30.0); self.vAmb.set(30.0)

    # ── Detection Settings ────────────────────────────────────────────────────
    def _build_detection(self):
        p = _card(self._sf, "🎯  Detection Settings")
        tk.Label(p,
                 text="Hotspot threshold and minimum region size. "
                      "Pixels above the threshold form regions; regions smaller "
                      "than the minimum area are ignored.",
                 font=(FF, 8), fg=C["dim"], bg=C["panel"],
                 wraplength=820, justify="left"
                 ).pack(anchor="w", pady=(0, 10))

        # Threshold (°C) — float slider mirroring the object-params layout.
        rf = _row(p)
        _lbl(rf, "Hotspot Threshold  (°C)", bold=True).pack(side="left", padx=(0, 6))
        disp_t = tk.StringVar()
        def _cb_t(*_):
            try: disp_t.set(f"{self.vThresh.get():.1f}")
            except: pass
        self.vThresh.trace_add("write", _cb_t); _cb_t()
        tk.Label(rf, textvariable=disp_t, font=(FF, 9, "bold"),
                 fg=C["blue"], bg=C["panel"], width=6, anchor="e"
                 ).pack(side="right")
        ttk.Scale(rf, from_=20.0, to=200.0, orient="horizontal",
                  variable=self.vThresh).pack(side="right", fill="x", expand=True, padx=4)
        ttk.Spinbox(rf, from_=20.0, to=200.0, increment=1.0,
                    textvariable=self.vThresh, format="%.1f", width=8
                    ).pack(side="right")

        # Min area (pixels) — integer.
        rf2 = _row(p)
        _lbl(rf2, "Min Area  (px²)", bold=True).pack(side="left", padx=(0, 6))
        disp_a = tk.StringVar()
        def _cb_a(*_):
            try: disp_a.set(f"{self.vMinArea.get()}")
            except: pass
        self.vMinArea.trace_add("write", _cb_a); _cb_a()
        tk.Label(rf2, textvariable=disp_a, font=(FF, 9, "bold"),
                 fg=C["blue"], bg=C["panel"], width=6, anchor="e"
                 ).pack(side="right")
        ttk.Scale(rf2, from_=1, to=500, orient="horizontal",
                  variable=self.vMinArea).pack(side="right", fill="x", expand=True, padx=4)
        ttk.Spinbox(rf2, from_=1, to=500, increment=1,
                    textvariable=self.vMinArea, width=8
                    ).pack(side="right")

        # KML export checkbox — backprojects each hotspot to lat/lon using
        # gimbal pitch + altitude + per-camera FOV, writes hotspots.kml.
        kml_row = _row(p, pady=8)
        tk.Checkbutton(
            kml_row, text="  Export hotspots.kml  (Google Earth / GIS markers)",
            variable=self.vKml, font=(FF, 9),
            fg=C["text"], bg=C["panel"], activebackground=C["panel"],
            selectcolor=C["panel"], highlightthickness=0,
        ).pack(side="left")

        _btn(p, "↺  Reset Defaults", self._reset_detection,
             bg=C["row"], fg=C["text"]).pack(anchor="w", pady=(10, 0))

    def _reset_detection(self):
        self.vThresh.set(60.0); self.vMinArea.set(20); self.vKml.set(False)

    # ── Run ───────────────────────────────────────────────────────────────────
    def _build_run(self):
        p = _card(self._sf)
        self.run_btn = tk.Button(
            p, text="▶   Run Analysis",
            font=(FF, 12, "bold"), bg=C["green"], fg="white",
            activebackground="#2ecc71", activeforeground="white",
            relief="flat", padx=28, pady=12, cursor="hand2",
            command=self._start)
        self.run_btn.pack(pady=(4, 4))
        self.status_var = tk.StringVar(
            value="Ready — select Thermal folder, arrange route order, then Run")
        self.status_lbl = tk.Label(p, textvariable=self.status_var,
                                    font=(FF, 8), fg=C["dim"], bg=C["panel"])
        self.status_lbl.pack(pady=(0, 4))
        self.progress = ttk.Progressbar(p, mode="indeterminate")
        self.progress.pack(fill="x", pady=(0, 4))

    # ── Log ───────────────────────────────────────────────────────────────────
    def _build_log(self):
        p = _card(self._sf, "📄  Log")
        self.log_txt = scrolledtext.ScrolledText(
            p, height=12, font=(FFC, 8),
            bg="#1e2a3a", fg="#e0e8f0",
            insertbackground="white", state="disabled", relief="flat")
        self.log_txt.pack(fill="both", expand=True)
        rb = tk.Frame(p, bg=C["panel"]); rb.pack(fill="x", pady=(6, 0))
        _btn(rb, "Clear", self._clear_log, bg=C["row"], fg=C["text"]).pack(side="left")
        self.open_btn = tk.Button(
            rb, text="📂  Open Output Folder",
            font=(FF, 8, "bold"), bg=C["blue"], fg="white",
            activebackground=C["blue_h"], activeforeground="white",
            relief="flat", padx=10, pady=4, cursor="hand2",
            command=self._open_output, state="disabled")
        self.open_btn.pack(side="right")

    # ── helpers ───────────────────────────────────────────────────────────────
    def _log(self, text, lvl="info"):
        pfx = {"info":"  ✓","warn":"  ⚠","error":"  ✗","head":"\n══"}.get(lvl,"  •")
        tag = {"info":"ok","warn":"warn","error":"err","head":"head"}.get(lvl,"ok")
        self.log_txt.configure(state="normal")
        self.log_txt.tag_config("ok",   foreground="#7bed9f")
        self.log_txt.tag_config("warn", foreground="#ffa502")
        self.log_txt.tag_config("err",  foreground="#ff6b81")
        self.log_txt.tag_config("head", foreground="#74b9ff")
        self.log_txt.insert("end", f"{pfx}  {text}\n", tag)
        self.log_txt.see("end")
        self.log_txt.configure(state="disabled")

    def _clear_log(self):
        self.log_txt.configure(state="normal")
        self.log_txt.delete("1.0","end")
        self.log_txt.configure(state="disabled")

    def _set_status(self, text, color=None):
        self.status_var.set(text)
        self.status_lbl.configure(fg=color or C["dim"])

    def _open_output(self):
        import subprocess
        path = self.vOutput.get()
        if not os.path.isdir(path): return
        if sys.platform=="win32":    os.startfile(path)
        elif sys.platform=="darwin": subprocess.Popen(["open",path])
        else:                        subprocess.Popen(["xdg-open",path])

    def _validate(self):
        # Fail fast with a friendly dialog if ExifTool isn't installed.
        from thermal_hotspot.loader import check_exiftool, ExifToolNotFoundError
        try:
            check_exiftool()
        except ExifToolNotFoundError as exc:
            messagebox.showerror("ExifTool Not Found", str(exc)); return False
        if not self.vThermal.get():
            messagebox.showerror("Missing","Please select a Thermal folder."); return False
        if not os.path.isdir(self.vThermal.get()):
            messagebox.showerror("Invalid","Thermal folder does not exist."); return False
        if not self.vOutput.get():
            messagebox.showerror("Missing","Please select an Output folder."); return False
        if not self.route.get_ordered_paths():
            messagebox.showerror("No Images",
                "No _T.JPG images found in the Thermal folder."); return False
        try: assert 0.01 <= self.vEmiss.get() <= 1.0
        except: messagebox.showerror("Param Error","Emissivity must be 0.01–1.00"); return False
        cp = self.vCover.get()
        if cp and not os.path.isfile(cp):
            if not messagebox.askyesno("Cover Missing",
                f"Cover image not found:\n{cp}\n\nContinue without it?"): return False
            self.vCover.set("")
        return True

    def _start(self):
        if self._running or not self._validate(): return
        self._running = True
        self.run_btn.configure(state="disabled", bg="#95a5a6", text="⏳  Running…")
        self.open_btn.configure(state="disabled")
        self.progress.start(12)
        self._set_status("Analysing… please wait", C["gold"])
        self._clear_log()
        threading.Thread(target=self._run_thread, daemon=True).start()

    def _run_thread(self):
        try: self._analyse()
        except Exception as exc:
            import traceback
            self.after(0, self._log, traceback.format_exc(), "error")
            self.after(0, self._fail, str(exc))

    def _analyse(self):
        from thermal_hotspot.loader import load_thermal_image
        from thermal_hotspot.processor import detect_hotspots, DetectionConfig
        from thermal_hotspot.analyzer import compute_stats
        from thermal_hotspot.report import generate_report, render_thermal_page
        from thermal_hotspot.kml_export import write_kml

        img_type      = self.vImgType.get()
        zoom_folder   = self.vZoom.get() if img_type == "zoom" else ""
        wide_folder   = self.vWide.get() if img_type == "wide"  else ""
        output_folder = self.vOutput.get()
        cover_image   = self.vCover.get()
        insp_date     = self._date.get_str()
        filepaths     = self.route.get_ordered_paths()

        parent = os.path.dirname(self.vThermal.get())
        if img_type=="wide" and not wide_folder:
            c=os.path.join(parent,"Wide")
            if os.path.isdir(c): wide_folder=c
        if img_type=="zoom" and not zoom_folder:
            c=os.path.join(parent,"Zoom")
            if os.path.isdir(c): zoom_folder=c

        params = {
            "emissivity":        self.vEmiss.get(),
            "humidity_pct":      self.vHumid.get(),
            "object_distance_m": self.vDist.get(),
            "reflected_temp_c":  self.vRefl.get(),
            "ambient_temp_c":    self.vAmb.get(),
        }

        def log(msg, lvl="info"): self.after(0, self._log, msg, lvl)

        log("════════════════════════════════════════","head")
        log(f"Thermal : {self.vThermal.get()}")
        if wide_folder: log(f"Wide    : {wide_folder}")
        if zoom_folder: log(f"Zoom    : {zoom_folder}")
        log(f"Output  : {output_folder}")
        log(f"Date    : {insp_date}")
        log(f"Images  : {len(filepaths)} (route order)")
        log(f"Params  : emiss={params['emissivity']:.2f}  "
            f"humid={params['humidity_pct']:.0f}%  "
            f"dist={params['object_distance_m']:.0f}m  "
            f"refl={params['reflected_temp_c']:.1f}°C")
        log(f"Detect  : threshold={float(self.vThresh.get()):.1f}°C  "
            f"min_area={int(self.vMinArea.get())}px²")
        log("════════════════════════════════════════","head")

        os.makedirs(output_folder, exist_ok=True)
        work_dir = os.path.join(output_folder, "_render_tmp")
        os.makedirs(work_dir, exist_ok=True)

        cfg = DetectionConfig(
            fixed_threshold_c=float(self.vThresh.get()),
            min_area_px=int(self.vMinArea.get()),
        )
        all_stats, all_hotspots = [], {}
        thermal_render_paths: dict[str, str] = {}
        thermal_filepaths: dict[str, str] = {}

        for i, fp in enumerate(filepaths):
            fname = os.path.basename(fp)
            log(f"[{i+1}/{len(filepaths)}]  {fname}")
            try:
                # One load — overrides flow through to the LUT decode, no
                # second exiftool pass needed.
                thermal = load_thermal_image(
                    fp,
                    emissivity_override=params["emissivity"],
                    reflected_temp_override=params["reflected_temp_c"],
                )
                # Non-decode metadata (humidity, distance, ambient) just goes
                # straight into the report.
                for k, v in params.items():
                    if hasattr(thermal.metadata, k):
                        setattr(thermal.metadata, k, v)

                hotspots = detect_hotspots(thermal.temperature, thermal.valid_mask, cfg)
                stats = compute_stats(thermal, hotspots, cfg)
                valid_flds = {f.name for f in dataclasses.fields(stats)}
                stats = dataclasses.replace(stats,
                    **{k: v for k, v in params.items() if k in valid_flds})
                all_stats.append(stats)
                all_hotspots[stats.filename] = hotspots

                # Render the report's thermal PNG now and drop the ThermalImage —
                # keeps GUI memory flat across long batches.
                base = os.path.splitext(stats.filename)[0]
                render_path = os.path.join(work_dir, f"{base}_thermal.png")
                render_thermal_page(
                    thermal.temperature, thermal.valid_mask, stats, render_path,
                )
                thermal_render_paths[stats.filename] = render_path
                thermal_filepaths[stats.filename] = fp

                vt = thermal.temperature[thermal.valid_mask]
                log(f"  → T: {vt.min():.1f}–{vt.max():.1f}°C  mean={vt.mean():.1f}°C")
                del thermal
            except Exception as e:
                log(f"  FAILED: {e}", "error")

        if not all_stats:
            self.after(0, self._fail, "All images failed."); return

        # Filename: YYYYMMDD_<report_title>.pdf
        # Parse inspection date from DateEntry (e.g. "5 April 2026" → "20260405")
        try:
            from datetime import datetime as _dt
            _ds = insp_date  # e.g. "5 April 2026"
            _d  = _dt.strptime(_ds, "%d %B %Y")
            _date_prefix = _d.strftime("%Y%m%d")
        except Exception:
            from datetime import datetime as _dt
            _date_prefix = _dt.now().strftime("%Y%m%d")
        _safe_title = re.sub(r'[\\/:*?"<>|]', "_", self.vTitle.get()).strip() or "Report"
        _pdf_name   = f"{_date_prefix}_{_safe_title}.pdf"
        pdf_path = os.path.join(output_folder, _pdf_name)
        try:
            generate_report(
                stats_list=all_stats, hotspots_by_file=all_hotspots,
                annotated_image_paths={}, histogram_paths={},
                output_path=pdf_path,
                report_title=self.vTitle.get(), site_name=self.vSite.get(),
                inspector=self.vInspect.get(), company=self.vCompany.get(),
                zoom_folder=zoom_folder, wide_folder=wide_folder,
                thermal_render_paths=thermal_render_paths,
                thermal_filepaths=thermal_filepaths,
                work_dir=work_dir,
                cover_image_path=cover_image, inspection_date=insp_date,
            )
        finally:
            # Wipe intermediate render PNGs/JPGs unless something downstream
            # still needs them. Leaves the actual report + CSVs untouched.
            if os.path.isdir(work_dir):
                try: shutil.rmtree(work_dir)
                except OSError as exc:
                    log(f"Could not remove {work_dir}: {exc}", "warn")
        log(f"Report saved: {pdf_path}")

        if self.vKml.get():
            try:
                kml_path = os.path.join(output_folder, "hotspots.kml")
                write_kml(
                    all_stats, all_hotspots, kml_path,
                    document_name=self.vSite.get() or self.vTitle.get() or "Thermal Inspection",
                )
                log(f"KML saved: {kml_path}")
            except Exception as exc:
                log(f"KML export failed: {exc}", "warn")

        self.after(0, self._done, pdf_path, len(all_stats))

    def _done(self, pdf_path, n):
        self._running=False; self.progress.stop()
        self.run_btn.configure(state="normal",bg=C["green"],text="▶   Run Analysis")
        self.open_btn.configure(state="normal")
        self._set_status(f"✓  Complete — {n} image(s) processed", C["green"])
        self._log("════════════════════════════════════════","head")
        self._log(f"DONE — {pdf_path}")
        if messagebox.askyesno("Complete",
                                f"Done! {n} image(s) processed.\n\nOpen output?"):
            self._open_output()

    def _fail(self, msg):
        self._running=False; self.progress.stop()
        self.run_btn.configure(state="normal",bg=C["green"],text="▶   Run Analysis")
        self._set_status(f"✗  Error: {msg}", C["error"])
        self._log(f"ERROR: {msg}","error")
        messagebox.showerror("Failed", msg)


def main():
    App().mainloop()

if __name__ == "__main__":
    main()
