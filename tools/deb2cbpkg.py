#!/usr/bin/env python3
"""Convert Debian (.deb) packages into CebiOS .cbpkg (tar + zstd) archives.

Usage:
  Single file mode:
    python3 tools/deb2cbpkg.py input.deb -o dist/

  Batch mode (downloads packages listed in packages.txt and converts them):
    python3 tools/deb2cbpkg.py --batch tools/packages.txt -o dist/
    python3 tools/deb2cbpkg.py --batch tools/packages.txt -o dist/ --index index.json --release-tag packages-v1
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple


DEFAULT_MAINTAINER = "Cebi Team <packages@cebios.org>"
DEFAULT_LICENSE = "GPL-3.0"
DEFAULT_CATEGORY = "utilities"
DEFAULT_SUITE = "bookworm"
DEFAULT_ARCH = "amd64"
DEFAULT_MIRROR = "https://deb.debian.org/debian"
DEFAULT_REPO = "cebistudio/packages"
DEFAULT_RELEASE_TAG = "packages-v1"

SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?$"
)

CATEGORY_MAP = {
    "net": "network",
    "web": "network",
    "editors": "editors",
    "vcs": "development",
    "devel": "development",
    "shells": "utilities",
    "utils": "utilities",
    "admin": "utilities",
    "misc": "utilities",
}

LICENSE_PATTERNS: List[Tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bgpl-?3(\.\d+)?\+?\b", re.IGNORECASE), "GPL-3.0"),
    (re.compile(r"\bgpl-?2(\.\d+)?\+?\b", re.IGNORECASE), "GPL-2.0"),
    (re.compile(r"\blgpl-?3(\.\d+)?\+?\b", re.IGNORECASE), "LGPL-3.0"),
    (re.compile(r"\blgpl-?2\.1\+?\b", re.IGNORECASE), "LGPL-2.1"),
    (re.compile(r"\blgpl-?2(\.\d+)?\+?\b", re.IGNORECASE), "LGPL-2.0"),
    (re.compile(r"\bapache-?2(\.0)?\b", re.IGNORECASE), "Apache-2.0"),
    (re.compile(r"\bbsd-?3-?clause\b", re.IGNORECASE), "BSD-3-Clause"),
    (re.compile(r"\bbsd-?2-?clause\b", re.IGNORECASE), "BSD-2-Clause"),
    (re.compile(r"\binfo-?zip\b", re.IGNORECASE), "Info-ZIP"),
    (re.compile(r"\bmit\b", re.IGNORECASE), "MIT"),
    (re.compile(r"\bexpat\b", re.IGNORECASE), "MIT"),
    (re.compile(r"\bisc\b", re.IGNORECASE), "ISC"),
    (re.compile(r"\bmpl-?2(\.0)?\b", re.IGNORECASE), "MPL-2.0"),
    (re.compile(r"\bvim\b", re.IGNORECASE), "Vim"),
    (re.compile(r"\bcurl\b", re.IGNORECASE), "curl"),
]


class ConversionError(RuntimeError):
    """Raised when downloading, parsing, packaging, or verifying a package fails."""


@dataclasses.dataclass
class PackageResult:
    name: str
    version: str
    upstream_version: Optional[str]
    release: int
    architecture: str
    description: str
    category: str
    license: str
    homepage: str
    filename: str
    output_path: Path
    size: int
    sha256: str
    dependencies: List[str]
    conflicts: List[str]
    download_url: str


def _handle_rmtree_error(func, path, _exc_info) -> None:
    """Make read-only files writable so temporary directories can be removed cleanly."""
    try:
        os.chmod(path, stat.S_IRWXU)
        func(path)
    except OSError:
        pass


def _rmtree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, onerror=_handle_rmtree_error)


def _run(
    cmd: List[str],
    *,
    env: Optional[Dict[str, str]] = None,
    cwd: Optional[Path] = None,
    check: bool = True,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        env=env,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=check,
    )


def _require_tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise ConversionError(f"Required tool not found in PATH: {name}")
    return path


def _detect_gnu_tar() -> Optional[str]:
    """Return path to GNU tar if available, else None."""
    for candidate in ("tar", "gtar"):
        path = shutil.which(candidate)
        if not path:
            continue
        try:
            proc = _run([path, "--version"], check=False)
            if "GNU tar" in (proc.stdout or ""):
                return path
        except OSError:
            continue
    return None


def parse_control_text(text: str) -> Dict[str, str]:
    """Parse a Debian control stanza using RFC822/Debian line-folding rules."""
    fields: Dict[str, str] = {}
    current_key: Optional[str] = None
    for raw_line in text.splitlines():
        if not raw_line.strip():
            # Stop at first blank line (single stanza).
            if fields:
                break
            continue
        if raw_line[0] in (" ", "\t"):
            if current_key is not None:
                cont = raw_line.strip()
                fields[current_key] = fields[current_key] + "\n" + ("." if cont == "." else cont)
            continue
        if ":" not in raw_line:
            continue
        key, val = raw_line.split(":", 1)
        current_key = key.strip()
        fields[current_key] = val.strip()
    return fields


def normalize_package_name(name: str) -> str:
    cleaned = name.strip().lower()
    cleaned = re.sub(r"[^a-z0-9+-]+", "-", cleaned).strip("-")
    if not cleaned:
        raise ConversionError(f"Invalid package name: {name!r}")
    return cleaned


def _strip_leading_zeros(num: str) -> str:
    return str(int(num)) if num.isdigit() else num


def normalize_semver(raw_version: str) -> str:
    """Normalize a Debian version string into SemVer 2.0.0 compatible form.

    Examples:
      1:2.39.5-0+deb12u3 -> 2.39.5
      7.2-1+deb12u1      -> 7.2.0
      3.3a-3             -> 3.3.0-a
      6.0-28             -> 6.0.0
    """
    ver = raw_version.strip()
    if not ver:
        raise ConversionError("Empty version string in DEBIAN/control")

    # 1. Strip epoch prefix (e.g., "1:", "2:").
    ver = re.sub(r"^\d+:", "", ver)

    # 2. Strip Debian revision suffix (from the last '-' onward).
    if "-" in ver:
        ver = ver.rsplit("-", 1)[0]

    # 3. Strip Debian repackaging/tilde suffixes (+dfsg..., +ds..., ~...).
    ver = re.sub(r"(\+dfsg|\+ds|~).*$", "", ver, flags=re.IGNORECASE)

    # 4. Extract leading numeric MAJOR(.MINOR(.PATCH)?) and any trailing suffix.
    match = re.match(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?(.*)$", ver)
    if not match:
        raise ConversionError(f"Cannot normalize version {raw_version!r} to SemVer")

    major = _strip_leading_zeros(match.group(1))
    minor = _strip_leading_zeros(match.group(2) or "0")
    patch = _strip_leading_zeros(match.group(3) or "0")
    trailing = (match.group(4) or "").strip()

    semver = f"{major}.{minor}.{patch}"
    if trailing:
        # Sanitize trailing suffix to [0-9A-Za-z.-] (avoid '+' for GitHub Releases).
        suffix = re.sub(r"[^0-9A-Za-z.-]+", "-", trailing).strip(".-")
        if suffix:
            semver = f"{semver}-{suffix}"

    if not SEMVER_RE.match(semver):
        raise ConversionError(
            f"Normalized version {semver!r} (from {raw_version!r}) is not valid SemVer"
        )
    return semver


def split_dep_list(value: Optional[str]) -> List[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def map_category(section: Optional[str]) -> str:
    if not section:
        return DEFAULT_CATEGORY
    sec = section.strip().lower()
    if "/" in sec:
        sec = sec.rsplit("/", 1)[1]
    return CATEGORY_MAP.get(sec, DEFAULT_CATEGORY)


def _normalize_license_token(token: str) -> Optional[str]:
    tok = token.strip()
    if not tok:
        return None
    # Strip trailing qualifiers like "or other" / "with ... exception" for lookup
    for pattern, canonical in LICENSE_PATTERNS:
        if pattern.search(tok):
            return canonical
    return None


def detect_license(data_dir: Path, pkg_name: str) -> str:
    """Detect license from usr/share/doc/<pkg>/copyright if available."""
    copyright_path = data_dir / "usr" / "share" / "doc" / pkg_name / "copyright"
    if not copyright_path.is_file():
        return DEFAULT_LICENSE
    try:
        content = copyright_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return DEFAULT_LICENSE

    # Prefer DEP-5 "License:" lines first.
    dep5_licenses: List[str] = []
    for line in content.splitlines():
        if line.startswith("License:"):
            val = line.split(":", 1)[1].strip()
            if not val:
                continue
            # Split compound expressions like "GPL-2+ or MIT" / "GPL-2 and LGPL-2.1"
            candidate = _normalize_license_token(val.split(" or ")[0].split(" and ")[0])
            if candidate and candidate not in dep5_licenses:
                dep5_licenses.append(candidate)
    if dep5_licenses:
        return dep5_licenses[0]

    # Fallback: scan for well-known license strings in free-form copyright files.
    header = content[:4000]
    for pattern, canonical in LICENSE_PATTERNS:
        if canonical in ("Vim", "curl") and canonical.lower() != pkg_name.lower():
            continue
        if pattern.search(header):
            return canonical

    return DEFAULT_LICENSE


def compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_zstd_archive(path: Path) -> None:
    zstd_bin = _require_tool("zstd")
    proc = _run([zstd_bin, "-t", str(path)], check=False)
    if proc.returncode != 0:
        raise ConversionError(
            f"zstd integrity check failed for {path.name}: {(proc.stderr or proc.stdout).strip()}"
        )


def create_cbpkg_archive(staging_dir: Path, pkg_name: str, output_path: Path) -> None:
    """Create a zstd-compressed tar archive containing <pkg_name>/."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        output_path.unlink()

    env = os.environ.copy()
    env["COPYFILE_DISABLE"] = "1"

    gnu_tar = _detect_gnu_tar()
    if gnu_tar:
        cmd = [
            gnu_tar,
            "--zstd",
            "--owner=0",
            "--group=0",
            "--numeric-owner",
            "-cf",
            str(output_path),
            "-C",
            str(staging_dir),
            pkg_name,
        ]
        proc = _run(cmd, env=env, check=False)
        if proc.returncode != 0:
            raise ConversionError(
                f"tar --zstd failed for {pkg_name}: {(proc.stderr or proc.stdout).strip()}"
            )
    else:
        # Fallback for environments with only bsdtar + zstd.
        tar_bin = _require_tool("tar")
        zstd_bin = _require_tool("zstd")
        tar_proc = subprocess.Popen(
            [
                tar_bin,
                "--no-xattrs",
                "--uid",
                "0",
                "--gid",
                "0",
                "-cf",
                "-",
                "-C",
                str(staging_dir),
                pkg_name,
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        zstd_proc = subprocess.Popen(
            [zstd_bin, "-q", "-f", "-o", str(output_path)],
            stdin=tar_proc.stdout,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if tar_proc.stdout is not None:
            tar_proc.stdout.close()
        _z_out, z_err = zstd_proc.communicate()
        _t_out, t_err = tar_proc.communicate()
        if tar_proc.returncode != 0 or zstd_proc.returncode != 0:
            raise ConversionError(
                f"tar|zstd failed for {pkg_name}: "
                f"tar={t_err.decode(errors='replace').strip()} "
                f"zstd={z_err.decode(errors='replace').strip()}"
            )


def convert_deb(
    deb_path: Path,
    output_dir: Path,
    *,
    repo: str = DEFAULT_REPO,
    release_tag: str = DEFAULT_RELEASE_TAG,
) -> PackageResult:
    """Convert a single .deb archive into a verified .cbpkg package."""
    dpkg_deb = _require_tool("dpkg-deb")
    if not deb_path.is_file():
        raise ConversionError(f"Input .deb file not found: {deb_path}")

    tmpdir = Path(tempfile.mkdtemp(prefix="deb2cbpkg_"))
    try:
        control_dir = tmpdir / "control"
        control_dir.mkdir(parents=True, exist_ok=True)
        proc = _run([dpkg_deb, "-e", str(deb_path), str(control_dir)], check=False)
        if proc.returncode != 0:
            raise ConversionError(
                f"dpkg-deb -e failed for {deb_path.name}: {(proc.stderr or proc.stdout).strip()}"
            )

        control_file = control_dir / "control"
        if not control_file.is_file():
            raise ConversionError(f"Missing DEBIAN/control in {deb_path.name}")

        fields = parse_control_text(control_file.read_text(encoding="utf-8", errors="replace"))
        raw_name = fields.get("Package", "")
        raw_version = fields.get("Version", "")
        raw_arch = fields.get("Architecture", "").strip()
        if not raw_name or not raw_version or not raw_arch:
            raise ConversionError(
                f"Incomplete DEBIAN/control in {deb_path.name}: "
                f"Package={raw_name!r}, Version={raw_version!r}, Architecture={raw_arch!r}"
            )

        pkg_name = normalize_package_name(raw_name)
        version = normalize_semver(raw_version)
        architecture = raw_arch
        description = fields.get("Description", "").splitlines()[0].strip() if fields.get("Description") else ""
        homepage = fields.get("Homepage", "").strip()
        category = map_category(fields.get("Section"))
        dependencies = split_dep_list(fields.get("Depends"))
        conflicts = split_dep_list(fields.get("Conflicts"))

        staging_dir = tmpdir / "staging"
        pkg_root = staging_dir / pkg_name
        info_dir = pkg_root / "CBPKG-INFO"
        data_dir = pkg_root / "data"
        info_dir.mkdir(parents=True, exist_ok=True)
        data_dir.mkdir(parents=True, exist_ok=True)

        proc = _run([dpkg_deb, "-x", str(deb_path), str(data_dir)], check=False)
        if proc.returncode != 0:
            raise ConversionError(
                f"dpkg-deb -x failed for {deb_path.name}: {(proc.stderr or proc.stdout).strip()}"
            )

        pkg_license = detect_license(data_dir, pkg_name)

        manifest: Dict[str, object] = {
            "name": pkg_name,
            "version": version,
        }
        upstream_version: Optional[str] = None
        if raw_version != version:
            upstream_version = raw_version
            manifest["upstream_version"] = upstream_version
        manifest.update(
            {
                "release": 1,
                "architecture": architecture,
                "description": description,
                "maintainer": DEFAULT_MAINTAINER,
                "license": pkg_license,
                "homepage": homepage,
                "category": category,
                "dependencies": dependencies,
                "conflicts": conflicts,
            }
        )

        manifest_path = info_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        # Copy maintainer scripts if present.
        for src_name, dst_name in (("postinst", "postinst.sh"), ("prerm", "prerm.sh")):
            src_script = control_dir / src_name
            if src_script.is_file():
                dst_script = info_dir / dst_name
                shutil.copy2(src_script, dst_script)
                os.chmod(dst_script, 0o755)

        filename = f"{pkg_name}_{version}_{architecture}.cbpkg"
        output_path = output_dir / filename
        create_cbpkg_archive(staging_dir, pkg_name, output_path)
        verify_zstd_archive(output_path)

        sha256 = compute_sha256(output_path)
        size = output_path.stat().st_size
        download_url = f"https://github.com/{repo}/releases/download/{release_tag}/{filename}"

        return PackageResult(
            name=pkg_name,
            version=version,
            upstream_version=upstream_version,
            release=1,
            architecture=architecture,
            description=description,
            category=category,
            license=pkg_license,
            homepage=homepage,
            filename=filename,
            output_path=output_path,
            size=size,
            sha256=sha256,
            dependencies=dependencies,
            conflicts=conflicts,
            download_url=download_url,
        )
    finally:
        _rmtree(tmpdir)


def read_package_list(path: Path) -> List[str]:
    if not path.is_file():
        raise ConversionError(f"Packages list file not found: {path}")
    names: List[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if line and line not in names:
            names.append(line)
    return names


def fetch_debian_index(mirror: str, suite: str, arch: str) -> Dict[str, Dict[str, str]]:
    """Download and parse Debian Packages.gz index into a mapping of package -> metadata."""
    index_url = f"{mirror.rstrip('/')}/dists/{suite}/main/binary-{arch}/Packages.gz"
    print(f"Fetching Debian index: {index_url}")
    req = urllib.request.Request(index_url, headers={"User-Agent": "deb2cbpkg/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            compressed = resp.read()
    except (urllib.error.URLError, OSError) as exc:
        raise ConversionError(f"Failed to fetch Debian index {index_url}: {exc}") from exc

    index: Dict[str, Dict[str, str]] = {}
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as gz:
        text = gz.read().decode("utf-8", errors="replace")

    for block in text.split("\n\n"):
        if not block.strip():
            continue
        stanza = parse_control_text(block)
        pkg = stanza.get("Package")
        if pkg:
            index[pkg] = stanza
    return index


def download_via_mirror(
    packages: List[str],
    dest_dir: Path,
    *,
    mirror: str,
    suite: str,
    arch: str,
) -> List[Path]:
    """Download .deb files directly from a Debian mirror and verify SHA-256."""
    index = fetch_debian_index(mirror, suite, arch)
    downloaded: List[Path] = []
    for pkg in packages:
        entry = index.get(pkg)
        if not entry:
            raise ConversionError(
                f"Package {pkg!r} not found in Debian {suite}/main ({arch}) index"
            )
        rel_path = entry.get("Filename")
        expected_sha256 = entry.get("SHA256", "").strip().lower()
        if not rel_path:
            raise ConversionError(f"Package {pkg!r} missing Filename field in index")

        url = f"{mirror.rstrip('/')}/{rel_path.lstrip('/')}"
        deb_path = dest_dir / Path(rel_path).name
        print(f"Downloading {pkg} -> {deb_path.name}")
        req = urllib.request.Request(url, headers={"User-Agent": "deb2cbpkg/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp, deb_path.open("wb") as out:
                shutil.copyfileobj(resp, out)
        except (urllib.error.URLError, OSError) as exc:
            raise ConversionError(f"Failed to download {url}: {exc}") from exc

        if expected_sha256:
            actual_sha256 = compute_sha256(deb_path).lower()
            if actual_sha256 != expected_sha256:
                raise ConversionError(
                    f"SHA-256 mismatch for {deb_path.name}: "
                    f"expected {expected_sha256}, got {actual_sha256}"
                )
        downloaded.append(deb_path)
    return downloaded


def download_via_apt(packages: List[str], dest_dir: Path) -> List[Path]:
    """Download .deb files using apt-get download."""
    apt_get = _require_tool("apt-get")
    downloaded: List[Path] = []
    for pkg in packages:
        before = set(dest_dir.glob("*.deb"))
        print(f"Downloading {pkg} via apt-get...")
        proc = _run([apt_get, "download", pkg], cwd=dest_dir, check=False)
        if proc.returncode != 0:
            raise ConversionError(
                f"apt-get download {pkg} failed: {(proc.stderr or proc.stdout).strip()}"
            )
        after = set(dest_dir.glob("*.deb"))
        new_files = sorted(after - before)
        if not new_files:
            raise ConversionError(f"apt-get download {pkg} produced no .deb file")
        downloaded.append(new_files[0])
    return downloaded


def write_index_json(
    results: List[PackageResult],
    index_path: Path,
    *,
    repo: str,
    release_tag: str,
) -> None:
    """Write repository index.json containing metadata for all converted packages."""
    entries = []
    for res in sorted(results, key=lambda r: r.name):
        entry: Dict[str, object] = {
            "name": res.name,
            "version": res.version,
        }
        if res.upstream_version is not None:
            entry["upstream_version"] = res.upstream_version
        entry.update(
            {
                "release": res.release,
                "architecture": res.architecture,
                "description": res.description,
                "category": res.category,
                "license": res.license,
                "homepage": res.homepage,
                "filename": res.filename,
                "size": res.size,
                "sha256": res.sha256,
                "dependencies": res.dependencies,
                "conflicts": res.conflicts,
                "download_url": res.download_url,
            }
        )
        entries.append(entry)

    payload = {
        "schema_version": 1,
        "repository": repo,
        "release_tag": release_tag,
        "generated_at": datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "package_count": len(entries),
        "packages": entries,
    }

    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Convert Debian (.deb) packages into CebiOS .cbpkg archives."
    )
    parser.add_argument(
        "input",
        nargs="?",
        help="Path to a single .deb file (or a packages.txt list file).",
    )
    parser.add_argument(
        "-b",
        "--batch",
        "--packages-file",
        dest="batch_file",
        help="Path to a packages.txt file for batch download and conversion.",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        default="dist",
        help="Output directory for .cbpkg files (default: dist).",
    )
    parser.add_argument(
        "--suite",
        default=DEFAULT_SUITE,
        help=f"Debian suite for mirror downloads (default: {DEFAULT_SUITE}).",
    )
    parser.add_argument(
        "--arch",
        default=DEFAULT_ARCH,
        help=f"Target Debian architecture for mirror downloads (default: {DEFAULT_ARCH}).",
    )
    parser.add_argument(
        "--mirror",
        default=DEFAULT_MIRROR,
        help=f"Debian mirror base URL (default: {DEFAULT_MIRROR}).",
    )
    parser.add_argument(
        "--download-method",
        choices=("auto", "apt", "mirror"),
        default="auto",
        help="Method to download packages in batch mode (default: auto).",
    )
    parser.add_argument(
        "--index",
        dest="index_path",
        help="Optional output path for repository index.json.",
    )
    parser.add_argument(
        "--release-tag",
        default=DEFAULT_RELEASE_TAG,
        help=f"GitHub Release tag used for download_url (default: {DEFAULT_RELEASE_TAG}).",
    )
    parser.add_argument(
        "--repo",
        default=DEFAULT_REPO,
        help=f"GitHub repository slug (default: {DEFAULT_REPO}).",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    batch_path: Optional[Path] = None
    deb_path: Optional[Path] = None

    if args.batch_file:
        batch_path = Path(args.batch_file)
    elif args.input:
        candidate = Path(args.input)
        if candidate.suffix == ".txt":
            batch_path = candidate
        else:
            deb_path = candidate
    else:
        parser.error("Provide either a .deb file or --batch <packages.txt>.")

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    results: List[PackageResult] = []
    try:
        if batch_path is not None:
            packages = read_package_list(batch_path)
            if not packages:
                raise ConversionError(f"No package names found in {batch_path}")

            method = args.download_method
            if method == "auto":
                method = "apt" if shutil.which("apt-get") else "mirror"

            dl_dir = Path(tempfile.mkdtemp(prefix="deb2cbpkg_dl_"))
            try:
                if method == "apt":
                    deb_files = download_via_apt(packages, dl_dir)
                else:
                    deb_files = download_via_mirror(
                        packages,
                        dl_dir,
                        mirror=args.mirror,
                        suite=args.suite,
                        arch=args.arch,
                    )

                for fpath in deb_files:
                    res = convert_deb(
                        fpath,
                        output_dir,
                        repo=args.repo,
                        release_tag=args.release_tag,
                    )
                    results.append(res)
                    print(
                        f"OK: {res.filename} ({res.size} bytes, sha256={res.sha256[:12]}...)"
                    )
            finally:
                _rmtree(dl_dir)
        else:
            assert deb_path is not None
            res = convert_deb(
                deb_path,
                output_dir,
                repo=args.repo,
                release_tag=args.release_tag,
            )
            results.append(res)
            print(f"OK: {res.filename} ({res.size} bytes, sha256={res.sha256})")

        if args.index_path:
            index_path = Path(args.index_path)
            write_index_json(
                results,
                index_path,
                repo=args.repo,
                release_tag=args.release_tag,
            )
            print(f"Wrote index: {index_path} ({len(results)} packages)")

    except ConversionError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
