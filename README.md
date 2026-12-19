# REAPER-AI

Official Windows installer distribution for REAPER-AI, a local autonomous software engineering agent.

![REAPER-AI project workspace](assets/reaper-ai-warm-paper-project-workspace.png)

## Download

Download the current release from the [Releases page](https://github.com/robertbackhaus-a11y/REAPER-AI/releases). Each public release contains only these artifacts:

- `REAPER-AI-Setup-vX.Y.Z.exe`
- `SHA256SUMS.txt`

REAPER-AI currently supports 64-bit Windows 10 and Windows 11.

## Install and update

1. Download the installer and `SHA256SUMS.txt` from the same release.
2. Verify the installer checksum before running it.
3. Run the installer. A later installer updates the existing installation and preserves application data.

To verify a download in PowerShell:

```powershell
Get-FileHash .\REAPER-AI-Setup-vX.Y.Z.exe -Algorithm SHA256
```

Compare the reported hash with the corresponding entry in `SHA256SUMS.txt`.

## Product

REAPER-AI carries out software-engineering tasks in a local workspace. It can inspect a repository, edit files, run commands and report observed results. It supports local and selected cloud model providers while keeping the application and its workspace under the user's control.

For the product background, visit the [REAPER-AI project page](https://www.okami.de/projekte/reaper-ai-from-a-local-chat-interface-to-an-autonomous-coding-agent/).

## Support and security

- For usage questions, open an [application support issue](https://github.com/robertbackhaus-a11y/REAPER-AI/issues/new?title=Support%3A%20).
- For reproducible problems, open a [bug report](https://github.com/robertbackhaus-a11y/REAPER-AI/issues/new?title=Bug%3A%20).
- Do not report security vulnerabilities in public issues. Follow [SECURITY.md](SECURITY.md).

This repository is limited to public release artifacts and product documentation. It intentionally contains no application source code, build scripts, test fixtures, or development history.
