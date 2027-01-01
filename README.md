# 📦 CebiOS Official Package Repository (`packages`)

![CebiOS](https://img.shields.io/badge/CebiOS-Linux-1D4ED8?style=for-the-badge&logo=linux&logoColor=white)
![Format](https://img.shields.io/badge/Package%20Format-.cbpkg-38BDF8?style=for-the-badge)
![Release](https://img.shields.io/badge/Release-v1.2-0EA5E9?style=for-the-badge)
![Packages](https://img.shields.io/badge/Packages-256-22C55E?style=for-the-badge)
![License](https://img.shields.io/badge/License-GPLv3-0F2C8C?style=for-the-badge)
![PRs Welcome](https://img.shields.io/badge/PRs-Welcome-22C55E?style=for-the-badge)

Welcome to the main GitHub repository hosting the official `.cbpkg` package sources, build recipes, and repository indexes for **CebiOS Linux** and the **Cebi Store**.

This repository is maintained by the Cebi developer team and the community to deliver fast, secure, and reliably managed software to CebiOS users.

---

## 📑 Table of Contents

1. [What is `.cbpkg`?](#-what-is-cbpkg)
2. [Quick Start & Repository Setup](#-quick-start--repository-setup)
3. [Basic Usage & Commands](#-basic-usage--commands)
4. [Installing Local `.cbpkg` Files](#-installing-local-cbpkg-files)
5. [Package Structure & Standards](#️-package-structure--standards)
6. [Building Your Own `.cbpkg` Package](#️-building-your-own-cbpkg-package)
7. [Contributing (Pull Requests)](#-contributing-pull-requests)
8. [Troubleshooting](#-troubleshooting)

---

## 🧩 What is `.cbpkg`?

`.cbpkg` is a modern Linux package format designed specifically for CebiOS, featuring high compression ratios (`zstd`) and cryptographic signature verification.

- **Fast Installation:** Extracts and installs in seconds thanks to the `zstd` compression algorithm.
- **Secure:** Every package is signed with the official CebiOS GPG key and undergoes SHA-256 integrity checks prior to installation.
- **Clean Dependency Management:** Detects conflicting libraries in advance and automatically cleans up leftover files.
- **Store Integration:** Manage packages seamlessly via the terminal or with a single click through the graphical **Cebi Store**.

---

## 🚀 Quick Start & Repository Setup

On standard CebiOS installations, the official package repository is enabled by default. If you need to reset your repository configuration or add it manually, follow the steps below:

### 1. Add the Official GPG Key
Import the CebiOS signing key so your system can verify package authenticity:

```bash
curl -fsSL [https://packages.cebios.org/keys/cebi-archive-keyring.gpg](https://packages.cebios.org/keys/cebi-archive-keyring.gpg) | sudo tee /usr/share/keyrings/cebi-archive-keyring.gpg > /dev/null
```

### 2. Configure the Package Repository
Open `/etc/cebi/sources.list` and make sure the following line is present:

```text
deb-cbpkg [signed-by=/usr/share/keyrings/cebi-archive-keyring.gpg] [https://packages.cebios.org/stable](https://packages.cebios.org/stable) main contrib non-free
```

### 3. Synchronize the Package Index
```bash
sudo cebi update
```

---

## 💻 Basic Usage & Commands

The CebiOS package manager uses a clean, intuitive command syntax.

### 🔄 Updating Repository Indexes & Upgrading the System
Fetch the latest package lists and version metadata from the servers:
```bash
sudo cebi update
```

Upgrade all currently installed packages to their latest stable versions:
```bash
sudo cebi upgrade
```

Update the repository index and upgrade the entire system in a single command:
```bash
sudo cebi update && sudo cebi upgrade -y
```

### 📥 Installing Packages
Install a new package from the Cebi Store repository:
```bash
sudo cebi install <package-name>
```
**Example:**
```bash
sudo cebi install firefox vlc git
```

Install a specific version of a package:
```bash
sudo cebi install <package-name>=1.4.2
```

### 🗑️ Removing Packages
Remove an installed package from your system:
```bash
sudo cebi remove <package-name>
```

Completely remove a package along with all of its configuration files:
```bash
sudo cebi purge <package-name>
```

Clean up orphaned dependencies that are no longer required by any package:
```bash
sudo cebi clean
```

### 🔍 Searching & Inspecting Packages
Search the repository by keyword:
```bash
cebi search <keyword>
```

Display version, size, maintainer, and dependency details for a package:
```bash
cebi info <package-name>
```

List all `.cbpkg` packages currently installed on your system:
```bash
cebi list --installed
```

---

## 📂 Installing Local `.cbpkg` Files

You can directly install a `.cbpkg` file downloaded from GitHub Releases or another source:

```bash
sudo cebi install ./app-name_1.0.0_amd64.cbpkg
```

> **Note:** If any missing dependencies are detected during a local installation, the CebiOS package manager will automatically fetch and install them from the official repository.

---

## 🏗️ Package Structure & Standards

A `.cbpkg` archive follows this standard directory layout:

```text
example-app/
├── CBPKG-INFO/
│   ├── manifest.json       # Package metadata and dependencies
│   ├── postinst.sh         # (Optional) Post-installation script
│   └── prerm.sh            # (Optional) Pre-removal script
└── data/
    └── usr/
        ├── bin/
        │   └── example-app
        └── share/
            ├── applications/
            │   └── example-app.desktop
            └── icons/
                └── hicolor/scalable/apps/example-app.svg
```

### Example `manifest.json`

```json
{
  "name": "example-app",
  "version": "1.2.0",
  "release": 1,
  "architecture": "amd64",
  "description": "An example desktop application built for CebiOS.",
  "maintainer": "Cebi Team <packages@cebios.org>",
  "license": "MIT",
  "homepage": "[https://cebios.org](https://cebios.org)",
  "category": "utilities",
  "dependencies": [
    "libc6 (>= 2.38)",
    "libgtk-4-1"
  ],
  "conflicts": []
}
```

---

## 🛠️ Building Your Own `.cbpkg` Package

To package your own application for the Cebi Store, start by installing the developer toolkit:

```bash
sudo install cebi cebi-dev-tools
```

1. **Create the package directory:**
   Set up the `CBPKG-INFO/manifest.json` file and the `data/` directory following the structure shown above.

2. **Build and compress the package:**
   ```bash
   cbpkg-build ./example-app/
   ```
   This command generates `example-app_1.2.0_amd64.cbpkg` in the current working directory.

3. **Validate the package (Lint):**
   ```bash
   cbpkg-lint ./example-app_1.2.0_amd64.cbpkg
   ```

4. **Test locally:**
   ```bash
   sudo install cebi ./example-app_1.2.0_amd64.cbpkg
   ```

---

## Contributing (Pull Requests)

We welcome contributions to help grow the CebiOS package ecosystem! To add a new package or update an existing one:

1. **Fork** this repository.
2. Create a new branch:
   ```bash
   git checkout -b pkg/add-package-name
   ```
3. Add your package recipe under `packages/<category>/<package-name>/`.
4. Ensure your package passes `cbpkg-lint` without errors.
5. Commit your changes:
   ```bash
   git commit -m "feat(pkg): add package-name v1.0.0"
   ```
6. Push your branch to GitHub and open a **Pull Request**.

### Package Naming Conventions
- Package names must contain only lowercase letters (`a-z`), digits (`0-9`), and hyphens (`-`).
- Spaces and special/non-ASCII characters are not allowed.
- Version numbers must follow [Semantic Versioning (SemVer)](https://semver.org/).

---

## 🩺 Troubleshooting

### "Package database is locked" Error
This occurs when another installation or update process is already running. After confirming no background package operations are active, remove the lock file and refresh:
```bash
sudo rm -f /var/lib/cebi/lock
sudo update cebi
```

### GPG Signature Verification Error
Your repository signing keys may be outdated or expired. Reinstall the keyring and update:
```bash
sudo install cebi --reinstall cebi-keyring
sudo update cebi
```

### Repairing Broken Dependencies
To automatically fix broken or incomplete installations:
```bash
sudo repair cebi
```

- **Website:** [https://cebistudio.com](https://cebistudio.com)
