#!/usr/bin/env python3
"""Read or patch skin weights of an MHW .mod3 binary in place (no re-export).

Vertex layout:
  pos (12B), normal (4B), tangent (4B), uv (4B * n_uvs),
  weights (4-weight: uint32 3x10-bit / 1023 + implicit 4th;
           8-weight: +4 single bytes, also read / 1023 + implicit 8th;
           byte max 255 -> 0.2493),
  bone ids (n bytes), optional vertex color (4B).
"""

from __future__ import annotations

import argparse
import pathlib
import struct

__version__ = "1.1.0"

BLOCKS: dict[int, tuple[int, int, int]] = {
    0xF637401C: (1, 4, 0),
    0xF471FE45: (2, 4, 0),
    0x3C730760: (1, 4, 1),
    0xB2FC0083: (2, 4, 1),
    0x81F58067: (1, 8, 0),
    0x83B33E3E: (2, 8, 0),
    0x366995A7: (1, 8, 1),
    0xB8E69244: (2, 8, 1),
}
MH = "<HHHHiHBBIIIIIIBBHHHhhiiI4i"


class Mod3:
    def __init__(self, data: bytes | bytearray):
        self.d = bytearray(data)
        d = self.d
        self.boneCount, self.meshCount = struct.unpack_from("<HH", d, 6)
        (
            self.boneOffset,
            self.groupOffset,
            self.matOffset,
            self.meshOffset,
            self.vertexOffset,
            self.facesOffset,
        ) = struct.unpack_from("<6Q", d, 0x30)
        self.func = [
            struct.unpack_from("<h", d, self.boneOffset + 24 * i)[0]
            for i in range(self.boneCount)
        ]
        self.meshes: list[dict[str, int]] = []
        hs = struct.calcsize(MH)
        for m in range(self.meshCount):
            o = self.meshOffset + m * hs
            f = struct.unpack_from(MH, d, o)
            vcount, lod, bsz, vsub, voff, btype, vbase = (
                f[1],
                f[4],
                f[6],
                f[8],
                f[9],
                f[10],
                f[13],
            )
            self.meshes.append(
                dict(
                    i=m,
                    vcount=vcount,
                    lod=lod,
                    bsz=bsz,
                    btype=btype,
                    mat=f[3],
                    start=self.vertexOffset + voff + bsz * (vsub + vbase),
                )
            )

    def verts(self, m: dict[str, int]):
        """Yield (addr, weight_offset, n_weights, slots, top_bits); last slot is implicit."""
        if m["btype"] not in BLOCKS:
            return
        uvs, nw, _col = BLOCKS[m["btype"]]
        d = self.d
        wo = 20 + 4 * uvs
        io = wo + (4 if nw == 4 else 8)
        for v in range(m["vcount"]):
            a = m["start"] + v * m["bsz"]
            t = struct.unpack_from("<I", d, a + wo)[0]
            ints = [(t >> (10 * k)) & 0x3FF for k in range(3)]
            ids = list(d[a + io : a + io + nw])
            if nw == 4:
                slots = [(ids[k], ints[k], 1023) for k in range(3)] + [(ids[3], None, 1023)]
            else:
                by = list(d[a + wo + 4 : a + wo + 8])
                slots = (
                    [(ids[k], ints[k], 1023) for k in range(3)]
                    + [(ids[3 + k], by[k], 1023) for k in range(4)]
                    + [(ids[7], None, 1)]
                )
            yield a, wo, nw, slots, t >> 30

    @staticmethod
    def weights(slots):
        w = [(b, x / sc) for b, x, sc in slots if x is not None]
        return w + [(slots[-1][0], 1.0 - sum(x for _, x in w))]

    def write(self, a: int, wo: int, nw: int, slots, bits: int) -> None:
        d = self.d
        ints = [slots[k][1] for k in range(3)]
        assert all(0 <= x <= 1023 for x in ints)
        struct.pack_into(
            "<I",
            d,
            a + wo,
            ints[0] | (ints[1] << 10) | (ints[2] << 20) | (bits << 30),
        )
        if nw == 8:
            by = [slots[3 + k][1] for k in range(4)]
            assert all(0 <= x <= 255 for x in by)
            d[a + wo + 4 : a + wo + 8] = bytes(by)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mod3w.py",
        description="Inspect mesh and weight-block metadata of an MHW .mod3 file.",
    )
    parser.add_argument("mod3", type=pathlib.Path, help="Path to a .mod3 file.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)
    m = Mod3(args.mod3.read_bytes())
    print(f"{args.mod3.name}: {m.boneCount} bones, {m.meshCount} meshes")
    for me in m.meshes:
        info = BLOCKS.get(me["btype"])
        desc = f"{info[0]}uv/{info[1]}wt/col={info[2]}" if info else f"unknown(0x{me['btype']:08x})"
        print(f"  mesh[{me['i']:2d}] verts={me['vcount']:6d} lod={me['lod']:5d} mat={me['mat']:2d} {desc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
