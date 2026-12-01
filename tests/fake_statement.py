"""A made-up Trade Republic depot statement, as text and as a small PDF.

Every name, address, number and security here is invented. The ISINs have valid check
digits but belong to no real listing. The personal details are deliberately distinctive
so a test can prove that none of them comes through an import.
"""

from __future__ import annotations

HOLDER = "Erika Quoxbeispiel"
STREET = "Zwiebelmusterweg 17"
TOWN = "D 01234 Fantasiestadt"
DEPOT_NO = "987654321"
PERSONAL = ("Erika", "Quoxbeispiel", "Zwiebelmusterweg", "01234", "Fantasiestadt", DEPOT_NO)

ZORBEX = "DE000ZRBX006"  # a company
GLOBEX = "IE00GLBX0009"  # a fund
COIN = "XF000ZRC0003"  # a crypto pseudo-ISIN

PAGE_1 = [
    "TRADE REPUBLIC BANK GMBH  KASTANIENALLEE 32  10435 BERLIN",
    f"{HOLDER} SEITE 1 von 2",
    f"{STREET} DATUM 02.12.2026",
    f"{TOWN} DEPOT {DEPOT_NO}",
    "DEPOTAUSZUG",
    "zum 28.11.2026",
    "POSITIONEN",
    f"Aufstellung über die Wertpapiere in Deinem Depot {DEPOT_NO} zum 28.11.2026.",
    "NOMINALE WERTPAPIERBEZEICHNUNG KURS PRO STÜCK KAUFWERT IN EUR GEWINN / VERLUST "
    "KURSWERT IN EUR",
    "12,5 Stk. Zorbex Widgets AG 40,10 EUR 450,00 51,25 EUR 501,25",
    "Inhaber-Aktien o.N. 28.11.2026 11,39%",
    f"ISIN: {ZORBEX}",
    "1.234,567891 Stk. Globex World 98,765 EUR 100.000,00 21.932,10 EUR 121.932,10",
    "Index UCITS ETF 28.11.2026 21,93%",
    "Registered Shs USD",
    "(Acc) o.N.",
    f"ISIN: {GLOBEX}",
    "Wertpapierrechnung",
    "Lagerland: Republik",
    "Irland",
]
PAGE_2 = [
    "TRADE REPUBLIC BANK GMBH  KASTANIENALLEE 32  10435 BERLIN",
    f"{HOLDER} SEITE 2 von 2",
    f"{TOWN} DEPOT {DEPOT_NO}",
    "NOMINALE WERTPAPIERBEZEICHNUNG KURS PRO STÜCK KAUFWERT IN EUR GEWINN / VERLUST "
    "KURSWERT IN EUR",
    "0,0421 Stk. Zorbcoin 2.500,00 EUR 90,00 15,25 EUR 105,25",
    "28.11.2026 16,94%",
    f"ISIN: {COIN}",
    "ANZAHL POSITIONEN: 3 SUMME KURSWERTE: 122.538,60 EUR",
    "Bitte beachte:",
    "Trade Republic Bank GmbH www.traderepublic.com Sitz der Gesellschaft: Düsseldorf",
]
PAGES = ["\n".join(PAGE_1), "\n".join(PAGE_2)]
TOTAL = "122538.60"


def _pdf_string(text: str) -> bytes:
    raw = text.encode("cp1252")
    return b"(" + raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)") + b")"


def make_pdf(pages: list[list[str]]) -> bytes:
    """A minimal valid PDF: one Helvetica text line per entry, top to bottom."""
    objs: list[bytes] = []
    n_pages = len(pages)
    font_id = 3 + 2 * n_pages
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n_pages))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())
    for i, lines in enumerate(pages):
        content = (
            b"BT /F1 9 Tf 11 TL 40 800 Td "
            + b" ".join(_pdf_string(line) + b" Tj T*" for line in lines)
            + b" ET"
        )
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {4 + 2 * i} 0 R >>".encode()
        )
        objs.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    objs.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for k, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % k + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objs) + 1,
        xref,
    )
    return bytes(out)
