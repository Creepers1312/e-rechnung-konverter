"""EHF 3 / Peppol BIS Billing 3.0 (UBL 2.1): XSD + official EN 16931 (UBL) and Peppol rules."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from app.convert import NotExportable, check_xml, convert
from app.export.cii import build_cii
from app.export.ubl import CAC, CBC, CUSTOMIZATION_ID, build_ubl, check_xsd, endpoint
from app.model import Address, Invoice, Party
from app.validation import required_fields, validate

from .test_schematron import VARIANTS as CII_VARIANTS

NS = {"cac": CAC, "cbc": CBC}


def _norwegian_buyer(inv: Invoice) -> None:
    inv.buyer = Party(
        name="Kunde AS",
        address=Address(line1="Storgata 1", postcode="0155", city="Oslo", country_code="NO"),
        vat_id="NO987654325MVA",
    )
    for line in inv.lines:
        line.vat_category, line.vat_rate = "G", Decimal("0")  # export outside the EU


def _peppol(variant: Callable[[Invoice], None]) -> Callable[[Invoice], None]:
    def apply(inv: Invoice) -> None:
        variant(inv)
        inv.buyer.electronic_address = "0192:987654325"

    return apply


VARIANTS: dict[str, Callable[[Invoice], None]] = {
    "norway_export": _norwegian_buyer,
    **{name: _peppol(v) for name, v in CII_VARIANTS.items()},
}


@pytest.mark.parametrize("variant", VARIANTS)
def test_generated_ubl_passes_official_rules(invoice: Invoice, variant: str) -> None:
    VARIANTS[variant](invoice)
    assert [i for i in validate(invoice, "ehf") if i.severity == "error"] == []
    xml = build_ubl(invoice)
    assert check_xsd(xml) is None
    issues = check_xml(xml, "ehf")
    assert [i for i in issues if i.severity == "error"] == []


def test_ubl_content(invoice: Invoice) -> None:
    _norwegian_buyer(invoice)
    doc = etree.fromstring(build_ubl(invoice))
    assert etree.QName(doc).localname == "Invoice"
    assert doc.findtext("cbc:CustomizationID", namespaces=NS) == CUSTOMIZATION_ID
    buyer = doc.find("cac:AccountingCustomerParty/cac:Party", NS)
    ep = buyer.find("cbc:EndpointID", NS)
    assert (ep.get("schemeID"), ep.text) == ("0192", "987654325")  # from the Norwegian VAT ID
    seller_ep = doc.find("cac:AccountingSupplierParty/cac:Party/cbc:EndpointID", NS)
    assert (seller_ep.get("schemeID"), seller_ep.text) == ("9930", invoice.seller.vat_id)
    assert doc.findtext("cbc:DueDate", namespaces=NS) == "2026-11-18"
    assert len(doc.findall("cac:InvoiceLine", NS)) == len(invoice.lines)


def test_credit_note_is_a_ubl_credit_note(invoice: Invoice) -> None:
    _norwegian_buyer(invoice)
    invoice.type_code = "381"
    doc = etree.fromstring(build_ubl(invoice))
    assert etree.QName(doc).localname == "CreditNote"
    assert doc.find("cbc:DueDate", NS) is None
    assert doc.findtext("cac:PaymentMeans/cbc:PaymentDueDate", namespaces=NS) == "2026-11-18"
    assert doc.find("cac:CreditNoteLine/cbc:CreditedQuantity", NS) is not None


def test_endpoint_sources() -> None:
    assert endpoint(Party(electronic_address="0192:123456785")) == ("0192", "123456785")
    assert endpoint(Party(vat_id="NO 123456785 MVA")) == ("0192", "123456785")
    assert endpoint(Party(vat_id="DE123456789", electronic_address="a@b.example")) == ("9930", "DE123456789")
    assert endpoint(Party(vat_id="ATU12345678")) is None


def test_peppol_id_is_marked_when_missing_or_unknown(invoice: Invoice) -> None:
    assert invoice.buyer.vat_id == ""  # e-mail only: no Peppol ID
    codes = {(i.code, i.field) for i in validate(invoice, "ehf") if i.severity == "error"}
    assert ("PEPPOL-ENDPOINT", "buyer.electronic_address") in codes
    assert "buyer.electronic_address" in required_fields(invoice, "ehf")
    invoice.buyer.electronic_address = "1234:abc"
    codes = {(i.code, i.field) for i in validate(invoice, "ehf") if i.severity == "error"}
    assert ("PEPPOL-EAS", "buyer.electronic_address") in codes


def test_references(invoice: Invoice) -> None:
    _norwegian_buyer(invoice)
    invoice.buyer_reference = invoice.order_reference = ""
    assert ("PEPPOL-R003", "buyer_reference") in {(i.code, i.field) for i in validate(invoice, "ehf")}
    invoice.order_reference = "PO-1"  # one of the two is enough abroad
    assert not [i for i in validate(invoice, "ehf") if i.severity == "error"]
    invoice.buyer = Party(
        name="Kunde AG",
        address=Address(line1="Hauptstr. 5", postcode="10115", city="Berlin"),
        electronic_address="9930:DE111111125",
    )
    for line in invoice.lines:
        line.vat_category, line.vat_rate = "S", Decimal("19")
    assert ("DE-R-015", "buyer_reference") in {(i.code, i.field) for i in validate(invoice, "ehf")}
    assert "buyer_reference" in required_fields(invoice, "ehf")


def test_xsd_catches_broken_ubl(invoice: Invoice) -> None:
    _norwegian_buyer(invoice)
    doc = etree.fromstring(build_ubl(invoice))
    doc.insert(0, etree.Element(f"{{{CBC}}}Unbekannt"))
    assert check_xsd(etree.tostring(doc))
    assert check_xml(etree.tostring(doc), "ehf")[0].code == "XSD"
    assert check_xsd(build_cii(invoice, "xrechnung"))  # CII is not UBL


def test_convert_returns_xml(invoice: Invoice) -> None:
    _norwegian_buyer(invoice)
    result = convert(invoice, "ehf")
    assert result.filename == "RE-2026-0042.xml" and result.media_type == "application/xml"
    invoice.issue_date = None
    with pytest.raises(NotExportable):
        convert(invoice, "ehf")


def test_export_api(client: TestClient, invoice: Invoice) -> None:
    _norwegian_buyer(invoice)
    r = client.post("/api/export/ehf", json=invoice.model_dump(mode="json"))
    assert r.status_code == 200, r.text
    assert b"urn:fdc:peppol.eu:2017:poacc:billing:3.0" in r.content
    docs = client.get("/api/documents", params={"profile": "ehf"}).json()
    assert docs["total"] == 1 and docs["items"][0]["profile"] == "ehf"
    invoice.buyer.vat_id = ""
    r = client.post("/api/export/ehf", json=invoice.model_dump(mode="json"))
    assert r.status_code == 422


def test_validate_endpoint_with_ehf(client: TestClient, invoice: Invoice) -> None:
    _norwegian_buyer(invoice)
    invoice.delivery_date = date(2026, 10, 31)
    r = client.post("/api/validate", json={"invoice": invoice.model_dump(mode="json"), "profile": "ehf"})
    assert r.status_code == 200
    assert not [i for i in r.json()["issues"] if i["severity"] == "error"]


def test_cii_uses_the_peppol_scheme_too(invoice: Invoice) -> None:
    """A Peppol ID in the electronic address also works for XRechnung/ZUGFeRD (scheme instead of EM)."""
    invoice.buyer.electronic_address = "0192:987654325"
    doc = etree.fromstring(build_cii(invoice, "xrechnung"))
    uri = doc.find(".//{*}BuyerTradeParty/{*}URIUniversalCommunication/{*}URIID")
    assert (uri.get("schemeID"), uri.text) == ("0192", "987654325")
    assert [i for i in check_xml(build_cii(invoice, "xrechnung"), "xrechnung") if i.severity == "error"] == []
