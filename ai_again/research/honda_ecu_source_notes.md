# HondaECU-1 — source review notes

**Checked:** 2026-12-12 (UTC)
**Scope:** public GitHub README/source-link review only. No ECU, vehicle, adapter, ROM, EEPROM image, installer, or firmware was accessed, downloaded, executed, or operated. These are repository-authored claims, not independent hardware verification.

## Attributed findings

1. **Original HondaECU — Ryan M. Hope / roccofz1**
   Source: [roccofz1/HondaECU README](https://github.com/roccofz1/HondaECU/blob/master/README.md)
   The README describes a Windows/libusbK + FTDI-oriented tool and lists `read`, `write`, `recover`, and checksum actions. It also publishes a model/ROM-size/checksum-address table and identifies K-line communication as the interface. This is useful as a historical software reference, but the table is not a substitute for confirming the exact ECU part number, ROM layout, and checksum definition. GitHub repository search metadata reports the source was last pushed in 2018; treat it as a legacy reference.

2. **TunerPro HondaECU plugin — AlexDev-TH**
   Source: [AlexDev-TH/TunerPro-HondaECU README](https://github.com/AlexDev-TH/TunerPro-HondaECU/blob/main/README.md)
   The README describes a TunerPro RT v6 plugin ported from HondaECU 3.3.0, with claimed ROM/EEPROM, diagnostic-code, and live-data features over K-Line. It names several adapter families and links to releases. Those compatibility and feature statements remain claims from the project README; no installer/release asset was fetched or tested.

3. **gromecu — traeak**
   Source: [traeak/gromecu README](https://github.com/traeak/gromecu/blob/main/README.md)
   The README says it is a Zig port based on HondaECU/eculib and ECUemu captures, and provides an ECM-ID support table for Grom/MSX125 and Monkey examples. Importantly, the project explicitly says it has **not yet been tested on a motorcycle** and that some Monkey image-size/offset information is less certain. Its simulator/reference-code tests therefore do not establish physical ECU behavior.

4. **JOSAVE TUNER — Sirawit45**
   Source: [Sirawit45/josave-tuner README](https://github.com/Sirawit45/josave-tuner/blob/main/README.md)
   The README advertises broad Honda model coverage and K-Line / ISO 14230 / KWP2000 features. This was reviewed only as a lead: the claims have not been independently matched against source implementations, release provenance, exact ECU variants, or hardware tests. No release, installer, firmware, or binary was accessed.

## Working conclusions and limits

- Treat all model coverage, ROM geometry, checksum addresses, adapter compatibility, and protocol claims above as **unverified until tied to the exact ECU ID and authoritative model-specific documentation or validated by a qualified bench/hardware test**.
- A tool's simulator, README, or database entry does not prove that a particular bike/market/year ECU will respond the same way. No flashing or ECU operation is recommended by this note.
- No HondaECU knowledge was taught into AI Again. `memory/knowledge.json` and `memory/skills.json` were checked as valid JSON with empty `items` arrays; this research note is kept separate from the learning store.
