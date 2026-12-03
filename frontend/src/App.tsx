import { useEffect, useRef, type ComponentType } from "react";
import { AnimatePresence, MotionConfig, motion } from "motion/react";
import { Sidebar, TabBar, TopBar, NAV } from "@/components/shell";
import { useSession, type View } from "@/lib/session";
import { viewV } from "@/lib/motion";
import { OverviewView } from "@/views/overview";
import { InboxView } from "@/views/inbox";
import { EntitiesView } from "@/views/entities";
import { AskView } from "@/views/ask";
import { SourcesView } from "@/views/sources";
import { QualityView } from "@/views/quality";
import { AuditView, OpsView, RulesView } from "@/views/admin";
import { SettingsView } from "@/views/settings";

const VIEW: Record<View, ComponentType> = {
  overview: OverviewView, inbox: InboxView, entities: EntitiesView, ask: AskView, sources: SourcesView,
  rules: RulesView, audit: AuditView, quality: QualityView, ops: OpsView, settings: SettingsView,
};

export function App() {
  const { view, me, demo } = useSession();
  const main = useRef<HTMLElement | null>(null);
  const Page = VIEW[view];
  useEffect(() => {
    document.title = `${NAV.find((n) => n.id === view)?.label ?? "Provenance"} · Provenance`;
    main.current?.scrollTo({ top: 0 });
  }, [view]);
  return (
    <MotionConfig reducedMotion="user">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[60] focus:rounded-full focus:bg-card focus:px-4 focus:py-2 focus:shadow-pop">Skip to content</a>
      <div className="flex h-dvh gap-3 p-2.5 sm:gap-4 sm:p-4">
        <Sidebar />
        <div className="flex min-w-0 flex-1 flex-col gap-3 sm:gap-4">
          <TopBar />
          {demo ? (
            <p role="note" className="rounded-2xl bg-amber-bg px-4 py-2.5 text-[13.5px] text-amber">
              Public demo on synthetic data. Pick any user in the top right. Uploads, connectors and configuration changes are turned off.
            </p>
          ) : null}
          <main id="main" ref={main} tabIndex={-1} className="scroll-thin min-h-0 flex-1 overflow-y-auto rounded-[26px] pb-28 outline-none lg:pb-6">
            <AnimatePresence mode="wait">
              {me ? (
                <motion.div key={`${view}-${me.id}`} variants={viewV} initial="hidden" animate="show" exit="exit" className="mx-auto max-w-[1440px] px-0.5 pt-2 sm:px-2">
                  <Page />
                </motion.div>
              ) : null}
            </AnimatePresence>
          </main>
        </div>
      </div>
      <TabBar />
    </MotionConfig>
  );
}
