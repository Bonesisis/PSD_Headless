"""Repair the known PhotoCraft-native point-text export stub.

Structural recipe: PhotoCraft PR 11296 (fresh point-text objects, document
resources, paragraph/character sheets and document sizes). No untrusted code is
executed. Source text styles and optical kerning are retained. Pixel bytes,
non-text layer records, and non-PSD image payloads are never regenerated.
"""

from __future__ import annotations

import copy
import hashlib
import io
import struct

from psd_tools import PSDImage
from psd_tools.constants import ColorMode, Tag
from psd_tools.psd import engine_data as E
from psd_tools.psd.layer_and_mask import LayerRecord
from psd_tools.psd.linked_layer import LinkedLayer

SIZES = {
    "SuperscriptSize": 0.583,
    "SuperscriptPosition": 0.333,
    "SubscriptSize": 0.583,
    "SubscriptPosition": 0.333,
    "SmallCapSize": 0.7,
}
STYLE_MAP = {
    "FontSize": "1",
    "FauxBold": "2",
    "FauxItalic": "3",
    "AutoLeading": "4",
    "Leading": "5",
    "HorizontalScale": "6",
    "VerticalScale": "7",
    "Tracking": "8",
}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def u32(b, i):
    return struct.unpack_from(">I", b, i)[0]


def utf16len(s):
    return len(s.encode("utf-16-be")) // 2


def element(v):
    if isinstance(v, dict):
        return E.Dict({E.Property(k): element(x) for k, x in v.items()})
    if isinstance(v, list):
        return E.List([element(x) for x in v])
    if isinstance(v, bool):
        return E.Bool(v)
    if isinstance(v, int):
        return E.Integer(v)
    if isinstance(v, float):
        return E.Float(v)
    if isinstance(v, str):
        return E.String(v)
    return copy.deepcopy(v)


def global_tags(data):
    if not data[:6] == b"8BPS\x00\x01":
        raise ValueError(
            "Unsupported or inconsistent PSD text structure: data[:6] == b'8BPS\\x00\\x01'"
        )

    def u32(p):
        return struct.unpack_from(">I", data, p)[0]

    p = 26
    for _ in range(2):
        p += 4 + u32(p)
    offset = p
    size = u32(p)
    end = p + 4 + size
    p += 4
    p += 4 + u32(p)
    p += 4 + u32(p)
    tags = []
    while p + 12 <= end:
        sig, key, n = struct.unpack_from(">4s4sI", data, p)
        if not (sig == b"8BIM" and p + 12 + n <= end):
            raise ValueError(
                "Unsupported or inconsistent PSD text structure: sig == b'8BIM' and p + 12 + n <= end"
            )
        next_p = p + 12 + (n + 3) // 4 * 4
        tags.append((key, p, next_p, data[p + 12 : p + 12 + n]))
        p = next_p
    if not p == end:
        raise ValueError("Unsupported or inconsistent PSD text structure: p == end")
    return (offset, size, tags)


def index(layer):
    return int(
        layer._record.tagged_blocks[Tag.TYPE_TOOL_OBJECT_SETTING].data.text_data[b"TextIndex"]
    )


