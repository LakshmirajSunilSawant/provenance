import { useCallback, useEffect, useRef, useState } from "react";
import { animate, useReducedMotion } from "motion/react";

/** Load data; reload when deps change. */
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const seq = useRef(0);
  const reload = useCallback(() => {
    const n = ++seq.current;
    setLoading(true);
    fn().then((d) => { if (n === seq.current) { setData(d); setError(null); } })
      .catch((e: Error) => { if (n === seq.current) setError(e.message); })
      .finally(() => { if (n === seq.current) setLoading(false); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  useEffect(() => { reload(); }, [reload]);
  return { data, error, loading, reload, setData };
}

export function useCountUp(to: number, duration = 1.2) {
  const reduce = useReducedMotion();
  const [v, setV] = useState(reduce ? to : 0);
  const cur = useRef(reduce ? to : 0);
  useEffect(() => {
    if (reduce) { cur.current = to; setV(to); return; }
    const c = animate(cur.current, to, { duration, ease: [0.22, 1, 0.36, 1], onUpdate: (x) => { cur.current = x; setV(x); } });
    return () => c.stop();
  }, [to, reduce, duration]);
  return v;
}
