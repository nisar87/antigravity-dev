import unittest
from src.ratelimit.clock import FakeClock
from src.ratelimit.limiter import TokenBucketLimiter


class TestLimiter(unittest.TestCase):
    def test_allow_and_refill(self):
        clk = FakeClock()
        lim = TokenBucketLimiter(capacity=2, refill_per_sec=1.0, clock=clk)
        self.assertTrue(lim.allow('u1'))
        self.assertTrue(lim.allow('u1'))
        self.assertFalse(lim.allow('u1'))
        clk.advance(1.0)
        self.assertTrue(lim.allow('u1'))


    def test_burst_mode(self):
        clk = FakeClock()
        lim = TokenBucketLimiter(capacity=1, refill_per_sec=1.0, clock=clk, burst_limit=2)
        self.assertTrue(lim.allow('u1', cost=1))
        self.assertTrue(lim.allow('u1', cost=2, burst=True))
        self.assertFalse(lim.allow('u1', cost=1, burst=True))


if __name__ == '__main__':
    unittest.main()
