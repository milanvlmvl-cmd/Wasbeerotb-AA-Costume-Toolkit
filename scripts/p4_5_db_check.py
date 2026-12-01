"""P4.5 done check: verify SQL inserts cleanly into both the 1.2 server and client schemas (on temporary copies)."""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

from aacm import db12, project as proj, targets

SERVER_DB = Path("/home/milanvl/Documents/AAEmu/server/AAEmu.Game/Data/compact.sqlite3")
CLIENT_DB = Path("/home/milanvl/Documents/AAEmu/server/.client_files/ArcheAge 1.2 (r208022) for AAEmu/game/db/compact.sqlite3")


def main() -> int:
    p = proj.CostumeProject(
        code="sk_library_test",
        name="Witchcraft Disciple (Test)",
        description="Rebuilt through aacm.",
        variants={v.prefix: proj.VariantConfig(heel_offset_height=0.09 if v.gender == "f" else 0.03)
                  for v in targets.get_target("1.2").variants},
    )
    rows = db12.build_rows(p, "1.2")
    sql = db12.to_sql(rows)
    out = Path("out/p4.5")
    out.mkdir(parents=True, exist_ok=True)
    (out / "insert.sql").write_text(sql, encoding="utf-8")
    db12.export_neutral(rows, out / "neutral")

    good = True
    for label, src_db in (("server", SERVER_DB), ("client", CLIENT_DB)):
        with tempfile.TemporaryDirectory() as td:
            tmp_db = Path(td) / "test.sqlite3"
            src = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
            dst = sqlite3.connect(tmp_db)
            for t in db12.TABLE_ORDER:
                ddl = src.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0]
                dst.execute(ddl)
            dst.commit()
            src.close()
            dst.close()

            db12.apply_sqlite(tmp_db, rows, backup=True)
            con = sqlite3.connect(tmp_db)
            counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in db12.TABLE_ORDER}
            con.close()
            expected = {t: len(rows[t]) for t in db12.TABLE_ORDER}
            ok = counts == expected
            good &= ok
            print(f"{'ok ' if ok else 'BAD'} {label} schema: {counts}")

    print("P4.5 check:", "PASS" if good else "FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
