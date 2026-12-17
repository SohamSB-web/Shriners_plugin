"""Export a QTM session to C3D from copies whose unconfigured analog force plates are switched off.

Started without a window by prepare_optima_export.bat. The recordings are only read.
"""

import ctypes
import json
import msvcrt
import os
from pathlib import Path
import shutil
import struct
import sys
import time
from tempfile import TemporaryDirectory
import traceback
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

import pythoncom


# A generic analog plate that was never set up: no size, location, type, board or
# calibration. QTM cannot calculate force from it. It reports "The force plate
# 'Force-plate 1' has incorrect analog channels and will be disabled." for every trial.
UNCONFIGURED = {
    "Force Plate Width": bytes(8),
    "Force Plate Length": bytes(8),
    "Force Plate Corners XYZ": struct.pack("<I", 4) + bytes(96),
    "Force Plate Type": bytes(4),
    "Force Plate Model": bytes(4),
    "Board Number": bytes(4),
    "Board Index": bytes(4),
    "Channels": struct.pack("<7I", 6, 0, 1, 2, 3, 4, 5),
    "Calibration Matrix": struct.pack("<I", 36) + bytes(288),
}


def _schema(metadata):
    """Class and property names by ID. QTM numbers the properties differently in each file."""
    count = struct.unpack_from("<I", metadata)[0]
    cursor = 8
    classes = {}
    for identifier in range(1, count + 1):
        size = struct.unpack_from("<I", metadata, cursor)[0]
        classes[identifier] = _ascii(metadata[cursor + 4:cursor + 4 + size])
        cursor += 4 + size
        cursor += 8 + struct.unpack_from("<I", metadata, cursor)[0]
    count = struct.unpack_from("<I", metadata, cursor)[0]
    cursor += 8
    properties = {}
    for identifier in range(1, count + 1):
        size = struct.unpack_from("<I", metadata, cursor)[0]
        properties[identifier] = _ascii(metadata[cursor + 4:cursor + 4 + size])
        cursor += 4 + size + 5
        cursor += 4 + struct.unpack_from("<I", metadata, cursor)[0] + 20
    if cursor != len(metadata):
        raise ValueError("Unsupported QTM settings schema")
    return classes, properties


def _ascii(raw):
    if not raw.endswith(b"\0"):
        raise ValueError("Invalid QTM settings schema")
    return raw[:-1].decode("latin-1")


def _text(raw):
    if len(raw) < 6 or len(raw) != 6 + 2 * struct.unpack_from("<I", raw)[0]:
        raise ValueError("Invalid QTM settings text")
    return raw[4:-2].decode("utf-16-le")


def _items(data, classes, properties, wanted, name_field):
    """Yield (class name, {property: (offset, value)}) for the named items of the wanted classes."""
    for identifier in (key for key, name in classes.items() if name in wanted):
        prefix = struct.pack("<I", identifier)
        start = data.find(prefix)
        while start >= 0:
            fields = _fields(data, start, properties)
            if fields and name_field in fields:
                yield classes[identifier], fields
            start = data.find(prefix, start + 1)


def _fields(data, start, properties):
    if start + 12 > len(data):
        return None
    count = struct.unpack_from("<I", data, start + 8)[0]
    if not 2 <= count <= 64:
        return None
    fields = {}
    cursor = start + 12
    for _ in range(count):
        if cursor + 8 > len(data):
            return None
        identifier, size = struct.unpack_from("<II", data, cursor)
        cursor += 8
        name = properties.get(identifier)
        if name is None or name in fields or cursor + size > len(data):
            return None
        fields[name] = (cursor, data[cursor:cursor + size])
        cursor += size
    return fields


