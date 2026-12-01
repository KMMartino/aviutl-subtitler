import { useSyncExternalStore } from "react";

type Listener = () => void;
export type Store<T> = {
  get(): T;
  set(patch: Partial<T> | ((state: T) => Partial<T>)): void;
  replace(next: T): void;
  subscribe(listener: Listener): () => void;
};

/** Minimal external store: no dependencies, works with useSyncExternalStore. */
export function createStore<T extends object>(initial: T): Store<T> {
  let state = initial;
  const listeners = new Set<Listener>();
  const emit = () => listeners.forEach((listener) => listener());
  return {
    get: () => state,
    set(patch) {
      const next = typeof patch === "function" ? patch(state) : patch;
      state = { ...state, ...next };
      emit();
    },
    replace(next) {
      state = next;
      emit();
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

/** Subscribe a component to a slice of a store. The selector must return stable values. */
export function useStore<T extends object, S>(store: Store<T>, selector: (state: T) => S): S {
  return useSyncExternalStore(store.subscribe, () => selector(store.get()));
}
