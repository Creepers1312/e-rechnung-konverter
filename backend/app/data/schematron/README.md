# Official Schematron rules (vendored)

Compiled XSLT versions of the official business rules, run by `app/schematron.py`
(Saxon via `saxonche`). They are bundled because the worker has no internet.

| File | Rules | Version | Source | Licence |
|---|---|---|---|---|
| `EN16931-CII-validation.xslt` | EN 16931 (CEN/TC 434), CII syntax | 1.3.17 | <https://github.com/ConnectingEurope/eInvoicing-EN16931/releases/tag/validation-1.3.17> (`en16931-cii-1.3.17.zip`, `xslt/`) | EUPL 1.2 |
| `EN16931-UBL-validation.xslt` | EN 16931 (CEN/TC 434), UBL syntax | 1.3.17 | <https://github.com/ConnectingEurope/eInvoicing-EN16931/releases/tag/validation-1.3.17> (`ubl/xslt/`) | EUPL 1.2 |
| `PEPPOL-EN16931-UBL.xslt` | Peppol BIS Billing 3.0 = EHF 3 (OpenPeppol), UBL | 3.1.0 | <https://github.com/OpenPEPPOL/peppol-bis-invoice-3/tree/3.1.0> (`rules/sch/PEPPOL-EN16931-UBL.sch`, compiled with SchXslt 1.10.1) | © OpenPeppol, CEN content reproduced with permission (see header) |
| `XRechnung-CII-validation.xsl` | XRechnung 3.0.2 (KoSIT), CII syntax | 2.6.0 | <https://github.com/itplr-kosit/xrechnung-schematron/releases/tag/v2.6.0> (`xrechnung-3.0.2-schematron-2.6.0.zip`, `schematron/cii/`) | Apache 2.0 |

ZUGFeRD / Factur-X (profile EN 16931) is checked against the EN 16931 rules,
XRechnung against EN 16931 **and** the XRechnung rules – the same combination
the KoSIT validator uses. EHF (Peppol BIS 3, UBL) is checked against the UBL
variant of the EN 16931 rules **and** the Peppol rules, as Peppol access points
do. The UBL 2.1 XSD (OASIS, `../ubl/`) is checked first.

The Peppol rules are published only as Schematron. Compile them with SchXslt
(`pipeline-for-svrl.xsl` from `schxslt-1.10.1.jar`, run with Saxon):
`transform -s:PEPPOL-EN16931-UBL.sch -xsl:xslt/2.0/pipeline-for-svrl.xsl -o:PEPPOL-EN16931-UBL.xslt`.

## Updating

1. Download the new release zips from the links above.
2. Replace the files here (keep the file names), update the table.
3. `pytest tests/test_schematron.py` – and read the changelog: new rules may
   need a change in `app/export/cii.py` / `app/export/ubl.py` (`tests/test_ehf.py`).
