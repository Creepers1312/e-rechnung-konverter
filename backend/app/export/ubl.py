"""Generate EHF / Peppol BIS Billing 3.0 (UBL 2.1) XML from an `Invoice`.

EHF ("Elektronisk handelsformat") is the Norwegian e-invoice format; since
EHF 3.0 it *is* Peppol BIS Billing 3.0, a CIUS of EN 16931 in UBL syntax.
Type code 381 produces a UBL `CreditNote`, everything else an `Invoice`.

Element order follows the UBL 2.1 XSD – do not reorder casually. The XML is
checked against the XSD (`check_xsd`) and the official EN 16931 (UBL) and
Peppol BIS 3 Schematron rules (`app/schematron.py`) before release.

Peppol needs an electronic address (EndpointID) with a code from the EAS list
for seller and buyer – an e-mail address is *not* allowed. `endpoint` takes an
explicit Peppol ID from the "electronic address" field ("0192:123456789") or
derives it from the VAT ID (Norway: organisation number, scheme 0192;
Germany: VAT ID, scheme 9930).
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from lxml import etree

from ..model import Address, Invoice, LineItem, Party, compute_totals
from .cii import EXEMPTION_REASONS, PEPPOL_ID

CUSTOMIZATION_ID = "urn:cen.eu:en16931:2017#compliant#urn:fdc:peppol.eu:2017:poacc:billing:3.0"
PROFILE_ID = "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"

NS_INVOICE = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
NS_CREDIT_NOTE = "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "data" / "ubl" / "maindoc"

NO_VAT = re.compile(r"^NO(\d{9})(MVA)?$")
DE_VAT = re.compile(r"^DE\d{9}$")


# Electronic Address Scheme codes accepted by Peppol (PEPPOL-EN16931-UBL.sch, `eaid`, release 3.1.0)
_EAS = (
    "0002 0007 0009 0060 0088 0096 0097 0106 0130 0135 0142 0151 0158 0183 0184 0188 0190 0191 0192 0195 "
    "0196 0198 0199 0200 0201 0204 0208 0209 0210 0211 0216 0218 0221 0225 0230 0235 0240 0242 0244 0245 "
    "0246 0248 9910 9913 9914 9915 9918 9919 9920 9922 9923 9924 9925 9926 9927 9928 9929 9930 9931 9932 "
    "9933 9934 9935 9936 9937 9938 9939 9940 9941 9942 9943 9944 9945 9946 9947 9948 9949 9950 9951 9952 "
    "9953 9957 9959"
)
EAS_CODES = frozenset(_EAS.split())


def endpoint(party: Party) -> tuple[str, str] | None:
    """(EAS scheme, identifier) for the Peppol EndpointID, or None if none can be determined."""
    explicit = PEPPOL_ID.match(party.electronic_address.strip())
    if explicit:
        return explicit.group(1), explicit.group(2)
    return endpoint_from_vat(party.vat_id)


def endpoint_from_vat(vat_id: str) -> tuple[str, str] | None:
    vat = vat_id.replace(" ", "").upper()
    if m := NO_VAT.match(vat):
        return "0192", m.group(1)  # Norwegian organisation number (Enhetsregisteret)
    if DE_VAT.match(vat):
        return "9930", vat  # German VAT ID
    return None


def _c(parent: etree._Element, tag: str, text: str | None = None, **attrs: str) -> etree._Element:
    el = etree.SubElement(parent, f"{{{CBC}}}{tag}", attrs)
    if text is not None:
        el.text = text
    return el


def _a(parent: etree._Element, tag: str) -> etree._Element:
    return etree.SubElement(parent, f"{{{CAC}}}{tag}")


def _amount(value: Decimal) -> str:
    return f"{value:.2f}"


def _number(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text if "." not in text else text.rstrip("0").rstrip(".") or "0"


def _address(parent: etree._Element, tag: str, a: Address) -> None:
    addr = _a(parent, tag)
    if a.line1:
        _c(addr, "StreetName", a.line1)
    if a.line2:
        _c(addr, "AdditionalStreetName", a.line2)
    if a.city:
        _c(addr, "CityName", a.city)
    if a.postcode:
        _c(addr, "PostalZone", a.postcode)
    _c(_a(addr, "Country"), "IdentificationCode", a.country_code or "DE")


def _party(parent: etree._Element, tag: str, party: Party, *, seller: bool) -> None:
    p = _a(_a(parent, tag), "Party")
    ep = endpoint(party)
    if ep:
        _c(p, "EndpointID", ep[1], schemeID=ep[0])
    _address(p, "PostalAddress", party.address)
    if party.vat_id:
        scheme = _a(p, "PartyTaxScheme")
        _c(scheme, "CompanyID", party.vat_id.replace(" ", ""))
        _c(_a(scheme, "TaxScheme"), "ID", "VAT")
    if seller and party.tax_number:  # BT-32: tax registration other than VAT
        scheme = _a(p, "PartyTaxScheme")
        _c(scheme, "CompanyID", party.tax_number)
        _c(_a(scheme, "TaxScheme"), "ID", "TAX")
    legal = _a(p, "PartyLegalEntity")
    _c(legal, "RegistrationName", party.name)
    if ep and ep[0] == "0192":  # BT-30 / BT-47: Norwegian organisation number
        _c(legal, "CompanyID", ep[1], schemeID="0192")
    c = party.contact
    if c.name or c.phone or c.email:
        contact = _a(p, "Contact")
        if c.name:
            _c(contact, "Name", c.name)
        if c.phone:
            _c(contact, "Telephone", c.phone)
        if c.email:
            _c(contact, "ElectronicMail", c.email)


def _tax_category(parent: etree._Element, tag: str, category: str, rate: Decimal, *, reason: bool) -> None:
    cat = _a(parent, tag)
    _c(cat, "ID", category)
    _c(cat, "Percent", _number(rate))
    if reason and category in EXEMPTION_REASONS:
        _c(cat, "TaxExemptionReason", EXEMPTION_REASONS[category])
    _c(_a(cat, "TaxScheme"), "ID", "VAT")


def _line(root: etree._Element, line: LineItem, cur: str, *, credit: bool) -> None:
    el = _a(root, "CreditNoteLine" if credit else "InvoiceLine")
    _c(el, "ID", line.id)
    _c(el, "CreditedQuantity" if credit else "InvoicedQuantity", _number(line.quantity), unitCode=line.unit_code)
    _c(el, "LineExtensionAmount", _amount(line.net_amount), currencyID=cur)
    item = _a(el, "Item")
    _c(item, "Name", line.name)
    if line.seller_item_id:
        _c(_a(item, "SellersItemIdentification"), "ID", line.seller_item_id)
    rate = line.vat_rate if line.vat_category == "S" else Decimal("0")
    _tax_category(item, "ClassifiedTaxCategory", line.vat_category, rate, reason=False)
    price = _a(el, "Price")
    _c(price, "PriceAmount", _number(line.unit_price), currencyID=cur)
    if line.price_base_quantity != 1:  # BT-149/150, e.g. price per 100 kg
        _c(price, "BaseQuantity", _number(line.price_base_quantity), unitCode=line.unit_code)


def build_ubl(invoice: Invoice) -> bytes:
    totals = compute_totals(invoice)
    cur = invoice.currency
    credit = invoice.type_code == "381"
    ns = NS_CREDIT_NOTE if credit else NS_INVOICE
    root = etree.Element(f"{{{ns}}}{'CreditNote' if credit else 'Invoice'}", nsmap={None: ns, "cac": CAC, "cbc": CBC})

    _c(root, "CustomizationID", CUSTOMIZATION_ID)
    _c(root, "ProfileID", PROFILE_ID)
    _c(root, "ID", invoice.number)
    _c(root, "IssueDate", (invoice.issue_date or date.today()).isoformat())
    pay = invoice.payment
    if not credit and pay.due_date:
        _c(root, "DueDate", pay.due_date.isoformat())
    _c(root, "CreditNoteTypeCode" if credit else "InvoiceTypeCode", invoice.type_code)
    if invoice.note:
        _c(root, "Note", invoice.note)
    _c(root, "DocumentCurrencyCode", cur)
    if invoice.buyer_reference:
        _c(root, "BuyerReference", invoice.buyer_reference)
    if invoice.order_reference:
        _c(_a(root, "OrderReference"), "ID", invoice.order_reference)

    _party(root, "AccountingSupplierParty", invoice.seller, seller=True)
    _party(root, "AccountingCustomerParty", invoice.buyer, seller=False)

    intra_eu = any(line.vat_category == "K" for line in invoice.lines)
    if invoice.delivery_date or intra_eu:
        delivery = _a(root, "Delivery")
        if invoice.delivery_date:
            _c(delivery, "ActualDeliveryDate", invoice.delivery_date.isoformat())
        if intra_eu:  # BR-IC-12: deliver-to country; goods go to the buyer's address
            _address(_a(delivery, "DeliveryLocation"), "Address", invoice.buyer.address)

    if pay.iban or pay.means_code:
        means = _a(root, "PaymentMeans")
        _c(means, "PaymentMeansCode", pay.means_code or "58")
        if credit and pay.due_date:  # BT-9 sits here in a credit note
            _c(means, "PaymentDueDate", pay.due_date.isoformat())
        _c(means, "PaymentID", invoice.number)
        if pay.iban:
            account = _a(means, "PayeeFinancialAccount")
            _c(account, "ID", pay.iban.replace(" ", ""))
            if pay.account_holder:
                _c(account, "Name", pay.account_holder)
            if pay.bic:
                _c(_a(account, "FinancialInstitutionBranch"), "ID", pay.bic)
    if pay.terms:
        _c(_a(root, "PaymentTerms"), "Note", pay.terms)

    tax_total = _a(root, "TaxTotal")
    _c(tax_total, "TaxAmount", _amount(totals.tax_total), currencyID=cur)
    for b in totals.breakdown:
        sub = _a(tax_total, "TaxSubtotal")
        _c(sub, "TaxableAmount", _amount(b.basis), currencyID=cur)
        _c(sub, "TaxAmount", _amount(b.amount), currencyID=cur)
        _tax_category(sub, "TaxCategory", b.category, b.rate, reason=True)

    money = _a(root, "LegalMonetaryTotal")
    _c(money, "LineExtensionAmount", _amount(totals.line_total), currencyID=cur)
    _c(money, "TaxExclusiveAmount", _amount(totals.tax_basis_total), currencyID=cur)
    _c(money, "TaxInclusiveAmount", _amount(totals.grand_total), currencyID=cur)
    _c(money, "PayableAmount", _amount(totals.due_payable), currencyID=cur)

    for line in invoice.lines:
        _line(root, line, cur, credit=credit)

    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True)


@lru_cache(maxsize=2)
def _schema(credit: bool) -> etree.XMLSchema:
    name = "UBL-CreditNote-2.1.xsd" if credit else "UBL-Invoice-2.1.xsd"
    return etree.XMLSchema(etree.parse(str(SCHEMA_DIR / name)))


def check_xsd(xml: bytes) -> str | None:
    """None if the UBL XML is valid against the OASIS UBL 2.1 schema, else the first error."""
    doc = etree.fromstring(xml)
    schema = _schema(etree.QName(doc).localname == "CreditNote")
    if schema.validate(doc):
        return None
    err = schema.error_log.last_error
    return f"Zeile {err.line}: {err.message}" if err else "unbekannter Schema-Fehler"
