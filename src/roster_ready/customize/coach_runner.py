"""Local desktop form for running the MLB decision-model CLI."""

import json
import subprocess
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from uuid import uuid4

from roster_ready.decision_model import validate_scenario

ROOT = Path.cwd()
CUSTOM_DATA = ROOT / "data" / "customize"


def read_json(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Choose a JSON file containing a single object.")
    return value


def prepare_run(snapshot, scenario, run_dir):
    """Persist exactly the inputs used and return CLI arguments, without a shell."""
    validate_scenario(snapshot, scenario)
    run_dir.mkdir(parents=True, exist_ok=False)
    snapshot_path = run_dir / "snapshot.json"
    snapshot_path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    scenario_path = run_dir / "scenario.json"
    scenario_path.write_text(json.dumps(scenario, indent=2), encoding="utf-8")
    report_path = run_dir / "report.json"
    return [
        sys.executable,
        "-m",
        "roster_ready.decision_model",
        str(snapshot_path),
        str(scenario_path),
        "--output",
        str(report_path),
    ]


def powershell_command(args):
    return "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in args)


def summarize(report, names):
    delta = report["difference_from_baseline"]
    low, high = delta["interval90"]
    lines = [
        report["verdict"],
        f"Estimated runs vs. baseline: {delta['expected_runs']:+.3f} "
        f"(90% interval {low:+.3f} to {high:+.3f})",
        f"Batting {delta['batting_runs']:+.3f}  |  Fielding {delta['fielding_runs']:+.3f}",
        "",
        "Proposed lineups",
    ]
    for game in report["optimized"]["schedule"]:
        lineup = ", ".join(f"{pos}: {names[pid]}" for pos, pid in game["lineup"].items())
        lines.append(f"{game['date']} · {game['game_id']} · {lineup}")
    return "\n".join(lines)


class CoachRunner:
    def __init__(self, window):
        self.window = window
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.busy = False
        self.snapshot = None
        self.preset = {}
        window.title("MLB lineup simulator")
        window.geometry("940x740")
        frame = ttk.Frame(window, padding=16)
        frame.pack(fill="both", expand=True)
        toolbar = ttk.Frame(frame)
        toolbar.pack(fill="x")
        ttk.Button(toolbar, text="Open snapshot…", command=self.open_snapshot).pack(side="left")
        ttk.Button(toolbar, text="Load scenario…", command=self.open_scenario).pack(
            side="left", padx=8
        )
        self.context = tk.StringVar(value="Open a dated MLB snapshot to begin.")
        ttk.Label(frame, textvariable=self.context).pack(anchor="w", pady=8)
        self.form = ttk.Frame(frame)
        self.form.pack(fill="x")
        self.form_fields = ttk.Frame(self.form)
        self.form_fields.pack(fill="x")
        controls = ttk.Frame(frame)
        controls.pack(fill="x", pady=8)
        ttk.Label(controls, text="Games").pack(side="left", padx=(10, 0))
        self.games = ttk.Spinbox(controls, from_=1, to=1, width=5)
        self.games.set(1)
        self.games.pack(side="left", padx=6)
        self.run_button = ttk.Button(
            controls, text="Run simulation", command=self.run, state="disabled"
        )
        self.run_button.pack(side="right")
        self.command = tk.StringVar()
        ttk.Entry(frame, textvariable=self.command, state="readonly").pack(fill="x")
        ttk.Button(frame, text="Copy PowerShell command", command=self.copy_command).pack(
            anchor="w", pady=6
        )
        output_frame = ttk.Frame(frame)
        output_frame.pack(fill="both", expand=True)
        self.output = tk.Text(output_frame, height=12, wrap="word", state="disabled")
        scrollbar = ttk.Scrollbar(output_frame, command=self.output.yview)
        self.output.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.output.pack(side="left", fill="both", expand=True)
        demo = CUSTOM_DATA / "generated" / "yankees_20250701.json"
        if demo.is_file():
            self.load_snapshot(demo)
            self.load_scenario(CUSTOM_DATA / "scenarios" / "short_scenario.json")

    def show(self, value):
        self.output.configure(state="normal")
        self.output.delete("1.0", "end")
        self.output.insert("1.0", value)
        self.output.configure(state="disabled")

    def copy_command(self):
        if self.command.get():
            self.window.clipboard_clear()
            self.window.clipboard_append(self.command.get())

    def choose_file(self, title):
        return filedialog.askopenfilename(
            title=title, initialdir=CUSTOM_DATA, filetypes=[("JSON files", "*.json")]
        )

    def open_snapshot(self):
        if not self.busy and (path := self.choose_file("Open user or MLB snapshot")):
            try:
                self.load_snapshot(path)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                messagebox.showerror("Snapshot could not be opened", str(exc))

    def load_snapshot(self, path):
        snapshot = read_json(path)
        if (
            snapshot.get("schema_version") != 2
            or not snapshot.get("games")
            or not snapshot.get("players")
            or not snapshot.get("positions")
        ):
            raise ValueError(
                "Choose a version-2 snapshot with players, positions and scheduled games."
            )
        self.snapshot = snapshot
        self.preset = {}
        self.render_form()

    def open_scenario(self):
        if not self.snapshot or self.busy:
            return
        if path := self.choose_file("Open scenario for the selected snapshot"):
            try:
                self.load_scenario(path)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                messagebox.showerror("Scenario does not fit this snapshot", str(exc))

    def load_scenario(self, path):
        preset = read_json(path)
        validate_scenario(self.snapshot, preset)
        self.preset = preset
        self.render_form()

    def render_form(self):
        snapshot, preset = self.snapshot, self.preset
        for child in self.form_fields.winfo_children():
            child.destroy()
        self.names = {p["id"]: p["name"] for p in snapshot["players"]}
        self.labels = {pid: f"{name} ({pid})" for pid, name in self.names.items()}
        self.ids = {label: pid for pid, label in self.labels.items()}
        self.baseline = {}
        for i, pos in enumerate(snapshot["positions"]):
            row, col = divmod(i, 3)
            ttk.Label(self.form_fields, text=pos).grid(row=row, column=2 * col, padx=4, pady=3)
            values = [self.labels[p["id"]] for p in snapshot["players"] if pos in p["eligible"]]
            picker = ttk.Combobox(self.form_fields, values=values, state="readonly", width=24)
            picker.set(self.labels.get(preset.get("baseline", {}).get(pos), ""))
            picker.grid(row=row, column=2 * col + 1, sticky="ew", padx=4)
            self.baseline[pos] = picker
        row = (len(self.baseline) + 2) // 3
        self.roster_lists = {}
        for col, (key, label) in enumerate(
            (("unavailable", "Unavailable"), ("fixed_elsewhere", "Starting at other positions"))
        ):
            ttk.Label(self.form_fields, text=label).grid(
                row=row, column=col * 3, columnspan=3, sticky="w", pady=(8, 2)
            )
            picker = tk.Listbox(
                self.form_fields, height=6, selectmode="multiple", exportselection=False
            )
            for idx, (pid, text) in enumerate(self.labels.items()):
                picker.insert("end", text)
                if pid in preset.get(key, []):
                    picker.selection_set(idx)
            picker.grid(row=row + 1, column=col * 3, columnspan=3, sticky="ew", padx=4)
            self.roster_lists[key] = picker
        self.games.configure(to=len(snapshot["games"]))
        self.games.set(preset.get("game_limit", 1))
        team = snapshot.get("team", "Custom roster")
        start, end = snapshot["as_of"], snapshot["end"]
        self.context.set(
            f"Team {team} · {start} to {end} · {len(snapshot['games'])} scheduled games"
        )
        extras = set(preset) & {
            "available_from",
            "max_starts",
            "prior_starts",
            "locked",
            "unavailable_by_game",
        }
        self.command.set("")
        self.show(
            "Choose the baseline starter for each position. Click names to toggle availability."
            + (
                "\nRules kept from the loaded scenario: " + ", ".join(sorted(extras))
                if extras
                else ""
            )
        )
        self.run_button.configure(state="normal")

    def run(self):
        try:
            if any(not picker.get() for picker in self.baseline.values()):
                raise ValueError("Choose a baseline starter for every modeled position.")
            scenario = dict(
                self.preset,
                name="Coach runner",
                game_limit=int(self.games.get()),
                baseline={pos: self.ids[picker.get()] for pos, picker in self.baseline.items()},
            )
            for key, picker in self.roster_lists.items():
                scenario[key] = [self.ids[picker.get(i)] for i in picker.curselection()]
            args = prepare_run(
                self.snapshot, scenario, CUSTOM_DATA / "generated" / "ui_runs" / uuid4().hex
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            messagebox.showerror("Check the simulation inputs", str(exc))
            return
        self.command.set(powershell_command(args))
        self.busy = True
        self.run_button.configure(state="disabled")
        self.show("Running the simulation…")
        future = self.worker.submit(
            subprocess.run,
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=ROOT,
        )
        self.window.after(100, self.finish, future, Path(args[-1]))

    def finish(self, future, report_path):
        if not future.done():
            self.window.after(100, self.finish, future, report_path)
            return
        self.busy = False
        self.run_button.configure(state="normal")
        try:
            result = future.result()
            if result.returncode:
                detail = (result.stderr or result.stdout).strip().splitlines()
                self.show(
                    "Simulation could not complete.\n"
                    + (detail[-1] if detail else "No report was generated.")
                )
                return
            self.show(
                summarize(read_json(report_path), self.names) + f"\n\nFull report: {report_path}"
            )
        except (OSError, ValueError) as exc:
            self.show(str(exc))


if __name__ == "__main__":
    app = tk.Tk()
    CoachRunner(app)
    app.mainloop()
