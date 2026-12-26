from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

from stash_csv import StashCSVError, select_terms


class TestStashCSV(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _write_text(
        self,
        name: str,
        content: str,
        *,
        encoding: str = "utf-8-sig",
    ) -> Path:
        path = self.root / name
        with path.open("w", encoding=encoding, newline="") as fh:
            fh.write(content)
        return path

    def _write_bytes(self, name: str, data: bytes) -> Path:
        path = self.root / name
        path.write_bytes(data)
        return path

    def test_bom_canonical_default_field_dedup_and_sort(self) -> None:
        csv_path = self._write_text(
            "mods.csv",
            (
                "Mod_Group,Tier,Item_Class,Tier_Name,Mod_Text\r\n"
                'MaximumLife,1,Ring,Vigorous,"+(60-69) to maximum Life"\r\n'
                'MaximumLife,1,Amulet,Vigorous,"+(60-69) to maximum Life"\r\n'
                'MaximumLife,2,Ring,Athlete\'s,"+(50-59) to maximum Life"\r\n'
                'FireRes,1,Ring,of the Volcano,"+(31-35)% to Fire Resistance"\r\n'
            ),
            encoding="utf-8-sig",
        )
        groups_path = self._write_text(
            "groups.txt",
            "FireRes\r\n\r\nMaximumLife\r\nMaximumLife\r\n",
            encoding="utf-8-sig",
        )

        result = select_terms(str(csv_path), str(groups_path))
        self.assertEqual(result, ["Athlete's", "Vigorous", "of the Volcano"])

    def test_alias_columns_and_literal_mod_text(self) -> None:
        csv_path = self._write_text(
            "alias.csv",
            (
                "group_key,tier,item_class,tier_name,text\n"
                'FlatLife,1,Ring,Vigorous,"+(60-69) to maximum Life"\n'
                'FlatLife,2,Ring,Hale,"+(40-49) to maximum Life"\n'
                'FlatLife,1,Belt,Vigorous,"+(80-89) to maximum Life"\n'
            ),
            encoding="utf-8",
        )
        groups_path = self._write_text("groups.txt", "FlatLife\n", encoding="utf-8")

        self.assertEqual(
            select_terms(csv_path, groups_path, "Tier_Name", ["1"], ["Ring"]),
            ["Vigorous"],
        )
        self.assertEqual(
            select_terms(csv_path, groups_path, "Mod_Text", ["1"], ["Ring", "Belt"]),
            ["+(60-69) to maximum Life", "+(80-89) to maximum Life"],
        )
        self.assertEqual(
            select_terms(csv_path, groups_path, "text", ["2"], ["Ring"]),
            ["+(40-49) to maximum Life"],
        )

    def test_custom_field_and_minimal_columns_when_filters_empty(self) -> None:
        csv_path = self._write_text(
            "custom.csv",
            (
                "Mod_Group,Display_Tag\n"
                "CritChance,暴擊率T1\n"
                "CritChance,暴击率T1\n"
                "OtherGroup,\n"
            ),
        )
        groups_path = self._write_text("groups.txt", "CritChance\n")

        self.assertEqual(
            select_terms(csv_path, groups_path, field="Display_Tag", tiers=[], classes=[]),
            ["暴击率T1", "暴擊率T1"],
        )

    def test_multilingual_traditional_simplified_english_exact_distinction(self) -> None:
        csv_path = self._write_text(
            "i18n.csv",
            (
                "Mod_Group,Tier,Item_Class,Tier_Name,Mod_Text\n"
                '生命回復,1,戒指,再生之,"每秒回復 (10-15) 生命"\n'
                '生命回复,1,戒指,复生之,"每秒回复 (10-15) 生命"\n'
                '生命回復,1,項鍊,不朽之,"每秒回復 (16-20) 生命"\n'
                'LifeRegen,1,Ring,of the Troll,"Regenerate (10-15) Life per second"\n'
            ),
        )
        groups_tw = self._write_text("g_tw.txt", "生命回復\n")
        groups_cn = self._write_text("g_cn.txt", "生命回复\n")
        groups_en = self._write_text("g_en.txt", "LifeRegen\n")

        self.assertEqual(
            select_terms(csv_path, groups_tw, "Tier_Name", ["1"], ["戒指"]),
            ["再生之"],
        )
        self.assertEqual(
            select_terms(csv_path, groups_cn, "Mod_Text", ["1"], ["戒指"]),
            ["每秒回复 (10-15) 生命"],
        )
        self.assertEqual(
            select_terms(csv_path, groups_en, "Tier_Name", ["1"], ["Ring"]),
            ["of the Troll"],
        )

    def test_disambiguation_exact_group_tier_and_class_matching(self) -> None:
        csv_path = self._write_text(
            "ambig.csv",
            (
                "Mod_Group,Tier,Item_Class,Tier_Name,Mod_Text\n"
                "Life,1,Ring,ExactHit,exact\n"
                "Life,10,Ring,TierTen,tier10\n"
                "Life,T1,Ring,TierT1,tierT1\n"
                "Life,1,Breach Ring,BreachRingHit,breach\n"
                "LifeRegen,1,Ring,RegenPrefixHit,regen\n"
                "Life,1,單手劍,OneHandHit,1h\n"
                "Life,1,雙手劍,TwoHandHit,2h\n"
            ),
        )
        groups_path = self._write_text("groups.txt", "Life\n")

        self.assertEqual(
            select_terms(csv_path, groups_path, "Tier_Name", ["1"], ["Ring"]),
            ["ExactHit"],
        )
        self.assertEqual(
            select_terms(csv_path, groups_path, "Tier_Name", ["1"], ["單手劍"]),
            ["OneHandHit"],
        )

    def test_multi_group_partial_class_overlap_and_empty_result(self) -> None:
        csv_path = self._write_text(
            "overlap.csv",
            (
                "Mod_Group,Tier,Item_Class,Tier_Name\n"
                "MoveSpeed,1,Boots,Cheetah's\n"
                "MaxLife,1,Ring,Vigorous\n"
                "MaxLife,1,Boots,Vigorous\n"
            ),
        )
        groups_path = self._write_text("groups.txt", "MoveSpeed\nMaxLife\n")

        self.assertEqual(
            select_terms(csv_path, groups_path, "Tier_Name", ["1"], ["Ring"]),
            ["Vigorous"],
        )
        with self.assertRaises(StashCSVError):
            select_terms(csv_path, groups_path, "Tier_Name", ["1"], ["Wand"])

    def test_reject_ambiguous_and_duplicate_columns(self) -> None:
        groups_path = self._write_text("groups.txt", "Life\n")
        cases = [
            "Mod_Group,group_key,Tier_Name\nLife,Life,Vigorous\n",
            "Mod_Group,Tier_Name,tier_name\nLife,Vigorous,Vigorous\n",
            "Mod_Group,Mod_Text,text,Tier_Name\nLife,a,b,Vigorous\n",
            "Mod_Group,Tier_Name,Tier_Name\nLife,Vigorous,Vigorous\n",
            "Mod_Group,Tier_Name,Label,label\nLife,Vigorous,a,b\n",
        ]
        for idx, content in enumerate(cases):
            csv_path = self._write_text(f"ambig_col_{idx}.csv", content)
            with self.subTest(case=idx), self.assertRaises(StashCSVError):
                select_terms(csv_path, groups_path)

    def test_reject_missing_columns(self) -> None:
        groups_path = self._write_text("groups.txt", "Life\n")

        no_group = self._write_text("no_group.csv", "Tier,Item_Class,Tier_Name\n1,Ring,A\n")
        with self.assertRaises(StashCSVError):
            select_terms(no_group, groups_path)

        no_default_field = self._write_text("no_tname.csv", "Mod_Group,Mod_Text\nLife,abc\n")
        with self.assertRaises(StashCSVError):
            select_terms(no_default_field, groups_path)

        no_custom_field = self._write_text("no_custom.csv", "Mod_Group,Tier_Name\nLife,A\n")
        with self.assertRaises(StashCSVError):
            select_terms(no_custom_field, groups_path, field="MissingCol")

        no_tier = self._write_text("no_tier.csv", "Mod_Group,Item_Class,Tier_Name\nLife,Ring,A\n")
        with self.assertRaises(StashCSVError):
            select_terms(no_tier, groups_path, tiers=["1"])

        no_class = self._write_text("no_class.csv", "Mod_Group,Tier,Tier_Name\nLife,1,A\n")
        with self.assertRaises(StashCSVError):
            select_terms(no_class, groups_path, classes=["Ring"])

    def test_reject_missing_groups_and_empty_groups_file(self) -> None:
        csv_path = self._write_text("mods.csv", "Mod_Group,Tier_Name\nLife,Vigorous\n")

        missing_group = self._write_text("missing.txt", "Life\nUnknownGroup\n")
        with self.assertRaisesRegex(StashCSVError, "UnknownGroup"):
            select_terms(csv_path, missing_group)

        empty_groups = self._write_text("empty.txt", "   \n\r\n")
        with self.assertRaises(StashCSVError):
            select_terms(csv_path, empty_groups)

    def test_reject_selected_empty_value_but_allow_unselected_empty(self) -> None:
        csv_path = self._write_text(
            "empty_vals.csv",
            (
                "Mod_Group,Tier,Item_Class,Tier_Name,Mod_Text\n"
                "Life,1,Ring,Vigorous,\n"
                "Life,2,Ring,   ,some text\n"
                "Other,1,Ring,,\n"
            ),
        )
        groups_path = self._write_text("groups.txt", "Life\n")

        # Selected Tier_Name on Tier 1 is non-empty even though unselected Mod_Text and Other are empty.
        self.assertEqual(
            select_terms(csv_path, groups_path, "Tier_Name", ["1"], ["Ring"]),
            ["Vigorous"],
        )
        # Selected Tier_Name on Tier 2 is whitespace-only -> reject.
        with self.assertRaises(StashCSVError):
            select_terms(csv_path, groups_path, "Tier_Name", ["2"], ["Ring"])
        # Selected Mod_Text on Tier 1 is empty -> reject.
        with self.assertRaises(StashCSVError):
            select_terms(csv_path, groups_path, "Mod_Text", ["1"], ["Ring"])

    def test_reject_malformed_files_and_bad_arguments(self) -> None:
        groups_path = self._write_text("groups.txt", "Life\n")
        valid_csv = self._write_text(
            "valid.csv",
            "Mod_Group,Tier,Item_Class,Tier_Name\nLife,1,Ring,Vigorous\n",
        )

        malformed_csvs = [
            "",
            "Mod_Group,Tier_Name\n",
            "Mod_Group,,Tier_Name\nLife,x,Vigorous\n",
            "Mod_Group,Tier_Name\nLife\n",
            "Mod_Group,Tier_Name\nLife,Vigorous,Extra\n",
            'Mod_Group,Tier_Name\nLife,"Unclosed\n',
            'Mod_Group,Tier_Name\nLife,"Bad"Quote\n',
            "Mod_Group,Tier_Name\n   ,Vigorous\n",
            "Mod_Group,Tier_Name\nLife,Vigorous\n\nLife,Hale\n",
        ]
        for idx, content in enumerate(malformed_csvs):
            bad_csv = self._write_text(f"bad_{idx}.csv", content)
            with self.subTest(bad_csv=idx), self.assertRaises(StashCSVError):
                select_terms(bad_csv, groups_path)

        bad_utf8_csv = self._write_bytes("bad_utf8.csv", b"\xff\xfe\x00\x00")
        with self.assertRaises(StashCSVError):
            select_terms(bad_utf8_csv, groups_path)

        bad_utf8_groups = self._write_bytes("bad_utf8.txt", b"\xc9\xfa\xc3\xfc")
        with self.assertRaises(StashCSVError):
            select_terms(valid_csv, bad_utf8_groups)

        with self.assertRaises(StashCSVError):
            select_terms(valid_csv, groups_path, field="   ")
        with self.assertRaises(StashCSVError):
            select_terms(valid_csv, groups_path, tiers="1")  # type: ignore[arg-type]
        with self.assertRaises(StashCSVError):
            select_terms(valid_csv, groups_path, classes="Ring")  # type: ignore[arg-type]
        with self.assertRaises(StashCSVError):
            select_terms(valid_csv, groups_path, tiers=[""])
        with self.assertRaises(StashCSVError):
            select_terms(valid_csv, groups_path, classes=[123])  # type: ignore[list-item]


if __name__ == "__main__":
    unittest.main()
