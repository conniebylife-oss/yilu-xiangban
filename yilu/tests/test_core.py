"""核心功能測試：日期計算、輸入驗證、資料庫與功能流程。

執行：python -m unittest discover -s tests -v
（不需要 Google 授權或 Gradio；日曆同步失敗時應仍能存檔）
"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import db  # noqa: E402
import services  # noqa: E402
from date_calc import calc_register_open, calc_reminder, calc_run_out, days_left  # noqa: E402
from export_ics import build_ics  # noqa: E402
from validators import validate_appointment, validate_medication  # noqa: E402


class TestDateCalc(unittest.TestCase):
    def test_tc1_run_out_and_reminder(self):
        """TC1：12/1 領 28 顆、每日 1 顆 → 12/29 用完，12/22 提醒"""
        run_out = calc_run_out("2026-12-01", 28, 1)
        self.assertEqual(run_out, date(2026, 12, 29))
        self.assertEqual(calc_reminder(run_out, 7), date(2026, 12, 22))

    def test_tc2_cross_year(self):
        """TC2：跨年 — 12/20 領 30 顆、每日 1 顆 → 隔年 1/19"""
        self.assertEqual(calc_run_out("2026-12-20", 30, 1), date(2027, 1, 19))

    def test_twice_a_day(self):
        """每日 2 顆、領 27 顆 → 只夠 13 天（無條件捨去）"""
        self.assertEqual(calc_run_out("2026-12-01", 27, 2), date(2026, 12, 14))

    def test_tc3_register_open(self):
        """TC3：看診 12/30、前 14 天 09:00 開放 → 12/16 09:00"""
        self.assertEqual(calc_register_open("2026-12-30", 14, "09:00"), datetime(2026, 12, 16, 9, 0))

    def test_days_left(self):
        self.assertEqual(days_left("2026-12-29", date(2026, 12, 22)), 7)


class TestValidators(unittest.TestCase):
    def test_tc4_bad_medication_input(self):
        """TC4：每日用量 0、日期空白、數量負數 → 都要擋下"""
        errors = validate_medication({"alias": "A", "pickup_date": "", "quantity": -3, "daily_dose": 0})
        self.assertEqual(len(errors), 3)

    def test_bad_date_format(self):
        errors = validate_medication({"alias": "A", "pickup_date": "2026/12/01", "quantity": 28, "daily_dose": 1})
        self.assertTrue(any("格式" in e for e in errors))

    def test_good_appointment(self):
        form = dict(department="胸腔內科", doctor="王醫師", visit_date="2026-12-30", days_before=14, open_time="09:00")
        self.assertEqual(validate_appointment(form), [])

    def test_bad_open_time(self):
        form = dict(department="胸腔內科", doctor="王醫師", visit_date="2026-12-30", days_before=14, open_time="9點")
        self.assertTrue(validate_appointment(form))


class TestServices(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.init_db(os.path.join(self.tmp.name, "test.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_tc6_saves_even_without_calendar(self):
        """TC6：沒有授權 Google 日曆時，資料仍要存進資料庫，並提示未同步"""
        msg = services.add_medication(dict(alias="藥物A", department="", pickup_date="2026-12-01", quantity=28, daily_dose=1))
        self.assertIn("日曆未同步", msg)
        meds = db.list_medications()
        self.assertEqual(len(meds), 1)
        self.assertEqual(meds[0]["run_out_date"], "2026-12-29")

    def test_invalid_input_not_saved(self):
        msg = services.add_medication(dict(alias="藥物A", pickup_date="", quantity=28, daily_dose=0))
        self.assertTrue(msg.startswith("❌"))
        self.assertEqual(db.list_medications(), [])

    def test_tc5_reschedule(self):
        """TC5：改期後資料庫更新，不會多出一筆"""
        services.add_appointment(dict(department="胸腔內科", doctor="王醫師", visit_date="2026-12-30",
                                      session="上午", days_before=14, open_time="09:00"))
        services.update_visit_date(1, "2027-01-06")
        rows = db.list_appointments()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["visit_date"], "2027-01-06")

    def test_tc7_overview_sorted_and_warned(self):
        """TC7：總覽依剩餘天數排序，7 天內的藥要有警示"""
        for alias, qty in (("長", 60), ("短", 5), ("中", 20)):
            services.add_medication(dict(alias=alias, pickup_date="2026-12-01", quantity=qty, daily_dose=1))
        warning, _, _, meds = services.overview(today=date(2026, 12, 1))
        self.assertEqual([m[1] for m in meds], ["短", "中", "長"])
        self.assertIn("短", warning)
        self.assertNotIn("長", warning)

    def test_refill(self):
        services.add_medication(dict(alias="藥物A", pickup_date="2026-12-01", quantity=28, daily_dose=1))
        services.refill_medication(1, "2026-12-25", 28)
        self.assertEqual(db.get_record("medications", 1)["run_out_date"], "2027-01-22")

    def test_days_ahead_setting(self):
        db.set_setting("days_ahead", 10)
        msg = services.preview_medication(dict(alias="A", pickup_date="2026-12-01", quantity=28, daily_dose=1))
        self.assertIn("2026-12-19", msg)

    def test_ics_export(self):
        services.add_medication(dict(alias="藥物A", pickup_date="2026-12-01", quantity=28, daily_dose=1))
        ics = services.build_all_ics()
        self.assertIn("BEGIN:VCALENDAR", ics)
        self.assertIn("SUMMARY:領藥提醒：藥物A", ics)
        self.assertIn("DTSTART;VALUE=DATE:20261222", ics)


class TestIcs(unittest.TestCase):
    def test_timed_event(self):
        ics = build_ics([{"uid": "x", "title": "掛號提醒", "start": datetime(2026, 12, 16, 9, 0), "remind_minutes": 60}])
        self.assertIn("DTSTART;TZID=Asia/Taipei:20261216T090000", ics)


if __name__ == "__main__":
    unittest.main()
