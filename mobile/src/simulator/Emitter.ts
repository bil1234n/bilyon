export class Emitter<T> {
  private listeners = new Set<(v: T) => void>();

  subscribe(cb: (v: T) => void): () => void {
    this.listeners.add(cb);
    return () => {
      this.listeners.delete(cb);
    };
  }

  emit(v: T): void {
    this.listeners.forEach(l => l(v));
  }

  get size(): number {
    return this.listeners.size;
  }
}
