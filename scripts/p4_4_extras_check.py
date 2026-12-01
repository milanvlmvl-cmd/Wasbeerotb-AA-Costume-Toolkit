"""P4.4 done check: generate _dyeing, _v100, and _h extras for 1.2 and aac35 and verify XML & pak paths."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from aacm import config, extras, mtl


def main() -> int:
    tpl = mtl.parse(config.refs_dir() / "1.2/game/objects/characters/nuian/female/costume/nu_f_sk_library001/nu_f_sk_library001.mtl")
    good = True
    for target in ("1.2", "aac35"):
        d = extras.build_dyeing(tpl, target, "nu_f", "sk_test001", src_target="1.2")
        v = extras.build_colour_variant(tpl, target, "nu_f", "sk_test001", "v100", src_target="1.2")
        h = extras.build_hood_variant("nu_f", "sk_test001")
        for label, b in (("dyeing", d), ("v100", v), ("hood", h)):
            for p, data in b.files.items():
                ET.fromstring(data.decode("utf-8"))  # valid XML
            ok = len(b.files) >= 1 and not b.warnings
            good &= ok
            print(f"{'ok ' if ok else 'BAD'} {target} {label}: {sorted(b.files.keys())}")
    print("P4.4 check:", "PASS" if good else "FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
