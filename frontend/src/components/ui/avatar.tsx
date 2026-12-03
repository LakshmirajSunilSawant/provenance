import { initials, tintFor } from "@/lib/utils";

export function Avatar({ name, id, size = 40, ring }: { name: string; id?: string; size?: number; ring?: string }) {
  return (
    <span aria-hidden="true" className="grid flex-none place-items-center rounded-full font-semibold tracking-[0.02em] text-[rgb(19_26_21/0.78)]"
      style={{ width: size, height: size, background: tintFor(id ?? name), fontSize: Math.round(size * 0.32), boxShadow: ring ? `0 0 0 2px ${ring}` : undefined }}>
      {initials(name)}
    </span>
  );
}

export function AvatarStack({ names, size = 28 }: { names: string[]; size?: number }) {
  return (
    <span className="flex">
      {names.slice(0, 4).map((n, i) => (
        <span key={n + i} className={i ? "-ml-[6px]" : ""}><Avatar name={n} size={size} ring="var(--card)" /></span>
      ))}
    </span>
  );
}
