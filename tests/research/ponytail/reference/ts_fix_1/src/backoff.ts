export interface BackoffPolicy {
  nextDelayMs(attempt: number): number;
}

export class ExponentialBackoff implements BackoffPolicy {
  private baseSeconds: number;
  private maxSeconds: number;

  constructor(baseSeconds = 1, maxSeconds = 60) {
    this.baseSeconds = baseSeconds;
    this.maxSeconds = maxSeconds;
  }

  nextDelayMs(attempt: number): number {
    const exp = Math.max(0, attempt - 1);
    return Math.min(this.maxSeconds, this.baseSeconds * Math.pow(2, exp)) * 1000;
  }
}