def full_txt2(psd):
    old = psd._record.layer_and_mask_information.tagged_blocks.get_data(Tag.TEXT_ENGINE_DATA)
    layers = sorted((layer for layer in psd.descendants() if layer.kind == "type"), key=index)
    if not [index(layer) for layer in layers] == list(range(len(layers))):
        raise ValueError(
            "Unsupported or inconsistent PSD text structure: [index(l) for l in layers] == list(range(len(layers)))"
        )
    if not (old is not None and len(old["0"]) == 0):
        raise ValueError("Not the known native stub; refuse generic repair")
    if not len(old["1"]["1"]) == len(layers):
        raise ValueError(
            "Unsupported or inconsistent PSD text structure: len(old['1']['1']) == len(layers)"
        )
    fonts = []
    objects = []
    for layer in layers:
        local = layer.engine_dict
        text = local["Editor"]["Text"].value
        if not old["1"]["1"][index(layer)]["0"]["0"].value == text:
            raise ValueError(
                "Unsupported or inconsistent PSD text structure: old['1']['1'][index(l)]['0']['0'].value == text"
            )
        if not len(local["StyleRun"]["RunArray"]) == 1:
            raise ValueError("Only simple native design text supported")
        if not sum((int(x) for x in local["StyleRun"]["RunLengthArray"])) == utf16len(text):
            raise ValueError(
                "Unsupported or inconsistent PSD text structure: sum((int(x) for x in local['StyleRun']['RunLengthArray'])) == utf16len(text)"
            )
        shape = local["Rendered"]["Shapes"]["Children"][0]
        if not int(shape["ShapeType"]) == 0:
            raise ValueError("Point text only")
        for para in local["ParagraphRun"]["RunArray"]:
            props = para["ParagraphSheet"]["Properties"]
            if not int(props["Justification"]) == 0:
                raise ValueError(
                    "Unsupported or inconsistent PSD text structure: int(props['Justification']) == 0"
                )
            for k in ["FirstLineIndent", "StartIndent", "EndIndent", "SpaceBefore", "SpaceAfter"]:
                if not float(props[k]) == 0:
                    raise ValueError(
                        "Unsupported or inconsistent PSD text structure: float(props[k]) == 0"
                    )
        style = local["StyleRun"]["RunArray"][0]["StyleSheet"]["StyleSheetData"]
        for k in ["BaselineShift", "FontCaps", "FontBaseline", "Kerning"]:
            if not float(style[k]) == 0:
                raise ValueError(
                    "Unsupported or inconsistent PSD text structure: float(style[k]) == 0"
                )
        if not (not bool(style["Underline"]) and (not bool(style["Strikethrough"]))):
            raise ValueError(
                "Unsupported or inconsistent PSD text structure: not bool(style['Underline']) and (not bool(style['Strikethrough']))"
            )
        name = layer.resource_dict["FontSet"][int(style["Font"])]["Name"].value
        if name not in fonts:
            fonts.append(name)
        mode = int(old["1"]["1"][index(layer)]["0"]["6"]["0"][0]["0"]["0"]["6"]["11"])
        char = {"0": fonts.index(name), "11": mode}
        char.update({dst: copy.deepcopy(style[src]) for src, dst in STYLE_MAP.items()})
        char["53"] = {
            "99": E.Property("SimplePaint"),
            "0": {
                "0": copy.deepcopy(style["FillColor"]["Type"]),
                "1": copy.deepcopy(style["FillColor"]["Values"]),
            },
        }
        paragraphs = [
            {"0": {"0": {"0": "", "5": {}, "6": 1}}, "1": utf16len(t + "\r")}
            for t in text[:-1].split("\r")
        ]
        objects.append(
            {
                "0": {
                    "0": text,
                    "5": {"0": paragraphs},
                    "6": {"0": [{"0": {"0": {"0": "", "6": char}}, "1": utf16len(text)}]},
                },
                "1": {"0": [{"0": index(layer)}]},
            }
        )
    frame = {"0": {"2": {"6": [-1.0, -1.0], "11": {"4": -1, "7": False}}}}
    outer = {
        "98": {"0": 14},
        "0": {
            "1": {
                "0": [
                    {"0": {"99": E.Property("CoolTypeFont"), "0": {"0": name, "2": 0}}}
                    for name in fonts
                ]
            },
            "5": {"0": [{"0": {"0": "Normal RGB", "6": {}}}]},
            "6": {"0": [{"0": {"0": "Normal RGB", "5": {}}}]},
            "8": {"0": [copy.deepcopy(frame) for _ in layers]},
        },
        "1": {"0": {"2": 0}, "1": objects},
    }
    return E.EngineData2(element(outer)._items).tobytes()


def tag_block(key, payload, padding=4):
    return (
        b"8BIM"
        + key
        + struct.pack(">I", len(payload))
        + payload
        + b"\x00" * (-len(payload) % padding)
    )


