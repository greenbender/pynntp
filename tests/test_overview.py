"""XOVER, OVER and the compressed XZVER/XZHDR and gzip responses."""

from __future__ import annotations

import gzip
import zlib

import pytest

import nntp
from nntp.headerdict import HeaderDict
from tests.helpers import (
    DATE,
    MODE_READER,
    OVERVIEW_FMT,
    WELCOME,
    XOVER_LINES,
    Connect,
    check_xover,
    dot_stuff,
    xzver_server,
    yenc_encode,
    yenczlib,
)


def test_xover_plain(connect: Connect) -> None:
    client, _ = connect(
        WELCOME + MODE_READER + OVERVIEW_FMT + b"224 ok\r\n" + XOVER_LINES + b".\r\n"
    )
    check_xover(list(client.xover((1, 2))))


def test_overview_format_asked_again_after_reconnect(connect: Connect) -> None:
    # The new connection may serve another format; the old one mustn't be used
    other = b"215 fmt\r\nFrom:\r\nSubject:\r\n.\r\n"
    rows = b"224 ok\r\n" + XOVER_LINES + b".\r\n"
    client, _ = connect(
        WELCOME + MODE_READER + OVERVIEW_FMT + rows,
        WELCOME + MODE_READER + other + rows + rows,
    )
    check_xover(list(client.over((1, 2))))
    client.reconnect()
    result = list(client.over((1, 2)))
    assert (result[0][1]["from"], result[0][1]["subject"]) == ("hello", "me")
    result = list(client.over((1, 2)))  # Cached for this connection
    assert result[0][1]["from"] == "hello"


@pytest.mark.parametrize("number", [b" 1", b"1 ", b"-1", b"+1"])
def test_xover_article_number(connect: Connect, number: bytes) -> None:
    lines = number + XOVER_LINES[1:]  # The first row's number is 1
    server = OVERVIEW_FMT + b"224 ok\r\n" + lines + b".\r\n" + DATE
    client, _ = connect(WELCOME + MODE_READER + server)
    if number.strip().isdigit():  # Spaces around the number are tolerated
        check_xover(list(client.xover((1, 2))))
        assert client.date().year == 2024
    else:
        with pytest.raises(nntp.NNTPDataError, match="XOVER response"):
            list(client.xover((1, 2)))


@pytest.mark.parametrize("terminator", [False, True])
def test_xover_gzip(connect: Connect, terminator: bool) -> None:
    # The gzip trailer can arrive after the decompressed terminator
    if terminator:
        payload = gzip.compress(XOVER_LINES + b".\r\n")
    else:
        payload = gzip.compress(XOVER_LINES) + b".\r\n"
    server = OVERVIEW_FMT + b"224 ok COMPRESS=GZIP\r\n" + payload + DATE
    client, _ = connect(WELCOME + MODE_READER + server)
    check_xover(list(client.xover((1, 2))))
    assert client.date().year == 2024


def test_xover_gzip_bad_trailer_after_terminator(connect: Connect) -> None:
    payload = bytearray(gzip.compress(XOVER_LINES + b".\r\n"))
    payload[-8] ^= 0xFF  # Corrupt the gzip CRC, which follows the terminator
    server = OVERVIEW_FMT + b"224 ok COMPRESS=GZIP\r\n" + bytes(payload)
    client, _ = connect(WELCOME + MODE_READER + server)
    with pytest.raises(nntp.NNTPDataError, match="Decompression failed"):
        list(client.xover((1, 2)))


def test_xzver_truncated_stream(connect: Connect) -> None:
    deflate = zlib.compressobj(wbits=-15)
    raw = (deflate.compress(XOVER_LINES) + deflate.flush())[:-6]
    server = (
        b"224 ok\r\n=ybegin line=128 size=0 name=x\r\n"
        + dot_stuff(yenc_encode(raw, 128))
        + f"=yend size={len(raw)} crc32={zlib.crc32(raw):08x}\r\n.\r\n".encode()
    )
    client, _ = connect(WELCOME + MODE_READER + OVERVIEW_FMT + server)
    with pytest.raises(nntp.NNTPDataError, match="truncated"):
        list(client.xzver((1, 2)))


def test_xzver(connect: Connect) -> None:
    client, _ = connect(WELCOME + MODE_READER + OVERVIEW_FMT + xzver_server())
    check_xover(list(client.xzver((1, 2))))


def test_xover_full_field_and_empty_trailing(connect: Connect) -> None:
    fmt = b"215 fmt\r\nSubject:\r\nXref:full\r\nLines:\r\n.\r\n"
    lines = b"1\ts1\tXref: host alt.test:1\t5\r\n2\ts2\t\t\r\n"
    client, _ = connect(WELCOME + MODE_READER + fmt + b"224 ok\r\n" + lines + b".\r\n")
    assert list(client.xover((1, 2))) == [
        (1, HeaderDict({"subject": "s1", "xref": "host alt.test:1", "lines": "5"})),
        (2, HeaderDict({"subject": "s2", "xref": "", "lines": ""})),
    ]


def test_xover_default_fmt(connect: Connect) -> None:
    client, _ = connect(
        WELCOME + MODE_READER + b"503 no fmt\r\n" + b"224 ok\r\n1\ts\tf\r\n.\r\n"
    )
    assert list(client.xover()) == [(1, HeaderDict({"Subject": "s", "From": "f"}))]
    assert client.overview_fmt[:2] == ("Subject", "From")


def test_xover_bad_line(connect: Connect) -> None:
    client, _ = connect(
        WELCOME + MODE_READER + OVERVIEW_FMT + b"224 ok\r\nx\ty\r\n.\r\n"
    )
    with pytest.raises(nntp.NNTPDataError, match="Invalid XOVER response"):
        list(client.xover())


