"""Step 5 (online part) of docs/plugins/ani-colle.md: photos of an item."""

import hashlib
import struct
import uuid
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from lifeboard.main import create_app
from lifeboard.plugins.library import photos
from lifeboard.plugins.library.models import LibraryPhoto
from tests.clients import anon_client, auth_client

T0 = datetime(2026, 1, 1, 12, tzinfo=UTC)


def png(width: int = 3, height: int = 2) -> bytes:
    """A well-formed PNG header and chunks; the pixels are one stored block, not a real image
    (the server reads headers only)."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\0" * 8))
        + chunk(b"IEND", b"")
    )


def jpeg(width: int = 5, height: int = 4) -> bytes:
    sof = b"\x08" + struct.pack(">HH", height, width) + b"\x01\x01\x11\x00"
    return (
        b"\xff\xd8"
        + b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
        + b"\xff\xc0"
        + struct.pack(">H", len(sof) + 2)
        + sof
        + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
        + b"\x12\x34\xff\x00\x56"
        + b"\xff\xd9"
    )


def webp(kind: str, width: int = 7, height: int = 6) -> bytes:
    if kind == "lossy":
        body = b"VP8 " + struct.pack("<I", 10) + b"\x00\x00\x00\x9d\x01\x2a"
        body += struct.pack("<HH", width, height)
    elif kind == "lossless":
        bits = (width - 1) | ((height - 1) << 14)
        body = b"VP8L" + struct.pack("<I", 5) + b"\x2f" + struct.pack("<I", bits)
        body += b"\x00"  # pad to even
    else:
        flags = struct.pack("<I", 0)
        size = (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
        body = b"VP8X" + struct.pack("<I", 10) + flags + size
    return b"RIFF" + struct.pack("<I", len(body) + 4) + b"WEBP" + body


@pytest.fixture
def client(library_session: Session) -> TestClient:
    return auth_client(create_app())


def item(client: TestClient, **over: object) -> str:
    item_id = str(uuid.uuid4())
    body = {
        "kind": "figure",
        "status": "owned",
        "title": "Frieren",
        "created_at": T0.isoformat(),
        "updated_at": T0.isoformat(),
    } | over
    assert client.put(f"/api/library/items/{item_id}", json=body).status_code == 200
    return item_id


def upload(
    client: TestClient, item_id: str, data: bytes, *, name: str = "p.jpg", mime: str = "image/jpeg"
):
    return client.post(f"/api/library/items/{item_id}/photos", files={"file": (name, data, mime)})


def folder(data_dir: Path) -> list[str]:
    return sorted(p.name for p in (data_dir / "photos").iterdir())


@pytest.mark.parametrize(
    ("data", "kind", "size"),
    [
        (jpeg(5, 4), "image/jpeg", (5, 4)),
        (png(3, 2), "image/png", (3, 2)),
        (webp("lossy", 7, 6), "image/webp", (7, 6)),
        (webp("lossless", 9, 8), "image/webp", (9, 8)),
        (webp("extended", 11, 10), "image/webp", (11, 10)),
    ],
    ids=["jpeg", "png", "webp-lossy", "webp-lossless", "webp-extended"],
)
def test_the_header_gives_type_and_size(data: bytes, kind: str, size: tuple[int, int]) -> None:
    found = photos.sniff(data)
    assert (found.content_type, (found.width, found.height)) == (kind, size)


def test_a_round_trip_upload_list_serve_delete(client: TestClient, data_dir: Path) -> None:
    item_id = item(client)
    data = jpeg()
    r = upload(client, item_id, data)
    assert r.status_code == 201, r.text
    photo = r.json()
    assert photo["item_id"] == item_id
    assert (photo["content_type"], photo["width"], photo["height"], photo["bytes"]) == (
        "image/jpeg",
        5,
        4,
        len(data),
    )
    assert photo["url"] == f"/api/library/photos/{photo['id']}"
    name = f"{hashlib.sha256(data).hexdigest()}.jpg"
    assert folder(data_dir) == [name]
    assert (data_dir / "photos" / name).read_bytes() == data

    listed = client.get("/api/library/photos").json()["photos"]
    assert [p["id"] for p in listed] == [photo["id"]]
    assert client.get("/api/library/photos", params={"item_id": item_id}).json() == {
        "photos": listed
    }

    served = client.get(photo["url"])
    assert served.status_code == 200
    assert served.content == data
    assert served.headers["content-type"] == "image/jpeg"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["cache-control"].startswith("private, max-age=")
    again = client.get(photo["url"], headers={"If-None-Match": served.headers["etag"]})
    assert again.status_code == 304

    assert client.delete(photo["url"]).status_code == 204
    assert client.delete(photo["url"]).status_code == 204  # idempotent
    assert client.get(photo["url"]).status_code == 404
    assert client.get("/api/library/photos").json() == {"photos": []}
    assert folder(data_dir) == [name]  # a file is never deleted


def test_the_type_comes_from_the_bytes_not_the_upload(client: TestClient) -> None:
    item_id = item(client)
    r = upload(client, item_id, png(), name="x.svg", mime="image/svg+xml")
    assert r.status_code == 201 and r.json()["content_type"] == "image/png"
    assert client.get(r.json()["url"]).headers["content-type"] == "image/png"


SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>'
HUGE_PNG = png(20_000, 20_000)
PNG_HEADER_ONLY = png()[:33]  # signature and IHDR, then nothing
PNG_BAD_CRC = png()[:29] + b"\0\0\0\0" + png()[33:]
PNG_TRAILING = png() + b"<script>"
JPEG_NO_SCAN = jpeg()[:20]
JPEG_NO_EOI = jpeg()[:-2]


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(SVG, id="svg"),
        pytest.param(b"<html><script>alert(1)</script></html>", id="html"),
        pytest.param(b"GIF89a" + b"\0" * 20, id="gif"),
        pytest.param(b"\x89PNG\r\n\x1a\n" + b"garbage" * 20, id="png-header-on-garbage"),
        pytest.param(PNG_HEADER_ONLY, id="png-cut-after-ihdr"),
        pytest.param(PNG_BAD_CRC, id="png-bad-crc"),
        pytest.param(PNG_TRAILING, id="png-trailing-bytes"),
        pytest.param(b"\xff\xd8\xff" + b"\0" * 50, id="jpeg-header-on-garbage"),
        pytest.param(JPEG_NO_SCAN, id="jpeg-cut-before-scan"),
        pytest.param(JPEG_NO_EOI, id="jpeg-without-end"),
        pytest.param(b"RIFF\x04\0\0\0WEBP", id="webp-empty"),
        pytest.param(
            b"RIFF" + struct.pack("<I", 4000) + b"WEBPVP8 " + b"\0" * 30, id="webp-size-lies"
        ),
        pytest.param(b"", id="zero-bytes"),
        pytest.param(b"\xff", id="one-byte"),
        pytest.param(HUGE_PNG, id="png-20000-square"),
        pytest.param(jpeg(0, 5), id="jpeg-zero-width"),
        pytest.param(jpeg(10_001, 5), id="jpeg-too-wide"),
        pytest.param(webp("extended", 10_000, 10_000), id="webp-over-the-pixel-cap"),
    ],
)
def test_what_is_not_a_photo_is_refused_and_nothing_is_kept(
    client: TestClient, data_dir: Path, data: bytes
) -> None:
    item_id = item(client)
    r = upload(client, item_id, data, mime="image/png")
    assert r.status_code == 422, r.text
    assert "detail" in r.json()
    assert not (data_dir / "photos").exists() or folder(data_dir) == []
    assert client.get("/api/library/photos").json() == {"photos": []}


def test_a_photo_over_the_cap_is_refused(client: TestClient, data_dir: Path) -> None:
    item_id = item(client)
    big = jpeg() + b"\0" * photos.MAX_BYTES  # one valid file, too big
    assert upload(client, item_id, big).status_code == 413
    just = jpeg()
    just = just[:-2] + b"\0" * (photos.MAX_BYTES - len(just)) + just[-2:]
    assert len(just) == photos.MAX_BYTES
    assert upload(client, item_id, just).status_code == 201


def test_the_request_shape_is_checked(client: TestClient) -> None:
    item_id = item(client)
    url = f"/api/library/items/{item_id}/photos"
    assert client.post(url, files={"other": ("a.jpg", jpeg(), "image/jpeg")}).status_code == 422
    assert client.post(url, files={"file": (None, "text, not a file")}).status_code == 422
    assert client.post(url, data={"file": "a form, not multipart"}).status_code == 415
    assert (
        client.post(url, content=jpeg(), headers={"Content-Type": "image/jpeg"}).status_code == 415
    )
    assert (
        client.post(url, content=b"x", headers={"Content-Type": "application/json"}).status_code
        == 422
    )
    bad = client.post(
        url, content=b"--x\r\nbroken", headers={"Content-Type": "multipart/form-data; boundary=x"}
    )
    assert bad.status_code in (400, 422)
    two = client.post(
        url,
        files=[
            ("file", ("a.jpg", jpeg(), "image/jpeg")),
            ("file", ("b.jpg", jpeg(), "image/jpeg")),
        ],
    )
    assert two.status_code < 500


def test_the_same_image_twice_is_one_file(client: TestClient, data_dir: Path) -> None:
    first, second = item(client), item(client)
    data = png()
    a = upload(client, first, data, mime="image/png").json()
    b = upload(client, first, data, mime="image/png").json()
    c = upload(client, second, data, mime="image/png").json()
    assert len({a["id"], b["id"], c["id"]}) == 3
    assert folder(data_dir) == [f"{hashlib.sha256(data).hexdigest()}.png"]  # no temp files either
    # Deleting one row leaves the others and the file.
    assert client.delete(a["url"]).status_code == 204
    assert client.get(b["url"]).content == data
    assert client.get(c["url"]).content == data


def test_an_item_holds_a_limited_number_of_photos(client: TestClient) -> None:
    item_id = item(client)
    ids = []
    for n in range(photos.MAX_PER_ITEM):
        r = upload(client, item_id, jpeg(5 + n, 4))
        assert r.status_code == 201
        ids.append(r.json()["id"])
    assert upload(client, item_id, jpeg(99, 4)).status_code == 409
    assert client.delete(f"/api/library/photos/{ids[0]}").status_code == 204
    assert upload(client, item_id, jpeg(99, 4)).status_code == 201  # a deleted one frees a place


def test_an_unknown_or_deleted_item_has_no_photos_added(client: TestClient, data_dir: Path) -> None:
    assert upload(client, str(uuid.uuid4()), jpeg()).status_code == 404
    item_id = item(client)
    later = (T0 + timedelta(hours=1)).isoformat()
    body = {
        "kind": "figure",
        "status": "owned",
        "created_at": T0.isoformat(),
        "updated_at": later,
        "deleted_at": later,
    }
    assert client.put(f"/api/library/items/{item_id}", json=body).status_code == 200
    assert upload(client, item_id, jpeg()).status_code == 404


def test_a_full_body_put_of_the_item_keeps_its_photos(client: TestClient) -> None:
    item_id = item(client)
    photo = upload(client, item_id, jpeg()).json()
    later = (T0 + timedelta(hours=1)).isoformat()
    body = {
        "kind": "figure",
        "status": "owned",
        "title": "Edited",
        "created_at": T0.isoformat(),
        "updated_at": later,
    }
    assert client.put(f"/api/library/items/{item_id}", json=body).status_code == 200
    assert [p["id"] for p in client.get("/api/library/photos").json()["photos"]] == [photo["id"]]
    # Deleting the item hides its photos; restoring the item brings them back.
    gone = (T0 + timedelta(hours=2)).isoformat()
    assert (
        client.put(
            f"/api/library/items/{item_id}", json=body | {"updated_at": gone, "deleted_at": gone}
        ).status_code
        == 200
    )
    assert client.get("/api/library/photos").json() == {"photos": []}
    back = (T0 + timedelta(hours=3)).isoformat()
    assert (
        client.put(f"/api/library/items/{item_id}", json=body | {"updated_at": back}).status_code
        == 200
    )
    assert [p["id"] for p in client.get("/api/library/photos").json()["photos"]] == [photo["id"]]


def test_photos_can_be_put_in_order(client: TestClient) -> None:
    item_id = item(client)
    ids = [upload(client, item_id, jpeg(5 + n, 4)).json()["id"] for n in range(3)]
    url = f"/api/library/items/{item_id}/photos/order"
    r = client.put(url, json={"photo_ids": [ids[2], ids[0], ids[1]]})
    assert r.status_code == 200
    assert [p["id"] for p in r.json()["photos"]] == [ids[2], ids[0], ids[1]]
    listed = client.get("/api/library/photos", params={"item_id": item_id}).json()["photos"]
    assert [p["id"] for p in listed] == [ids[2], ids[0], ids[1]]
    for bad in ([ids[0]], [*ids, ids[0]], [*ids[:2], str(uuid.uuid4())], []):
        assert client.put(url, json={"photo_ids": bad}).status_code == 422
    assert (
        client.put(
            f"/api/library/items/{uuid.uuid4()}/photos/order", json={"photo_ids": []}
        ).status_code
        == 404
    )


def test_the_file_is_never_taken_from_the_request(
    client: TestClient, data_dir: Path, library_session: Session
) -> None:
    item_id = item(client)
    photo = upload(client, item_id, jpeg()).json()
    (data_dir / "secret.txt").write_text("secret")
    for bad in (
        "../lifeboard.db",
        "../secret.txt",
        "..\\secret.txt",
        "/etc/passwd",
        "C:\\x.jpg",
        "a" * 64 + ".svg",
        "",
    ):
        row = library_session.exec(select(LibraryPhoto)).one()
        row.file = bad
        library_session.add(row)
        library_session.commit()
        assert client.get(photo["url"]).status_code == 404, bad
    for odd in ("..", "..%2Flifeboard.db", "%2e%2e/%2e%2e/secret.txt", "x"):
        assert client.get(f"/api/library/photos/{odd}").status_code in (404, 422)


def test_every_photo_route_needs_a_session(client: TestClient) -> None:
    item_id = item(client)
    photo = upload(client, item_id, jpeg()).json()
    anon = anon_client(create_app())
    anon.headers["X-Lifeboard-CSRF"] = "1"
    jp = ("a.jpg", jpeg(), "image/jpeg")
    calls = [
        anon.post(f"/api/library/items/{item_id}/photos", files={"file": jp}),
        anon.get("/api/library/photos"),
        anon.get(photo["url"]),
        anon.delete(photo["url"]),
        anon.put(f"/api/library/items/{item_id}/photos/order", json={"photo_ids": [photo["id"]]}),
    ]
    assert [r.status_code for r in calls] == [401] * 5
    assert client.get(photo["url"]).status_code == 200  # and the photo is untouched


def test_the_writes_need_the_csrf_header(client: TestClient) -> None:
    item_id = item(client)
    photo = upload(client, item_id, jpeg()).json()
    del client.headers["X-Lifeboard-CSRF"]
    jp = ("a.jpg", jpeg(), "image/jpeg")
    assert (
        client.post(f"/api/library/items/{item_id}/photos", files={"file": jp}).status_code == 403
    )
    assert client.delete(photo["url"]).status_code == 403
    assert client.get(photo["url"]).status_code == 200  # reads need none


def test_the_export_lists_the_photos_with_their_files(client: TestClient) -> None:
    item_id = item(client)
    data = png()
    first = upload(client, item_id, data, mime="image/png").json()
    second = upload(client, item_id, jpeg()).json()
    client.delete(second["url"])
    doc = client.get("/api/library/export").json()
    (row,) = doc["items"]
    assert doc["version"] == 1
    assert [(p["id"], p["file"], p["content_type"]) for p in row["photos"]] == [
        (first["id"], f"{hashlib.sha256(data).hexdigest()}.png", "image/png")
    ]
    assert row["photos"][0]["deleted_at"] is None
    everything = client.get("/api/library/export", params={"include_deleted": 1}).json()
    assert [p["id"] for p in everything["items"][0]["photos"]] == [first["id"], second["id"]]
    assert everything["items"][0]["photos"][1]["deleted_at"] is not None
    assert client.get("/api/library/export", params={"format": "csv"}).status_code == 200


def _mutations(data: bytes) -> list[bytes]:
    """Every prefix, and every byte replaced by a few values, of a small valid file."""
    out = [data[:n] for n in range(len(data))]
    for pos in range(len(data)):
        for value in (0x00, 0xFF, 0x7F, 0x80):
            out.append(data[:pos] + bytes([value]) + data[pos + 1 :])
    return out


def test_a_damaged_image_is_refused_or_kept_but_never_a_5xx(client: TestClient) -> None:
    """Whatever the header parser is given, it answers with NotAnImage or a size in bounds."""
    for good in (jpeg(), png(), webp("lossy"), webp("lossless"), webp("extended")):
        for data in _mutations(good):
            try:
                found = photos.sniff(data)
            except photos.NotAnImage:
                continue
            assert 1 <= found.width <= photos.MAX_SIDE
            assert 1 <= found.height <= photos.MAX_SIDE
            assert found.width * found.height <= photos.MAX_PIXELS
    item_id = item(client)
    seen = set()
    for data in _mutations(png())[::7] + _mutations(webp("lossless"))[::5]:
        r = upload(client, item_id, data)
        seen.add(r.status_code)
        assert r.status_code in (201, 409, 422), (data, r.text)
    assert seen >= {201, 422} or seen >= {409, 422}


# ---- a photo id chosen by the device (the offline queue sends a photo again until it is answered)


def upload_as(client: TestClient, item_id: str, photo_id: object, data: bytes):
    return client.post(
        f"/api/library/items/{item_id}/photos",
        files={"file": ("p.jpg", data, "image/jpeg")},
        data={"id": photo_id},
    )


def rows(session: Session) -> list[LibraryPhoto]:
    return list(session.exec(select(LibraryPhoto)))


def test_a_chosen_id_is_the_photo_id_and_sending_it_again_adds_nothing(
    client: TestClient, library_session: Session, data_dir: Path
) -> None:
    item_id, photo_id, data = item(client), str(uuid.uuid4()), jpeg()
    first = upload_as(client, item_id, photo_id, data)
    assert first.status_code == 201, first.text
    assert first.json()["id"] == photo_id

    again = upload_as(client, item_id, photo_id, data)
    assert again.status_code == 200, again.text
    assert again.json() == first.json()
    library_session.expire_all()
    assert [r.id for r in rows(library_session)] == [photo_id]
    assert len(folder(data_dir)) == 1
    assert [p["id"] for p in client.get("/api/library/photos").json()["photos"]] == [photo_id]


def test_a_retry_still_works_when_the_item_has_since_reached_its_cap(client: TestClient) -> None:
    item_id, photo_id = item(client), str(uuid.uuid4())
    assert upload_as(client, item_id, photo_id, jpeg(5, 4)).status_code == 201
    for n in range(photos.MAX_PER_ITEM - 1):
        assert upload(client, item_id, jpeg(6 + n, 4)).status_code == 201
    assert upload(client, item_id, jpeg(99, 4)).status_code == 409  # full
    again = upload_as(client, item_id, photo_id, jpeg(5, 4))
    assert again.status_code == 200
    assert again.json()["id"] == photo_id


def test_a_chosen_id_with_other_bytes_or_another_item_is_a_409(
    client: TestClient, library_session: Session
) -> None:
    item_id, other_item, photo_id = item(client), item(client), str(uuid.uuid4())
    assert upload_as(client, item_id, photo_id, jpeg(5, 4)).status_code == 201
    different = upload_as(client, item_id, photo_id, jpeg(6, 4))
    assert different.status_code == 409
    elsewhere = upload_as(client, other_item, photo_id, jpeg(5, 4))
    assert elsewhere.status_code == 409
    library_session.expire_all()
    (only,) = rows(library_session)
    assert (only.id, only.item_id, only.width) == (photo_id, item_id, 5)


def test_a_retry_after_the_photo_was_deleted_does_not_bring_it_back(
    client: TestClient, library_session: Session
) -> None:
    item_id, photo_id, data = item(client), str(uuid.uuid4()), jpeg()
    assert upload_as(client, item_id, photo_id, data).status_code == 201
    assert client.delete(f"/api/library/photos/{photo_id}").status_code == 204
    again = upload_as(client, item_id, photo_id, data)
    assert again.status_code == 200
    assert client.get("/api/library/photos").json() == {"photos": []}
    library_session.expire_all()
    assert len(rows(library_session)) == 1


def test_a_chosen_id_for_a_missing_item_is_404_and_adds_nothing(
    client: TestClient, library_session: Session
) -> None:
    r = upload_as(client, str(uuid.uuid4()), str(uuid.uuid4()), jpeg())
    assert r.status_code == 404
    assert rows(library_session) == []


@pytest.mark.parametrize(
    "bad",
    ["", "nope", "0" * 36, "{" + str(uuid.uuid4()) + "}", " " + str(uuid.uuid4()), "\u00e9" * 36],
)
def test_a_chosen_id_must_be_a_uuid(client: TestClient, library_session: Session, bad: str) -> None:
    r = upload_as(client, item(client), bad, jpeg())
    assert r.status_code == 422, r.text
    assert rows(library_session) == []


def test_without_an_id_a_new_one_is_made_each_time(client: TestClient) -> None:
    item_id, data = item(client), jpeg()
    a, b = upload(client, item_id, data), upload(client, item_id, data)
    assert (a.status_code, b.status_code) == (201, 201)
    assert a.json()["id"] != b.json()["id"]
