"""Shared PDF naming and Windows path limits. No GUI imports in headless exports."""
from __future__ import annotations

import json
import os
import re
from hashlib import sha256
from pathlib import Path


def ordered_trial_ids(keys):
    """Use the same natural order in the report, the counts and the hash."""
    ids = {key for key in keys if re.fullmatch(r"[LR][0-9]+", key)}
    return sorted(ids, key=lambda key: (key[0], int(key[1:]), key))


def _identifier(value: str, fallback: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip(" .") or fallback
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]", value.split(".")[0], re.I):
        value = "_" + value
    return value


def report_filename(patient_id: str, session_id: str, keys) -> str:
    ids = ordered_trial_ids(keys)
    left = sum(key.startswith("L") for key in ids)
    payload = json.dumps(ids, separators=(",", ":")).encode("utf-8")
    digest = sha256(payload).hexdigest()[:6]
    patient = _identifier(patient_id, "Patient")
    session = _identifier(session_id, "Session")
    return f"{patient}_{session}_{left}L_{len(ids) - left}R_{digest}.pdf"


def _units(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def _shorten(text: str, room: int) -> str:
    # A cut between UTF-16 surrogates drops the incomplete character.
    head = text.encode("utf-16-le")[:2 * room].decode("utf-16-le", "ignore")
    return head.rstrip(" ._") or "_"


def pdf_output_path(requested: str | Path) -> Path:
    """Preserve the folder, extension and selection suffix. Never reuse an existing file."""
    path = Path(requested)
    if not path.name:
        raise ValueError("Please choose a PDF filename.")
    # Resolve the directory alone. An oversized leaf can fail even a stat call.
    folder = path.parent.resolve()
    # Include the separator (even at a drive root), reserving one unit for NUL.
    prefix = _units(str(folder / "x")) - 1
    budget = min(254, 259 - prefix)
    extension = path.suffix if path.suffix.lower() == ".pdf" else ".pdf"
    stem = path.stem if path.suffix.lower() == ".pdf" else path.name
    selection = re.search(r"_\d+L_\d+R_[0-9a-f]{6}(?:_\d+)?$", stem)
    for index in range(1, 10001):
        suffix = (f"_{index}" if index > 1 else "") + extension
        name = stem + suffix
        if _units(name) > budget:
            # Shorten identifiers, never the limb counts or selection hash.
            tail = selection.group() if selection else "_" + sha256(stem.encode()).hexdigest()[:8]
            room = budget - _units(tail + suffix)
            if room < 1:
                raise ValueError("The PDF path is too long for Windows. Please choose a shorter folder.")
            head = _shorten(stem, room)
            if selection and room >= 3:
                # Within Reports, use the folder names to distinguish identifiers
                # that contain underscores. Give each a share of the budget.
                patient = _identifier(folder.parent.parent.name, "Patient")
                session = _identifier(folder.parent.name, "Session")
                if stem == f"{patient}_{session}{tail}":
                    p_room = min(_units(patient), max((room - 1) // 2, room - 1 - _units(session)))
                    head = _shorten(patient, p_room) + "_" + _shorten(session, room - 1 - p_room)
            name = head + tail + suffix
        candidate = folder / name
        if not os.path.lexists(candidate):
            return candidate
    raise FileExistsError("Too many reports with this filename. Please choose a different name.")


def choose_pdf_path(default, ask, warn) -> str:
    """Check both the suggestion and the user's final choice, including folder changes."""
    try:
        suggestion = str(pdf_output_path(default))
    except ValueError as error:
        warn(str(error))
        suggestion = "Report.pdf"
    while chosen := ask(suggestion):
        try:
            return str(pdf_output_path(chosen))
        except ValueError as error:
            warn(str(error))
            suggestion = "Report.pdf"
    return ""


def ask_pdf_filename(directory, name, title, filedialog, messagebox) -> str:
    """Adapter for the standalone tools' save dialogs."""
    def ask(suggestion):
        path = Path(suggestion)
        return filedialog.asksaveasfilename(
            initialdir=str(path.parent), initialfile=path.name, title=title,
            defaultextension=".pdf", filetypes=(("pdf files", "*.pdf"), ("all files", "*.*")),
        )

    return choose_pdf_path(Path(directory) / name, ask,
                           lambda message: messagebox.showwarning("PDF Export", message))
