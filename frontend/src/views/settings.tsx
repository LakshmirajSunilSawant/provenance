import { motion } from "motion/react";
import { Check, Moon, Sun } from "lucide-react";
import { Card, CardTitle } from "@/components/ui/card";
import { Segmented } from "@/components/ui/segmented";
import { KV, PageHead } from "@/components/ui/misc";
import { useToast } from "@/components/ui/toast";
import { put } from "@/lib/api";
import { ACCENTS, useAppearance, useSession } from "@/lib/session";
import { cn } from "@/lib/utils";

export function SettingsView() {
  const { me, refresh } = useSession();
  const { dark, setDark, accent, setAccent } = useAppearance();
  const toast = useToast();
  const setDigest = async (d: string) => {
    try { await put("/v1/me/preferences", { digest: d }); toast(`Digest set to ${d}`); refresh(); } catch (e) { toast((e as Error).message); }
  };
  return (
    <>
      <PageHead title="Settings" sub="Appearance is saved in this browser. Notification preferences are saved on the server." />
      <div className="grid gap-4 xl:grid-cols-2">
        <Card label="Appearance">
          <CardTitle>Appearance</CardTitle>
          <div className="mt-5 grid gap-6">
            <div>
              <p className="mb-2 text-[13.5px] font-medium text-muted-foreground">Theme</p>
              <div className="grid grid-cols-2 gap-3">
                {[{ d: false, label: "Light", Icon: Sun }, { d: true, label: "Dark", Icon: Moon }].map(({ d, label, Icon }) => (
                  <button key={label} type="button" aria-pressed={dark === d} onClick={() => setDark(d)}
                    className={cn("focus-ring flex cursor-pointer items-center gap-3 rounded-2xl p-4 text-left transition-shadow", dark === d ? "bg-accent-soft shadow-[inset_0_0_0_2px_var(--accent-600)]" : "bg-surface")}>
                    <Icon className="h-5 w-5" /><span className="font-medium">{label}</span>
                    {dark === d ? <Check className="ml-auto h-4 w-4 text-accent-text" /> : null}
                  </button>
                ))}
              </div>
            </div>
            <div>
              <p className="mb-2 text-[13.5px] font-medium text-muted-foreground">Accent</p>
              <div className="flex flex-wrap gap-3" role="radiogroup" aria-label="Accent colour">
                {ACCENTS.map((a) => (
                  <button key={a.hex} type="button" role="radio" aria-checked={accent === a.hex} onClick={() => setAccent(a.hex)}
                    className={cn("focus-ring flex cursor-pointer items-center gap-2.5 rounded-full py-1.5 pl-1.5 pr-4 text-sm font-medium", accent === a.hex ? "bg-card shadow-[inset_0_0_0_2px_var(--accent-600)]" : "bg-surface")}>
                    <motion.span layout className="grid h-7 w-7 place-items-center rounded-full text-white" style={{ background: a.hex }}>
                      {accent === a.hex ? <Check className="h-4 w-4" /> : null}
                    </motion.span>
                    {a.label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </Card>
        <Card label="Notifications">
          <CardTitle>Notifications</CardTitle>
          <p className="mt-1 text-[13px] text-muted-foreground">How often the digest of new conflicts on your sources is sent. At most one per day.</p>
          {me ? (
            <div className="mt-5">
              <Segmented id="digest" label="Digest frequency" value={me.digest} onChange={setDigest}
                options={[{ id: "daily", label: "Daily" }, { id: "weekly", label: "Weekly" }, { id: "off", label: "Off" }]} />
              <div className="mt-6"><KV rows={[["Signed in as", me.name], ["Team", me.team], ["Roles", me.roles.join(", ")], ["Groups", me.groups.join(", ") || "none"], ["Sources owned", String(me.owned_sources)]]} /></div>
            </div>
          ) : null}
        </Card>
      </div>
    </>
  );
}
