"""Collect runtime dependency license files and Qt's upstream notices."""

from __future__ import annotations

import argparse
from collections import deque
import importlib.metadata
import json
from pathlib import Path
import re
import shutil
import sys
import tomllib

from packaging.requirements import Requirement


def normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def collect(output: Path) -> dict:
    root = Path(__file__).resolve().parents[1]
    with (root / "pyproject.toml").open("rb") as source:
        metadata = tomllib.load(source)["project"]
    distributions = {
        normalized(dist.metadata["Name"]): dist
        for dist in importlib.metadata.distributions()
        if dist.metadata.get("Name")
    }
    selected: dict[str, set[str]] = {}
    pending = deque()

    def include(requirement_text: str, extras: set[str]) -> None:
        requirement = Requirement(requirement_text)
        if requirement.marker and not any(
            requirement.marker.evaluate({"extra": extra}) for extra in (extras or {""})
        ):
            return
        name = normalized(requirement.name)
        requested = set(requirement.extras)
        is_new = name not in selected
        current = selected.setdefault(name, set())
        if is_new or not requested.issubset(current):
            current.update(requested)
            pending.append((name, current.copy()))

    for requirement in metadata.get("dependencies", []):
        include(requirement, set())
    optional = metadata.get("optional-dependencies", {})
    for extra in ("speech", "jianying"):
        for requirement in optional.get(extra, []):
            include(requirement, {extra})

    missing = set()
    while pending:
        name, requested_extras = pending.popleft()
        distribution = distributions.get(name)
        if distribution is None:
            missing.add(name)
            continue
        extras = {"", *requested_extras}
        for requirement in distribution.requires or []:
            include(requirement, extras)

    if missing:
        raise RuntimeError(f"Runtime distributions are missing from this environment: {sorted(missing)}")

    if output.exists():
        raise RuntimeError(f"Refusing to replace existing license output: {output}")
    output.mkdir(parents=True)
    manifest = []
    license_terms = ("license", "copying", "notice", "patent")
    for name in sorted(selected):
        distribution = distributions[name]
        candidates = []
        for item in distribution.files or []:
            filename = Path(str(item)).name.lower()
            if any(term in filename for term in license_terms) and not filename.endswith((".pyc", ".so", ".dll")):
                source = Path(distribution.locate_file(item))
                if source.is_file():
                    candidates.append((source, Path(str(item))))
        if not candidates:
            manifest.append({"distribution": distribution.metadata["Name"], "version": distribution.version,
                             "license": distribution.metadata.get("License-Expression") or distribution.metadata.get("License"),
                             "files": []})
            continue
        entries = []
        for source, relative in candidates:
            destination = output / "python" / normalized(distribution.metadata["Name"]) / distribution.version / relative.name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            entries.append(str(destination.relative_to(output)))
        manifest.append({"distribution": distribution.metadata["Name"], "version": distribution.version,
                         "license": distribution.metadata.get("License-Expression") or distribution.metadata.get("License"),
                         "files": entries})

    qt_source = Path(__file__).resolve().parent / "third_party"
    if not qt_source.is_dir():
        raise RuntimeError("Qt/PySide license files are missing; run scripts/fetch_legal.ps1 first.")
    qt_sources = json.loads((qt_source / "sources.json").read_text(encoding="utf-8-sig"))
    qt_revision = qt_sources["pyside-LICENSES/LGPL-3.0-only.txt"]["revision"].removeprefix("v")
    installed_qt = distributions.get(normalized("PySide6"))
    if installed_qt is None or installed_qt.version != qt_revision:
        raise RuntimeError(
            f"PySide6 runtime version does not match bundled license snapshot {qt_revision}; "
            "regenerate scripts/third_party with that exact version."
        )
    qt_destination = output / "qt-and-third-party"
    shutil.copytree(qt_source, qt_destination)
    report = {
        "application": metadata["name"],
        "application_version": metadata["version"],
        "python": sys.version.split()[0],
        "runtime_distributions": manifest,
        "qt_and_pyside": f"PySide6 {installed_qt.version}; upstream LGPL/GPL texts and Qt third-party notices are included under qt-and-third-party.",
        "dynamic_linking": "Qt and PySide shared libraries are shipped as separate replaceable files in the onedir package. See README.txt.",
        "source_locations": [
            "https://code.qt.io/cgit/qt/qtbase.git/",
            "https://code.qt.io/cgit/qt/qtmultimedia.git/",
            "https://code.qt.io/cgit/qt/qtdeclarative.git/",
            "https://code.qt.io/cgit/qt/qtimageformats.git/",
            "https://code.qt.io/cgit/qt/qtsvg.git/",
            "https://code.qt.io/cgit/pyside/pyside-setup.git/",
        ],
    }
    (output / "THIRD_PARTY_LICENSES.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output / "README.txt").write_text(
        "AutoCut AI is distributed with third-party components under their own licenses.\n"
        "See THIRD_PARTY_LICENSES.json, the adjacent license files, and qt-and-third-party.\n\n"
        "PySide6/Qt use dynamically linked shared libraries in this onedir package. Those files are\n"
        "kept separate so users can replace compatible LGPL-covered libraries. No proprietary\n"
        "Qt license, FFmpeg binary, model weights, music, or Jianying resources are included.\n"
        "The Qt/PySide source repositories and shipped release tags are listed in\n"
        "THIRD_PARTY_LICENSES.json.\n",
        encoding="utf-8",
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    report = collect(arguments.output.resolve())
    print(f"Collected license notices for {len(report['runtime_distributions'])} runtime distributions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
