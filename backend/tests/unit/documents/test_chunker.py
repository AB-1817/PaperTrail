from __future__ import annotations

from itertools import pairwise

from app.documents.chunker import chunk_document, estimate_tokens
from app.documents.parser_interface import ParsedDocument, ParsedSection


def sentences(count: int, prefix: str = "w") -> str:
    """`count` ten-word sentences with every word distinct."""
    return " ".join(
        " ".join(f"{prefix}{n}x{i}" for i in range(9)) + f" {prefix}{n}end." for n in range(count)
    )


def section(
    text: str, offset: int = 0, heading: str | None = "Methods", **kwargs: object
) -> ParsedSection:
    values: dict[str, object] = {"page_start": 1, "page_end": 1, "page_breaks": []}
    values.update(kwargs)
    return ParsedSection(heading=heading, text=text, char_offset_start=offset, **values)  # type: ignore[arg-type]


def document(*sections: ParsedSection) -> ParsedDocument:
    return ParsedDocument(title=None, sections=list(sections), page_count=9, parser_name="test")


def test_offsets_locate_each_chunk_in_its_section() -> None:
    first = section(sentences(100, "a"))
    second = section(sentences(100, "b"), offset=len(first.text) + 2, heading="Results")

    chunks = chunk_document(document(first, second))

    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    for chunk in chunks:
        source = first if chunk.section == "Methods" else second
        start = chunk.char_offset - source.char_offset_start
        assert source.text[start : start + len(chunk.text)] == chunk.text
    assert len({c.char_offset for c in chunks}) == len(chunks)


def test_chunks_never_cross_a_section_boundary() -> None:
    chunks = chunk_document(
        document(section(sentences(50, "a")), section(sentences(50, "b"), heading="Results"))
    )

    for chunk in chunks:
        prefixes = {word[0] for word in chunk.text.split()}
        assert prefixes == ({"a"} if chunk.section == "Methods" else {"b"})


def test_neighbouring_chunks_overlap_by_64_tokens() -> None:
    chunks = chunk_document(document(section(sentences(120))))

    assert len(chunks) > 2
    for previous, following in pairwise(chunks):
        # 64 tokens are estimated as 48 words.
        assert following.text.split()[:48] == previous.text.split()[-48:]


def test_chunks_stay_within_the_target_and_end_at_a_sentence() -> None:
    chunks = chunk_document(document(section(sentences(120))))

    assert all(c.token_count <= 512 for c in chunks)
    assert all(c.text.endswith(".") for c in chunks)
    assert chunks[0].token_count == estimate_tokens(len(chunks[0].text.split()))


def test_text_without_sentence_ends_is_still_split() -> None:
    chunks = chunk_document(document(section(" ".join(f"w{i}" for i in range(1000)))))

    assert [len(c.text.split()) for c in chunks] == [384, 384, 328]
    assert chunks[-1].text.split()[-1] == "w999"


def test_fragments_under_50_tokens_are_discarded() -> None:
    short = section(" ".join(["word"] * 36))  # 48 tokens
    enough = section(" ".join(["word"] * 38), heading="Results")  # 51 tokens

    chunks = chunk_document(document(short, enough))

    assert [c.section for c in chunks] == ["Results"]


def test_page_number_is_that_of_the_chunks_first_character() -> None:
    text = sentences(120)
    second_page = text.index("w45x0")
    third_page = text.index("w90x0")
    chunks = chunk_document(
        document(
            section(
                text,
                page_start=3,
                page_end=5,
                page_breaks=[(0, 3), (second_page, 4), (third_page, 5)],
            )
        )
    )

    for chunk in chunks:
        expected = 3 + (chunk.char_offset >= second_page) + (chunk.char_offset >= third_page)
        assert chunk.page_number == expected
    assert {c.page_number for c in chunks} >= {3, 4}
