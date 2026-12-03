"""The output formats and their XML syntax: one place to dispatch by profile.

- ``zugferd``: ZUGFeRD / Factur-X EN 16931 – CII embedded in a PDF/A-3
- ``xrechnung``: XRechnung 3.0 – CII XML
- ``ehf``: EHF 3 = Peppol BIS Billing 3.0 – UBL 2.1 XML
"""

from __future__ import annotations

from typing import Literal

from ..model import Invoice
from . import ubl, zugferd
from .cii import build_cii

Profile = Literal["zugferd", "xrechnung", "ehf"]
PROFILES: tuple[Profile, ...] = ("zugferd", "xrechnung", "ehf")


def build_xml(invoice: Invoice, profile: Profile) -> bytes:
    if profile == "ehf":
        return ubl.build_ubl(invoice)
    return build_cii(invoice, profile)


def check_xsd(xml: bytes, profile: Profile) -> str | None:
    """None if the XML is valid against the schema of its syntax, else the error."""
    return ubl.check_xsd(xml) if profile == "ehf" else zugferd.check_xsd(xml)
