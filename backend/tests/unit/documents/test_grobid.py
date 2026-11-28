"""GROBID responses. The TEI below is hand-written test data."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.documents.grobid_parser import GrobidError, GROBIDParser, parse_tei

TEI = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <teiHeader>
    <fileDesc><titleStmt><title>A Test Paper</title></titleStmt></fileDesc>
    <profileDesc><abstract><div><p><s coords="1,1,1,1,1">We test parsing.</s></p></div></abstract>
    </profileDesc>
  </teiHeader>
  <text><body>
    <div><head coords="2,1,1,1,1">Methods</head>
      <p><s coords="2,1,1,1,1">We follow <ref type="bibr">[1]</ref> closely.</s>
         <s coords="3,1,1,1,1;3,2,2,2,2">This sentence is on page three.</s></p>
      <p><s coords="4,1,1,1,1">And this one is on page four.</s></p>
    </div>
    <div><head>Empty</head></div>
  </body></text>
</TEI>"""


def test_sections_keep_inline_references_and_page_numbers() -> None:
    document = parse_tei(TEI, page_count=6)

    assert document.title == "A Test Paper" and document.page_count == 6
    assert [s.heading for s in document.sections] == ["Abstract", "Methods"]
    methods = document.sections[1]
    assert methods.text.startswith("We follow [1] closely. This sentence")
    assert (methods.page_start, methods.page_end) == (2, 4)
    assert methods.page_at(methods.text.index("This sentence")) == 3
    assert methods.page_at(methods.text.index("And this one")) == 4
    assert methods.char_offset_start == len(document.sections[0].text) + 2


async def test_requests_sentence_coordinates(tmp_path: Path) -> None:
    sent: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.read())
        assert str(request.url) == "http://grobid.test/api/processFulltextDocument"
        return httpx.Response(200, text=TEI)

    path = tmp_path / "a.pdf"
    path.write_bytes(b"%PDF-1.4")
    parser = GROBIDParser("http://grobid.test/", httpx.MockTransport(handler))

    document = await parser.parse(path, page_count=4)

    assert document.parser_name == "grobid"
    assert b'name="segmentSentences"' in sent[0] and b'name="teiCoordinates"' in sent[0]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503),
        httpx.Response(200, text="not xml"),
        httpx.Response(200, text='<TEI xmlns="http://www.tei-c.org/ns/1.0"/>'),
    ],
)
async def test_any_failure_is_reported_as_grobid_error(
    tmp_path: Path, response: httpx.Response
) -> None:
    path = tmp_path / "a.pdf"
    path.write_bytes(b"%PDF-1.4")
    parser = GROBIDParser("http://grobid.test", httpx.MockTransport(lambda request: response))

    with pytest.raises(GrobidError):
        await parser.parse(path, page_count=1)