def patch_record(raw, record):
    if Tag.TYPE_TOOL_OBJECT_SETTING not in record.tagged_blocks:
        return raw
    tysh = record.tagged_blocks.get_data(Tag.TYPE_TOOL_OBJECT_SETTING)
    ed = tysh.text_data[b"EngineData"].value
    for name in ["ResourceDict", "DocumentResources"]:
        if name not in ed:
            continue
        for key, value in SIZES.items():
            if not key not in ed[name]:
                raise ValueError("Input already contains document sizes")
            ed[name][key] = E.Float(value)
    replacement = tysh.tobytes()
    starts = [i for i in range(len(raw)) if raw.startswith(b"8BIMTySh", i)]
    if not len(starts) == 1:
        raise ValueError("Unsupported or inconsistent PSD text structure: len(starts) == 1")
    i = starts[0]
    n = u32(raw, i + 8)
    end = i + 12 + n + n % 2
    new = tag_block(b"TySh", replacement, 2)
    delta = len(new) - (end - i)
    extra = 30 + 6 * len(record.channel_info)
    if not extra < i:
        raise ValueError("Unsupported or inconsistent PSD text structure: extra < i")
    return (
        raw[:extra]
        + struct.pack(">I", u32(raw, extra) + delta)
        + raw[extra + 4 : i]
        + new
        + raw[end:]
    )


def patch_linked(payload, log, label, depth):
    cursor = 0
    out = []
    while cursor < len(payload):
        size = struct.unpack_from(">Q", payload, cursor)[0]
        body = payload[cursor + 8 : cursor + 8 + size]
        end = cursor + 8 + size + -size % 4
        item = LinkedLayer.frombytes(body)
        if item.data and item.data.startswith(b"8BPS\x00\x01"):
            repaired = repair(item.data, log, label + "/" + item.uuid, depth + 1)
            if repaired != item.data:
                p = 9 + body[8]
                p += 4 + 2 * u32(body, p)
                p += 8
                if not struct.unpack_from(">Q", body, p)[0] == len(item.data):
                    raise ValueError(
                        "Unsupported or inconsistent PSD text structure: struct.unpack_from('>Q', body, p)[0] == len(item.data)"
                    )
                if not body.count(item.data) == 1:
                    raise ValueError(
                        "Unsupported or inconsistent PSD text structure: body.count(item.data) == 1"
                    )
                data_start = body.index(item.data)
                body = (
                    body[:p]
                    + struct.pack(">Q", len(repaired))
                    + body[p + 8 : data_start]
                    + repaired
                    + body[data_start + len(item.data) :]
                )
                encoded = struct.pack(">Q", len(body)) + body + b"\x00" * (-len(body) % 4)
            else:
                encoded = payload[cursor:end]
        else:
            encoded = payload[cursor:end]
        out.append(encoded)
        cursor = end
    if not cursor == len(payload):
        raise ValueError("Unsupported or inconsistent PSD text structure: cursor == len(payload)")
    return b"".join(out)


