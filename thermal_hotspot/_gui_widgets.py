"""
_gui_widgets.py — Shared Tk widgets and styling for the GUI.

Houses:
  • Color palette `C`, font constants `FF` / `FFC`.
  • Small layout helpers (`_card`, `_row`, `_lbl`, `_btn`, `_folder_row`,
    `_browse_folder_confirmed`).
  • `DateEntry` — day / month / year picker.
  • `RouteWidget` — image-order listbox with Excel import / export.

Kept under a leading underscore because nothing outside the GUI imports it.
"""

import os
import re
import sys
import tkinter as tk
from datetime import datetime
from tkinter import ttk, filedialog, messagebox

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    _XL = True
except ImportError:
    _XL = False


FF  = "Segoe UI" if sys.platform == "win32" else "Helvetica"
FFC = "Consolas"  if sys.platform == "win32" else "Courier New"

C = dict(
    bg="#f0f2f5", panel="#ffffff", navy="#1e3a5f", navy_h="#2a4f82",
    blue="#2980b9", blue_h="#3498db", border="#c8d6e5",
    text="#2c3e50", dim="#7f8c8d", green="#27ae60",
    gold="#f39c12", row="#f0f4f8", error="#e74c3c", sel="#dbeafe",
)


# ── Widget helpers (pure pack) ────────────────────────────────────────────────
def _card(parent, title="", pady=5):
    """Full-width white card. Returns inner frame."""
    outer = tk.Frame(parent, bg=C["bg"])
    outer.pack(fill="x", padx=12, pady=pady)
    box = tk.Frame(outer, bg=C["panel"],
                   highlightbackground=C["border"], highlightthickness=1)
    box.pack(fill="both", expand=True)
    inner = tk.Frame(box, bg=C["panel"])
    inner.pack(fill="both", expand=True, padx=14, pady=11)
    if title:
        tk.Label(inner, text=title, font=(FF, 10, "bold"),
                 fg=C["navy"], bg=C["panel"]
                 ).pack(anchor="w", pady=(0, 7))
    return inner


def _row(parent, pady=4):
    f = tk.Frame(parent, bg=C["panel"])
    f.pack(fill="x", pady=pady)
    return f


def _lbl(parent, text, bold=False, dim=False):
    return tk.Label(parent, text=text,
                    font=(FF, 9, "bold" if bold else "normal"),
                    fg=C["dim"] if dim else C["text"],
                    bg=C["panel"], anchor="w")


def _btn(parent, text, cmd, bg=None, fg="white", px=10, py=4):
    return tk.Button(parent, text=text, font=(FF, 8, "bold"),
                     bg=bg or C["blue"], fg=fg,
                     activebackground=C["blue_h"], activeforeground="white",
                     relief="flat", padx=px, pady=py,
                     cursor="hand2", command=cmd)


def _folder_row(parent, label_text, var, browse_cb, pady=4):
    f = _row(parent, pady)
    _lbl(f, label_text, bold=True).pack(side="left", padx=(0, 8))
    ttk.Entry(f, textvariable=var, state="readonly"
              ).pack(side="left", fill="x", expand=True, padx=(0, 6))
    _btn(f, "Browse…", browse_cb).pack(side="left")


def _browse_folder_confirmed(title, suffix=None):
    path = filedialog.askdirectory(title=title)
    if not path:
        return ""
    if suffix:
        sl = suffix.lower()
        found = [f for f in os.listdir(path) if f.lower().endswith(sl)]
        if not found:
            messagebox.showwarning(
                "No Matching Images",
                f"No '*{suffix}' files found in:\n{path}\n\n"
                "Please select the correct folder.")
            return ""
        sample = "\n  ".join(found[:8])
        if len(found) > 8:
            sample += f"\n  … and {len(found)-8} more"
        messagebox.showinfo(
            f"Found {len(found)} image(s)",
            f"Folder: {path}\n\nImages found:\n  {sample}")
    return path


# ── DateEntry ─────────────────────────────────────────────────────────────────
class DateEntry(tk.Frame):
    _MS = ["Jan","Feb","Mar","Apr","May","Jun",
           "Jul","Aug","Sep","Oct","Nov","Dec"]
    _MF = ["January","February","March","April","May","June",
           "July","August","September","October","November","December"]

    def __init__(self, parent, **kw):
        super().__init__(parent, bg=C["panel"], **kw)
        t = datetime.today()
        self._d = tk.IntVar(value=t.day)
        self._y = tk.IntVar(value=t.year)
        ttk.Spinbox(self, from_=1, to=31, textvariable=self._d,
                    width=4, font=(FF, 9)).pack(side="left", padx=(0, 2))
        self._mc = ttk.Combobox(self, values=self._MS, width=5,
                                 font=(FF, 9), state="readonly")
        self._mc.current(t.month - 1)
        self._mc.pack(side="left", padx=(0, 2))
        ttk.Spinbox(self, from_=2000, to=2099, textvariable=self._y,
                    width=6, font=(FF, 9)).pack(side="left")

    def get_str(self):
        return f"{self._d.get()} {self._MF[self._mc.current()]} {self._y.get()}"


