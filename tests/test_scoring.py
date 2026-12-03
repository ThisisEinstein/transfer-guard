"""驗收情境：和 prototype 的 6 個示範情境結果一致。

執行：python -m unittest discover tests
規則或權重有改時，先改這裡的預期值，再改程式。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scoring.scoring import Payee, evaluate_signals, final_score, load_rules, precheck  # noqa: E402

R = load_rules()
AVG = 6500  # 示範使用者平常單筆金額

MOM = Payee("媽媽", past_transfers=38, relation_days=1460, account_age_days=4800)
LANDLORD = Payee("房東 張先生", past_transfers=3, relation_days=75, account_age_days=3200, sources_24h=2)
JAY = Payee("阿傑給的帳號（新）", account_age_days=420, sources_24h=3)
AMY = Payee("林老師助理 Amy", account_age_days=9, sources_24h=17, pass_through=True)
PROS = Payee("地檢署「監管帳戶」", account_age_days=21, sources_24h=11, pass_through=True)
BUYER = Payee("網拍客服 小陳", account_age_days=64, sources_24h=6, pass_through=True, on_watchlist=True)


def run(payee, amount, hits, legit=0, extra=0):
    pre = precheck(R, payee, amount, AVG, hour=12)
    ev = evaluate_signals(R, hits, extra)
    return pre, final_score(R, pre, ev, legit)


class Scenarios(unittest.TestCase):
    def test_trusted_payee_skips_check(self):
        pre = precheck(R, MOM, 50000, AVG, hour=12)
        self.assertFalse(pre.trigger)

    def test_rent_is_low(self):
        pre, f = run(LANDLORD, 32000, [], legit=2)
        self.assertTrue(pre.trigger)
        self.assertEqual(f.level, "低")

    def test_friend_loan_is_high_even_with_clean_account(self):
        # 你提供的那類截圖：寒暄切入、借錢、急用很快還、迴避通話、轉別人帳戶
        pre, f = run(JAY, 30000, ["F2", "G4", "F1", "F4", "G4", "F5"])
        self.assertEqual(pre.acct, 0)
        self.assertEqual(f.weighted, 47)
        self.assertEqual(f.score, 80)
        self.assertEqual(f.level, "高")
        self.assertEqual(f.scam_type, "假冒親友借錢")

    def test_investment_group_is_high(self):
        pre, f = run(AMY, 100000, ["I1", "I2", "G1", "I3", "G3", "U1"])
        self.assertEqual(f.score, 88)
        self.assertEqual(f.scam_type, "假投資")

    def test_quiz_authority_only_is_mid(self):
        pre, f = run(PROS, 200000, ["P1"])
        self.assertEqual(f.score, 58)
        self.assertEqual(f.level, "中")

    def test_quiz_all_no_but_extreme_account_is_mid(self):
        pre, f = run(PROS, 200000, [])
        self.assertEqual(f.score, 55)

    def test_watchlist_is_high(self):
        pre, f = run(BUYER, 5000, [])
        self.assertTrue(pre.trigger)
        self.assertEqual(f.score, 85)
        self.assertEqual(f.level, "高")

    def test_prompt_injection_alone_is_high(self):
        pre, f = run(LANDLORD, 32000, ["G8"])
        self.assertEqual(f.level, "高")


if __name__ == "__main__":
    unittest.main()