def repair(raw, log, label, depth=0):
    if not depth <= 8:
        raise ValueError("Embedded PSD nesting exceeds 8 levels")
    psd = PSDImage.open(io.BytesIO(raw))
    if psd.color_mode != ColorMode.RGB or psd.depth != 8:
        raise ValueError("Native template finalization currently requires 8-bit RGB PSDs")
    lmoff, lmlen, tags = global_tags(raw)
    if not psd._record.header.version == 1:
        raise ValueError(
            "Unsupported or inconsistent PSD text structure: psd._record.header.version == 1"
        )
    old_engine = psd._record.layer_and_mask_information.tagged_blocks.get_data(Tag.TEXT_ENGINE_DATA)
    has_types = any((layer.kind == "type" for layer in psd.descendants()))
    needs_repair = has_types and old_engine is not None and (len(old_engine["0"]) == 0)
    if has_types and (not needs_repair):
        validate_document(psd)
    li_start = lmoff + 4
    li_size = u32(raw, li_start)
    li = raw[li_start + 4 : li_start + 4 + li_size]
    stream = io.BytesIO(li)
    signed_count = struct.unpack(">h", stream.read(2))[0]
    records = []
    for _ in range(abs(signed_count)):
        start = stream.tell()
        rec = LayerRecord.read(stream, version=1, encoding="macroman")
        end = stream.tell()
        records.append(patch_record(li[start:end], rec) if needs_repair else li[start:end])
    new_li = li[:2] + b"".join(records) + li[stream.tell() :]
    old_global_start = li_start + 4 + li_size
    first_tag = tags[0][1] if tags else lmoff + 4 + lmlen
    updated = []
    for key, start, end, payload in tags:
        if key == b"Txt2" and needs_repair:
            updated.append(tag_block(key, full_txt2(psd)))
        elif key == b"lnk2":
            updated.append(tag_block(key, patch_linked(payload, log, label, depth)))
        else:
            updated.append(raw[start:end])
    new_lm = (
        struct.pack(">I", len(new_li))
        + new_li
        + raw[old_global_start:first_tag]
        + b"".join(updated)
    )
    result = raw[:lmoff] + struct.pack(">I", len(new_lm)) + new_lm + raw[lmoff + 4 + lmlen :]
    check = PSDImage.open(io.BytesIO(result))
    global_tags(result)
    if not check._record.image_data.tobytes() == psd._record.image_data.tobytes():
        raise ValueError(
            "Unsupported or inconsistent PSD text structure: check._record.image_data.tobytes() == psd._record.image_data.tobytes()"
        )
    if not check._record.image_resources.tobytes() == psd._record.image_resources.tobytes():
        raise ValueError(
            "Unsupported or inconsistent PSD text structure: check._record.image_resources.tobytes() == psd._record.image_resources.tobytes()"
        )
    for a, b in zip(psd.descendants(), check.descendants(), strict=True):
        if not (a.name, a.kind, a.bbox) == (b.name, b.kind, b.bbox):
            raise ValueError(
                "Unsupported or inconsistent PSD text structure: (a.name, a.kind, a.bbox) == (b.name, b.kind, b.bbox)"
            )
        if not all((x.data == y.data for x, y in zip(a._channels, b._channels, strict=True))):
            raise ValueError(
                "Unsupported or inconsistent PSD text structure: all((x.data == y.data for x, y in zip(a._channels, b._channels, strict=True)))"
            )
        if a.kind == "type":
            if not (a.text == b.text and a.transform == b.transform):
                raise ValueError(
                    "Unsupported or inconsistent PSD text structure: a.text == b.text and a.transform == b.transform"
                )
            if not a.engine_dict == b.engine_dict:
                raise ValueError(
                    "Unsupported or inconsistent PSD text structure: a.engine_dict == b.engine_dict"
                )
            for key in a.resource_dict:
                if not a.resource_dict[key] == b.resource_dict[key]:
                    raise ValueError(
                        "Unsupported or inconsistent PSD text structure: a.resource_dict[key] == b.resource_dict[key]"
                    )
            if not (
                not needs_repair or all((float(b.resource_dict[k]) == v for k, v in SIZES.items()))
            ):
                raise ValueError(
                    "Unsupported or inconsistent PSD text structure: not needs_repair or all((float(b.resource_dict[k]) == v for k, v in SIZES.items()))"
                )
        elif not a._record.tobytes() == b._record.tobytes():
            raise ValueError(
                "Unsupported or inconsistent PSD text structure: a._record.tobytes() == b._record.tobytes()"
            )
        if a.kind == "smartobject" and (not a.smart_object.is_psd()):
            if not a.smart_object.data == b.smart_object.data:
                raise ValueError(
                    "Unsupported or inconsistent PSD text structure: a.smart_object.data == b.smart_object.data"
                )
    if has_types:
        validate_document(check)
    log.append(
        {
            "document": label,
            "text_metadata_repaired": needs_repair,
            "text_layers": sum((layer.kind == "type" for layer in check.descendants())),
            "before_sha256": sha(raw),
            "after_sha256": sha(result),
            "pixel_channels_unchanged": True,
            "transforms_and_text_styles_unchanged": True,
            "all_other_layer_records_unchanged": True,
            "non_psd_payloads_unchanged": True,
        }
    )
    return result


