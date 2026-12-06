import unittest
from datetime import date

from engine.drivers.praao import rank_seat_candidates, seats_capacity


def _mk_seat(sid, name, x, y, gid="g1", order=0, disabled=False):
    return {
        "id": sid,
        "name": name,
        "positionX": x,
        "positionY": y,
        "groupId": gid,
        "groupOrder": order,
        "isDisableSeat": disabled,
    }


class TestPraaoSeats(unittest.TestCase):
    def test_seats_capacity_rules(self):
        self.assertEqual(seats_capacity([]), 0)
        self.assertEqual(seats_capacity(["L1"]), 4)
        self.assertEqual(seats_capacity(["L1", "L2"]), 6)
        self.assertEqual(seats_capacity(["L1", "L2", "L3"]), 9)
        self.assertEqual(seats_capacity(["LL1"]), 6)
        self.assertEqual(seats_capacity(["LL1", "L1"]), 9)
        self.assertEqual(seats_capacity(["LL1", "LL2"]), 12)
        self.assertEqual(seats_capacity(["RR1", "RR2", "R1"]), 15)

    def test_rank_seat_candidates_and_strict_override(self):
        seats = [
            _mk_seat("s1", "RR1", 520, 400, "g1", 0),
            _mk_seat("s2", "RR2", 540, 400, "g1", 1),
            _mk_seat("s3", "RR3", 560, 400, "g1", 2),
            _mk_seat("s4", "LL1", 200, 700, "g2", 0),
        ]
        groups = [
            {"id": "g1", "seats": [{"id": "s1", "groupOrder": 0}, {"id": "s2", "groupOrder": 1}, {"id": "s3", "groupOrder": 2}]},
            {"id": "g2", "seats": [{"id": "s4", "groupOrder": 0}]},
        ]
        rules = {"max_tables_weekend": 3, "max_tables_weekday": 5, "stage_center": [520, 380]}
        friday = date(2026, 12, 11)  # Friday (weekend rule)

        ranked = rank_seat_candidates(seats, set(), groups, 10, friday, rules)
        self.assertTrue(len(ranked) >= 1)
        self.assertEqual(ranked[0]["names"], ["RR1", "RR2"])
        self.assertEqual(ranked[0]["capacity"], 12)

        # Strict non-contiguous override must fail
        with self.assertRaises(RuntimeError):
            rank_seat_candidates(
                seats, set(), groups, 10, friday, rules,
                seat_override=["RR1", "RR3"], strict_seats=True,
            )

        # Cross-group override must fail
        with self.assertRaises(RuntimeError):
            rank_seat_candidates(
                seats, set(), groups, 10, friday, rules,
                seat_override=["RR1", "LL1"], strict_seats=True,
            )

        # Forbidden seat in strict mode must fail
        with self.assertRaises(RuntimeError):
            rank_seat_candidates(
                seats, {"s1"}, groups, 6, friday, rules,
                seat_override=["RR1"], strict_seats=True,
            )


if __name__ == "__main__":
    unittest.main()
