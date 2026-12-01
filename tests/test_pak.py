import hashlib
import shutil
from pathlib import Path

import pytest

from aacm.pak import Pak, PakToolError, paktool_path

pytestmark = pytest.mark.skipif(not paktool_path().exists(), reason="paktool not built")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path: Path, size: int, seed: int) -> Path:
    path.write_bytes(bytes((i * 31 + seed) % 251 for i in range(size)))
    return path


@pytest.fixture
def pristine(tmp_path):
    """A pak with three files and no journal, as if it came with the game."""
    pak = Pak.create(tmp_path / "game_pak")
    pak.add("game/a.dds", write(tmp_path / "a", 1000, 1))
    pak.add("game/b.chr", write(tmp_path / "b", 5000, 2))
    pak.add("game/c.mtl", write(tmp_path / "c", 300, 3))
    shutil.rmtree(str(pak.path) + ".aacm-journal")
    assert not pak.has_journal()
    return pak


def test_find_and_read(pristine, tmp_path):
    names = {e.name: e.size for e in pristine.find("game/")}
    assert names == {"game/a.dds": 1000, "game/b.chr": 5000, "game/c.mtl": 300}
    assert pristine.read("game/b.chr") == (tmp_path / "b").read_bytes()
    assert pristine.read("GAME/B.CHR") == (tmp_path / "b").read_bytes()


def test_writes_then_restore_is_byte_identical(pristine, tmp_path):
    before = sha(pristine.path)
    small = write(tmp_path / "a2", 600, 9)  # fits in a.dds's slot: in place
    big = write(tmp_path / "b2", 20000, 8)  # larger than b.chr's slot: appended
    new = write(tmp_path / "d", 777, 7)

    pristine.replace("game/a.dds", small)
    pristine.replace("game/b.chr", big)
    pristine.add("game/new/d.cdf", new)
    pristine.replace("game/a.dds", write(tmp_path / "a3", 900, 6))  # second in-place write to the same slot

    assert pristine.read("game/a.dds") == (tmp_path / "a3").read_bytes()
    assert pristine.read("game/b.chr") == big.read_bytes()
    assert pristine.read("game/new/d.cdf") == new.read_bytes()
    assert pristine.read("game/c.mtl") == (tmp_path / "c").read_bytes()
    assert pristine.has_journal()
    assert "1 saved region" in pristine.status()

    pristine.restore()
    assert sha(pristine.path) == before
    assert not pristine.has_journal()
    assert "no journal" in pristine.status()


def test_apply_batch(pristine, tmp_path):
    before = sha(pristine.path)
    pristine.apply([("game/c.mtl", write(tmp_path / "c2", 200, 4)), ("game/e.dds", write(tmp_path / "e", 4096, 5))])
    assert pristine.read("game/c.mtl") == (tmp_path / "c2").read_bytes()
    assert pristine.read("game/e.dds") == (tmp_path / "e").read_bytes()
    pristine.restore()
    assert sha(pristine.path) == before


def test_restore_survives_several_sessions(pristine, tmp_path):
    before = sha(pristine.path)
    pristine.replace("game/a.dds", write(tmp_path / "x", 100, 11))
    pristine.add("game/f.dds", write(tmp_path / "f", 3000, 12))
    # A later session: more writes onto the same journal.
    pristine.replace("game/a.dds", write(tmp_path / "y", 999, 13))
    pristine.replace("game/f.dds", write(tmp_path / "f2", 9000, 14))
    pristine.restore()
    assert sha(pristine.path) == before


def test_mode_errors_leave_pak_untouched(pristine, tmp_path):
    before = sha(pristine.path)
    src = write(tmp_path / "z", 10, 1)
    with pytest.raises(PakToolError, match="use add"):
        pristine.replace("game/missing.dds", src)
    with pytest.raises(PakToolError, match="use replace"):
        pristine.add("game/a.dds", src)
    with pytest.raises(PakToolError, match="no such file"):
        pristine.add("game/z.dds", tmp_path / "does-not-exist")
    with pytest.raises(PakToolError, match="nothing to restore"):
        pristine.restore()
    assert sha(pristine.path) == before


def test_damaged_journal_blocks_restore(pristine, tmp_path):
    pristine.replace("game/a.dds", write(tmp_path / "x", 100, 11))
    tail = Path(str(pristine.path) + ".aacm-journal", "tail.bin")
    data = bytearray(tail.read_bytes())
    data[0] ^= 0xFF
    tail.write_bytes(bytes(data))
    changed = sha(pristine.path)
    with pytest.raises(PakToolError, match="damaged"):
        pristine.restore()
    assert sha(pristine.path) == changed