def _force_flag_offsets(metadata, data):
    """Flags of enabled, never configured analog plates, and whether a usable plate has recorded data."""
    classes, properties = _schema(metadata)
    plates = []
    wanted = {name for name in classes.values() if name.startswith("ForcePlateSettings")}
    for kind, fields in _items(data, classes, properties, wanted, "Input Device Name"):
        enabled = fields.get("Utilized", (0, b""))
        if enabled[1] not in (b"\0", b"\1"):
            raise ValueError("Invalid QTM force plate settings")
        placeholder = kind == "ForcePlateSettingsAnalog" and all(
            fields.get(name, (0, None))[1] == value for name, value in UNCONFIGURED.items()
        )
        plates.append((_text(fields["Input Device Name"][1]), enabled, placeholder))

    offsets = [offset for _, (offset, flag), placeholder in plates if placeholder and flag == b"\1"]
    recorded = {
        _text(fields["Force Label"][1])
        for _, fields in _items(data, classes, properties, {"ForceDataSeries"}, "Force Label")
    }
    usable = any(name in recorded for name, (_, flag), placeholder in plates if not placeholder and flag == b"\1")
    return offsets, usable


def _fix_export_recording(path):
    # Only called on a staged copy. The original recordings are opened for copying only.
    root = pythoncom.StgOpenStorage(str(path), None, 0x12)
    measurement = root.OpenStorage("Measurement NBC", None, 0x12)
    metadata = measurement.OpenStream("Metadata", None, 0x12)
    settings = measurement.OpenStream("Data Items", None, 0x12)
    before = settings.Read(settings.Stat(1)[2])
    try:
        offsets, usable = _force_flag_offsets(metadata.Read(metadata.Stat(1)[2]), before)
    except (ValueError, struct.error) as error:
        # An unknown settings layout must not block the export: QTM handles it as recorded.
        return "kept recorded settings", f"force plate settings could not be checked ({error})"
    problem = "" if usable else "no force plate data was recorded, so there will be no joint moments or powers"
    if not offsets:
        return "kept recorded settings", problem
    expected = bytearray(before)
    for offset in offsets:
        expected[offset] = 0
        settings.Seek(offset, 0)
        settings.Write(b"\0")
    settings.Commit(0)
    measurement.Commit(0)
    root.Commit(0)
    settings.Seek(0, 0)
    if settings.Read(len(before)) != expected:
        raise OSError("QTM force settings verification failed")
    return "switched off the unconfigured analog plate", problem


def prepare_export_copies(session_xml, staged):
    """Copy the ticked recordings to ``staged`` and correct the copies. Returns problems to report."""
    session_xml = session_xml.resolve(strict=True)
    folder = session_xml.parent
    session = next(ET.parse(session_xml).iter("Session"), None)
    if session is None:
        raise ValueError("No QTM Session found in session.xml")
    recordings = {}
    for item in session.findall("Measurement"):
        if item.findtext("Fields/Used", "true").strip().lower() in {"false", "0", "no"}:
            continue
        name = item.get("Filename", "")
        source = (folder / name).resolve()
        if Path(name).name != name or source.parent != folder or source.suffix.lower() != ".qtm":
            raise ValueError(f"Invalid local QTM measurement: {name!r}")
        if not source.is_file():
            raise FileNotFoundError(f"Measurement is missing: {name}")
        recordings[name] = source
    if not recordings:
        raise ValueError("No checked QTM recordings in this session")

    problems = []
    for name, source in recordings.items():
        copy = staged / name
        shutil.copy2(source, copy)
        try:
            action, problem = _fix_export_recording(copy)
        except (OSError, pythoncom.com_error) as error:
            raise RuntimeError(f"{name}: the copy could not be prepared ({error})") from error
        print(f"{name}: {action}")
        if problem:
            problems.append(f"{name}: {problem}")
    return problems


def _qtm_json(path, *args):
    url = f"http://127.0.0.1:7979/api/{path}"
    request = Request(url)
    if path.startswith("scripting/"):
        request = Request(url, data=json.dumps(args).encode(), headers={"Content-Type": "application/json"})
    deadline = time.monotonic() + 15
    while True:
        try:
            with urlopen(request, timeout=60) as response:
                payload = response.read()
            break
        except HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            if "main application window to be enabled" not in detail:
                raise RuntimeError(f"QTM could not complete the requested operation: {detail}") from error
            # QTM may still be closing its own processing window.
            if time.monotonic() > deadline:
                raise RuntimeError("Dismiss the open dialog in QTM, then run Start Processing again.") from error
            time.sleep(0.5)
        except URLError as error:
            raise RuntimeError("The QTM scripting service is unavailable. Check that QTM is open and REST is enabled.") from error
    return json.loads(payload) if payload else None


