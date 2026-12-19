# Contributing

Issues and pull requests are welcome, in English or Turkish.

## Before you post anything

Remove private details from logs and screenshots:
- passwords, tokens and `rtsp://` addresses that contain an account
- pictures of people, homes, licence plates or screens
- public IP addresses and device serial numbers

Never attach `ayar.json`. It contains your camera passwords.

## Opening an issue

Search existing issues first, then choose a form. One issue, one subject.

| Form | Use it for |
|---|---|
| Bug report | Something worked before, or does not do what the README says |
| Camera report | A camera model that works, partly works or does not work |
| Feature request | Something loCAM cannot do yet |

**Title:** say what happens and where, not just that something is broken.
- Good: `Recording does not resume after the router restarts (C220)`
- Not useful: `Camera problem`

**A good bug report has** the steps, what you expected, what happened, the camera model and firmware, the device, and the last lines of `.kamera/panel.log`.

Security problems do not belong in an issue. See [SECURITY.md](SECURITY.md).

## Opening a pull request

For anything larger than a small fix, open an issue first so we can agree on the approach.

1. Branch from `main`: `fix/...`, `feature/...` or `docs/...`
2. Keep it to one subject. Leave unrelated formatting alone.
3. Add or update a test when behaviour changes.
4. Run `python3 -m unittest discover tests`.
5. Fill in the pull request template, including what you did not test.

**Commit messages** start with a verb and say what changes: `Keep the subscription when a camera drops a request`. Explain the reason in the body if it is not obvious.

### Rules that keep loCAM what it is

- **Standard library only**, and it must run on Python 3.9. The target device has 512 MB of RAM.
- **Never lose footage.** When the code is unsure whether to keep a recording, it keeps it.
- **Delete carefully.** Automatic deletion may only touch files that match loCAM's own naming pattern.
- **Keep passwords out** of command lines, logs and API responses.
- **No external files** in the interface: no fonts, scripts or images from elsewhere.
- **Interface style:** square corners, neutral greys with one yellow accent, no decorative animation. Check light, dark and phone layouts, and add screenshots.

### Adding a camera brand

Include the model and firmware you tested, and state separately whether recording, live view, events and quality settings work. Please do not break the Tapo models listed in the README. If you cannot test them, say so.
