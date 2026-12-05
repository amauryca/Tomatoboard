import unittest
from engine import Settings, effective, parse_message, should_post, vote_score

class EngineTests(unittest.TestCase):
    def test_unique_voters(self):
        self.assertEqual(vote_score([1,2,2,3,4],[4],1),1)
    def test_thresholds(self):
        s=Settings(123,required=5,remove_at=2)
        self.assertFalse(should_post(4,False,s))
        self.assertTrue(should_post(5,False,s))
        self.assertTrue(should_post(3,True,s))
        self.assertFalse(should_post(2,True,s))
        self.assertTrue(should_post(0,True,s,True))
    def test_overrides(self):
        self.assertEqual(effective(Settings(123),[{"required":8}]).required,8)
        with self.assertRaises(ValueError):
            effective(Settings(123),[{"remove_at":3}])
    def test_links(self):
        self.assertEqual(parse_message("https://discord.com/channels/1/2/3",1),(2,3))
        with self.assertRaises(ValueError):
            parse_message("https://discord.com/channels/1/2/3",2)
    def test_disabled(self):
        self.assertFalse(should_post(100,True,Settings(123,enabled=False),True))