def _file(method, *args):
    return _qtm_json(f"scripting/qtm/file/{method}/", *args)


def export_c3ds(folder, project):
    """Export every recording in ``folder`` to a C3D beside it, through the running QTM."""
    active = _qtm_json("v1/project").get("ProjectDirectory")
    if not active or Path(active).resolve() != project:
        raise ValueError("Open this Shriners project in QTM before starting export.")

    previous = None
    if _file("is_open"):
        if _file("is_dirty"):
            raise ValueError("Save or close the open QTM recording before starting this export.")
        previous = Path(_file("get_path") or "")
        if not previous.is_file():
            raise ValueError("Close QTM preview before starting this export.")
        _file("close")

    try:
        for recording in sorted(folder.glob("*.qtm")):
            if _file("is_open"):
                raise RuntimeError("Another measurement was opened in QTM during export.")
            _file("open", str(recording))
            try:
                if Path(_file("get_path") or "").resolve() != recording:
                    raise RuntimeError(f"QTM did not open the intended copy of {recording.name}")
                c3d = recording.with_suffix(".c3d")
                _file("export_c3d", str(c3d))
                if not c3d.is_file() or c3d.stat().st_size < 512:
                    raise ValueError(f"QTM did not write a complete export for {recording.name}")
                with c3d.open("rb") as stream:
                    prefix = stream.read(2)
                if len(prefix) != 2 or prefix[0] < 2 or prefix[1] != 0x50:
                    raise ValueError(f"Invalid C3D header for {recording.name}")
                print(f"Exported {c3d.name}", flush=True)
            finally:
                if _file("is_open") and Path(_file("get_path") or "").resolve() == recording and not _file("is_dirty"):
                    _file("close")
    finally:
        if previous and not _file("is_open"):
            _file("open", str(previous))


def publish_c3ds(source, session):
    """Replace the session's C3Ds once every trial has exported, so a failure leaves the old set."""
    exports = sorted(source.glob("*.c3d"))
    for c3d in exports:
        target = session / c3d.name
        if target.exists():
            try:
                with target.open("r+b"):
                    pass
            except OSError as error:
                raise RuntimeError(f"{c3d.name} is open in another program. Close it and start processing again.") from error
    with TemporaryDirectory(prefix=".c3d-", dir=session) as directory:
        for c3d in exports:
            shutil.copyfile(c3d, Path(directory) / c3d.name)
        for c3d in exports:
            os.replace(Path(directory) / c3d.name, session / c3d.name)


def main(session_xml, work):
    project = Path(__file__).resolve().parents[1]
    session_xml = session_xml.resolve(strict=True)
    # QTM's active measurement is shared by all export requests.
    with (work / ".export.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError("A C3D export is already running. Wait for it to finish.") from error
        with TemporaryDirectory(prefix=".export-", dir=work) as directory:
            folder = Path(directory).resolve()
            problems = prepare_export_copies(session_xml, folder)
            export_c3ds(folder, project)
            publish_c3ds(folder, session_xml.parent)
    print(f"C3D files saved in {session_xml.parent}")
    return problems


def _report(message, icon):
    print(message, flush=True)
    if not os.environ.get("SHRINERS_NO_PAUSE"):
        # MB_SETFOREGROUND: there is no other window to show that something needs attention.
        ctypes.windll.user32.MessageBoxW(None, message, "Shriners C3D export", icon | 0x10000)


def run(session_xml):
    work = Path(os.environ["LOCALAPPDATA"]) / "Shriners" / "QTM Export"
    work.mkdir(parents=True, exist_ok=True)
    log = work / "export.log"
    with log.open("w", encoding="utf-8") as stream:
        sys.stdout = sys.stderr = stream
        try:
            problems = main(session_xml, work)
        except Exception as error:
            traceback.print_exc()
            _report(f"The C3D files were not updated.\n\n{error}\n\nDetails: {log}", 0x10)
            return 1
        if problems:
            _report("The C3D files were saved, but check these trials:\n\n" + "\n".join(problems), 0x30)
    if not os.environ.get("SHRINERS_NO_PAUSE"):
        os.startfile(session_xml.parent)
    return 0


if __name__ == "__main__":
    sys.exit(run(Path(sys.argv[1])))
