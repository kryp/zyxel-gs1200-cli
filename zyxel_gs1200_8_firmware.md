# Zyxel GS1200-8: firmware

## Your switch

| | Value |
|---|---|
| Model | GS1200-8 (plain, non-PoE) |
| Installed firmware | `V2.00(ABME.2)C0` (Patch 2, Nov 2022) |
| Latest firmware | `V2.00(ABME.3)C0` (Patch 3, Nov 2023) |
| Status | **One patch behind** — Patch 3 available |

Check the running version any time with the CLI:

```bash
python -m zyxel_gs1200 status      # see the "Firmware" field
```

## Version / naming scheme

Firmware strings look like `V2.00(ABME.3)C0`:

- `V2.00` — major firmware line (the current line for this model).
- `ABME` — model code. **`ABME` = GS1200-8**; `ABMF` = GS1200-8HP v2. The
  GS1200-5 and other variants use different codes.
- `.3` — **patch level** (0, 1, 2, 3 …). This is the number that increments
  between releases; higher = newer.
- `C0` — build suffix.

## Release history (V2.00 line)

| Patch | Version | Date | Summary |
|---|---|---|---|
| 0 | `V2.00(ABME.0)C0` | 2021 | Initial V2.00 release. |
| 1 | `V2.00(ABME.1)C0` | Oct 2021 | Per-port LAG status on system page; case-sensitive password storage; loop-prevention/ARP and gateway-`.255` fixes. |
| 2 | `V2.00(ABME.2)C0` | Nov 2022 | **(installed)** Security + bug-fix only release — no new features. |
| 3 | `V2.00(ABME.3)C0` | Nov 2023 | **(latest)** Web security, configurable HTTP timeout, LED ECO, duplex/speed display, Safari + LAG fixes. |

### Patch 1 (Oct 2021)
- **Enhancement:** display per-port status of LAG ports on the system page.
- **Fixes:** gateway address with `255` in the final octet; device inaccessible
  in some link-aggregation + loop-prevention scenarios; loop prevention failing
  to block ARP packets during loops; passwords now stored **case-sensitively**
  (earlier firmware ignored case).

### Patch 2 (Nov 2022) — currently installed
- **New features:** none.
- **Fixes:** timing side-channel mitigation; PVID no longer reset to 0 when
  modifying an existing VLAN; port limits adjusted to stop ARP packet drops;
  double-click "Apply" no longer restores the previous config on the
  link-aggregation / port-mirroring / port-isolation pages; fixed the
  unclickable "Apply" button when enabling Port Mirroring.

### Patch 3 (Nov 2023) — latest
- **New features / enhancements:**
  - Web access security improvements.
  - **HTTP session timeout configurable 1–30 min** (Patch 2 is fixed at 5 min —
    see `http_timeout_time` in `system_data.js`).
  - LED ECO mode (turn off all port link LEDs).
  - Speed display now includes full/half **duplex**; new speed options
    1G-full, 100M-AN/full, 10M-AN/full.
- **Fixes:** abnormal web-page display in Safari; prevents configuring link
  aggregation and port isolation on the same port simultaneously.
- **File:** `GS1200-8_2.00(ABME.3)C0.zip`.

## Updating

The GS1200-8 has no CLI/SNMP upgrade path — updates go through the web UI.

1. Download `GS1200-8_2.00(ABME.3)C0.zip` from the Zyxel download library and
   unzip to obtain the firmware image.
2. **Back up the running config first** (web UI → *Management* → *Backup*). This
   is a browser action; the management CLI in this directory does not yet expose
   config backup.
3. Web UI → *Management* → *Firmware Upgrade*, upload the image, let it reboot.
4. Re-check with `python -m zyxel_gs1200 status`.

## Impact on this CLI

The state/write protocol is unchanged across these patches: state from
`*_data.js`, writes to `*.cgi` (see `README.md`). The Patch 3 duplex-in-speed
change is already handled — `status` / `monitor` print whatever `speed[]` string
the firmware reports.

**The login did change at Patch 3.** Its "web access security" update issues a
session **`token` cookie** on a successful `login.cgi` (and adds CSP/HSTS
headers); the logged-out landing page only sets an already-expired placeholder
token. The CLI handles this via `firmware: secure` (the default), which detects
login success from that cookie instead of the old response-body string match —
the string `"Incorrect password"` now appears in every login page's JavaScript,
which broke the old check. Use `firmware: legacy` (or `--firmware legacy`) for a
switch still on Patch 2 or earlier. The password obfuscation itself is
unchanged.

## Sources

- [GS1200-8 V2.00 Patch 3 firmware release](https://community.zyxel.com/en/discussion/20343/switch-gs1200-8-series-v2-00-patch-3-firmware-release)
- [GS1200-8 V2.00 Patch 2 firmware release](https://community.zyxel.com/en/discussion/15043/switch-gs1200-8-series-v2-00-patch-2-firmware-release)
- [GS1200-8 V2.00 Patch 1 firmware release](https://community.zyxel.com/en/discussion/12467/switch-gs1200-8-series-v2-00-patch-1-firmware-release)
- [GS1200-8 V2.00 Patch 0 firmware release](https://community.zyxel.com/en/discussion/9667/switch-gs1200-8-series-v2-00-patch-0-firmware-release)
- [Zyxel download library — GS1200-8](https://www.zyxel.com/global/en/support/download?model=gs1200-8)
