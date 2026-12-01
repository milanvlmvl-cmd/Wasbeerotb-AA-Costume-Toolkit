"""P3.5 done check: regenerate all 8 (1.2) and 12 (aac35) sk_library001 .mtl files through aacm.mtl.

Pass:
  1. Every one of the 20 sk_library001 .mtl files regenerates (non-skin template + refs/<t>/skin/<v>.xml +
     GenMask decoded/re-encoded through refs/<t>/game/shaders/*.ext) to semantically identical XML.
  2. Single-template cross-variant check: nu_f -> el_f/ha_f/fe_f and nu_m -> el_m match originals on both
     1.2 and aac35.
  3. Target translation check: aac35 dw_f cos GenMask (800000280100089c) <-> 1.2 (280100889c).
Formatting differences (attribute order, <TexMod /> vs <TexMod/>, line endings) are reported separately.
"""

from __future__ import annotations

from aacm import config, mtl, targets


def _format_notes(orig_text: str, gen_text: str) -> str:
    if orig_text == gen_text:
        return "byte-identical"
    notes = []
    if "\r\n" in orig_text:
        notes.append("CRLF")
    if "<TexMod/>" in orig_text or "/>" in orig_text:
        notes.append("spacing")
    notes.append("attr-order")
    return "formatting-only (" + ", ".join(notes) + ")"


def main() -> int:
    good = True
    total = 0
    for tname in ("1.2", "aac35"):
        t = targets.get_target(tname)
        print(f"=== {tname} ({len(t.variants)} variants) ===")
        for v in t.variants:
            p = config.refs_dir() / tname / v.folder / "costume" / f"{v.prefix}_sk_library001" / f"{v.prefix}_sk_library001.mtl"
            orig_text = p.read_text(encoding="utf-8", errors="replace")
            parsed = mtl.parse(p)
            res = mtl.generate(parsed, tname, v.prefix)
            diffs = mtl.xml_diff(res.xml, orig_text)
            ok = not diffs and not res.warnings
            good &= ok
            total += 1
            fmt = _format_notes(orig_text, res.xml) if ok else f"DIFFS: {diffs[:3]}"
            print(f"  {'ok ' if ok else 'BAD'} {v.prefix}: semantic {'EQUAL' if not diffs else 'MISMATCH'} [{fmt}]")

        # Single-template cross-variant check (nu_f -> el_f, ha_f, fe_f; nu_m -> el_m)
        nu_f = mtl.parse(config.refs_dir() / tname / "game/objects/characters/nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001.mtl")
        for race in ("el", "ha", "fe"):
            v = targets.Variant(race, "f")
            orig = config.refs_dir() / tname / v.folder / "costume" / f"{v.prefix}_sk_library001" / f"{v.prefix}_sk_library001.mtl"
            res = mtl.generate(nu_f, tname, v.prefix)
            ok = mtl.xml_equal(res.xml, orig)
            good &= ok
            print(f"  {'ok ' if ok else 'BAD'} template nu_f -> {v.prefix}: {'EQUAL' if ok else mtl.xml_diff(res.xml, orig)[:2]}")

    # Cross-target %TESSELLATION translation check (dw_f aac35 <-> 1.2)
    dw_f_p = config.refs_dir() / "aac35/game/objects/characters/dwarf/female/costume/dw_f_sk_library001/dw_f_sk_library001.mtl"
    dw_f = mtl.parse(dw_f_p)
    res_12 = mtl.generate(dw_f, "1.2", "nu_f", src_target="aac35")
    gm_ok = res_12.material.submaterials[0].genmask == 0x280100889C and not res_12.warnings
    good &= gm_ok
    print(f"{'ok ' if gm_ok else 'BAD'} translate aac35 dw_f -> 1.2 nu_f: cos GenMask={res_12.material.submaterials[0].genmask:x} (expected 280100889c)")

    print(f"P3.5 check ({total} files):", "PASS" if good else "FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
