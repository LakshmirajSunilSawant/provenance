import { useEffect, useId, useRef, type ReactNode } from "react";
import { motion } from "motion/react";
import { X } from "lucide-react";
import { E_OUT } from "@/lib/motion";

/** Modal with focus trap and Escape to close. Render inside <AnimatePresence>. */
export function Dialog({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  const box = useRef<HTMLDivElement | null>(null);
  const id = useId();
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    box.current?.querySelector<HTMLElement>("input,textarea,select,button")?.focus();
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "Tab" && box.current) {
        const els = [...box.current.querySelectorAll<HTMLElement>("input,textarea,select,button")];
        const first = els[0], last = els[els.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    };
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("keydown", key); prev?.focus?.(); };
  }, [onClose]);
  return (
    <motion.div className="fixed inset-0 z-[60] grid place-items-center p-4" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
      <button type="button" tabIndex={-1} aria-label="Close dialog" className="absolute inset-0 cursor-default bg-[rgb(13_24_17/0.4)] backdrop-blur-[3px]" onClick={onClose} />
      <motion.div ref={box} role="dialog" aria-modal="true" aria-labelledby={id}
        initial={{ opacity: 0, y: 14, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 8, scale: 0.98, transition: { duration: 0.16 } }}
        transition={{ duration: 0.35, ease: E_OUT }}
        className="relative grid w-full max-w-[460px] gap-4 rounded-[22px] bg-card p-6 shadow-[0_30px_80px_-20px_rgb(19_26_21/0.45)]">
        <div className="flex items-center justify-between">
          <h2 id={id} className="text-[22px] font-semibold tracking-[-0.03em]">{title}</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="focus-ring grid h-9 w-9 cursor-pointer place-items-center rounded-full text-muted-foreground hover:bg-surface hover:text-foreground">
            <X className="h-5 w-5" />
          </button>
        </div>
        {children}
      </motion.div>
    </motion.div>
  );
}
