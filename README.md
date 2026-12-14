# Gait Analysis Platform — Clinical Motion Analysis Workstation

[![Security Policy](https://img.shields.io/badge/Security-Strict%20Clinical%20Governance-teal)](#confidentiality--security-notice)
[![Repository Visibility](https://img.shields.io/badge/Visibility-Private-critical)](#confidentiality--security-notice)
[![Interface](https://img.shields.io/badge/UI-PySide6%20Qt-blue)](#system-architecture)
[![Python](https://img.shields.io/badge/Python-3.10%20%7C%203.11-success)](#installation--setup)

A hospital-grade clinical gait analysis and biomechanical motion visualization suite developed for Motion Analysis Centers (MAC). The platform automates data acquisition, auto-event labeling, kinematic/kinetic processing, and longitudinal case presentation reports across Qualisys Track Manager (QTM) and Vicon optical motion capture systems.

---

## Confidentiality & Security Notice

> **RESTRICTED ACCESS — CONFIDENTIAL HOSPITAL-GRADE APPLICATION**
>
> This repository is maintained as a **STRICTLY PRIVATE** repository. It contains proprietary biomechanical algorithms, clinical presentation software, and hospital workflow configurations.
>
> - **Patient Privacy**: Protected Health Information (PHI), patient records, medical videos, and raw clinical trials (`.qtm`, `.c3d`, `.GCD`, `.avi`) must **NEVER** be committed to version control.
> - **Security Governance**: All development must adhere to the policies documented in [docs/data-security.md](docs/data-security.md) and [docs/security.md](docs/security.md).
> - **Regulatory Disclaimer**: The platform features a security-conscious architecture; formal regulatory compliance (e.g., HIPAA, GDPR) requires institutional operational verification.

---

## Key Features

- **Modern PySide6 Workstation UI**: Clean, ergonomic medical desktop interface with responsive layout, Dark/Light theme switching, and real-time system monitors.
- **Automated Gait Event Labeling**: Accurate Foot Strike (FS) and Foot Off (FO) gait cycle detection using ground reaction forces and marker trajectories.
- **Force Plate Configuration**: Interactive 3D platform assignment, threshold tuning, and ground reaction force alignment.
- **Biomechanical Processing**: Seamless conversion of Vicon Nexus models to Qualisys, generating Gait Clinical Data (GCD) files with kinematics, kinetics, and EMG amplification.
- **Longitudinal Case Presentation (MAC_CasePresentation)**: Multi-session overlay visualization comparing pre- and post-intervention studies with automated clinical PDF reports.
- **Real-Time QTM Bridge**: Asynchronous telemetry streaming and camera control over QTM RT Protocol and gRPC.

---

## System Architecture

```text
[ Desktop Workstation UI (PySide6) ]
  ├── Dashboard & Patient Management
  ├── Static Calibration & Anthropometrics
  ├── Dynamic Trial Processing & Auto-Event Labeling
  ├── Force Plate Assignment & Thresholds
  └── MAC Case Presentation & PDF Reporting
              │
              ▼
[ Asynchronous Service Layer ]
  ├── GaitProcessingService (Background QThread Worker)
  ├── QTMBridgeService (Asyncio RT Protocol & gRPC)
  ├── EventDetectionService (Kinematic & Kinetic Event Engine)
  └── C3DService (Binary Marker & Analog Parser)
              │
              ▼
[ Biomechanical Computation Engines ]
  ├── Gait-lab-Vicon-to-QTM (Kinematics, Kinetics, EMG)
  ├── PAF Project Templates & AIM Models (Shriners_Model.qam)
  └── auto_event_trigger (Gait Cycle Segmentation)
              │
              ▼
[ Isolated Clinical Storage — OUTSIDE GIT ]
  └── /Data/ (Patient Trials: .qtm, .c3d, .GCD, .avi, Reports)
```

For complete technical specifications, see [docs/architecture.md](docs/architecture.md).

---

## Project Structure

```text
Shriners_Plugin/
│
├── app/                              # Core modern PySide6 desktop workstation
│   ├── config/                       # Settings, design tokens, and theme system
│   ├── services/                     # Asynchronous services (Gait, QTM, C3D, Events)
│   └── ui/                           # Windows, pages, dialogs, and components
│
├── Gait-lab-Vicon-to-QTM/            # Biomechanical kinematic/kinetic computation engine
│   ├── proto/                        # Protocol buffer definitions
│   ├── QTM_GRPC/                     # Embedded gRPC bridge bindings
│   └── Py3_DynamicMain.py            # Primary dynamic gait pipeline
│
├── MAC_CasePresentation/             # Clinical case reporting and comparison tool
│   ├── MAC_CasePresentation.py       # Longitudinal visualization application
│   └── *.py                          # Display and plotting configuration
│
├── QTM-GRPC/                         # Standalone QTM gRPC integration scripts
├── pre.bat                           # One-time Windows setup and dependency checks
├── run.bat                           # Daily workstation launcher
├── requirements.txt                  # Workstation and external processing packages
│
├── Shriners_Gait_Model_PAF_v1.0/     # Qualisys PAF project models & AIM models
│
├── tests/                            # Comprehensive component & regression tests
│
├── docs/                             # Engineering, security, and governance docs
│   ├── architecture.md               # Detailed system architecture
│   ├── security.md                   # Secret scanning and security controls
│   ├── data-security.md              # Patient privacy & clinical data segregation
│   └── github-security.md            # SSH configuration & GitHub protection rules
│
├── .env.example                      # Safe environment variable template
├── .gitattributes                    # Line ending normalization & binary rules
├── .gitignore                        # Comprehensive exclusions for clinical data & secrets
├── CONTRIBUTING.md                   # Developer workflow & commit standards
├── SECURITY.md                       # Vulnerability reporting procedure
└── README.md                         # Project documentation
```

---

## Installation & Setup

On Windows, install Miniconda or Anaconda first. Use a writable project folder. Install Qualisys Track Manager (QTM) for live capture and export.

**Step 1 — Initial setup:** Run [`pre.bat`](pre.bat). Wait for “Setup complete.” Internet access is needed for missing packages.

**Step 2 — Launch the application:** Run [`run.bat`](run.bat). Use this launcher every day. It does not install packages or start Conda.

For more control during development or troubleshooting, open an Anaconda Prompt in the project root (the folder containing `app.py`) and run these two commands in place of `run.bat`.

```bat
conda activate python-example
python app.py
```

This keeps the console open so you can read logs and tracebacks, change environment variables, and restart the app after editing the code. Run `pre.bat` once before using either launch method.

### What setup does

- Creates the `python-example` Conda environment with Python 3.11 if needed, or uses an existing Python 3.10/3.11 environment of that name. It checks [requirements.txt](requirements.txt), installs missing or incompatible packages, verifies imports and records the interpreter location in the ignored file `.env.python-example`.
- Uses `ezc3d` for C3D support and `olefile` for QTM recording metadata.
- Installs **pywin32 306 or newer** in `python-example` for the AMTI Optima exporter, `prepare_optima_export.py`. Setup verifies `pythoncom`, `pywintypes` and `StgOpenStorage`, then prints the installed pywin32 version and DLL path. The exporter uses this same external interpreter.
- Checks NumPy, gRPC, the gRPC tools, protobuf and the generated bridge bindings separately in QTM’s bundled Python. Offline use is available when QTM is absent.
- Copies `.env.example` to `.env` only if missing. Keep local settings and credentials out of Git. Review the template’s QTM ports and `PATIENTS_DATA_LOCATION` for integrations that use it. In the workstation, configure **Settings → File Paths → Patients Data Location** for your data folder.

### Python library inventory

Verified on Windows on 14 December 2026. These snapshots include all Python distributions visible to each interpreter, including indirect dependencies, packaging tools and pre-existing packages. Setup uses compatible versions from `requirements.txt` and the QTM checks in `pre.bat`. These lists record the tested machine and do not pin future installations.

Each setup run refreshes two local, Git-ignored inventory files in the project folder. They contain package names and versions only, with no patient data or environment paths.

#### Workstation and Optima — Conda `python-example`, Python 3.11.18

Local inventory file `.env.python-example-packages.txt`. The workstation, gait engine and external AMTI export helper share this interpreter. Tkinter comes with Python and Tk. The `pywin32` distribution provides `pythoncom` and `pywintypes`. The existing `c3d` package is listed for completeness. The processing code imports `ezc3d`.

| Purpose | Installed libraries and versions |
| --- | --- |
| Desktop UI | PySide6 6.12.1, PySide6_Addons 6.12.1, PySide6_Essentials 6.12.1, PySide6_Pdf 6.12.1.140, PySide6_WebEngine 6.12.1.140, shiboken6 6.12.1 |
| Gait processing and data files | numpy 2.4.6, scipy 1.17.1, pandas 3.1.2, ezc3d 1.7.2, c3d 0.6.0, olefile 0.47, lxml 6.2.1, xlrd 2.0.2 |
| Windows COM and AMTI Optima | **pywin32 312** |
| QTM client and gRPC | qtm-rt 3.1.0, grpcio 1.86.0, grpcio-tools 1.86.0, protobuf 7.37.0 |
| Plots and reports | matplotlib 3.11.2, reportlab 5.1.3, contourpy 1.3.3, cycler 0.12.1, fonttools 4.69.1, kiwisolver 1.5.1, pillow 13.0.0, pyparsing 3.3.3 |
| Runtime support | charset-normalizer 3.5.3, python-dateutil 4.0.0, typing_extensions 4.16.0, tzdata 2026.6 |
| Packaging | packaging 26.3, pip 26.2.2, setuptools 84.2.1, wheel 0.48.0 |

#### QTM bundled `python.exe` — Python 3.14.3

Local inventory file `.env.qtm-packages.txt`. QTM supplies its own `qtm` scripting API inside the host application. The Optima exporter runs outside that host, so setup installs pywin32 in Conda only.

| Purpose | Installed libraries and versions |
| --- | --- |
| Bridge dependencies checked by setup | grpcio 1.86.0, grpcio-tools 1.86.0, protobuf 7.37.0, numpy 2.5.5 |
| Runtime support | typing_extensions 4.16.0 |
| Packaging | packaging 26.0, pip 26.0.1, setuptools 82.0.1, wheel 0.46.3 |

### QTM and PAF configuration

1. Enable the real-time protocol in QTM for live capture. In **Project Options → Miscellaneous → Scripting**, select Python and enable [QTM-GRPC/startup_tools.py](QTM-GRPC/startup_tools.py) from this checkout. See the [scripting notes](QTM-GRPC/README.md) for optional menus.
2. For PAF, set **Project Options → Miscellaneous → Folder Options → Command Prompt** to `C:\Windows\System32\cmd.exe`. Keep the project’s template directory in place. The Optima export helper expects the session folder as its working directory and the local QTM HTTP scripting API on port 7979.
3. For a nonstandard QTM installation, set the Windows environment variable `QTM_PYTHON` to the full path of its bundled `python.exe` and rerun `pre.bat`. The default is `%ProgramFiles%\Qualisys\Qualisys Track Manager\python.exe`.

### Troubleshooting

- If Conda is missing, run `pre.bat` from the Miniconda or Anaconda Prompt. Confirm creation if Conda prompts. If the named environment uses an unsupported Python version, have it migrated to Python 3.11 first.
- If the exporter reports `No module named 'pythoncom'`, run `pre.bat` in the checkout used by QTM and look for the pywin32 verification message. Use the bundled Optima launcher so it reads the verified environment path. No separate `pythoncom` installation is needed.
- For a QTM permission error, close QTM and run `pre.bat` as administrator under the same Windows account, or have IT install the QTM dependencies. A user-site installation may be invisible to QTM’s embedded interpreter.
- Rerun `pre.bat` after moving the environment, installing QTM, changing requirements or seeing a missing dependency message. It preserves an existing `.env`. The older `req.txt` snapshots contain machine-specific build paths and are not setup inputs.

---

## Running the Application

For daily use, double-click **run.bat**. The commands below are optional developer entry points for the configured `python-example` environment.

### Equivalent module entry point for the workstation
```bash
python -m app.main
```

### Launching MAC Case Presentation:
```bash
python MAC_CasePresentation/MAC_CasePresentation.py
```

### Launching Biomechanical Processing Engine Directly:
```bash
python Gait-lab-Vicon-to-QTM/GUI.py
```

---

## Testing & Quality Assurance

For development, use the `python-example` environment with pytest installed. Run the comprehensive automated test suite:
```bash
# Run all tests using Conda Python
pytest tests/ -v

# Or run individual component test suites:
python -m unittest tests/test_all_components.py
python -m unittest tests/test_theme_toggle.py
python -m unittest tests/test_patients_data_location.py
```

---

## Security & Governance Documentation

- **[docs/security.md](docs/security.md)**: Secret scanning, push protection, and credential avoidance.
- **[docs/data-security.md](docs/data-security.md)**: Protected Health Information (PHI) segregation and clinical data policies.
- **[docs/github-security.md](docs/github-security.md)**: SSH setup, branch protection, and access control.
- **[SECURITY.md](SECURITY.md)**: Responsible vulnerability disclosure.
- **[CONTRIBUTING.md](CONTRIBUTING.md)**: Git branch naming, PR reviews, and coding standards.

---

## Authors & Acknowledgments

- **Shriners Hospitals for Children**: Motion Analysis Centers network (Montreal, Philadelphia, Chicago, Lexington, Greenville, Salt Lake City).
- **Core Contributors**: Motion Analysis Center clinical engineers, biomechanists, and software teams.
