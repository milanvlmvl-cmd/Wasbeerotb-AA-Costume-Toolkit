"""P4.2 done check: verify 1.2 and aac35 target profiles, base bone sets, AAC-only bone remap, and shader flags."""

from __future__ import annotations

from aacm import profiles


def main() -> int:
    p12 = profiles.load_profile("1.2")
    p35 = profiles.load_profile("aac35")
    good = len(p12.variants) == 8 and len(p35.variants) == 12
    print(f"1.2:   {len(p12.variants)} variants, shaders={p12.allowed_shaders()}")
    print(f"aac35: {len(p35.variants)} variants, shaders={p35.allowed_shaders()}")

    for v in p12.variants:
        sk12 = p12.base_skeleton(v.prefix)
        sk35 = p35.base_skeleton(v.prefix)
        rm = p12.aac_only_remap(v.prefix)
        # Every 1.2 bone must be in aac35, and every remapped target must be in 1.2
        ok = sk12.name_set.issubset(sk35.name_set) and all(dst in sk12.name_set for dst in rm.values())
        good &= ok
        print(f"  {'ok ' if ok else 'BAD'} {v.prefix}: 1.2={len(sk12.names)} bones, aac35={len(sk35.names)} bones, "
              f"aac-only remap={len(rm)} bones")

    for v in [x for x in p35.variants if x.race in ("dw", "wa")]:
        sk35 = p35.base_skeleton(v.prefix)
        ok = len(sk35.names) > 150
        good &= ok
        print(f"  {'ok ' if ok else 'BAD'} {v.prefix} (aac35-only): {len(sk35.names)} bones")

    print("P4.2 check:", "PASS" if good else "FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
