import type { BackoffPolicy } from './backoff.ts';
import type { Clock } from './clock.ts';

export class Worker {
  private backoff: BackoffPolicy;
  private clock: Clock;

  constructor(backoff: BackoffPolicy, clock: Clock) {
    this.backoff = backoff;
    this.clock = clock;
  }

  scheduleRetryAt(attempt: number): number {
    return this.clock.nowMs() + this.backoff.nextDelayMs(attempt);
  }
}
