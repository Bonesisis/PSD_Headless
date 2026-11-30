"""Synthetic regression tests for the native point-text Photoshop export defect."""

import io
import struct

import pytest
from psd_tools import PSDImage
from psd_tools.constants import LinkedLayerType, Tag
from psd_tools.psd import engine_data as ed
from psd_tools.psd.descriptor import Integer
from psd_tools.psd.linked_layer import LinkedLayer
from psd_tools.psd.tagged_blocks import TaggedBlock

from pshl.photocraft import exclusive_copy
from pshl.psd_compat import SIZES, element, patch_linked, prepare_psd_bytes, validate_psd_bytes
from tests.fixtures import make_template


def native_stub(tmp_path, alignment=0):
    path = tmp_path / "native.psd"
    make_template(path)
    psd = PSDImage.open(path)
    layer = next(layer for layer in psd.descendants() if layer.kind == "type")
    layer._record.tagged_blocks[Tag.TYPE_TOOL_OBJECT_SETTING].data.text_data[b"TextIndex"] = (
        Integer(0)
    )
    style = layer.engine_dict["StyleRun"]["RunArray"][0]["StyleSheet"]["StyleSheetData"]
    style.update(
        element(
            {
                "FauxBold": False,
                "FauxItalic": False,
                "AutoLeading": False,
                "Leading": 20.0,
                "HorizontalScale": 1.0,
                "VerticalScale": 1.0,
                "Tracking": 0,
                "BaselineShift": 0,
                "FontCaps": 0,
                "FontBaseline": 0,
                "Kerning": 0,
                "Underline": False,
                "Strikethrough": False,
            }
        )
    )
    props = layer.engine_dict["ParagraphRun"]["RunArray"][0]["ParagraphSheet"]["Properties"]
    props.update(
        element(
            {
                "Justification": alignment,
                "FirstLineIndent": 0,
                "StartIndent": 0,
                "EndIndent": 0,
                "SpaceBefore": 0,
                "SpaceAfter": 0,
            }
        )
    )
    layer.engine_dict["Rendered"]["Shapes"]["Children"][0]["ShapeType"] = ed.Integer(0)
    stub = element(
        {
            "0": {},
            "1": {
                "1": [
                    {"0": {"0": "Example\r", "6": {"0": [{"0": {"0": {"6": {"11": 2}}}, "1": 8}]}}}
                ]
            },
        }
    )
    psd._record.layer_and_mask_information.tagged_blocks[Tag.TEXT_ENGINE_DATA] = TaggedBlock(
        key=Tag.TEXT_ENGINE_DATA, data=ed.EngineData2(stub._items)
    )
    psd.save(path)
    return path


def test_repairs_native_text_preserving_pixels_and_is_idempotent(tmp_path):
    source = native_stub(tmp_path)
    raw = source.read_bytes()
    with pytest.raises(ValueError, match="Incomplete PSD"):
        validate_psd_bytes(raw)
    repaired, report = prepare_psd_bytes(raw)
    assert report[0]["text_metadata_repaired"]
    assert source.read_bytes() == raw
    old, new = PSDImage.open(io.BytesIO(raw)), PSDImage.open(io.BytesIO(repaired))
    assert old._record.image_data.tobytes() == new._record.image_data.tobytes()
    assert old._record.image_resources.tobytes() == new._record.image_resources.tobytes()
    for a, b in zip(old.descendants(), new.descendants(), strict=True):
        assert [channel.data for channel in a._channels] == [
            channel.data for channel in b._channels
        ]
        if a.kind == "type":
            assert a.text == b.text and a.transform == b.transform
            assert a.engine_dict == b.engine_dict
            assert all(key in b.resource_dict for key in SIZES)
    assert prepare_psd_bytes(repaired)[0] == repaired
    assert not validate_psd_bytes(repaired)[0]["text_metadata_repaired"]


def test_psd_delivery_gate_repairs_but_never_overwrites(tmp_path):
    source = native_stub(tmp_path)
    output = tmp_path / "delivered.psd"
    exclusive_copy(source, output)
    validate_psd_bytes(output.read_bytes())
    expected = output.read_bytes()
    with pytest.raises(FileExistsError):
        exclusive_copy(source, output)
    assert output.read_bytes() == expected


def test_unsupported_typography_cannot_leak_a_psd_output(tmp_path):
    source = native_stub(tmp_path, alignment=1)
    output = tmp_path / "blocked.psd"
    with pytest.raises(ValueError):
        exclusive_copy(source, output)
    assert not output.exists()
    assert not list(tmp_path.glob(".pshl-*"))


def test_repairs_embedded_psd_payload_and_preserves_other_link_bytes(tmp_path):
    raw = native_stub(tmp_path).read_bytes()
    native = LinkedLayer(
        kind=LinkedLayerType.DATA,
        version=1,
        uuid="synthetic-psd",
        filename="embedded.psd",
        filetype=b"8BPS",
        creator=b"8BIM",
        data=raw,
    )
    image = LinkedLayer(
        kind=LinkedLayerType.DATA,
        version=1,
        uuid="synthetic-png",
        filename="art.png",
        filetype=b"PNGf",
        creator=b"8BIM",
        data=b"image-payload",
    )

    def encode(item):
        data = item.tobytes()
        return struct.pack(">Q", len(data)) + data + b"\0" * (-len(data) % 4)

    before = encode(native) + encode(image)
    report = []
    after = patch_linked(before, report, "parent", 0)
    size = struct.unpack_from(">Q", after)[0]
    embedded = LinkedLayer.frombytes(after[8 : 8 + size])
    validate_psd_bytes(embedded.data)
    assert after[8 + size + (-size % 4) :] == encode(image)
    assert report[0]["text_metadata_repaired"]
