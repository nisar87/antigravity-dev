import { AuthError, TransientError } from './errors.ts';
import type { CatalogFetcher } from './fetcher.ts';
import { nullLogger, type Logger } from './logger.ts';
import { MemoryCache, type Item } from './store.ts';

export class CatalogClient {
  private cache: MemoryCache;
  private fetcher: CatalogFetcher;
  private logger: Logger;

  constructor(fetcher: CatalogFetcher, cache?: MemoryCache, logger?: Logger) {
    this.fetcher = fetcher;
    this.cache = cache ?? new MemoryCache();
    this.logger = logger ?? nullLogger;
  }

  async getOrFetch(key: string): Promise<Item> {
    const cached = this.cache.get(key);
    if (cached) return cached;
    try {
      const item = await this.fetcher.fetch(key);
      this.cache.set(key, item);
      return item;
    } catch (err) {
      if (err instanceof AuthError) throw err;
      if (err instanceof TransientError) {
        this.logger.warn(`transient failure for ${key}`);
        return { id: key, price: 0 };
      }
      throw err;
    }
  }

  async getOrFetchMany(keys: string[]): Promise<Map<string, Item>> {
    const out = new Map<string, Item>();
    for (const k of keys) {
      out.set(k, await this.getOrFetch(k));
    }
    return out;
  }
}