# ── RouteWidget ───────────────────────────────────────────────────────────────
class RouteWidget(tk.Frame):
    def __init__(self, parent, **kw):
        super().__init__(parent, bg=C["panel"], **kw)
        self._items: list[str] = []
        self._xl_path = ""
        self._build()

    def _build(self):
        # Step badges
        sf = tk.Frame(self, bg=C["panel"]); sf.pack(fill="x", pady=(0, 7))
        for num, title, desc, sd in [
            (1, "Export", "Export list → Excel\nReorder rows → Save", "left"),
            (2, "Import", "Import saved Excel\nOrder updates instantly", "right"),
        ]:
            f = tk.Frame(sf, bg=C["row"],
                         highlightbackground=C["border"], highlightthickness=1)
            f.pack(side=sd, fill="x", expand=True,
                   padx=(0, 5) if sd == "left" else 0)
            hf = tk.Frame(f, bg=C["navy"]); hf.pack(fill="x")
            tk.Label(hf, text=f" Step {num}  {title}",
                     font=(FF, 8, "bold"), fg="white", bg=C["navy"],
                     anchor="w").pack(fill="x", padx=6, pady=3)
            tk.Label(f, text=desc, font=(FF, 8), fg=C["dim"],
                     bg=C["row"], anchor="w", justify="left", wraplength=240
                     ).pack(fill="x", padx=8, pady=(4, 6))

        af = tk.Frame(self, bg=C["panel"]); af.pack(fill="x", pady=(0, 7))
        _btn(af, "📤 Export", self._export, bg=C["navy"]).pack(side="left", padx=(0,5))
        _btn(af, "📥 Import", self._import, bg=C["blue"]).pack(side="left", padx=(0,5))
        _btn(af, "↺ Reset",  self._reset,  bg=C["row"],  fg=C["text"]).pack(side="left")
        self._xl_lbl = tk.Label(af, text="", font=(FF, 8),
                                 fg=C["green"], bg=C["panel"])
        self._xl_lbl.pack(side="right")

        ph = tk.Frame(self, bg=C["panel"]); ph.pack(fill="x", pady=(0, 4))
        tk.Label(ph, text="Current Route Order",
                 font=(FF, 9, "bold"), fg=C["navy"], bg=C["panel"]
                 ).pack(side="left")
        tk.Label(ph, text=" — select rows & use ▲▼ for fine adjustments",
                 font=(FF, 8), fg=C["dim"], bg=C["panel"]
                 ).pack(side="left")

        lf = tk.Frame(self, bg=C["panel"]); lf.pack(fill="both", expand=True)
        vsb = ttk.Scrollbar(lf, orient="vertical")
        self.lb = tk.Listbox(lf, yscrollcommand=vsb.set, selectmode="extended",
                              font=(FFC, 8), bg="#fff", fg=C["text"],
                              selectbackground=C["sel"], selectforeground=C["navy"],
                              activestyle="none", relief="flat",
                              highlightbackground=C["border"], highlightthickness=1,
                              height=6)
        vsb.configure(command=self.lb.yview)
        self.lb.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        bf = tk.Frame(self, bg=C["panel"]); bf.pack(fill="x", pady=(5, 0))
        _btn(bf, "▲ Up",   self._up,   bg=C["navy"]).pack(side="left", padx=(0, 4))
        _btn(bf, "▼ Down", self._down, bg=C["navy"]).pack(side="left")
        self._cnt = tk.Label(bf, text="0 images", font=(FF, 8),
                              fg=C["dim"], bg=C["panel"])
        self._cnt.pack(side="right")

    def load_folder(self, folder):
        self._items = []
        if folder and os.path.isdir(folder):
            for f in sorted(os.listdir(folder)):
                if re.search(r'_T\.jpe?g$', f, re.IGNORECASE):
                    self._items.append(os.path.join(folder, f))
        self._refresh()

    def get_ordered_paths(self): return list(self._items)

    def _export(self):
        if not self._items:
            messagebox.showwarning("No Images", "Load a Thermal folder first."); return
        if not _XL:
            messagebox.showerror("Missing", "pip install openpyxl"); return
        path = filedialog.asksaveasfilename(
            title="Save Route Order Excel", defaultextension=".xlsx",
            filetypes=[("Excel","*.xlsx")], initialfile="route_order.xlsx")
        if not path: return
        wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Route Order"
        thin = Side(style="thin", color="C8D6E5")
        bd   = Border(left=thin, right=thin, top=thin, bottom=thin)
        nf   = PatternFill("solid", fgColor="1E3A5F")
        alt  = PatternFill("solid", fgColor="F0F4F8")
        hf   = Font(name="Calibri", bold=True, color="FFFFFF", size=10)
        df   = Font(name="Calibri", size=10)
        for ci,(h,w) in enumerate(zip(["Route Order","Filename","Full Path"],[14,50,80]),1):
            cell=ws.cell(1,ci,h); cell.font=hf; cell.fill=nf; cell.border=bd
            cell.alignment=Alignment(horizontal="center",vertical="center")
            ws.column_dimensions[chr(64+ci)].width=w
        ws.row_dimensions[1].height=20
        for ri,fp in enumerate(self._items,1):
            fill=alt if ri%2==0 else PatternFill()
            for ci,val in enumerate([ri,os.path.basename(fp),fp],1):
                cell=ws.cell(ri+1,ci,val); cell.font=df; cell.fill=fill; cell.border=bd
                cell.alignment=Alignment(vertical="center",
                                          horizontal="center" if ci==1 else "left")
            ws.row_dimensions[ri+1].height=16
        ws.freeze_panes="A2"
        ws2=wb.create_sheet("Instructions"); ws2["A1"]="HOW TO REORDER:"
        ws2["A1"].font=Font(bold=True,size=12)
        for i,t in enumerate(["1. Go to 'Route Order' sheet.",
                               "2. Select all data rows (row 2+).",
                               "3. Cut & paste rows into your sequence.",
                               "4. Save the file.",
                               "5. Click 'Import from Excel' in the GUI.",
                               "","TIP: GUI reads FILENAME column top-to-bottom."],3):
            ws2[f"A{i}"]=t; ws2[f"A{i}"].font=Font(size=10)
        ws2.column_dimensions["A"].width=65
        wb.save(path)
        self._xl_path=path
        self._xl_lbl.configure(text=f"✓ {os.path.basename(path)}")
        if messagebox.askyesno("Exported",f"Saved to:\n{path}\n\nOpen now?"):
            import subprocess
            if sys.platform=="win32":    os.startfile(path)
            elif sys.platform=="darwin": subprocess.Popen(["open",path])
            else:                        subprocess.Popen(["xdg-open",path])

    def _import(self):
        if not _XL:
            messagebox.showerror("Missing","pip install openpyxl"); return
        init=os.path.dirname(self._xl_path) if self._xl_path else ""
        path=filedialog.askopenfilename(title="Select Route Order Excel",
            filetypes=[("Excel","*.xlsx *.xls")],
            initialdir=init or os.path.expanduser("~"))
        if not path: return
        try:
            wb=openpyxl.load_workbook(path,read_only=True,data_only=True)
            ws=wb["Route Order"] if "Route Order" in wb.sheetnames else wb.active
            new_order=[]; seen=set()
            for row in ws.iter_rows(min_row=2,values_only=True):
                if not row or row[1] is None: continue
                fname=str(row[1]).strip()
                if not fname or fname in seen: continue
                seen.add(fname)
                matched=(next((p for p in self._items if os.path.basename(p)==fname),None)
                         or next((p for p in self._items
                                  if os.path.basename(p).lower()==fname.lower()),None))
                if matched: new_order.append(matched)
            wb.close()
            if not new_order:
                messagebox.showerror("Import Failed",
                    "No matching filenames found.\n"
                    "Check 'Filename' column has exact _T.JPG names."); return
            # The imported sheet is the authoritative list: rows you deleted in
            # Excel stay deleted. (We deliberately do NOT re-append the leftover
            # images here — that was the old behaviour that made deleted rows
            # reappear at the end of the report.)
            dropped = len(self._items) - len(new_order)
            self._items=new_order; self._refresh()
            msg = f"✓ Imported: {os.path.basename(path)} — {len(new_order)} images"
            if dropped > 0:
                msg += f"  ({dropped} excluded)"
            self._xl_lbl.configure(text=msg)
        except Exception as e:
            messagebox.showerror("Import Error",f"Could not read file:\n{e}")

    def _refresh(self):
        self.lb.delete(0,"end")
        for i,p in enumerate(self._items):
            self.lb.insert("end",
                f"  {i+1:>3}.   {os.path.splitext(os.path.basename(p))[0]}")
        n=len(self._items)
        self._cnt.configure(text=f"{n} image{'s' if n!=1 else ''}")

    def _up(self):
        idxs=list(self.lb.curselection())
        if not idxs or idxs[0]==0: return
        for i in idxs: self._items[i-1],self._items[i]=self._items[i],self._items[i-1]
        self._refresh()
        for i in idxs: self.lb.selection_set(i-1)

    def _down(self):
        idxs=list(self.lb.curselection())
        if not idxs or idxs[-1]==len(self._items)-1: return
        for i in reversed(idxs):
            self._items[i],self._items[i+1]=self._items[i+1],self._items[i]
        self._refresh()
        for i in idxs: self.lb.selection_set(i+1)

    def _reset(self):
        self._items.sort(); self._refresh()
        self._xl_lbl.configure(text="Order reset to alphabetical")
