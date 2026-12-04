/** Runs async tasks strictly one after another (shared across callers). */
export class SerialTaskQueue {
  private tail: Promise<void> = Promise.resolve();

  run<T>(task: () => Promise<T>): Promise<T> {
    const next = this.tail.then(task);
    this.tail = next.then(
      () => undefined,
      () => undefined,
    );
    return next;
  }
}

export const inlineImageLoadQueue = new SerialTaskQueue();
