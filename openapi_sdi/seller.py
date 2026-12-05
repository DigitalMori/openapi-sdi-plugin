"""The seller of a FatturaPA document (SRP: pure XML reading, no network).

Openapi handles invoices of the registered ``fiscal_id`` only: a different seller in the XML is a
configuration mistake, caught before sending.
"""

import xml.etree.ElementTree as ET
from typing import Set

from .config import fiscal_id_of

_SELLER = "FatturaElettronicaHeader/CedentePrestatore/DatiAnagrafici"


def seller_fiscal_ids(xml: bytes) -> Set[str]:
    """The seller's VAT number and fiscal code, as Openapi writes a ``fiscal_id`` (empty: none readable).

    ``xml`` is the document ZenShop built and validated against the schema, not outside input.
    """
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return set()
    values = (root.findtext(f"{_SELLER}/{path}") for path in ("IdFiscaleIVA/IdCodice", "CodiceFiscale"))
    return {fiscal_id for fiscal_id in map(fiscal_id_of, values) if fiscal_id}
