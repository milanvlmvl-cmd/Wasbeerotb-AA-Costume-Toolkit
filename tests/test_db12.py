import shutil
import sqlite3
from pathlib import Path

import pytest

from aacm import db12, project as proj, targets

CLIENT_DB = Path("/home/milanvl/Documents/AAEmu/server/.client_files/ArcheAge 1.2 (r208022) for AAEmu/game/db/compact.sqlite3")


def _sample_project():
    return proj.CostumeProject(
        code="sk_test001",
        name="Test Costume",
        description="A custom test costume.",
        localized={"de": {"name": "Testkostüm", "description": "Ein Testkostüm."}},
        ids=proj.IdsConfig(
            item_id=9_000_010,
            armor_asset_id=9_000_010,
            icon_id_f=9_000_010,
            icon_id_m=9_000_011,
            item_asset_id_start=9_000_010,
        ),
        variants={
            v.prefix: proj.VariantConfig(heel_offset_height=0.09 if v.gender == "f" else 0.03)
            for v in targets.get_target("1.2").variants
        },
    )


def test_build_rows_and_id_floor():
    p = _sample_project()
    rows = db12.build_rows(p, "1.2")
    assert len(rows["icons"]) == 2
    assert len(rows["armor_assets"]) == 1
    assert len(rows["item_assets"]) == 8
    assert len(rows["item_armor_assets"]) == 8
    assert len(rows["items"]) == 1
    assert len(rows["item_armors"]) == 1
    assert len(rows["localized_texts"]) == 2
    assert rows["localized_texts"][0]["de"] == "Testkostüm"
    assert rows["item_assets"][0]["path"].startswith("objects/characters/")

    p.ids.item_id = 1234
    with pytest.raises(ValueError, match="9000000"):
        db12.build_rows(p, "1.2")


def test_export_neutral_json_and_csv(tmp_path):
    rows = db12.build_rows(_sample_project(), "1.2")
    written = db12.export_neutral(rows, tmp_path / "db")
    names = {p.name for p in written}
    assert "rows.json" in names
    for t in db12.TABLE_ORDER:
        assert f"{t}.csv" in names


@pytest.mark.skipif(not CLIENT_DB.is_file(), reason="1.2 client compact.sqlite3 not present")
def test_apply_and_remove_on_real_schema_copy(tmp_path):
    # Copy schema of the 7 tables from the real 1.2 compact.sqlite3 into a small test SQLite DB
    test_db = tmp_path / "compact.sqlite3"
    src = sqlite3.connect(f"file:{CLIENT_DB}?mode=ro", uri=True)
    dst = sqlite3.connect(test_db)
    for t in db12.TABLE_ORDER:
        ddl = src.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0]
        dst.execute(ddl)
    dst.commit()
    src.close()
    dst.close()

    rows = db12.build_rows(_sample_project(), "1.2")
    bak = db12.apply_sqlite(test_db, rows, backup=True)
    assert bak is not None and bak.exists()

    con = sqlite3.connect(test_db)
    assert con.execute("SELECT COUNT(*) FROM items WHERE id=9000010").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM item_assets WHERE id>=9000010").fetchone()[0] == 8
    assert con.execute("SELECT COUNT(*) FROM localized_texts WHERE idx=9000010").fetchone()[0] == 2
    con.close()

    # Idempotent re-apply (must not create duplicates even without SQLite PRIMARY KEY constraints)
    db12.apply_sqlite(test_db, rows, backup=False)
    con = sqlite3.connect(test_db)
    assert con.execute("SELECT COUNT(*) FROM item_armors WHERE item_id=9000010").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM items WHERE id=9000010").fetchone()[0] == 1
    con.close()

    # Clean removal
    db12.remove_sqlite(test_db, rows)
    con = sqlite3.connect(test_db)
    for t in db12.TABLE_ORDER:
        assert con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0
    con.close()
