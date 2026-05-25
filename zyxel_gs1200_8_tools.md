# Zyxel GS1200-8: GitHub tools

## GitHub tools

| Tool | What it does | Relevance to GS1200-8 |
|---|---|---|
| [robinelfrink/gs1200-exporter](https://github.com/robinelfrink/gs1200-exporter) | Prometheus exporter that logs into the web UI, reads JavaScript-exposed counters, and exposes metrics because the GS1200 firmware does not provide native SNMP.[cite:1] | Directly targets the GS1200-5/GS1200-8 family and is the most clearly applicable monitoring tool.[cite:1] |
| [ctu-vras/zyxel_gs1200_snmp_agent](https://github.com/ctu-vras/zyxel_gs1200_snmp_agent) | External SNMP agent plus Python API for Zyxel (X)GS-1200 switches.[cite:2] | Lists the GS1200-8 as a supported model, but marks it as not tested and also notes it was not tested on 2.0 firmware.[cite:2] |
| [cretl/gs1200hp-ctrl](https://github.com/cretl/gs1200hp-ctrl) | Bash script to control PoE ports through the switch web interface.[cite:3] | Useful only for GS1200 PoE variants such as the GS1200-5HP, not for the non-PoE GS1200-8.[cite:3] |
| [firepinn/ha-zyxel-poe](https://github.com/firepinn/ha-zyxel-poe) | Home Assistant integration for PoE port switching and power sensors.[cite:4] | Relevant to GS1200-8HP v2, not the plain GS1200-8.[cite:4] |

## Notes

The strongest GitHub match for a plain GS1200-8 is the Prometheus exporter, because it specifically works around the model family's lack of native SNMP telemetry by scraping values exposed in the web interface.[cite:1] The external SNMP agent project is promising if SNMP compatibility is needed, but its GS1200-8 support is listed without validation on that model.[cite:2]
