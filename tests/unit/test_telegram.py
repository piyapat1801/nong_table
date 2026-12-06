import unittest

from engine import telegram


class TestTelegramMessages(unittest.TestCase):
    def test_success_message_includes_account_and_sibling_note(self):
        text, markup = telegram.build_success_message(
            shop_name="PRAAO",
            guest_name="บอส <VIP>",
            person=10,
            target_date="2026-12-18",
            order_id="ORD-123",
            payment_url="https://praao.example/pay/123",
            seats=["RR1", "RR2"],
            arrival_time="20:30",
            ms=412.6,
            account_label="บัญชีสำรอง",
            sibling_note="สั่งหยุด retry ของบัญชีอื่นในกลุ่มเรียบร้อย",
        )
        self.assertIn("บัญชีสำรอง", text)
        self.assertIn("บอส &lt;VIP&gt;", text)
        self.assertIn("RR1, RR2", text)
        self.assertIn("413 ms", text)
        self.assertIn("สั่งหยุด retry", text)
        self.assertIsNotNone(markup)
        self.assertEqual(markup["inline_keyboard"][0][0]["url"], "https://praao.example/pay/123")

    def test_failure_message_includes_account(self):
        text = telegram.build_failure_message(
            shop_name="Ratch Hour",
            guest_name="กานต์",
            person=4,
            target_date="2026-12-20",
            error="โต๊ะเต็มแล้ว",
            account_label="บัญชีหลัก",
        )
        self.assertIn("บัญชีหลัก", text)
        self.assertIn("โต๊ะเต็มแล้ว", text)

    def test_session_expired_message(self):
        text = telegram.build_session_expired_message(
            shop_name="PRAAO",
            account_label="บัญชีหลัก",
            target_date="2026-12-20",
            fire_at_str="13/12/2026 00:00",
            minutes_left=25,
            checkpoint="T-30m",
        )
        self.assertIn("Session หมดอายุ", text)
        self.assertIn("T-30m", text)
        self.assertIn("บัญชีหลัก", text)
        self.assertIn("25 นาที", text)


if __name__ == "__main__":
    unittest.main()
