"""Find Facebook exports on this machine, so `import` needs no path.

Meta's "Download your information" can deliver straight to Google Drive; Google
Drive for Desktop mirrors it under ~/Library/CloudStorage. Reading that mirror
avoids the Drive API, whose read scope needs a paid Google security review.
"""

import os
from pathlib import Path

import click

EXPORT_ENV = "FBARCHIVE_EXPORT"


def configured_export() -> Path | None:
    """The export folder from $FBARCHIVE_EXPORT (the extension's setting), if set."""
    value = os.environ.get(EXPORT_ENV, "").strip()
    # An unfilled optional extension setting arrives as the literal placeholder.
    if not value or value.startswith("${user_config"):
        return None
    path = Path(value).expanduser()
    if not path.is_dir():
        raise click.ClickException(
            f"the Facebook export folder {path} does not exist; "
            "fix it in the extension's settings or unset FBARCHIVE_EXPORT"
        )
    return path


def _has_facebook_child(path: Path) -> bool:
    return any(p.is_dir() and p.name.startswith("facebook-") for p in path.iterdir())


def candidates(home: Path) -> list[Path]:
    """Export folders under Google Drive for Desktop and ~/Downloads, sorted.

    A `meta-*` folder counts only when it holds a `facebook-*` export: Meta uses
    the same name for Instagram-only exports.
    """
    drives = sorted((home / "Library" / "CloudStorage").glob("GoogleDrive-*/*"))
    bases = [d for d in drives if d.is_dir()] + [home / "Downloads"]
    found: list[Path] = []
    for base in bases:
        if not base.is_dir():
            continue
        for p in sorted(base.iterdir()):
            if not p.is_dir():
                continue
            if p.name.startswith("meta-") and _has_facebook_child(p):
                found.append(p)
            elif p.name.startswith("facebook-"):
                found.append(p)
    return found


def _zips(home: Path) -> list[Path]:
    downloads = home / "Downloads"
    return sorted(downloads.glob("facebook-*.zip")) if downloads.is_dir() else []


def discover(home: Path | None = None) -> list[Path]:
    """The export folders `import` reads when given no path; never empty."""
    if configured := configured_export():
        return [configured]
    home = home or Path.home()
    found = candidates(home)
    if found:
        return found
    if zips := _zips(home):
        raise click.ClickException(
            f"found {zips[0].name} in Downloads but no unzipped export: "
            "double-click the zip to unzip it, then import again"
        )
    raise click.ClickException(
        "no Facebook export found in Google Drive or Downloads. On Facebook: Settings → "
        "Download your information → JSON format → transfer to Google Drive; install Google "
        "Drive for Desktop (https://www.google.com/drive/download/); then import again, or "
        "set the export folder in the extension's settings or pass it as PATH"
    )
