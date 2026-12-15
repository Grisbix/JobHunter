# Security policy

## Supported versions

Only the latest release of JobHunter receives fixes. The application updates itself
(the update button, the Microsoft Store or `winget upgrade Grisbix.JobHunter`), so a
fix reaches users through a new release.

## Reporting a vulnerability

Please report it privately, not in a public issue:
**[Report a vulnerability](https://github.com/Grisbix/JobHunter/security/advisories/new)**
(GitHub's private vulnerability reporting).

Say what an attacker can do, on which version, and how to reproduce it. You will get
an answer within 7 days; a confirmed problem is fixed in a release, and credited to
you if you wish.

## What JobHunter protects

- Your data (profile, CVs, letters, applications) stays in a folder on your computer;
  see the [privacy policy](docs/PRIVACY.md).
- The API keys you enter are encrypted with your Windows account (DPAPI).
- JobHunter handles no website password and never connects to a mailbox.
- Each update is checked before it is installed: its checksum, and the owner's
  signature of the release (`signature.json`).
