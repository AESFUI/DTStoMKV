"""Linux front end using only Tk and themed ttk controls."""
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

from .gui import BUTTONS, CHECKS, CHOICES, LABELS, TITLE, Controller


class Window:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title(TITLE)
        self.root.geometry("820x662")
        self.root.minsize(735, 607)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)
        self.controller = Controller(self)
        self.fields = {}
        self.variables = {}
        self.updating = False
        form = ttk.Frame(self.root, padding=(12, 10, 12, 0))
        form.grid(row=0, column=0, sticky="ew")
        self.rows = [ttk.Frame(form) for _ in range(16)]
        for key, value in self.controller.values.items():
            if key in CHECKS:
                var = tk.BooleanVar(value=value)
                field = ttk.Checkbutton(form, text=CHECKS[key], variable=var)
            elif key in CHOICES:
                var = tk.StringVar(value=CHOICES[key][value])
                field = ttk.Combobox(form, values=list(CHOICES[key].values()), textvariable=var,
                                     state="readonly", width=8)
            else:
                var = tk.StringVar(value=value)
                field = ttk.Entry(form, textvariable=var, width=8)
            var.trace_add("write", lambda *_, name=key: self.changed(name))
            self.fields[key], self.variables[key] = field, var
        for key, text in BUTTONS.items():
            self.fields[key] = ttk.Button(form, text=text, command=lambda name=key: self.controller.click(name))
        for key, text in LABELS.items():
            self.fields[key] = ttk.Label(form, text=text, width=1)
        self.fields["progress"] = ttk.Progressbar(form, maximum=1000)
        self.log = scrolledtext.ScrolledText(self.root, wrap="word", height=5, width=40, state="disabled")
        self.log.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 10))
        self.log.bind("<ButtonPress>", self.pause)
        self.log.bind("<KeyPress>", self.pause)
        self.log.vbar.bind("<ButtonPress-1>", self.pause)
        self.log.vbar.bind("<ButtonRelease-1>", self.scroll)
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>", "<Down>", "<Next>", "<End>"):
            self.log.bind(event, self.scroll)
        self.log.bind("<Control-End>", self.resume)
        self.controller.refresh()
        self.root.protocol("WM_DELETE_WINDOW", self.controller.close)
        self.timer = self.root.after(50, self.tick)

    def changed(self, key):
        if self.updating:
            return
        value = self.variables[key].get()
        if key in CHOICES:
            value = next(k for k, label in CHOICES[key].items() if label == value)
        self.controller.change(key, value)

    def set(self, key, value):
        if key in self.variables:
            self.updating = True
            try:
                self.variables[key].set(CHOICES[key][value] if key in CHOICES else value)
            finally:
                self.updating = False
        elif key == "progress":
            self.fields[key]["value"] = value
        else:
            self.fields[key]["text"] = value

    def enable(self, key, enabled):
        self.fields[key].state(["!disabled" if enabled else "disabled"])

    def layout(self):
        for field in self.fields.values():
            field.grid_forget()
        for frame in self.rows:
            frame.pack_forget()
            for col in range(6):
                frame.columnconfigure(col, weight=0, minsize=0)
        for frame, row in zip(self.rows, self.controller.rows()):
            if row[0][0] == "log":
                break
            frame.pack(fill="x", pady=3)
            for col, (key, width) in enumerate(row):
                frame.columnconfigure(col, minsize=max(0, width), weight=max(0, -width))
                field = self.fields[key]
                field.grid(in_=frame, row=0, column=col, padx=(0, 6), sticky="ew")
                field.tkraise()

    def browse(self, kind, current):
        if kind == "folder":
            return filedialog.askdirectory(parent=self.root)
        if kind == "output":
            return filedialog.asksaveasfilename(parent=self.root, initialfile=current,
                                               defaultextension=".mkv", filetypes=[("Matroska", "*.mkv")])
        filters = {"cue": [("CUE", "*.cue *.CUE")], "image": [("Изображения", "*.jpg *.jpeg *.png *.webp")],
                   "video_file": [("Видео", "*.mkv *.mp4 *.mov *.avi *.webm *.m4v *.mpg *.mpeg *.ts *.m2ts *.wmv")]}
        return filedialog.askopenfilename(parent=self.root, filetypes=filters.get(kind, []) + [("Все файлы", "*")])

    def pause(self, event):
        self.controller.assign("follow", False)

    def scroll(self, event):
        self.pause(event)
        self.root.after_idle(self.check_bottom)

    def check_bottom(self):
        if self.log.yview()[1] >= 1 and not self.log.tag_ranges("sel"):
            self.controller.assign("follow", True)

    def resume(self, event):
        self.log.tag_remove("sel", "1.0", "end")
        self.controller.assign("follow", True)
        return "break"

    def bottom(self):
        self.log.see("end")

    def append(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.configure(state="disabled")
        if self.controller.values["follow"]:
            self.bottom()

    def clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def error(self, text):
        messagebox.showerror("Ошибка", text, parent=self.root)

    def tick(self):
        self.timer = self.root.after(50, self.tick)
        self.controller.pump()

    def destroy(self):
        self.root.after_cancel(self.timer)
        self.root.destroy()

    def run(self):
        self.root.mainloop()
