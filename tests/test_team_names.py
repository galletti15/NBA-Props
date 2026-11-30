"""Offline tests for team-name matching between the Odds API and ESPN."""
import unittest
import totals_pipeline as tp

PAIRS = [
    ('American Eagles', 'American University Eagles'),
    ('Appalachian St Mountaineers', 'App State Mountaineers'),
    ('Arkansas St Red Wolves', 'Arkansas State Red Wolves'),
    ('Central Connecticut St Blue Devils', 'Central Connecticut Blue Devils'),
    ('East Tennessee St Buccaneers', 'East Tennessee State Buccaneers'),
    ('Florida St Seminoles', 'Florida State Seminoles'),
    ('Fresno St Bulldogs', 'Fresno State Bulldogs'),
    ('Grambling St Tigers', 'Grambling Tigers'),
    ('Grand Canyon Antelopes', 'Grand Canyon Lopes'),
    ('IUPUI Jaguars', 'IU Indianapolis Jaguars'),
    ('Loyola (Chi) Ramblers', 'Loyola Chicago Ramblers'),
    ('Morehead St Eagles', 'Morehead State Eagles'),
    ('New Orleans Privateers', 'LSU New Orleans Privateers'),
    ('Nicholls St Colonels', 'Nicholls Colonels'),
    ('Norfolk St Spartans', 'Norfolk State Spartans'),
    ('North Dakota St Bison', 'North Dakota State Bison'),
    ('Oklahoma St Cowboys', 'Oklahoma State Cowboys'),
    ('Oregon St Beavers', 'Oregon State Beavers'),
    ('SE Missouri St Redhawks', 'Southeast Missouri State Redhawks'),
    ('South Dakota St Jackrabbits', 'South Dakota State Jackrabbits'),
    ('Tennessee St Tigers', 'Tennessee State Tigers'),
]


class NameTests(unittest.TestCase):
    def test_odds_names_match_espn_names(self):
        for odds_name, espn_name in PAIRS:
            with self.subTest(odds_name):
                self.assertEqual(tp.key(odds_name), tp.key(espn_name))

    def test_unrelated_teams_stay_distinct(self):
        self.assertNotEqual(tp.key('Ohio State Buckeyes'), tp.key('Ohio Bobcats'))
        self.assertNotEqual(tp.key('Michigan State Spartans'), tp.key('Michigan Wolverines'))

    def test_leading_st_is_not_changed(self):
        self.assertEqual(tp.key("St. John's Red Storm"), 'stjohnsredstorm')


if __name__ == '__main__':
    unittest.main()