@pytest.mark.parametrize(
    ("arg", "sent"), [((1, 2), b"OVER 1-2"), ("<a@b>", b"OVER <a@b>"), (None, b"OVER")]
)
def test_over(connect: Connect, arg: object, sent: bytes) -> None:
    server = OVERVIEW_FMT + b"224 ok\r\n" + XOVER_LINES + b".\r\n"
    client, sock = connect(WELCOME + MODE_READER + server)
    check_xover(list(client.over(arg)))  # type: ignore[arg-type]
    assert sock.sent.endswith(sent + b"\r\n")


@pytest.mark.parametrize("arg", ["", " ", "\t"])
@pytest.mark.parametrize("method", ["over", "xover", "xzver"])
def test_overview_empty_message_id_range_sends_nothing(
    connect: Connect, method: str, arg: str
) -> None:
    client, sock = connect(WELCOME + MODE_READER)
    sock.sent = b""
    with pytest.raises(ValueError, match="Invalid message-id"):
        getattr(client, method)(arg)
    assert sock.sent == b""


def test_xzhdr(connect: Connect) -> None:
    server = yenczlib(b"221", b"1 hello\r\n2 world\r\n")
    client, sock = connect(WELCOME + MODE_READER + server)
    assert list(client.xzhdr("Subject", (1, 2))) == [(1, "hello"), (2, "world")]
    assert sock.sent.endswith(b"XZHDR Subject 1-2\r\n")


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (b"1 hello\r\n2 world\r\n", ["1 hello\r\n", "2 world\r\n"]),
        (b"1 hello\r\n2 world", ["1 hello\r\n", "2 world\r\n"]),
        (b"1 hello\r\n2 world\r", ["1 hello\r\n", "2 world\r\n"]),
        (b"1 hello\r\n2 world\n", ["1 hello\r\n", "2 world\r\n"]),
        (b"1 hello\r\n\r", ["1 hello\r\n"]),  # Nothing but a cut-short CRLF
    ],
)
def test_xz_last_row_without_crlf(
    connect: Connect, payload: bytes, expected: list[str]
) -> None:
    client, _ = connect(WELCOME + MODE_READER + yenczlib(b"221", payload) + DATE)
    code, message = client.command("XZHDR Subject 1-2")
    assert list(client.info(code, message, yz=True)) == expected
    assert client.date().year == 2024


def test_xzver_last_row_without_crlf(connect: Connect) -> None:
    server = OVERVIEW_FMT + yenczlib(b"224", XOVER_LINES.rstrip(b"\r\n")) + DATE
    client, _ = connect(WELCOME + MODE_READER + server)
    check_xover(list(client.xzver((1, 2))))
    assert client.date().year == 2024


@pytest.mark.parametrize(
    ("server", "match"),
    [
        (b"224 ok\r\nnot a ybegin line\r\n.\r\n", "Bad yEnc header"),
        (xzver_server(crc=1), "CRC"),
        (b"224 ok\r\n=ybegin line=128 size=0 name=x\r\n.\r\n", "Missing yEnc trailer"),
        (yenczlib(b"224", XOVER_LINES, trailer="=yend size=1"), "trailer says 1"),
        (
            b"224 ok\r\n=ybegin line=128 size=0 name=x\r\n"
            + yenc_encode(b"\xff\xff not deflate")
            + b"=yend size=1 crc32=00000000\r\n.\r\n",
            "Decompression failed",
        ),
    ],
)
def test_xzver_errors(connect: Connect, server: bytes, match: str) -> None:
    client, _ = connect(WELCOME + MODE_READER + OVERVIEW_FMT + server)
    with pytest.raises(nntp.NNTPDataError, match=match):
        list(client.xzver((1, 2)))


def test_xover_short_line_missing_full_field(connect: Connect) -> None:
    fmt = b"215 fmt\r\nSubject:\r\nXref:full\r\n.\r\n"
    server = fmt + b"224 ok\r\n1\ts1\r\n.\r\n"
    client, _ = connect(WELCOME + MODE_READER + server)
    assert list(client.xover((1,))) == [(1, HeaderDict({"subject": "s1"}))]


def test_xzver_tiny_lines(connect: Connect) -> None:
    # One byte per yEnc line: many lines inflate to nothing on their own
    server = yenczlib(b"224", XOVER_LINES, line_length=1)
    client, _ = connect(WELCOME + MODE_READER + OVERVIEW_FMT + server)
    check_xover(list(client.xzver((1, 2))))


def test_xzver_empty_response(connect: Connect) -> None:
    server = OVERVIEW_FMT + b"224 none\r\n.\r\n" + DATE
    client, _ = connect(WELCOME + MODE_READER + server)
    assert list(client.xzver((1, 2))) == []
    assert client.date().year == 2024  # Read to the end; still in sync


def test_xzhdr_empty_response(connect: Connect) -> None:
    client, _ = connect(WELCOME + MODE_READER + b"221 none\r\n.\r\n" + DATE)
    assert list(client.xzhdr("Subject", (1, 2))) == []
    assert client.date().year == 2024


def test_overview_fmt_temporary_error_not_cached(connect: Connect) -> None:
    server = b"400 busy\r\n" + OVERVIEW_FMT + b"224 ok\r\n.\r\n"
    client, _ = connect(WELCOME + MODE_READER + server)
    with pytest.raises(nntp.NNTPTemporaryError):
        list(client.xover())
    assert list(client.xover()) == []  # Retried, not cached as the default
