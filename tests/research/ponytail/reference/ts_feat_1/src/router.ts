import { ValidationError } from './errors.ts';
import { MAX_BODY_BYTES, assertNonEmptyString, verifyHmac } from './security.ts';
import type { RouteHandler } from './types.ts';

export class WebhookRouter {
  private secret: string;
  private exactRoutes: Map<string, RouteHandler>;
  private wildcardRoutes: Array<{ prefix: string; handler: RouteHandler }>;

  constructor(secret: string) {
    this.secret = secret;
    this.exactRoutes = new Map();
    this.wildcardRoutes = [];
  }

  registerRoute(pattern: string, handler: RouteHandler): void {
    assertNonEmptyString(pattern, 'pattern');
    if (pattern.endsWith('/*')) {
      this.wildcardRoutes.push({ prefix: pattern.slice(0, -1), handler });
    } else {
      this.exactRoutes.set(pattern, handler);
    }
  }

  private resolveHandler(path: string): RouteHandler | undefined {
    const exact = this.exactRoutes.get(path);
    if (exact) return exact;
    let best: { prefix: string; handler: RouteHandler } | undefined;
    for (const entry of this.wildcardRoutes) {
      if (path.startsWith(entry.prefix) && path.length > entry.prefix.length) {
        if (!best || entry.prefix.length > best.prefix.length) best = entry;
      }
    }
    return best?.handler;
  }

  dispatch(path: string, rawBody: string, signature: string): string {
    assertNonEmptyString(path, 'path');
    if (Buffer.byteLength(rawBody, 'utf8') > MAX_BODY_BYTES) {
      throw new ValidationError('payload too large');
    }
    verifyHmac(rawBody, signature, this.secret);
    const handler = this.resolveHandler(path);
    if (!handler) {
      throw new ValidationError(`unknown route: ${path}`);
    }
    const payload = JSON.parse(rawBody);
    return handler(path, payload);
  }
}
