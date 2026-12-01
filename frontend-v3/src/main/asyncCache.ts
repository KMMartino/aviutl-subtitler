/** Shares in-flight work and briefly reuses successful setup results. */
export class AsyncCache<T> {
  private readonly entries = new Map<string, { value: Promise<T>; expires: number }>();
  constructor(private readonly ttlMs: number) {}

  get(key: string, load: () => Promise<T>): Promise<T> {
    const previous = this.entries.get(key);
    if (previous && previous.expires > Date.now()) return previous.value;
    const entry = { value: Promise.resolve().then(load), expires: Infinity };
    this.entries.set(key, entry);
    void entry.value.then(() => {
      entry.expires = Date.now() + this.ttlMs;
    }, () => {
      if (this.entries.get(key) === entry) this.entries.delete(key);
    });
    return entry.value;
  }
}
