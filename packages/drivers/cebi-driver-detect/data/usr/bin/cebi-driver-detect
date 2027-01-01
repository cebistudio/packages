#!/usr/bin/env python3
"""CebiOS automatic hardware scanner and .cbpkg driver installer."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

VERSION = "1.0.0"

SYSTEM_RULES_PATH = Path("/usr/share/cebi-driver-detect/driver_rules.json")
LOCAL_RULES_PATH = Path(__file__).resolve().parent / "driver_rules.json"

PCI_LINE_RE = re.compile(
    r"^(?P<slot>\S+)\s+(?P<class_name>[^\[]+?)\s+\[(?P<class_code>[0-9a-fA-F]{4})\]:\s+"
    r"(?P<desc>.+?)\s+\[(?P<vendor>[0-9a-fA-F]{4}):(?P<device>[0-9a-fA-F]{4})\]"
)
USB_LINE_RE = re.compile(
    r"^Bus\s+\d+\s+Device\s+\d+:\s+ID\s+(?P<vendor>[0-9a-fA-F]{4}):(?P<product>[0-9a-fA-F]{4})\s*(?P<desc>.*)$"
)


def resolve_rules_path(explicit_path: Optional[str] = None) -> Path:
    """Resolve driver_rules.json path in standard precedence order.

    1) Explicit --rules path if provided
    2) /usr/share/cebi-driver-detect/driver_rules.json (installed system location)
    3) ./driver_rules.json alongside this script (dev/test location)
    """
    if explicit_path:
        path = Path(explicit_path)
        if not path.is_file():
            raise FileNotFoundError(f"Rules file not found: {path}")
        return path

    for candidate in (SYSTEM_RULES_PATH, LOCAL_RULES_PATH):
        if candidate.is_file():
            return candidate

    raise FileNotFoundError(
        f"driver_rules.json not found in {SYSTEM_RULES_PATH} or {LOCAL_RULES_PATH}"
    )


def load_rules(path: Path) -> Dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def _run_text_command(cmd: List[str]) -> Tuple[str, Optional[str]]:
    if not shutil.which(cmd[0]):
        return "", f"{cmd[0]} command not found"
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
    except OSError as exc:
        return "", str(exc)
    if proc.returncode != 0:
        return proc.stdout or "", (proc.stderr or f"{cmd[0]} exited with {proc.returncode}").strip()
    return proc.stdout or "", None


def parse_lspci(text: str) -> List[Dict[str, str]]:
    devices: List[Dict[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = PCI_LINE_RE.match(line)
        if not match:
            continue
        devices.append(
            {
                "bus": "pci",
                "slot": match.group("slot"),
                "class_name": match.group("class_name").strip(),
                "class_code": match.group("class_code").lower(),
                "vendor_id": match.group("vendor").lower(),
                "device_id": match.group("device").lower(),
                "description": match.group("desc").strip(),
            }
        )
    return devices


def parse_lsusb(text: str) -> List[Dict[str, str]]:
    devices: List[Dict[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = USB_LINE_RE.match(line)
        if not match:
            continue
        devices.append(
            {
                "bus": "usb",
                "vendor_id": match.group("vendor").lower(),
                "product_id": match.group("product").lower(),
                "description": match.group("desc").strip(),
            }
        )
    return devices


def detect_cpu_vendor(cpuinfo_path: Path = Path("/proc/cpuinfo")) -> Optional[str]:
    if not cpuinfo_path.is_file():
        return None
    try:
        text = cpuinfo_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("vendor_id"):
            parts = line.split(":", 1)
            if len(parts) == 2:
                return parts[1].strip()
    return None


def match_hardware(
    rules: Dict[str, object],
    pci_devices: List[Dict[str, str]],
    usb_devices: List[Dict[str, str]],
    cpu_vendor: Optional[str],
) -> Tuple[List[Dict[str, object]], List[str]]:
    matches: List[Dict[str, object]] = []
    recommended: List[str] = []
    seen_pkgs = set()

    def _add_packages(pkgs: List[str]) -> None:
        for pkg in pkgs:
            if pkg not in seen_pkgs:
                seen_pkgs.add(pkg)
                recommended.append(pkg)

    pci_rules = rules.get("pci_rules", [])
    if isinstance(pci_rules, list):
        for dev in pci_devices:
            for rule in pci_rules:
                if not isinstance(rule, dict):
                    continue
                vendors = [str(v).lower() for v in rule.get("vendor_ids", [])]
                classes = [str(c).lower() for c in rule.get("classes", [])]
                dev_ids = [str(d).lower() for d in rule.get("device_ids", [])]
                if vendors and dev["vendor_id"] not in vendors:
                    continue
                if classes and dev["class_code"] not in classes:
                    continue
                if dev_ids and dev["device_id"] not in dev_ids:
                    continue
                pkgs = [str(p) for p in rule.get("packages", [])]
                matches.append(
                    {
                        "rule_id": rule.get("id", ""),
                        "rule_description": rule.get("description", ""),
                        "device": dev,
                        "packages": pkgs,
                    }
                )
                _add_packages(pkgs)
                break  # First matching rule wins per PCI device (specific before generic)

    usb_rules = rules.get("usb_rules", [])
    if isinstance(usb_rules, list):
        for dev in usb_devices:
            desc_lower = dev["description"].lower()
            for rule in usb_rules:
                if not isinstance(rule, dict):
                    continue
                vendors = [str(v).lower() for v in rule.get("vendor_ids", [])]
                keywords = [str(k).lower() for k in rule.get("keywords", [])]
                if vendors and dev["vendor_id"] not in vendors:
                    continue
                if keywords and not any(k in desc_lower for k in keywords):
                    continue
                pkgs = [str(p) for p in rule.get("packages", [])]
                matches.append(
                    {
                        "rule_id": rule.get("id", ""),
                        "rule_description": rule.get("description", ""),
                        "device": dev,
                        "packages": pkgs,
                    }
                )
                _add_packages(pkgs)
                break

    cpu_rules = rules.get("cpu_rules", [])
    if cpu_vendor and isinstance(cpu_rules, list):
        for rule in cpu_rules:
            if not isinstance(rule, dict):
                continue
            if rule.get("vendor_id") == cpu_vendor:
                pkgs = [str(p) for p in rule.get("packages", [])]
                matches.append(
                    {
                        "rule_id": rule.get("id", ""),
                        "rule_description": rule.get("description", ""),
                        "device": {"bus": "cpu", "vendor_id": cpu_vendor, "description": cpu_vendor},
                        "packages": pkgs,
                    }
                )
                _add_packages(pkgs)

    return matches, recommended


def build_install_command(packages: List[str]) -> List[str]:
    prefix = ["sudo"] if hasattr(os, "geteuid") and os.geteuid() != 0 else []
    return prefix + ["install", "cebi"] + packages


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cebi-driver-detect",
        description="Scan system hardware and recommend/install CebiOS .cbpkg driver packages.",
    )
    parser.add_argument(
        "--scan",
        action="store_true",
        help="Scan hardware and print matching driver packages (default).",
    )
    parser.add_argument(
        "--install",
        action="store_true",
        help="Install recommended driver packages using 'install cebi'.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show the install command without executing it.",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Skip confirmation prompt when used with --install.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output scan results as JSON.",
    )
    parser.add_argument(
        "--rules",
        help="Explicit path to driver_rules.json.",
    )
    parser.add_argument(
        "--lspci-file",
        help="Read lspci -nn output from a file (for offline testing).",
    )
    parser.add_argument(
        "--lsusb-file",
        help="Read lsusb output from a file (for offline testing).",
    )
    parser.add_argument(
        "--cpuinfo-file",
        help="Read /proc/cpuinfo from a file (for offline testing).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {VERSION}",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        rules_path = resolve_rules_path(args.rules)
        rules = load_rules(rules_path)
    except (FileNotFoundError, json.JSONDecodeError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    warnings: List[str] = []

    if args.lspci_file:
        lspci_text = Path(args.lspci_file).read_text(encoding="utf-8", errors="replace")
    else:
        lspci_text, err = _run_text_command(["lspci", "-nn"])
        if err:
            warnings.append(f"lspci: {err}")

    if args.lsusb_file:
        lsusb_text = Path(args.lsusb_file).read_text(encoding="utf-8", errors="replace")
    else:
        lsusb_text, err = _run_text_command(["lsusb"])
        if err:
            warnings.append(f"lsusb: {err}")

    cpuinfo_path = Path(args.cpuinfo_file) if args.cpuinfo_file else Path("/proc/cpuinfo")
    cpu_vendor = detect_cpu_vendor(cpuinfo_path)

    pci_devices = parse_lspci(lspci_text)
    usb_devices = parse_lsusb(lsusb_text)
    matches, recommended = match_hardware(rules, pci_devices, usb_devices, cpu_vendor)
    install_cmd = build_install_command(recommended) if recommended else []

    if args.json:
        payload = {
            "version": VERSION,
            "rules_path": str(rules_path),
            "warnings": warnings,
            "detected_devices": {
                "pci_count": len(pci_devices),
                "usb_count": len(usb_devices),
                "cpu_vendor": cpu_vendor,
            },
            "matches": matches,
            "recommended_packages": recommended,
            "install_command": " ".join(install_cmd) if install_cmd else None,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"CebiOS Driver Detect v{VERSION}")
        print(f"Rules: {rules_path}")
        for w in warnings:
            print(f"WARNING: {w}", file=sys.stderr)

        if not matches:
            print("No matching hardware driver rules found.")
            return 0

        print(f"\nDetected {len(matches)} matching hardware component(s):")
        for m in matches:
            dev = m["device"]
            desc = dev.get("description", "")
            bus = str(dev.get("bus", "")).upper()
            pkgs = ", ".join(m["packages"])
            print(f"  - [{bus}] {m['rule_description']}: {desc}")
            print(f"      -> {pkgs}")

        print(f"\nRecommended packages ({len(recommended)}):")
        print("  " + " ".join(recommended))
        print(f"\nInstall command:\n  {' '.join(install_cmd)}")

    if not recommended or not (args.install or args.dry_run):
        return 0

    if args.dry_run:
        if not args.json:
            print("\n[dry-run] Command not executed.")
        return 0

    if not args.yes:
        try:
            answer = input("\nProceed with installation? [y/N]: ").strip().lower()
        except EOFError:
            answer = "n"
        if answer not in ("y", "yes", "e", "evet"):
            print("Installation cancelled.")
            return 0

    return subprocess.call(install_cmd)


if __name__ == "__main__":
    raise SystemExit(main())