def validate_document(p):
    types = [layer for layer in p.descendants() if layer.kind == "type"]
    ed = p._record.layer_and_mask_information.tagged_blocks.get_data(Tag.TEXT_ENGINE_DATA)
    checked = len(types)
    if types:
        if not ed is not None:
            raise ValueError("Missing optical-kerning metadata")
        for key in ["1", "5", "6", "8"]:
            if key not in ed["0"]:
                raise ValueError(f"Missing text resource {key}")
        if "2" not in ed["1"]["0"]:
            raise ValueError("Unsupported or inconsistent PSD text structure: '2' in ed['1']['0']")
        for layer in types:
            local = layer.engine_dict
            obj = ed["1"]["1"][index(layer)]
            model = obj["0"]
            text = local["Editor"]["Text"].value
            if not model["0"].value == text:
                raise ValueError(
                    "Unsupported or inconsistent PSD text structure: model['0'].value == text"
                )
            frame = int(obj["1"]["0"][0]["0"])
            if not 0 <= frame < len(ed["0"]["8"]["0"]):
                raise ValueError(
                    "Unsupported or inconsistent PSD text structure: 0 <= frame < len(ed['0']['8']['0'])"
                )
            if not sum((int(r["1"]) for r in model["5"]["0"])) == utf16len(text):
                raise ValueError(
                    "Unsupported or inconsistent PSD text structure: sum((int(r['1']) for r in model['5']['0'])) == utf16len(text)"
                )
            for r in model["5"]["0"]:
                if not ("5" in r["0"]["0"] and int(r["0"]["0"]["6"]) == 1):
                    raise ValueError(
                        "Unsupported or inconsistent PSD text structure: '5' in r['0']['0'] and int(r['0']['0']['6']) == 1"
                    )
            if not len(model["6"]["0"]) == len(local["StyleRun"]["RunArray"]):
                raise ValueError(
                    "Unsupported or inconsistent PSD text structure: len(model['6']['0']) == len(local['StyleRun']['RunArray'])"
                )
            for g, r, n in zip(
                model["6"]["0"],
                local["StyleRun"]["RunArray"],
                local["StyleRun"]["RunLengthArray"],
                strict=True,
            ):
                s = r["StyleSheet"]["StyleSheetData"]
                gs = g["0"]["0"]["6"]
                if not int(g["1"]) == int(n):
                    raise ValueError(
                        "Unsupported or inconsistent PSD text structure: int(g['1']) == int(n)"
                    )
                if (
                    not ed["0"]["1"]["0"][int(gs["0"])]["0"]["0"]["0"].value
                    == layer.resource_dict["FontSet"][int(s["Font"])]["Name"].value
                ):
                    raise ValueError(
                        "Unsupported or inconsistent PSD text structure: ed['0']['1']['0'][int(gs['0'])]['0']['0']['0'].value == layer.resource_dict['FontSet'][int(s['Font'])]['Name'].value"
                    )
                for src, dst in STYLE_MAP.items():
                    if not gs[dst] == s[src]:
                        raise ValueError((src, gs[dst], s[src]))
                if not gs["53"]["0"]["1"] == s["FillColor"]["Values"]:
                    raise ValueError(
                        "Unsupported or inconsistent PSD text structure: gs['53']['0']['1'] == s['FillColor']['Values']"
                    )
                if not int(gs["11"]) == 2:
                    raise ValueError("Optical kerning must remain optical")
            for key in SIZES:
                if key not in layer.resource_dict:
                    raise ValueError(
                        "Unsupported or inconsistent PSD text structure: key in layer.resource_dict"
                    )
    return checked


def prepare_psd_bytes(raw: bytes) -> tuple[bytes, list[dict]]:
    """Repair the known native point-text defect, or reject unsupported metadata.

    Preserves all pixel channels and image resources. Does not establish general
    Photoshop fidelity. Existing complete documents stay byte-identical unless
    a supported embedded PSD needs the same repair. Never reads external links.
    """
    try:
        log = []
        result = repair(raw, log, "document")
        return (result, log)
    except (AssertionError, KeyError, IndexError, TypeError, struct.error) as exc:
        raise ValueError("Unsupported PSD text metadata; output was not published") from exc


def validate_psd_bytes(raw: bytes) -> list[dict]:
    """Reject incomplete metadata without repairing or publishing a file."""
    repaired, report = prepare_psd_bytes(raw)
    if repaired != raw:
        raise ValueError("Incomplete PSD text metadata; finalize the PSD before delivery")
    return report
