"""Tests for data/cleaner.py: TMX parsing and the cleaning pipeline."""

import gzip

import pytest

from data.cleaner import clean, parse_tmx

TMX = """<?xml version="1.0" encoding="UTF-8" ?>
<tmx version="1.4"><header srclang="en"/><body>
<tu><tuv xml:lang="en"><seg>Do not take more than 2 tablets a day.</seg></tuv>
    <tuv xml:lang="es"><seg>No tome más de 2 comprimidos al día.</seg></tuv></tu>
<tu><tuv xml:lang="en"><seg>ABILIFY</seg></tuv><tuv xml:lang="es"><seg>ABILIFY</seg></tuv></tu>
<tu><tuv xml:lang="en"><seg>English only</seg></tuv></tu>
</body></tmx>
"""


@pytest.mark.parametrize("gz", [False, True])
def test_parse_tmx_reads_pairs_in_order(tmp_path, gz):
    path = tmp_path / ("t.tmx.gz" if gz else "t.tmx")
    data = TMX.encode("utf-8")
    path.write_bytes(gzip.compress(data) if gz else data)

    assert parse_tmx(str(path)) == [
        ("Do not take more than 2 tablets a day.", "No tome más de 2 comprimidos al día."),
        ("ABILIFY", "ABILIFY"),
        ("English only", ""),
    ]


def test_clean_keeps_good_pair_and_counts_steps():
    pairs = [
        ("Do not take more than 2 tablets a day.", "No tome más de 2 comprimidos al día."),
        ("ABILIFY", "ABILIFY"),  # source = target, and too short
        ("English only", ""),  # empty side
    ]
    cleaned, stats = clean(pairs)

    assert cleaned == [pairs[0]]
    assert stats["raw_pairs"] == 3
    assert stats["after_remove_empty"] == 2
    assert stats["after_remove_one_side_dupes"] == 1
