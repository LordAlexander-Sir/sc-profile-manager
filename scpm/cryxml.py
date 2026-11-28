"""Decoder for CryEngine binary XML ("CryXmlB"), the format Star Citizen
uses for most .xml files inside Data.p4k, including defaultProfile.xml.

Layout (little endian):
    char[8]  "CryXmlB\\0"
    u32 file_length
    u32 node_table_offset,      u32 node_count
    u32 attribute_table_offset, u32 attribute_count
    u32 child_table_offset,     u32 child_count
    u32 string_data_offset,     u32 string_data_size
  node (28 bytes): u32 tag, u32 content, u16 attr_count, u16 child_count,
                   u32 parent, u32 first_attr, u32 first_child, u32 reserved
  attribute (8 bytes): u32 key, u32 value      (offsets into string data)
"""
from __future__ import annotations

import struct
import xml.etree.ElementTree as ET

MAGIC = b"CryXmlB\x00"


def is_cryxml(data: bytes) -> bool:
    return data[:8] == MAGIC or data[:7] == b"CryXmlB"


def to_element(data: bytes) -> ET.Element:
    if not is_cryxml(data):
        raise ValueError("not a CryXmlB file")
    (_flen, node_off, node_cnt, attr_off, attr_cnt,
     child_off, child_cnt, str_off, str_size) = struct.unpack_from("<9I", data, 8)

    strings = data[str_off:str_off + str_size]

    def s(off: int) -> str:
        end = strings.find(b"\x00", off)
        return strings[off:end if end >= 0 else None].decode("utf-8", "replace")

    attrs = [struct.unpack_from("<2I", data, attr_off + 8 * i) for i in range(attr_cnt)]
    children = list(struct.unpack_from(f"<{child_cnt}I", data, child_off)) if child_cnt else []

    nodes = []
    for i in range(node_cnt):
        tag, content, n_attr, n_child, parent, first_attr, first_child, _r = \
            struct.unpack_from("<2I2H4I", data, node_off + 28 * i)
        nodes.append((tag, content, n_attr, n_child, parent, first_attr, first_child))

    elems: list[ET.Element] = []
    for tag, content, n_attr, _nc, _p, first_attr, _fc in nodes:
        el = ET.Element(s(tag))
        for k, v in attrs[first_attr:first_attr + n_attr]:
            el.set(s(k), s(v))
        txt = s(content)
        if txt:
            el.text = txt
        elems.append(el)

    for idx, (_t, _c, _na, n_child, _p, _fa, first_child) in enumerate(nodes):
        for ci in children[first_child:first_child + n_child]:
            if ci < len(elems) and ci != idx:
                elems[idx].append(elems[ci])
    return elems[0]


def from_element(root: ET.Element) -> bytes:
    """Encode an Element as CryXmlB (used for tests)."""
    order: list[ET.Element] = []
    parent_of: dict[int, int] = {}

    def walk(el, parent):
        idx = len(order)
        order.append(el)
        parent_of[idx] = parent
        return idx

    # breadth-first so each node's children are contiguous in the child table
    queue = [(root, 0xFFFFFFFF)]
    while queue:
        el, p = queue.pop(0)
        i = walk(el, p)
        queue.extend((c, i) for c in el)

    strtab = bytearray()
    cache: dict[str, int] = {}

    def so(text: str) -> int:
        if text not in cache:
            cache[text] = len(strtab)
            strtab.extend(text.encode("utf-8") + b"\x00")
        return cache[text]

    index = {id(e): i for i, e in enumerate(order)}
    node_bytes = bytearray()
    attr_bytes = bytearray()
    child_list: list[int] = []
    attr_i = 0
    for i, el in enumerate(order):
        kids = [index[id(c)] for c in el]
        node_bytes += struct.pack("<2I2H4I", so(el.tag), so(el.text or ""), len(el.attrib),
                                  len(kids), parent_of[i], attr_i, len(child_list), 0)
        for k, v in el.attrib.items():
            attr_bytes += struct.pack("<2I", so(k), so(v))
            attr_i += 1
        child_list += kids
    child_bytes = struct.pack(f"<{len(child_list)}I", *child_list)
    header_len = 8 + 4 * 9
    node_off = header_len
    attr_off = node_off + len(node_bytes)
    child_off = attr_off + len(attr_bytes)
    str_off = child_off + len(child_bytes)
    total = str_off + len(strtab)
    header = MAGIC + struct.pack("<9I", total, node_off, len(order), attr_off, attr_i,
                                 child_off, len(child_list), str_off, len(strtab))
    return bytes(header + node_bytes + attr_bytes + child_bytes + strtab)
